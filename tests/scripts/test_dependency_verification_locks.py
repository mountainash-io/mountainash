from __future__ import annotations

import base64
import csv
import io
import hashlib
import os
import tomllib
import zipfile
from pathlib import Path

import pytest

from mountainash.core.capabilities.capture import CapturedAddress
from mountainash.core.capabilities.schema import InformationLayer
from scripts.dependency_verification.requests import (
    RunRequest,
    SourceInput,
    canonical_requirements,
    derive_requirements,
    request_fingerprint,
    request_from_record,
    request_to_record,
)
from scripts.dependency_verification.locks import compare_locks, resolve_runtime_lock, validate_lock
from scripts.dependency_verification.toolchain import ToolchainError


REVISION = "a" * 40


def _address(path: str, entry: str = "") -> CapturedAddress:
    return CapturedAddress("https://example.invalid/project.git", path, entry or path, revision=REVISION)


def _request(tmp_path: Path, **changes: object) -> RunRequest:
    values = dict(
        source=_address("src"), oracle=_address("oracle"), control=_address("control"),
        source_root=tmp_path / "source", oracle_root=tmp_path / "oracle", control_root=tmp_path / "control",
        modules=(), subjects=(), backends=(), layer=InformationLayer.NATIVE, mode="minimum",
        python=Path(os.sys.executable), extras=(), hatch_entries=(), hatch_environment="test",
        sources={}, indexes=("https://pypi.org/simple",), find_links=(), constraints=None, upgrades=(),
        witnesses=(), reference_lock=None, attempt_id="attempt-1", input_class="public",
        execution_boundary="operator-boundary-receipt",
    )
    values.update(changes)
    return RunRequest(**values)


def _wheel(
    path: Path, *, name: str, version: str, requirements: tuple[str, ...] = (),
    extras: tuple[str, ...] = (), requires_python: str | None = None,
) -> Path:
    dist = name.replace("-", "_")
    wheel = path / f"{dist}-{version}-py3-none-any.whl"
    metadata = ["Metadata-Version: 2.3", f"Name: {name}", f"Version: {version}"]
    if requires_python is not None:
        metadata.append(f"Requires-Python: {requires_python}")
    metadata.extend(f"Provides-Extra: {extra}" for extra in extras)
    metadata.extend(f"Requires-Dist: {requirement}" for requirement in requirements)
    dist_info = f"{dist}-{version}.dist-info"
    files = {
        f"{dist_info}/METADATA": "\n".join(metadata).encode() + b"\n",
        f"{dist_info}/WHEEL": b"Wheel-Version: 1.0\nTag: py3-none-any\n",
    }
    record_path = f"{dist_info}/RECORD"
    record = io.StringIO(newline="")
    writer = csv.writer(record)
    for filename, contents in files.items():
        digest = base64.urlsafe_b64encode(hashlib.sha256(contents).digest()).rstrip(b"=").decode()
        writer.writerow((filename, f"sha256={digest}", len(contents)))
    writer.writerow((record_path, "", ""))
    files[record_path] = record.getvalue().encode()
    with zipfile.ZipFile(wheel, "w") as archive:
        for filename, contents in files.items():
            archive.writestr(filename, contents)
    return wheel


def _lock(path: Path, *packages: dict[str, object]) -> Path:
    import tomli_w

    path.write_bytes(tomli_w.dumps({"lock-version": "1.0", "created-by": "verifier-test", "environments": ["python_full_version >= '3.12'"], "packages": list(packages)}).encode())
    return path


def _package(name: str, version: str, wheel: Path, *, dependencies: tuple[str, ...] = ()) -> dict[str, object]:
    return {
        "name": name,
        "version": version,
        "dependencies": list(dependencies),
        "wheels": [{"url": wheel.as_uri(), "hashes": {"sha256": hashlib.sha256(wheel.read_bytes()).hexdigest()}}],
    }


def test_derive_requirements_uses_verified_wheel_and_expands_self_extras(tmp_path: Path) -> None:
    source = tmp_path / "source"
    oracle = tmp_path / "oracle"
    source.mkdir()
    oracle.mkdir()
    (source / "pyproject.toml").write_text(
        "[project]\nname='root-app'\nversion='1'\nrequires-python='>=3.12'\n"
        "dependencies=['helper>=1']\n[project.optional-dependencies]\n"
        "feature=['root-app[storage]>=1; python_version >= \"3.12\"', 'extra-lib>=2']\n"
        "storage=['storage-lib>=3']\n", encoding="utf-8"
    )
    (oracle / "pyproject.toml").write_text("[tool.hatch.envs.test]\ndependencies=['pytest>=8']\n", encoding="utf-8")
    wheel = _wheel(
        tmp_path, name="root-app", version="1",
        requirements=(
            "helper>=1",
            "root-app[storage]>=1; python_version >= '3.12' and extra == 'feature'",
            "extra-lib>=2; extra == 'feature'",
            "storage-lib>=3; extra == 'storage'",
        ),
        extras=("feature", "storage"), requires_python=">=3.12",
    )
    request = _request(tmp_path, extras=("feature",), hatch_entries=("pytest",))

    requirements = derive_requirements(request, source, oracle, root_wheel=wheel)

    from packaging.requirements import Requirement

    active = {
        item.name: item for item in map(Requirement, requirements)
        if item.marker is None or item.marker.evaluate({"extra": ""})
    }
    assert set(active) == {"helper", "extra-lib", "storage-lib", "pytest"}
    assert active["extra-lib"].specifier.contains("2")
    assert not active["extra-lib"].specifier.contains("1")
    assert active["storage-lib"].specifier.contains("3")
    assert not active["storage-lib"].specifier.contains("2")


def test_derive_requirements_rejects_unknown_self_extra(tmp_path: Path) -> None:
    source = tmp_path / "source"
    oracle = tmp_path / "oracle"
    source.mkdir()
    oracle.mkdir()
    (oracle / "pyproject.toml").write_text("[tool.hatch.envs.test]\ndependencies=[]\n", encoding="utf-8")
    (source / "pyproject.toml").write_text(
        "[project]\nname='root-app'\nversion='1'\nrequires-python='>=3.12'\n"
        "[project.optional-dependencies]\nfeature=['root-app[missing]>=1']\n", encoding="utf-8"
    )
    wheel = _wheel(
        tmp_path, name="root-app", version="1",
        requirements=("root-app[missing]>=1; extra == 'feature'",), extras=("feature",),
    )

    with pytest.raises(ValueError):
        derive_requirements(_request(tmp_path, extras=("feature",)), source, oracle, root_wheel=wheel)


def test_request_fingerprint_changes_with_target_and_constraint_contents(tmp_path: Path) -> None:
    constraints = tmp_path / "constraints.txt"
    constraints.write_text("demo>=1\n", encoding="utf-8")
    request = _request(tmp_path, constraints=constraints)
    before = request_fingerprint(request, requires_python=">=3.12", target_tags=("py312-none-any",))
    assert before != request_fingerprint(request, requires_python=">=3.12", target_tags=("py313-none-any",))

    constraints.write_text("demo>=2\n", encoding="utf-8")
    assert before != request_fingerprint(request, requires_python=">=3.12", target_tags=("py312-none-any",))


def test_run_request_rejects_conflicting_sources_for_canonical_name(tmp_path: Path) -> None:
    sources = {
        "demo-pkg": SourceInput(kind="git", path=tmp_path / "one", repository="https://example.invalid/one.git", revision=REVISION),
        "demo_pkg": SourceInput(kind="git", path=tmp_path / "two", repository="https://example.invalid/two.git", revision="b" * 40),
    }

    with pytest.raises(ValueError, match="conflicting source"):
        _request(tmp_path, sources=sources)


def test_real_uv_merges_repeated_extras_and_markers(tmp_path: Path) -> None:
    wheelhouse = tmp_path / "wheels"
    wheelhouse.mkdir()
    _wheel(wheelhouse, name="extra-sentinel", version="1.0", extras=("alpha", "beta"))
    requirements = tmp_path / "requirements.txt"
    requirements.write_text(
        'extra-sentinel[beta,alpha]>=1; python_version >= "3.12"\n'
        "extra_sentinel[alpha,beta]>=1; python_version >= '3.12'\n"
        "extra-sentinel[beta]>=1; python_version < '3.0'\n",
        encoding="utf-8",
    )
    output = tmp_path / "lock.toml"

    result = resolve_runtime_lock(
        _request(tmp_path, mode="candidate", indexes=(), find_links=(wheelhouse,)),
        requirements,
        output,
    )

    assert result == output
    assert output.read_text(encoding="utf-8").count('name = "extra-sentinel"') == 1


def test_real_uv_rejects_conflicting_same_name_direct_wheel_sources(tmp_path: Path) -> None:
    left, right = tmp_path / "left", tmp_path / "right"
    left.mkdir()
    right.mkdir()
    left_wheel = _wheel(left, name="conflict-sentinel", version="1.0")
    right_wheel = _wheel(right, name="conflict-sentinel", version="1.0", requirements=("other>=1",))
    requirements = tmp_path / "requirements.txt"
    requirements.write_text(
        f"conflict-sentinel @ {left_wheel.as_uri()}\nconflict_sentinel @ {right_wheel.as_uri()}\n",
        encoding="utf-8",
    )

    with pytest.raises(ToolchainError):
        resolve_runtime_lock(_request(tmp_path, mode="candidate", indexes=()), requirements, tmp_path / "lock.toml")


def test_real_uv_minimum_and_candidate_keep_full_artifact_differences(tmp_path: Path) -> None:
    wheelhouse = tmp_path / "wheels"
    wheelhouse.mkdir()
    _wheel(wheelhouse, name="policy-root", version="1.0", requirements=("policy-helper>=1,<2",))
    _wheel(wheelhouse, name="policy-root", version="2.0", requirements=("policy-helper>=2",))
    _wheel(wheelhouse, name="policy-helper", version="1.0")
    _wheel(wheelhouse, name="policy-helper", version="2.0")
    requirements = tmp_path / "requirements.txt"
    requirements.write_text("policy-root>=1\n", encoding="utf-8")
    minimum = resolve_runtime_lock(
        _request(tmp_path, mode="minimum", indexes=(), find_links=(wheelhouse,)),
        requirements,
        tmp_path / "minimum.toml",
    )
    candidate = resolve_runtime_lock(
        _request(tmp_path, mode="candidate", indexes=(), find_links=(wheelhouse,), upgrades=("policy-root",)),
        requirements,
        tmp_path / "candidate.toml",
    )

    before = {item["name"]: item["version"] for item in tomllib.loads(minimum.read_text())["packages"]}
    after = {item["name"]: item["version"] for item in tomllib.loads(candidate.read_text())["packages"]}
    assert before["policy-root"] == "1.0"
    assert after["policy-root"] == "2.0"
    diff = compare_locks(minimum, candidate)
    assert {"policy-root", "policy-helper"} <= diff["changed"].keys()


def test_canonical_requirements_deduplicates_extra_marker_spellings() -> None:
    requirements = canonical_requirements((
        "feature-lib[z,a]>=2; python_version >= \"3.12\"",
        "feature-lib[a,z]>=2; python_version >= '3.12'",
    ))

    assert len(requirements) == 1


def test_request_record_roundtrip_needs_no_live_checkout(tmp_path: Path) -> None:
    request = _request(tmp_path)
    record = request_to_record(request, root=tmp_path)

    restored = request_from_record(record, root=tmp_path / "relocated")

    assert restored.source == request.source
    assert restored.source_root == tmp_path / "relocated" / "source"
    assert restored.layer is InformationLayer.NATIVE


def test_resolve_runtime_lock_keeps_reference_bytes_and_skips_resolution(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from scripts.dependency_verification import locks

    reference = tmp_path / "reference.toml"
    reference.write_bytes(b"retained original lock bytes\n")
    request = _request(tmp_path, mode="reference", reference_lock=reference)
    monkeypatch.setattr(locks, "compile_lock", lambda *args, **kwargs: pytest.fail("reference mode resolved again"))

    assert resolve_runtime_lock(request, tmp_path / "requirements.txt", tmp_path / "output.toml") == reference
    assert reference.read_bytes() == b"retained original lock bytes\n"


def test_validate_lock_rejects_duplicate_selected_distribution(tmp_path: Path) -> None:
    wheel = _wheel(tmp_path, name="demo-pkg", version="1")
    duplicate = _package("demo-pkg", "1", wheel)
    request = _request(tmp_path, find_links=(tmp_path,))
    lock = _lock(tmp_path / "pylock.toml", duplicate)
    validate_lock(lock, request)
    _lock(lock, duplicate, duplicate)
    with pytest.raises(ValueError):
        validate_lock(lock, request)


def test_real_uv_minimum_rejects_textual_floor_blocked_by_transitive_constraint(tmp_path: Path) -> None:
    """Use two real wheel releases; direct floor 1.0 is unavailable under helper>=2."""
    wheelhouse = tmp_path / "wheels"
    wheelhouse.mkdir()
    _wheel(wheelhouse, name="floor-root", version="1.0", requirements=("floor-helper<2",))
    _wheel(wheelhouse, name="floor-root", version="2.0", requirements=("floor-helper>=2",))
    _wheel(wheelhouse, name="floor-helper", version="2.0")
    requirements = tmp_path / "requirements.txt"
    requirements.write_text("floor-root>=1\n", encoding="utf-8")
    constraints = tmp_path / "constraints.txt"
    constraints.write_text("floor-helper>=2\n", encoding="utf-8")
    output = tmp_path / "minimum.toml"
    request = _request(tmp_path, find_links=(wheelhouse,), indexes=(), constraints=constraints)

    result = resolve_runtime_lock(request, requirements, output)

    selected = {item["name"]: item["version"] for item in tomllib.loads(result.read_text())["packages"]}
    assert selected == {"floor-root": "2.0", "floor-helper": "2.0"}


def test_real_uv_ignores_inherited_incompatible_uv_constraint(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wheelhouse = tmp_path / "wheels"
    wheelhouse.mkdir()
    _wheel(wheelhouse, name="uv-env-sentinel", version="1.0")
    requirements = tmp_path / "requirements.txt"
    requirements.write_text("uv-env-sentinel>=1\n", encoding="utf-8")
    output = tmp_path / "candidate.toml"
    constraint = tmp_path / "inherited.txt"
    constraint.write_text("uv-env-sentinel<1\n", encoding="utf-8")
    monkeypatch.setenv("UV_CONSTRAINT", str(constraint))
    request = _request(tmp_path, mode="candidate", find_links=(wheelhouse,), indexes=())

    result = resolve_runtime_lock(request, requirements, output)

    assert result == output
    assert "1.0" in output.read_text(encoding="utf-8")
