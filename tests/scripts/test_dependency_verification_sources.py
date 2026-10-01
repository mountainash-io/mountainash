from __future__ import annotations

import base64
import csv
import hashlib
import io
import os
import subprocess
import tarfile
import zipfile
from dataclasses import replace
from pathlib import Path
from typing import Mapping

import pytest

from mountainash.core.capabilities.capture import CapturedAddress
from mountainash.core.capabilities.schema import InformationLayer
from scripts.dependency_verification.requests import RunRequest, SourceInput
from scripts.dependency_verification.sources import (
    SourcePreparationError,
    _artifact,
    _target_info,
    _validate_closure,
    materialize_lock,
    prepare_sources,
)


REPOSITORY = "https://example.invalid/verifier.git"


def _git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(root), *args], check=True, capture_output=True, text=True,
    )
    return result.stdout.strip()


def _project(root: Path, *, dependencies: tuple[str, ...] = ()) -> str:
    root.mkdir(parents=True)
    requirements = ", ".join(repr(item) for item in dependencies)
    dependency_metadata = "".join(f"Requires-Dist: {item}\n" for item in dependencies)
    (root / "pyproject.toml").write_text(
        "[build-system]\nrequires = []\nbuild-backend = 'backend'\nbackend-path = ['.']\n\n"
        "[project]\nname = 'verifier-root'\nversion = '1.0'\n"
        f"dependencies = [{requirements}]\n\n"
        "[tool.hatch.envs.test]\ndependencies = []\n",
        encoding="utf-8",
    )
    (root / "backend.py").write_text(
        "import base64, csv, hashlib, io\n"
        "from pathlib import Path\n"
        "from zipfile import ZipFile\n"
        "\n"
        "def get_requires_for_build_wheel(config_settings=None):\n"
        "    return []\n"
        "\n"
        "def build_wheel(wheel_directory, config_settings=None, metadata_directory=None):\n"
        "    name = 'verifier_root-1.0-py3-none-any.whl'\n"
        "    info = 'verifier_root-1.0.dist-info'\n"
        "    metadata = 'Metadata-Version: 2.3\\nName: verifier-root\\nVersion: 1.0\\n'\n"
        f"    metadata += {dependency_metadata!r}\n"
        "    files = {info + '/METADATA': metadata.encode(), info + '/WHEEL': b'Wheel-Version: 1.0\\nTag: py3-none-any\\n'}\n"
        "    record = io.StringIO(newline='')\n"
        "    writer = csv.writer(record, lineterminator='\\n')\n"
        "    for filename, content in files.items():\n"
        "        digest = base64.urlsafe_b64encode(hashlib.sha256(content).digest()).rstrip(b'=').decode()\n"
        "        writer.writerow((filename, 'sha256=' + digest, len(content)))\n"
        "    writer.writerow((info + '/RECORD', '', ''))\n"
        "    files[info + '/RECORD'] = record.getvalue().encode()\n"
        "    with ZipFile(Path(wheel_directory) / name, 'w') as wheel:\n"
        "        for filename, content in files.items():\n"
        "            wheel.writestr(filename, content)\n"
        "    return name\n",
        encoding="utf-8",
    )
    _git(root, "init", "-q")
    _git(root, "config", "user.name", "Verifier Test")
    _git(root, "config", "user.email", "verifier@example.invalid")
    _git(root, "remote", "add", "origin", REPOSITORY)
    _git(root, "add", ".")
    _git(root, "commit", "-q", "-m", "fixture")
    return _git(root, "rev-parse", "HEAD")


def _request(root: Path, revision: str, *, sources: dict[str, SourceInput]) -> RunRequest:
    address = CapturedAddress(REPOSITORY, "pyproject.toml", "project", revision=revision)
    return RunRequest(
        source=address,
        oracle=address,
        control=address,
        source_root=root,
        oracle_root=root,
        control_root=root,
        modules=(),
        subjects=(),
        backends=(),
        layer=InformationLayer.NATIVE,
        mode="reference",
        python=Path(os.sys.executable),
        extras=(),
        hatch_entries=(),
        hatch_environment="test",
        sources=sources,
        indexes=(),
        find_links=(),
        constraints=None,
        upgrades=(),
        witnesses=(),
        reference_lock=None,
        attempt_id="source-test",
        input_class="public",
        execution_boundary={
            "noncredentialed": True,
            "network_isolated": False,
            "description": "operator-provided public source test boundary",
        },
    )


def _archive(path: Path, entries: Mapping[str, bytes]) -> Path:
    with tarfile.open(path, "w:gz") as archive:
        for name, content in entries.items():
            member = tarfile.TarInfo(name)
            member.size = len(content)
            archive.addfile(member, io.BytesIO(content))
    return path


def _record_file(files: Mapping[str, bytes], dist_info: str) -> bytes:
    record = io.StringIO(newline="")
    writer = csv.writer(record, lineterminator="\n")
    for filename, content in files.items():
        digest = base64.urlsafe_b64encode(hashlib.sha256(content).digest()).rstrip(b"=").decode()
        writer.writerow((filename, "sha256=" + digest, len(content)))
    writer.writerow((f"{dist_info}/RECORD", "", ""))
    return record.getvalue().encode()
def _wheel(path: Path, *, name: str, version: str, requirements: tuple[str, ...] = ()) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    dist = name.replace("-", "_")
    wheel = path / f"{dist}-{version}-py3-none-any.whl"
    dist_info = f"{dist}-{version}.dist-info"
    metadata = f"Metadata-Version: 2.3\nName: {name}\nVersion: {version}\n"
    metadata += "".join(f"Requires-Dist: {requirement}\n" for requirement in requirements)
    files = {
        f"{dist_info}/METADATA": metadata.encode(),
        f"{dist_info}/WHEEL": b"Wheel-Version: 1.0\nTag: py3-none-any\n",
    }
    files[f"{dist_info}/RECORD"] = _record_file(files, dist_info)
    with zipfile.ZipFile(wheel, "w") as archive:
        for filename, content in files.items():
            archive.writestr(filename, content)
    return wheel


def _lock(path: Path, wheel: Path) -> Path:
    import tomli_w

    path.write_bytes(tomli_w.dumps({
        "lock-version": "1.0",
        "created-by": "verifier-test",
        "environments": ["python_full_version >= '3.8'"],
        "packages": [{
            "name": "middle",
            "version": "1.0",
            "wheels": [{
                "url": wheel.as_uri(),
                "hashes": {"sha256": hashlib.sha256(wheel.read_bytes()).hexdigest()},
            }],
        }],
    }).encode())
    return path


def test_transitive_git_requirement_matches_original_authorized_identity(tmp_path: Path) -> None:
    revision = "b" * 40
    git_requirement = f"helper @ git+https://example.invalid/helper.git#rev={revision}"
    root = _wheel(tmp_path / "root-wheel", name="root", version="1", requirements=("middle==1.0",))
    middle = _wheel(tmp_path / "middle-wheel", name="middle", version="1.0", requirements=(git_requirement,))
    helper = _wheel(tmp_path / "helper-wheel", name="helper", version="1.0")
    source = SourceInput(
        kind="git",
        path=tmp_path / "helper-source",
        repository="https://example.invalid/helper.git",
        revision=revision,
    )
    selected = {"middle": _artifact(middle), "helper": _artifact(helper)}

    closure = _validate_closure(
        root,
        selected,
        target=_target_info(Path(os.sys.executable), tmp_path),
        root_extras=(),
        runtime_requirements=("middle==1.0",),
        direct_sources={"helper": source},
    )

    assert closure["middle"] == (git_requirement,)


def test_transitive_git_requirement_rejects_an_unauthorized_revision(tmp_path: Path) -> None:
    revision = "b" * 40
    git_requirement = f"helper @ git+https://example.invalid/helper.git#rev={revision}"
    root = _wheel(tmp_path / "root-wheel", name="root", version="1", requirements=("middle==1.0",))
    middle = _wheel(tmp_path / "middle-wheel", name="middle", version="1.0", requirements=(git_requirement,))
    helper = _wheel(tmp_path / "helper-wheel", name="helper", version="1.0")
    source = SourceInput(
        kind="git",
        path=tmp_path / "helper-source",
        repository="https://example.invalid/helper.git",
        revision="c" * 40,
    )

    with pytest.raises(SourcePreparationError):
        _validate_closure(
            root,
            {"middle": _artifact(middle), "helper": _artifact(helper)},
            target=_target_info(Path(os.sys.executable), tmp_path),
            root_extras=(),
            runtime_requirements=("middle==1.0",),
            direct_sources={"helper": source},
        )


def test_wrong_archive_source_is_rejected_before_its_build_hook_runs(tmp_path: Path) -> None:
    root = tmp_path / "root"
    revision = _project(root)
    sentinel = tmp_path / "hook-ran"
    archive = _archive(tmp_path / "untrusted.tar.gz", {
        "pyproject.toml": b"[build-system]\nrequires=[]\nbuild-backend='hook_backend'\nbackend-path=['.']\n",
        "hook_backend.py": (
            "from pathlib import Path\n"
            f"Path({str(sentinel)!r}).write_text('executed')\n"
            "def get_requires_for_build_wheel(config_settings=None): return []\n"
        ).encode(),
    })
    bad_source = SourceInput(
        kind="archive", path=archive, sha256="0" * 64,
    )

    with pytest.raises(SourcePreparationError):
        prepare_sources(_request(root, revision, sources={"hook-package": bad_source}), tmp_path / "workspace")

    assert not sentinel.exists()


def test_archive_path_escape_is_rejected_without_writing_outside_extraction_root(tmp_path: Path) -> None:
    root = tmp_path / "root"
    revision = _project(root)
    archive = _archive(tmp_path / "escape.tar.gz", {
        "../../escaped.txt": b"outside",
        "project/pyproject.toml": b"[build-system]\nrequires=[]\nbuild-backend='missing_backend'\n",
    })
    source = SourceInput(
        kind="archive", path=archive, sha256=hashlib.sha256(archive.read_bytes()).hexdigest(),
    )

    with pytest.raises(SourcePreparationError):
        prepare_sources(_request(root, revision, sources={"escape-package": source}), tmp_path / "workspace")

    assert not (tmp_path / "escaped.txt").exists()


def test_wheel_source_hash_mismatch_is_rejected_before_accepting_metadata(tmp_path: Path) -> None:
    root = tmp_path / "root"
    revision = _project(root)
    wheel = _wheel(tmp_path / "wheels", name="wheel-package", version="1.0")
    source = SourceInput(kind="wheel", path=wheel, sha256="0" * 64)

    with pytest.raises(SourcePreparationError):
        prepare_sources(_request(root, revision, sources={"wheel-package": source}), tmp_path / "workspace")


def test_metadata_closure_rejects_a_missing_transitive_wheel(tmp_path: Path) -> None:
    root = tmp_path / "root"
    revision = _project(root, dependencies=("middle==1.0",))
    valid = _wheel(tmp_path / "valid", name="middle", version="1.0")
    request = replace(_request(root, revision, sources={}), find_links=(valid.parent,))
    workspace = tmp_path / "valid-workspace"
    prepared = prepare_sources(request, workspace)
    installation = materialize_lock(_lock(tmp_path / "pylock.valid.toml", valid), prepared, workspace)
    assert installation.metadata_closure["verifier-root"] == ("middle==1.0",)
    assert installation.metadata_closure["middle"] == ()

    middle = _wheel(tmp_path / "invalid", name="middle", version="1.0", requirements=("missing-leaf==2.0",))
    request = replace(request, find_links=(middle.parent,))
    workspace = tmp_path / "invalid-workspace"
    prepared = prepare_sources(request, workspace)
    lock = _lock(tmp_path / "pylock.invalid.toml", middle)
    with pytest.raises(SourcePreparationError):
        materialize_lock(lock, prepared, workspace)

def test_wrong_git_revision_is_rejected_before_its_build_hook_runs(tmp_path: Path) -> None:
    root = tmp_path / "root"
    revision = _project(root)
    direct = tmp_path / "direct"
    _project(direct)
    sentinel = tmp_path / "hook-ran"
    backend = direct / "backend.py"
    backend.write_text(backend.read_text(encoding="utf-8") + f"\nPath({str(sentinel)!r}).write_text('executed')\n", encoding="utf-8")
    _git(direct, "add", "backend.py")
    _git(direct, "commit", "-q", "-m", "sentinel hook")
    source = SourceInput(kind="git", path=direct, repository=REPOSITORY, revision="0" * 40)

    with pytest.raises(SourcePreparationError):
        prepare_sources(_request(root, revision, sources={"direct-package": source}), tmp_path / "workspace")

    assert not sentinel.exists()


def test_missing_git_subdirectory_is_rejected_before_its_build_hook_runs(tmp_path: Path) -> None:
    root = tmp_path / "root"
    revision = _project(root)
    direct = tmp_path / "direct"
    _project(direct)
    sentinel = tmp_path / "hook-ran"
    backend = direct / "backend.py"
    backend.write_text(backend.read_text(encoding="utf-8") + f"\nPath({str(sentinel)!r}).write_text('executed')\n", encoding="utf-8")
    _git(direct, "add", "backend.py")
    _git(direct, "commit", "-q", "-m", "sentinel hook")
    direct_revision = _git(direct, "rev-parse", "HEAD")
    source = SourceInput(
        kind="git",
        path=direct,
        repository=REPOSITORY,
        revision=direct_revision,
        subdirectory="missing-project",
    )

    with pytest.raises(SourcePreparationError):
        prepare_sources(_request(root, revision, sources={"direct-package": source}), tmp_path / "workspace")

    assert not sentinel.exists()


def test_dirty_local_git_source_is_rejected_before_its_build_hook_runs(tmp_path: Path) -> None:
    root = tmp_path / "root"
    revision = _project(root)
    direct = tmp_path / "direct"
    direct_revision = _project(direct)
    sentinel = tmp_path / "hook-ran"
    backend = direct / "backend.py"
    backend.write_text(backend.read_text(encoding="utf-8") + f"\nPath({str(sentinel)!r}).write_text('executed')\n", encoding="utf-8")
    source = SourceInput(
        kind="git",
        path=direct,
        repository=REPOSITORY,
        revision=direct_revision,
    )

    with pytest.raises(SourcePreparationError):
        prepare_sources(_request(root, revision, sources={"direct-package": source}), tmp_path / "workspace")

    assert not sentinel.exists()


def test_archive_symlink_escape_is_rejected_before_its_build_hook_runs(tmp_path: Path) -> None:
    root = tmp_path / "root"
    revision = _project(root)
    sentinel = tmp_path / "hook-ran"
    archive_path = tmp_path / "escape-link.tar.gz"
    pyproject = (
        "[build-system]\nrequires=[]\nbuild-backend='hook_backend'\nbackend-path=['.']\n"
    ).encode()
    backend = (
        "from pathlib import Path\n"
        f"Path({str(sentinel)!r}).write_text('executed')\n"
        "def get_requires_for_build_wheel(config_settings=None): return []\n"
    ).encode()
    with tarfile.open(archive_path, "w:gz") as archive:
        for name, content in (("project/pyproject.toml", pyproject), ("project/hook_backend.py", backend)):
            member = tarfile.TarInfo(name)
            member.size = len(content)
            archive.addfile(member, io.BytesIO(content))
        link = tarfile.TarInfo("project/escape")
        link.type = tarfile.SYMTYPE
        link.linkname = "../../../escaped.txt"
        archive.addfile(link)
    source = SourceInput(
        kind="archive",
        path=archive_path,
        sha256=hashlib.sha256(archive_path.read_bytes()).hexdigest(),
        subdirectory="project",
    )

    with pytest.raises(SourcePreparationError):
        prepare_sources(_request(root, revision, sources={"escape-package": source}), tmp_path / "workspace")

    assert not sentinel.exists()
    assert not (tmp_path / "escaped.txt").exists()


def test_relative_wheel_binding_survives_original_lock_retention(tmp_path: Path) -> None:
    root = tmp_path / "root"
    revision = _project(root, dependencies=("middle==1.0",))
    middle = _wheel(tmp_path / "wheels", name="middle", version="1.0")
    request = replace(_request(root, revision, sources={}), find_links=(middle.parent,))
    workspace = tmp_path / "workspace"
    prepared = prepare_sources(request, workspace)
    lock = tmp_path / "pylock.toml"
    lock.write_text(
        'lock-version = "1.0"\ncreated-by = "verifier-test"\n[[packages]]\nname = "middle"\nversion = "1.0"\n'
        '[[packages.wheels]]\n'
        f'path = "{middle.relative_to(tmp_path).as_posix()}"\n'
        f'hashes = {{sha256 = "{hashlib.sha256(middle.read_bytes()).hexdigest()}"}}\n'
    )
    installation = materialize_lock(lock, prepared, workspace)
    assert installation.selected_wheels["middle"].path.read_bytes() == middle.read_bytes()
    assert installation.original_lock.read_bytes() == lock.read_bytes()
