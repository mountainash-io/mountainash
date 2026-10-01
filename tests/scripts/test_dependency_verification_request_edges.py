from __future__ import annotations

import base64
import csv
import hashlib
import io
import os
import zipfile
from pathlib import Path

import pytest

from mountainash.core.capabilities.capture import CapturedAddress
from mountainash.core.capabilities.schema import InformationLayer
from scripts.dependency_verification.requests import RunRequest, SourceInput, derive_requirements


REVISION = "a" * 40


def _request(tmp_path: Path, **changes: object) -> RunRequest:
    values = dict(
        source=CapturedAddress("https://example.invalid/project.git", "src", "src", revision=REVISION),
        oracle=CapturedAddress("https://example.invalid/project.git", "oracle", "oracle", revision=REVISION),
        control=CapturedAddress("https://example.invalid/project.git", "control", "control", revision=REVISION),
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
    path: Path, *, name: str = "root-app", version: str = "1", requirements: tuple[str, ...] = (),
    extras: tuple[str, ...] = (),
) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    dist = name.replace("-", "_")
    wheel = path / f"{dist}-{version}-py3-none-any.whl"
    metadata = ["Metadata-Version: 2.3", f"Name: {name}", f"Version: {version}"]
    metadata.extend(f"Provides-Extra: {extra}" for extra in extras)
    metadata.extend(f"Requires-Dist: {requirement}" for requirement in requirements)
    files = {
        f"{dist}-{version}.dist-info/METADATA": "\n".join(metadata).encode() + b"\n",
        f"{dist}-{version}.dist-info/WHEEL": b"Wheel-Version: 1.0\nTag: py3-none-any\n",
    }
    record_path = f"{dist}-{version}.dist-info/RECORD"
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


def _projects(tmp_path: Path, *, project: str = "[project]\nname='root-app'\nversion='1'\n") -> tuple[Path, Path]:
    source = tmp_path / "source"
    oracle = tmp_path / "oracle"
    source.mkdir()
    oracle.mkdir()
    (source / "pyproject.toml").write_text(project, encoding="utf-8")
    (oracle / "pyproject.toml").write_text("[tool.hatch.envs.test]\ndependencies=[]\n", encoding="utf-8")
    return source, oracle


def test_reads_selected_entries_from_standalone_hatch_toml(tmp_path: Path) -> None:
    source, oracle = _projects(tmp_path)
    (oracle / "hatch.toml").write_text("[envs.test]\ndependencies=['pytest>=8']\n", encoding="utf-8")
    wheel = _wheel(tmp_path)

    result = derive_requirements(_request(tmp_path, hatch_entries=("pytest",)), source, oracle, root_wheel=wheel)

    assert "pytest>=8" in result


def test_rewrites_only_authorized_hatch_sibling_direct_reference(tmp_path: Path) -> None:
    source, oracle = _projects(tmp_path)
    sibling = tmp_path / "sibling"
    sibling.mkdir()
    (oracle / "hatch.toml").write_text(
        "[envs.test]\ndependencies=['sibling-lib @ {root:uri}/../sibling']\n", encoding="utf-8"
    )
    wheel = _wheel(tmp_path)
    prepared = _wheel(tmp_path / "prepared", name="sibling-lib")
    original = SourceInput(
        kind="git", path=sibling, repository="https://example.invalid/sibling.git", revision=REVISION
    )
    runtime = SourceInput(kind="wheel", path=prepared, sha256=hashlib.sha256(prepared.read_bytes()).hexdigest())

    result = derive_requirements(
        _request(tmp_path, hatch_entries=("sibling-lib",), sources={"sibling-lib": runtime}),
        source, oracle, root_wheel=wheel, authorized_sources={"sibling-lib": original},
    )
    assert any(f"sibling-lib @ {prepared.as_uri()}" == item for item in result)




def test_unrewritten_requirements_preserve_authored_version_restrictions(tmp_path: Path) -> None:
    source, oracle = _projects(tmp_path)
    (oracle / "hatch.toml").write_text("[envs.test]\ndependencies=['sibling-lib>=2,<3']\n", encoding="utf-8")
    wheel = _wheel(tmp_path)
    prepared = _wheel(tmp_path / "prepared", name="sibling-lib", version="2")
    runtime = SourceInput(kind="wheel", path=prepared, sha256=hashlib.sha256(prepared.read_bytes()).hexdigest())

    authored = derive_requirements(
        _request(tmp_path, hatch_entries=("sibling-lib",), sources={"sibling-lib": runtime}),
        source, oracle, root_wheel=wheel, rewrite_sources=False,
    )

    assert authored == ("sibling-lib<3,>=2",)



def test_rejects_unrelated_direct_uri_even_if_source_name_is_authorized(tmp_path: Path) -> None:
    source, oracle = _projects(tmp_path)
    sibling = tmp_path / "sibling"
    sibling.mkdir()
    (oracle / "hatch.toml").write_text(
        "[envs.test]\ndependencies=['sibling-lib @ https://unrelated.invalid/sibling.whl']\n", encoding="utf-8"
    )
    wheel = _wheel(tmp_path)
    prepared = _wheel(tmp_path / "prepared", name="sibling-lib")
    original = SourceInput(
        kind="git", path=sibling, repository="https://example.invalid/sibling.git", revision=REVISION
    )
    runtime = SourceInput(kind="wheel", path=prepared, sha256=hashlib.sha256(prepared.read_bytes()).hexdigest())

    with pytest.raises(ValueError):
        derive_requirements(
            _request(tmp_path, hatch_entries=("sibling-lib",), sources={"sibling-lib": runtime}),
            source, oracle, root_wheel=wheel, authorized_sources={"sibling-lib": original},
        )


def test_inactive_hatch_self_reference_does_not_activate_its_extra(tmp_path: Path) -> None:
    source, oracle = _projects(
        tmp_path,
        project="[project]\nname='root-app'\nversion='1'\n[project.optional-dependencies]\nfeature=['feature-lib>=1']\n",
    )
    (oracle / "hatch.toml").write_text(
        "[envs.test]\ndependencies=[\"root-app[feature]; python_version < '3.0'\"]\n", encoding="utf-8"
    )
    wheel = _wheel(tmp_path, requirements=("feature-lib>=1; extra == 'feature'",), extras=("feature",))

    result = derive_requirements(_request(tmp_path, hatch_entries=("root-app",)), source, oracle, root_wheel=wheel)

    assert not any(item.startswith("feature-lib") for item in result)


def test_base_environment_keeps_active_or_mixed_extra_requirement(tmp_path: Path) -> None:
    source, oracle = _projects(
        tmp_path,
        project="[project]\nname='root-app'\nversion='1'\ndynamic=['dependencies']\n",
    )
    wheel = _wheel(
        tmp_path, requirements=("shared-lib>=1; extra == 'feature' or python_version >= '3.0'",),
        extras=("feature",),
    )

    result = derive_requirements(_request(tmp_path), source, oracle, root_wheel=wheel)

    assert any(item.startswith("shared-lib>=1") for item in result)


def test_static_optional_dependency_marker_must_match_wheel_metadata(tmp_path: Path) -> None:
    source, oracle = _projects(
        tmp_path,
        project=(
            "[project]\nname='root-app'\nversion='1'\n"
            "[project.optional-dependencies]\nfeature=[\"helper; python_version >= '3.13'\"]\n"
        ),
    )
    wheel = _wheel(
        tmp_path, requirements=("helper; extra == 'feature' and python_version >= '3.12'",), extras=("feature",)
    )

    with pytest.raises(ValueError):
        derive_requirements(_request(tmp_path, extras=("feature",)), source, oracle, root_wheel=wheel)


def test_semantically_matching_optional_dependency_markers_are_accepted(tmp_path: Path) -> None:
    source, oracle = _projects(
        tmp_path,
        project=(
            "[project]\nname='root-app'\nversion='1'\n"
            "[project.optional-dependencies]\nfeature=[\"helper; python_version >= '3.12'\"]\n"
        ),
    )
    wheel = _wheel(
        tmp_path, requirements=("helper; python_version >= '3.12' and extra == 'feature'",), extras=("feature",)
    )

    result = derive_requirements(_request(tmp_path, extras=("feature",)), source, oracle, root_wheel=wheel)

    from packaging.requirements import Requirement

    active = {
        item.name for item in map(Requirement, result)
        if item.marker is None or item.marker.evaluate({"extra": ""})
    }
    assert active == {"helper"}
