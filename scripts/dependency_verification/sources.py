"""Verified source acquisition, PEP 517 builds, and frozen wheel installations."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib
import urllib.parse
import urllib.request
import venv
import zipfile
from dataclasses import dataclass, field, replace
from email.parser import Parser
from pathlib import Path, PurePosixPath
from types import MappingProxyType
from typing import Any, Iterable, Mapping, Sequence

from packaging.markers import Marker, default_environment
from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet
from packaging.tags import compatible_tags, cpython_tags, generic_tags, parse_tag, platform_tags, sys_tags
from packaging.utils import canonicalize_name, parse_wheel_filename
from packaging.version import InvalidVersion, Version

from mountainash.core.capabilities.capture import CapturedAddress
from scripts.dependency_verification.requests import (
    RunRequest,
    SourceInput,
    direct_source_matches,
    derive_requirements,
    request_fingerprint,
    target_metadata,
    request_to_record,
)
from scripts.dependency_verification.toolchain import compile_lock, sync_lock


@dataclass(frozen=True)
class WheelArtifact:
    name: str
    version: str
    path: Path
    sha256: str
    tags: tuple[str, ...]


@dataclass(frozen=True)
class SourceProvenance:
    distribution: str
    kind: str
    locator: str
    repository: str | None
    revision: str | None
    subdirectory: str | None
    captured_path: str | None
    captured_entry: str | None
    source_sha256: str
    snapshot: Path
    snapshot_sha256: str
    project_directory: Path | None
    project_tree_sha256: str | None
    wheel: Path
    wheel_sha256: str
    wheel_name: str
    wheel_version: str


@dataclass(frozen=True)
class BuildProvenance:
    distribution: str
    wheel_name: str
    wheel_version: str
    source_directory: Path
    source_tree_sha256: str
    backend_path: tuple[str, ...]
    backend: str
    static_requirements: tuple[str, ...]
    dynamic_requirements: tuple[str, ...]
    config_settings: tuple[tuple[str, str], ...]
    build_lock: Path
    build_lock_sha256: str
    selected_artifacts: tuple[WheelArtifact, ...]
    uv_version: str
    python_version: str

    @property
    def identity(self) -> str:
        value = {
            "distribution": self.distribution,
            "wheel_name": self.wheel_name,
            "wheel_version": self.wheel_version,
            "source_tree_sha256": self.source_tree_sha256,
            "backend": self.backend,
            "backend_path": self.backend_path,
            "static_requirements": self.static_requirements,
            "dynamic_requirements": self.dynamic_requirements,
            "config_settings": self.config_settings,
            "selected_artifacts": [
                (item.name, item.version, item.sha256, item.tags) for item in self.selected_artifacts
            ],
            "uv_version": self.uv_version,
            "python_version": self.python_version,
        }
        encoded = json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()


@dataclass(frozen=True)
class PreparedSources:
    source_root: Path
    oracle_root: Path
    control_root: Path
    root_wheel: Path
    dependency_wheels: Mapping[str, Path]
    original_request: RunRequest
    runtime_request: RunRequest
    runtime_requirements: tuple[str, ...]
    authored_requirements: tuple[str, ...]
    source_provenance: tuple[SourceProvenance, ...]
    build_provenance: tuple[BuildProvenance, ...]
    workspace: Path

    def __post_init__(self) -> None:
        object.__setattr__(self, "dependency_wheels", MappingProxyType(dict(self.dependency_wheels)))

@dataclass(frozen=True)
class FrozenInstallation:
    manifest_path: Path
    source_root: Path
    oracle_root: Path
    control_root: Path
    request_fingerprint: str
    target_python: Path
    target_version: str
    target_tags: tuple[str, ...]
    original_lock: Path
    effective_lock: Path
    original_lock_sha256: str
    effective_lock_sha256: str
    root_wheel: WheelArtifact
    selected_wheels: Mapping[str, WheelArtifact]
    source_provenance: tuple[SourceProvenance, ...]
    build_provenance: tuple[BuildProvenance, ...]
    metadata_closure: Mapping[str, tuple[str, ...]]
    target_environment: Mapping[str, str] = field(default_factory=dict)
    request_record: Mapping[str, Any] = field(default_factory=dict)
    runtime_requirements: tuple[str, ...] = ()
    root_extras: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "selected_wheels", MappingProxyType(dict(self.selected_wheels)))
        object.__setattr__(self, "metadata_closure", MappingProxyType({key: tuple(value) for key, value in self.metadata_closure.items()}))
        object.__setattr__(self, "target_environment", MappingProxyType(dict(self.target_environment)))
        object.__setattr__(self, "request_record", MappingProxyType(dict(self.request_record)))
        object.__setattr__(self, "runtime_requirements", tuple(self.runtime_requirements))
        object.__setattr__(self, "root_extras", tuple(self.root_extras))


class SourcePreparationError(RuntimeError):
    """A source, build, or frozen-installation input was not authorized or complete."""

    def __init__(
        self,
        message: str,
        *,
        argv: tuple[str, ...] = (),
        returncode: int | None = None,
        stdout: str = "",
        stderr: str = "",
    ) -> None:
        self.argv = argv
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr
        super().__init__(message)


@dataclass(frozen=True)
class _Target:
    python: Path
    version: str
    major_minor: tuple[int, int]
    environment: Mapping[str, str]
    tags: tuple[str, ...]


@dataclass(frozen=True)
class _SourceSnapshot:
    distribution: str
    kind: str
    locator: str
    repository: str | None
    revision: str | None
    subdirectory: str | None
    source_sha256: str
    snapshot: Path
    snapshot_sha256: str
    project_root: Path | None
    wheel: Path | None
    wheel_sha256: str | None

def validate_execution_boundary(request: RunRequest) -> None:
    """Require the operator's isolation receipt before any project build hook runs."""
    receipt = request.execution_boundary
    if not isinstance(receipt, Mapping):
        raise SourcePreparationError("execution boundary receipt must be a mapping")
    if receipt.get("noncredentialed") is not True:
        raise SourcePreparationError("execution boundary must confirm a noncredentialed operation")
    if type(receipt.get("network_isolated")) is not bool:
        raise SourcePreparationError("execution boundary must explicitly record network isolation")
    description = receipt.get("description")
    if not isinstance(description, str) or not description.strip():
        raise SourcePreparationError("execution boundary must include an operator description")
    if request.input_class == "private" and receipt["network_isolated"] is not True:
        raise SourcePreparationError("private inputs require an operator-provided outbound network isolation boundary")

def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _tree_sha256(root: Path) -> str:
    digest = hashlib.sha256()
    root = root.resolve(strict=True)
    for path in sorted(root.rglob("*"), key=lambda item: item.relative_to(root).as_posix()):
        relative = path.relative_to(root).as_posix().encode("utf-8")
        digest.update(len(relative).to_bytes(8, "big"))
        digest.update(relative)
        if path.is_symlink():
            digest.update(b"L")
            digest.update(os.readlink(path).encode("utf-8"))
        elif path.is_file():
            digest.update(b"F")
            digest.update(bytes.fromhex(_sha256(path)))
        elif path.is_dir():
            digest.update(b"D")
        else:
            raise SourcePreparationError(f"source tree contains unsupported filesystem object: {path}")
    return digest.hexdigest()


def _git(root: Path, *args: str, operation: str) -> str:
    argv = ("git", "-C", str(root), *args)
    try:
        result = subprocess.run(argv, cwd=root, capture_output=True, text=True, check=False)
    except OSError as error:
        raise SourcePreparationError(f"could not start git {operation}: {error}", argv=argv) from error
    if result.returncode:
        raise SourcePreparationError(
            f"git {operation} failed with status {result.returncode}: {result.stderr.strip() or result.stdout.strip()}",
            argv=argv,
            returncode=result.returncode,
            stdout=result.stdout,
            stderr=result.stderr,
        )
    return result.stdout.strip()


def _verify_git_checkout(root: Path, address: CapturedAddress, label: str) -> tuple[str, str]:
    root = root.resolve(strict=True)
    if not root.is_dir():
        raise SourcePreparationError(f"{label} source root is not a directory")
    top = Path(_git(root, "rev-parse", "--show-toplevel", operation=f"identify {label}")).resolve()
    revision = _git(root, "rev-parse", "HEAD", operation=f"read {label} commit")
    dirty = _git(root, "status", "--porcelain", "--untracked-files=all", operation=f"check {label} cleanliness")
    if top != root or address.revision is None or revision != address.revision:
        raise SourcePreparationError(f"{label} checkout differs from its captured immutable revision")
    if dirty:
        raise SourcePreparationError(f"{label} source checkout is dirty or has untracked files")
    remote = _git(root, "remote", "get-url", "origin", operation=f"read {label} repository")
    if not _credential_free_locator(remote) or remote != address.repository:
        raise SourcePreparationError(f"{label} checkout repository differs from its captured repository")
    _reject_gitlinks(root, revision, label)
    return revision, remote


def _credential_free_locator(value: str) -> bool:
    parsed = urllib.parse.urlsplit(value)
    return bool(parsed.scheme and parsed.netloc and parsed.username is None and parsed.password is None)


def _reject_gitlinks(root: Path, revision: str, label: str) -> None:
    listing = _git(root, "ls-tree", "-r", revision, operation=f"inspect {label} tree")
    for line in listing.splitlines():
        if line.startswith("160000 commit "):
            raise SourcePreparationError(f"{label} source contains a submodule without captured immutable identity")


def _relative_parts(name: str, label: str) -> tuple[str, ...]:
    normalized = name.replace("\\", "/")
    path = PurePosixPath(normalized)
    if not normalized or normalized.startswith("/") or re.match(r"^[A-Za-z]:", normalized) or "\x00" in normalized:
        raise SourcePreparationError(f"{label} archive path is absolute or invalid: {name!r}")
    parts = tuple(part for part in path.parts if part not in ("", "."))
    if any(part == ".." for part in parts):
        raise SourcePreparationError(f"{label} archive path escapes its extraction root: {name!r}")
    return parts


def _safe_destination(root: Path, name: str, label: str) -> Path:
    parts = _relative_parts(name, label)
    destination = root.joinpath(*parts)
    if not destination.resolve(strict=False).is_relative_to(root.resolve()):
        raise SourcePreparationError(f"{label} archive path escapes its extraction root: {name!r}")
    return destination


def _safe_link_target(root: Path, destination: Path, target: str, label: str) -> Path:
    if not target or "\x00" in target or target.replace("\\", "/").startswith("/") or re.match(r"^[A-Za-z]:", target):
        raise SourcePreparationError(f"{label} archive link has an absolute or invalid target")
    target_path = Path(target)
    resolved = (destination.parent / target_path).resolve(strict=False)
    if not resolved.is_relative_to(root.resolve()):
        raise SourcePreparationError(f"{label} archive link escapes its extraction root")
    return resolved


def _extract_archive(archive_path: Path, destination: Path, label: str) -> None:
    destination.mkdir(parents=True, exist_ok=False)
    files: list[tuple[str, bytes]] = []
    directories: set[Path] = set()
    links: list[tuple[Path, str]] = []
    seen: set[str] = set()

    def add_file(name: str, content: bytes) -> None:
        target = _safe_destination(destination, name, label)
        key = target.relative_to(destination).as_posix()
        if key in seen:
            raise SourcePreparationError(f"{label} archive contains duplicate path {name!r}")
        seen.add(key)
        files.append((name, content))
        parent = target.parent
        while parent != destination and destination in parent.parents:
            directories.add(parent)
            parent = parent.parent

    if zipfile.is_zipfile(archive_path):
        try:
            with zipfile.ZipFile(archive_path) as archive:
                for item in archive.infolist():
                    name = item.filename
                    target = _safe_destination(destination, name.rstrip("/"), label)
                    mode = item.external_attr >> 16
                    if item.is_dir():
                        directories.add(target)
                    elif (mode & 0o170000) == 0o120000:
                        raw_target = archive.read(item).decode("utf-8")
                        _safe_link_target(destination, target, raw_target, label)
                        links.append((target, raw_target))
                    elif (mode & 0o170000) in (0, 0o100000):
                        add_file(name, archive.read(item))
                    else:
                        raise SourcePreparationError(f"{label} archive contains a special file: {name!r}")
        except (OSError, zipfile.BadZipFile, UnicodeDecodeError) as error:
            raise SourcePreparationError(f"{label} zip archive is unreadable") from error
    else:
        try:
            with tarfile.open(archive_path, "r:*") as archive:
                for item in archive.getmembers():
                    target = _safe_destination(destination, item.name.rstrip("/"), label)
                    if item.isdir():
                        directories.add(target)
                    elif item.isfile():
                        stream = archive.extractfile(item)
                        if stream is None:
                            raise SourcePreparationError(f"{label} archive member is unreadable: {item.name!r}")
                        add_file(item.name, stream.read())
                    elif item.issym():
                        _safe_link_target(destination, target, item.linkname, label)
                        links.append((target, item.linkname))
                    elif item.islnk():
                        link_target = _safe_destination(destination, item.linkname, label)
                        stream = archive.extractfile(item)
                        if stream is None or not link_target.is_relative_to(destination):
                            raise SourcePreparationError(f"{label} archive hard link is invalid")
                        add_file(item.name, stream.read())
                    else:
                        raise SourcePreparationError(f"{label} archive contains a special file: {item.name!r}")
        except (OSError, tarfile.TarError) as error:
            raise SourcePreparationError(f"{label} tar archive is unreadable") from error

    for directory in sorted(directories, key=lambda item: len(item.parts)):
        directory.mkdir(parents=True, exist_ok=True)
    for name, content in files:
        target = _safe_destination(destination, name, label)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    for target, link_target in links:
        _safe_link_target(destination, target, link_target, label)
        target.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(link_target, target)
    for target, _ in links:
        try:
            if not target.resolve(strict=False).is_relative_to(destination.resolve()):
                raise SourcePreparationError(f"{label} archive link escapes its extraction root")
        except RuntimeError as error:
            raise SourcePreparationError(f"{label} archive contains a cyclic link") from error


def _git_snapshot(root: Path, revision: str, subdirectory: str | None, output: Path, label: str) -> tuple[Path, str]:
    output.parent.mkdir(parents=True, exist_ok=True)
    args = ["archive", "--format=tar", revision]
    if subdirectory:
        args.append(subdirectory)
    argv = ("git", "-C", str(root), *args)
    try:
        with output.open("wb") as stream:
            result = subprocess.run(argv, cwd=root, stdout=stream, stderr=subprocess.PIPE, check=False)
    except OSError as error:
        raise SourcePreparationError(f"could not start git archive for {label}: {error}", argv=argv) from error
    if result.returncode:
        raise SourcePreparationError(
            f"git archive failed for {label} with status {result.returncode}: {result.stderr.decode(errors='replace').strip()}",
            argv=argv,
            returncode=result.returncode,
            stderr=result.stderr.decode(errors="replace"),
        )
    extracted = output.with_suffix("").with_suffix("")
    if extracted.exists():
        shutil.rmtree(extracted)
    _extract_archive(output, extracted, label)
    project_root = extracted / subdirectory if subdirectory else extracted
    if not project_root.is_dir():
        raise SourcePreparationError(f"{label} selected git subdirectory does not exist")
    return project_root, _sha256(output)


def _target_info(python: Path, workspace: Path) -> _Target:
    python = Path(os.path.abspath(python))
    try:
        values = target_metadata(python, workspace=workspace)
        version = str(values["python_full_version"])
        major_minor = tuple(int(part) for part in str(values["python_version"]).split("."))
        tags = tuple(str(item) for item in values["tags"])
    except (KeyError, TypeError, ValueError) as error:
        raise SourcePreparationError(f"selected target interpreter metadata is incomplete: {python}") from error
    if len(major_minor) != 2 or not tags:
        raise SourcePreparationError(f"selected target interpreter metadata is incomplete: {python}")
    marker_env = {str(key): str(value) for key, value in default_environment().items()}
    marker_env.update({
        key: str(values[key])
        for key in (
            "implementation_name", "implementation_version", "os_name", "platform_machine",
            "platform_python_implementation", "platform_release", "platform_system",
            "platform_version", "python_full_version", "python_version", "sys_platform",
        )
    })
    return _Target(python, version, major_minor, MappingProxyType(marker_env), tags)


def _target_tag_order(target: _Target) -> tuple[str, ...]:
    return target.tags


def _wheel_metadata(path: Path) -> tuple[str, str, tuple[str, ...], Any, tuple[Requirement, ...], str | None, tuple[str, ...]]:
    if not path.is_file() or path.suffix != ".whl":
        raise SourcePreparationError(f"expected a wheel artifact: {path}")
    try:
        filename_name, filename_version, _build, filename_tags = parse_wheel_filename(path.name)
        with zipfile.ZipFile(path) as archive:
            names = [item for item in archive.namelist() if item.endswith(".dist-info/METADATA")]
            if len(names) != 1:
                raise SourcePreparationError("wheel must contain exactly one dist-info/METADATA")
            message = Parser().parsestr(archive.read(names[0]).decode("utf-8"))
    except (OSError, zipfile.BadZipFile, UnicodeDecodeError, InvalidVersion, ValueError) as error:
        if isinstance(error, SourcePreparationError):
            raise
        raise SourcePreparationError(f"wheel metadata or filename is invalid: {path}") from error
    try:
        name = str(message["Name"])
        version = str(Version(str(message["Version"])))
        if canonicalize_name(name) != canonicalize_name(str(filename_name)) or Version(version) != filename_version:
            raise ValueError("wheel filename and metadata identities differ")
        requirements = tuple(Requirement(item) for item in (message.get_all("Requires-Dist") or ()))
        requires_python = message.get("Requires-Python")
        if requires_python is not None:
            SpecifierSet(requires_python)
        extras = tuple(canonicalize_name(item) for item in (message.get_all("Provides-Extra") or ()))
    except Exception as error:
        raise SourcePreparationError(f"wheel metadata is invalid: {path}") from error
    return name, version, tuple(map(str, filename_tags)), message, requirements, requires_python, extras


def _artifact(path: Path) -> WheelArtifact:
    name, version, tags, *_ = _wheel_metadata(path)
    return WheelArtifact(name, version, path.resolve(), _sha256(path), tags)


def _copy_wheel(source: Path, artifact_dir: Path) -> WheelArtifact:
    artifact_dir.mkdir(parents=True, exist_ok=True)
    original = _artifact(source)
    target_dir = artifact_dir / original.sha256[:16]
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / source.name
    if target.exists():
        if _sha256(target) != original.sha256:
            raise SourcePreparationError("artifact output path already contains different bytes")
    else:
        shutil.copyfile(source, target)
    return WheelArtifact(original.name, original.version, target.resolve(), original.sha256, original.tags)


def _safe_build_environment(workspace: Path) -> dict[str, str]:
    home = workspace / ".build-home"
    temp = workspace / ".build-tmp"
    home.mkdir(parents=True, exist_ok=True)
    temp.mkdir(parents=True, exist_ok=True)
    return {
        "PATH": os.defpath,
        "HOME": str(home),
        "TMPDIR": str(temp),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "PYTHONNOUSERSITE": "1",
        "PYTHONPATH": "",
    }




def _requirements_with_authorized_sources(
    requirements: Sequence[str],
    request: RunRequest,
    context: dict[str, Any],
    workspace: Path,
    stack: tuple[str, ...],
) -> tuple[str, ...]:
    normalized: list[str] = []
    for text in requirements:
        try:
            requirement = Requirement(text)
        except Exception as error:
            raise SourcePreparationError(f"invalid PEP 517 build requirement {text!r}") from error
        if requirement.url is None:
            normalized.append(text)
            continue
        name = canonicalize_name(requirement.name)
        source = request.sources.get(name)
        if source is None or not direct_source_matches(source, requirement.url):
            raise SourcePreparationError(f"build requirement source for {name!r} is not authorized")
        artifact = _prepare_source(request, name, source, context, workspace, stack)
        extras = f"[{','.join(sorted(requirement.extras))}]" if requirement.extras else ""
        marker = f"; {requirement.marker}" if requirement.marker else ""
        normalized.append(f"{requirement.name}{extras} @ {artifact.path.as_uri()}{marker}")
    return tuple(normalized)


def _resolve_build_closure(
    requirements: tuple[str, ...],
    *,
    request: RunRequest,
    target: _Target,
    workspace: Path,
    label: str,
) -> tuple[Path, tuple[WheelArtifact, ...]]:
    build_dir = workspace / "build-closures" / label
    build_dir.mkdir(parents=True, exist_ok=False)
    raw_lock = build_dir / "pylock.build.toml"
    artifact_dir = build_dir / "artifacts"
    artifact_dir.mkdir()
    if requirements:
        requirements_file = build_dir / "requirements.in"
        requirements_file.write_text("\n".join(requirements) + "\n", encoding="utf-8")
        compile_lock(
            requirements_file,
            raw_lock,
            python=request.python,
            mode="reference",
            upgrades=(),
            preferences=None,
            indexes=request.indexes,
            find_links=request.find_links,
            constraints=request.constraints,
            offline=request.input_class == "private",
            workspace=build_dir / "resolver",
        )
        selected_pairs = _materialize_lock_artifacts(
            raw_lock,
            artifact_dir,
            target,
            source_map={},
            target_markers={**target.environment, "extras": set(), "dependency_groups": set()},
            allow_download=request.input_class != "private",
        )
        lock_path = _write_effective_lock(raw_lock, selected_pairs, build_dir / "pylock.effective.toml")
        selected = tuple(artifact for _record, artifact in selected_pairs)
        env_path = build_dir / "environment"
        argv = (str(request.python), "-m", "venv", "--without-pip", str(env_path))
        result = subprocess.run(argv, cwd=build_dir, env=_safe_build_environment(build_dir), capture_output=True, text=True, check=False)
        if result.returncode:
            raise SourcePreparationError(
                f"could not create frozen build environment (status {result.returncode}): {result.stderr.strip()}",
                argv=argv,
                returncode=result.returncode,
                stdout=result.stdout,
                stderr=result.stderr,
            )
        build_python = _venv_python(env_path)
        sync_lock(lock_path, python=build_python, workspace=build_dir)
    else:
        import tomli_w

        raw_lock.write_text(tomli_w.dumps({
            "lock-version": "1.0", "created-by": "mountainash-dependency-verification", "packages": [],
        }), encoding="utf-8")
        lock_path = raw_lock
        selected = ()
        env_path = build_dir / "environment"
        argv = (str(request.python), "-m", "venv", "--without-pip", str(env_path))
        result = subprocess.run(argv, cwd=build_dir, env=_safe_build_environment(build_dir), capture_output=True, text=True, check=False)
        if result.returncode:
            raise SourcePreparationError(
                f"could not create frozen build environment (status {result.returncode}): {result.stderr.strip()}",
                argv=argv,
                returncode=result.returncode,
                stdout=result.stdout,
                stderr=result.stderr,
            )
        build_python = _venv_python(env_path)
    return build_python, tuple(selected)


def _venv_python(root: Path) -> Path:
    return root / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def _materialize_lock_artifacts(
    lock: Path,
    artifact_dir: Path,
    target: _Target,
    *,
    source_map: Mapping[str, WheelArtifact],
    target_markers: Mapping[str, Any],
    allow_download: bool,
) -> tuple[tuple[dict[str, Any], WheelArtifact], ...]:
    from scripts.dependency_verification.locks import _selected as lock_record_selected
    document = tomllib.loads(lock.read_text(encoding="utf-8"))
    packages = document.get("packages")
    if not isinstance(packages, list):
        raise SourcePreparationError("PEP 751 lock has no packages array")
    result: list[tuple[dict[str, Any], WheelArtifact]] = []
    seen: set[str] = set()
    tag_rank = {tag: index for index, tag in enumerate(_target_tag_order(target))}
    for record in packages:
        if not isinstance(record, dict):
            raise SourcePreparationError("PEP 751 package record must be a table")
        if not lock_record_selected(record, target_markers):
            continue
        name = record.get("name")
        version_text = record.get("version")
        if not isinstance(name, str) or not isinstance(version_text, str):
            raise SourcePreparationError("selected PEP 751 package requires a name and version")
        canonical = canonicalize_name(name)
        if canonical in seen:
            raise SourcePreparationError(f"duplicate selected distribution {canonical!r} in PEP 751 lock")
        seen.add(canonical)
        try:
            version = Version(version_text)
        except InvalidVersion as error:
            raise SourcePreparationError(f"invalid locked version for {canonical!r}") from error
        direct = source_map.get(canonical)
        wheels = record.get("wheels")
        if not isinstance(wheels, list) or not wheels:
            raise SourcePreparationError(f"selected package {canonical!r} has no wheel artifacts")
        candidates: list[tuple[int, str, str, Path, str]] = []
        for wheel in wheels:
            if not isinstance(wheel, dict):
                raise SourcePreparationError("wheel record must be a table")
            location = wheel.get("url") or wheel.get("path")
            if not isinstance(location, str):
                raise SourcePreparationError("wheel record must contain a URL or relative path")
            hashes = wheel.get("hashes")
            digest = hashes.get("sha256") if isinstance(hashes, dict) else None
            if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
                raise SourcePreparationError(f"wheel for {canonical!r} must have a lowercase sha256")
            if direct is not None:
                if _lock_url_path(location, lock.parent) != direct.path.resolve() or digest != direct.sha256:
                    continue
            filename = urllib.parse.unquote(urllib.parse.urlsplit(location).path.rsplit("/", 1)[-1])
            try:
                filename_name, filename_version, _build, filename_tags = parse_wheel_filename(filename)
            except (InvalidVersion, ValueError) as error:
                raise SourcePreparationError(f"lock wheel filename is invalid for {canonical!r}") from error
            if canonicalize_name(str(filename_name)) != canonical or filename_version != version:
                raise SourcePreparationError(f"lock wheel identity differs from package record for {canonical!r}")
            matching = [tag_rank[str(tag)] for tag in filename_tags if str(tag) in tag_rank]
            if not matching:
                continue
            candidates.append((min(matching), location, digest, _lock_url_path(location, lock.parent), location))
        if not candidates:
            raise SourcePreparationError(f"no authorized wheel for {canonical!r} matches the target compatibility tags")
        candidates.sort(key=lambda item: (item[0], item[1]))
        _, url, digest, local_path, _ = candidates[0]
        downloaded = _fetch_wheel(url, local_path, digest, artifact_dir, canonical, allow_download=allow_download)
        artifact = _artifact(downloaded)
        if canonicalize_name(artifact.name) != canonical or Version(artifact.version) != version:
            raise SourcePreparationError(f"downloaded wheel identity differs from selected lock record for {canonical!r}")
        if direct is not None and artifact.sha256 != direct.sha256:
            raise SourcePreparationError(f"prepared source wheel for {canonical!r} differs from its lock mapping")
        result.append((record, artifact))
    if packages and not result:
        raise SourcePreparationError("PEP 751 lock has no packages selected for the target")
    return tuple(result)


def _lock_url_path(url: str, base: Path) -> Path:
    parsed = urllib.parse.urlsplit(url)
    if parsed.username is not None or parsed.password is not None:
        raise SourcePreparationError("wheel URLs must not contain credentials")
    if parsed.scheme == "file":
        if parsed.netloc not in ("", "localhost"):
            raise SourcePreparationError("wheel file URL must be local")
        raw = urllib.request.url2pathname(parsed.path)
        path = Path(raw)
        return (base / path).resolve() if not path.is_absolute() else path.resolve()
    if not parsed.scheme:
        return (base / urllib.parse.unquote(parsed.path)).resolve()
    if parsed.scheme not in {"https", "http"}:
        raise SourcePreparationError(f"unsupported wheel URL scheme: {parsed.scheme!r}")
    return Path()


def _fetch_wheel(
    url: str,
    local_path: Path,
    expected: str,
    artifact_dir: Path,
    name: str,
    *,
    allow_download: bool,
) -> Path:
    artifact_dir.mkdir(parents=True, exist_ok=True)
    if local_path != Path() and local_path.is_file():
        if _sha256(local_path) != expected:
            raise SourcePreparationError(f"locked wheel digest mismatch for {name!r}")
        source = local_path
    else:
        if not allow_download:
            raise SourcePreparationError(f"locked wheel for {name!r} was not pre-acquired for private input")
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme == "file":
            raise SourcePreparationError(f"locked wheel file is missing: {local_path}")
        if parsed.scheme not in {"https", "http"}:
            if not parsed.scheme:
                raise SourcePreparationError(f"locked wheel path is missing: {local_path}")
            raise SourcePreparationError(f"unsupported locked wheel URL scheme: {parsed.scheme!r}")
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(url, timeout=60) as response, tempfile.NamedTemporaryFile(dir=artifact_dir, prefix="download-", suffix=".whl", delete=False) as output:
                temporary = Path(output.name)
                shutil.copyfileobj(response, output)
        except (OSError, urllib.error.URLError) as error:
            raise SourcePreparationError(f"could not acquire selected locked wheel {url!r}: {error}") from error
        if _sha256(temporary) != expected:
            temporary.unlink(missing_ok=True)
            raise SourcePreparationError(f"locked wheel digest mismatch for {name!r}")
        source = temporary
    parsed_name = urllib.parse.urlsplit(url).path.rsplit("/", 1)[-1]
    safe_name = Path(urllib.parse.unquote(parsed_name)).name
    if not safe_name.endswith(".whl"):
        raise SourcePreparationError("selected lock artifact is not a wheel filename")
    destination_dir = artifact_dir / expected[:16]
    destination_dir.mkdir(parents=True, exist_ok=True)
    destination = destination_dir / safe_name
    if source.resolve() != destination.resolve():
        if destination.exists():
            if _sha256(destination) != expected:
                raise SourcePreparationError("artifact digest collision in installation capsule")
        else:
            shutil.copyfile(source, destination)
    if source.parent == artifact_dir and source.name.startswith("download-"):
        source.unlink(missing_ok=True)
    return destination




def _write_effective_lock(
    original: Path,
    selected: Sequence[tuple[dict[str, Any], WheelArtifact]],
    output: Path,
    *,
    root_artifact: WheelArtifact | None = None,
) -> Path:
    import tomli_w

    document = tomllib.loads(original.read_text(encoding="utf-8"))
    effective: dict[str, Any] = {
        key: value for key, value in document.items()
        if key not in {"packages", "extras", "dependency-groups", "default-groups"}
    }
    effective["created-by"] = "mountainash-dependency-verification"
    packages: list[dict[str, Any]] = []
    entries = list(selected)
    if root_artifact is not None:
        entries.append(({"name": root_artifact.name, "version": root_artifact.version}, root_artifact))
    for record, artifact in entries:
        replacement = {
            key: value for key, value in record.items()
            if key not in {"wheels", "source", "marker", "vcs", "archive", "directory", "sdist"}
        }
        relative = os.path.relpath(artifact.path.resolve(), output.parent.resolve()).replace(os.sep, "/")
        replacement["wheels"] = [{"path": relative, "hashes": {"sha256": artifact.sha256}}]
        packages.append(replacement)
    effective["packages"] = packages
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(tomli_w.dumps(effective), encoding="utf-8")
    return output


def _target_version_satisfies(specifier: str | None, target: _Target) -> bool:
    if not specifier:
        return True
    try:
        return SpecifierSet(specifier).contains(Version(target.version), prereleases=True)
    except Exception as error:
        raise SourcePreparationError(f"invalid Requires-Python specifier {specifier!r}") from error


def _validate_closure(
    root_wheel: Path,
    selected: Mapping[str, WheelArtifact],
    *,
    target: _Target,
    root_extras: tuple[str, ...],
    runtime_requirements: tuple[str, ...],
    direct_sources: Mapping[str, SourceInput],
) -> dict[str, tuple[str, ...]]:
    root_name, root_version, _, root_metadata, root_requires, root_python, root_provided = _wheel_metadata(root_wheel)
    if not _target_version_satisfies(root_python, target):
        raise SourcePreparationError(f"root wheel Requires-Python {root_python!r} excludes the selected target")
    canonical_root = canonicalize_name(root_name)
    nodes: dict[str, tuple[WheelArtifact, tuple[Requirement, ...], str | None, tuple[str, ...]]] = {}
    if canonical_root in selected:
        raise SourcePreparationError("selected runtime lock duplicates the separately installed root wheel")
    for canonical, artifact in selected.items():
        name, version, _, _metadata, requirements, python_req, provided = _wheel_metadata(artifact.path)
        if canonicalize_name(name) != canonical:
            raise SourcePreparationError(f"selected wheel metadata has the wrong distribution name for {canonical!r}")
        if not _target_version_satisfies(python_req, target):
            raise SourcePreparationError(f"{canonical!r} Requires-Python {python_req!r} excludes the selected target")
        nodes[canonical] = (artifact, requirements, python_req, provided)
    root_artifact = _artifact(root_wheel)
    nodes[canonical_root] = (root_artifact, root_requires, root_python, root_provided)
    active_extras: dict[str, set[str]] = {name: set() for name in nodes}
    for extra in root_extras:
        canonical = canonicalize_name(extra)
        if canonical not in root_provided:
            raise SourcePreparationError(f"root wheel does not provide requested extra {extra!r}")
        active_extras[canonical_root].add(canonical)
    for text in runtime_requirements:
        requirement = Requirement(text)
        if requirement.marker and not _requirement_marker(requirement, (), target.environment):
            continue
        name = canonicalize_name(requirement.name)
        if name not in nodes:
            raise SourcePreparationError(f"runtime requirement {requirement} is not selected in the frozen lock")
        artifact, *_ = nodes[name]
        if not requirement.specifier.contains(Version(artifact.version), prereleases=True):
            raise SourcePreparationError(f"selected {name}=={artifact.version} does not satisfy runtime requirement {requirement}")
        active_extras[name].update(canonicalize_name(extra) for extra in requirement.extras)
        source = direct_sources.get(name)
        if requirement.url is not None and (source is None or not direct_source_matches(source, requirement.url)):
            # Prepared runtime requirements point at the locally built wheel instead of the original source.
            expected = selected.get(name)
            if expected is None or _lock_url_path(requirement.url, Path.cwd()) != expected.path.resolve():
                raise SourcePreparationError(f"runtime direct source for {name!r} differs from its authorized prepared wheel")
    seen_edges: set[tuple[str, str]] = set()
    closure: dict[str, set[str]] = {name: set() for name in nodes}
    changed = True
    while changed:
        changed = False
        for owner, (_artifact_value, requirements, _python, provided) in nodes.items():
            extras = set(active_extras[owner])
            for extra in extras:
                if extra not in provided:
                    raise SourcePreparationError(f"{owner!r} does not provide requested extra {extra!r}")
            for requirement in requirements:
                if not _requirement_marker(requirement, tuple(sorted(extras)), target.environment):
                    continue
                dependency = canonicalize_name(requirement.name)
                if dependency == owner and owner == canonical_root and not requirement.extras and not requirement.specifier:
                    raise SourcePreparationError("root wheel has an unconditional self-dependency")
                if dependency not in nodes:
                    raise SourcePreparationError(f"metadata closure requires unselected distribution {dependency!r} from {owner!r}")
                dependency_artifact = nodes[dependency][0]
                if not requirement.specifier.contains(Version(dependency_artifact.version), prereleases=True):
                    raise SourcePreparationError(
                        f"selected {dependency}=={dependency_artifact.version} does not satisfy metadata requirement {requirement} from {owner!r}"
                    )
                if requirement.url is not None:
                    source = direct_sources.get(dependency)
                    selected_artifact = selected.get(dependency)
                    if source is None or selected_artifact is None:
                        raise SourcePreparationError(f"metadata direct source for {dependency!r} is not authorized")
                    if not direct_source_matches(source, requirement.url) and _lock_url_path(requirement.url, Path.cwd()) != selected_artifact.path.resolve():
                        raise SourcePreparationError(f"metadata direct source for {dependency!r} differs from the authorized wheel")
                closure[owner].add(str(requirement))
                edge = (owner, str(requirement))
                if edge not in seen_edges:
                    seen_edges.add(edge)
                for extra in requirement.extras:
                    canonical_extra = canonicalize_name(extra)
                    if canonical_extra not in nodes[dependency][3]:
                        raise SourcePreparationError(f"{dependency!r} does not provide requested extra {extra!r}")
                    if canonical_extra not in active_extras[dependency]:
                        active_extras[dependency].add(canonical_extra)
                        changed = True
    return {name: tuple(sorted(values)) for name, values in closure.items()}


def _requirement_marker(requirement: Requirement, extras: tuple[str, ...], environment: Mapping[str, str]) -> bool:
    if requirement.marker is None:
        return True
    candidates = extras or ("",)
    return any(requirement.marker.evaluate({**environment, "extra": extra}) for extra in candidates)


def _source_to_json(item: SourceProvenance, root: Path) -> dict[str, Any]:
    return {
        "distribution": item.distribution,
        "kind": item.kind,
        "locator": item.locator,
        "repository": item.repository,
        "revision": item.revision,
        "subdirectory": item.subdirectory,
        "captured_path": item.captured_path,
        "captured_entry": item.captured_entry,
        "source_sha256": item.source_sha256,
        "snapshot": _relative(item.snapshot, root),
        "snapshot_sha256": item.snapshot_sha256,
        "project_directory": _relative(item.project_directory, root) if item.project_directory else None,
        "project_tree_sha256": item.project_tree_sha256,
        "wheel": _relative(item.wheel, root),
        "wheel_sha256": item.wheel_sha256,
        "wheel_name": item.wheel_name,
        "wheel_version": item.wheel_version,
    }


def _build_to_json(item: BuildProvenance, root: Path) -> dict[str, Any]:
    return {
        "distribution": item.distribution,
        "wheel_name": item.wheel_name,
        "wheel_version": item.wheel_version,
        "source_directory": _relative(item.source_directory, root),
        "source_tree_sha256": item.source_tree_sha256,
        "backend": item.backend,
        "static_requirements": list(item.static_requirements),
        "backend_path": list(item.backend_path),
        "dynamic_requirements": list(item.dynamic_requirements),
        "config_settings": [list(pair) for pair in item.config_settings],
        "build_lock": _relative(item.build_lock, root),
        "build_lock_sha256": item.build_lock_sha256,
        "selected_artifacts": [_artifact_to_json(artifact, root) for artifact in item.selected_artifacts],
        "uv_version": item.uv_version,
        "python_version": item.python_version,
    }


def _artifact_to_json(item: WheelArtifact, root: Path) -> dict[str, Any]:
    return {"name": item.name, "version": item.version, "path": _relative(item.path, root), "sha256": item.sha256, "tags": list(item.tags)}


def _relative(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError as error:
        raise SourcePreparationError(f"manifest artifact is outside its preparation root: {path}") from error


def _manifest_path(root: Path, value: object, label: str) -> Path:
    if not isinstance(value, str) or not value or Path(value).is_absolute():
        raise SourcePreparationError(f"installation manifest {label} path must be relative")
    path = (root / value).resolve(strict=True)
    if not path.is_relative_to(root.resolve()):
        raise SourcePreparationError(f"installation manifest {label} path escapes its root")
    return path

def _retained_digest(path: Path) -> str:
    if path.is_symlink():
        value = b"symlink\0" + os.readlink(path).encode("utf-8", errors="surrogateescape")
        return hashlib.sha256(value).hexdigest()
    return _sha256(path)


def _installation_files(
    workspace: Path,
    *,
    roots: Sequence[Path],
    source_provenance: Sequence[SourceProvenance],
    build_provenance: Sequence[BuildProvenance],
    artifacts: Sequence[WheelArtifact],
    locks: Sequence[Path],
) -> dict[str, str]:
    files: dict[str, str] = {}
    base = workspace.absolute()

    def add_file(path: Path) -> None:
        absolute = path.absolute()
        if not absolute.is_relative_to(base):
            raise SourcePreparationError(f"retained installation input is outside its workspace: {path}")
        if not absolute.is_file() and not absolute.is_symlink():
            raise SourcePreparationError(f"retained installation input is missing: {path}")
        files[absolute.relative_to(base).as_posix()] = _retained_digest(absolute)

    def add_tree(path: Path) -> None:
        if not path.is_dir():
            raise SourcePreparationError(f"retained installation tree is missing: {path}")
        for entry in sorted(path.rglob("*")):
            if entry.is_file() or entry.is_symlink():
                add_file(entry)

    for root in roots:
        add_tree(root)
    for item in source_provenance:
        add_file(item.snapshot)
        add_file(item.wheel)
        if item.project_directory is not None:
            add_tree(item.project_directory)
    for item in build_provenance:
        add_tree(item.source_directory)
        add_file(item.build_lock)
        for artifact in item.selected_artifacts:
            add_file(artifact.path)
    for artifact in artifacts:
        add_file(artifact.path)
    for lock in locks:
        add_file(lock)
    return dict(sorted(files.items()))


def _validate_manifest_files(root: Path, value: object) -> dict[str, str]:
    if not isinstance(value, dict):
        raise SourcePreparationError("installation manifest retained-file map is missing")
    files: dict[str, str] = {}
    links: list[Path] = []
    base = root.resolve()
    for relative, digest in value.items():
        if not isinstance(relative, str) or not relative or Path(relative).is_absolute() or ".." in Path(relative).parts:
            raise SourcePreparationError("installation manifest retained-file path must be confined and relative")
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise SourcePreparationError("installation manifest retained-file digest is invalid")
        path = root / relative
        is_link = path.is_symlink()
        try:
            resolved = path.resolve(strict=not is_link)
        except (OSError, RuntimeError) as error:
            raise SourcePreparationError(f"retained installation input is missing or cyclic: {relative}") from error
        if not resolved.is_relative_to(base):
            raise SourcePreparationError(f"installation manifest retained-file path escapes its root: {relative}")
        if not is_link and not path.is_file():
            raise SourcePreparationError(f"retained installation input is not a regular file: {relative}")
        if _retained_digest(path) != digest:
            raise SourcePreparationError(f"retained installation input differs from its manifest: {relative}")
        files[relative] = digest
        if is_link and resolved.exists():
            links.append(resolved)
    for target in links:
        if target.is_file():
            required = target.relative_to(base).as_posix()
            if required not in files:
                raise SourcePreparationError(f"retained symlink target is not included in the manifest: {required}")
        elif target.is_dir():
            for entry in target.rglob("*"):
                if entry.is_file() or entry.is_symlink():
                    required_path = entry.resolve(strict=False) if entry.is_symlink() else entry
                    if not required_path.is_relative_to(base):
                        raise SourcePreparationError("retained symlink target tree escapes the manifest root")
                    required = required_path.relative_to(base).as_posix()
                    if required not in files:
                        raise SourcePreparationError(f"retained symlink target tree is not included: {required}")
    return files


def _validate_effective_lock(
    lock: Path,
    root_artifact: WheelArtifact,
    selected: Mapping[str, WheelArtifact],
) -> None:
    document = tomllib.loads(lock.read_text(encoding="utf-8"))
    records = document.get("packages")
    if not isinstance(records, list):
        raise SourcePreparationError("effective lock must contain a packages array")
    expected = dict(selected)
    root_name = canonicalize_name(root_artifact.name)
    if root_name in expected:
        raise SourcePreparationError("root distribution is duplicated in selected runtime wheels")
    expected[root_name] = root_artifact
    actual: set[str] = set()
    for record in records:
        if not isinstance(record, dict) or not isinstance(record.get("name"), str):
            raise SourcePreparationError("effective lock package record is invalid")
        name = canonicalize_name(record["name"])
        artifact = expected.get(name)
        if artifact is None or name in actual or str(record.get("version")) != artifact.version:
            raise SourcePreparationError("effective lock package identities differ from retained wheels")
        wheels = record.get("wheels")
        if not isinstance(wheels, list) or len(wheels) != 1 or not isinstance(wheels[0], dict):
            raise SourcePreparationError(f"effective lock package {name!r} must have exactly one wheel")
        wheel = wheels[0]
        location = wheel.get("path")
        hashes = wheel.get("hashes")
        digest = hashes.get("sha256") if isinstance(hashes, dict) else None
        if not isinstance(location, str) or _lock_url_path(location, lock.parent) != artifact.path.resolve() or digest != artifact.sha256:
            raise SourcePreparationError(f"effective lock wheel binding differs for {name!r}")
        if record.get("source") is not None:
            raise SourcePreparationError(f"effective lock package {name!r} still has a source reference")
        actual.add(name)
    if actual != set(expected):
        raise SourcePreparationError("effective lock does not include exactly the retained root and dependency wheels")


def _artifact_from_json(value: object, root: Path) -> WheelArtifact:
    if not isinstance(value, dict):
        raise SourcePreparationError("installation manifest artifact must be a table")
    path = _manifest_path(root, value.get("path"), "artifact")
    digest = value.get("sha256")
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest) or _sha256(path) != digest:
        raise SourcePreparationError(f"retained wheel bytes differ from the installation manifest: {path}")
    name, version, tags, *_ = _wheel_metadata(path)
    if name != value.get("name") or version != value.get("version") or list(tags) != value.get("tags"):
        raise SourcePreparationError(f"retained wheel metadata differs from the installation manifest: {path}")
    return WheelArtifact(name, version, path, digest, tuple(tags))


def _source_from_json(value: object, root: Path) -> SourceProvenance:
    if not isinstance(value, dict):
        raise SourcePreparationError("installation manifest source provenance must be a table")
    snapshot = _manifest_path(root, value.get("snapshot"), "source snapshot")
    wheel = _manifest_path(root, value.get("wheel"), "source wheel")
    snapshot_digest = value.get("snapshot_sha256")
    wheel_digest = value.get("wheel_sha256")
    if not isinstance(snapshot_digest, str) or _sha256(snapshot) != snapshot_digest:
        raise SourcePreparationError(f"retained source snapshot differs from its manifest: {snapshot}")
    if not isinstance(wheel_digest, str) or _sha256(wheel) != wheel_digest:
        raise SourcePreparationError(f"retained source wheel differs from its manifest: {wheel}")
    project_directory = _manifest_path(root, value["project_directory"], "source project") if value.get("project_directory") else None
    project_tree = value.get("project_tree_sha256")
    if project_directory is not None and (not isinstance(project_tree, str) or _tree_sha256(project_directory) != project_tree):
        raise SourcePreparationError(f"retained source project differs from its manifest: {project_directory}")
    return SourceProvenance(
        distribution=str(value["distribution"]), kind=str(value["kind"]), locator=str(value["locator"]),
        repository=value.get("repository"), revision=value.get("revision"), subdirectory=value.get("subdirectory"),
        captured_path=value.get("captured_path"), captured_entry=value.get("captured_entry"),
        source_sha256=str(value["source_sha256"]), snapshot=snapshot, snapshot_sha256=snapshot_digest,
        project_directory=project_directory, project_tree_sha256=project_tree,
        wheel=wheel, wheel_sha256=wheel_digest, wheel_name=str(value["wheel_name"]), wheel_version=str(value["wheel_version"]),
    )


def _build_from_json(value: object, root: Path) -> BuildProvenance:
    if not isinstance(value, dict):
        raise SourcePreparationError("installation manifest build provenance must be a table")
    source_directory = _manifest_path(root, value.get("source_directory"), "build source")
    source_tree_sha256 = value.get("source_tree_sha256")
    if not isinstance(source_tree_sha256, str) or _tree_sha256(source_directory) != source_tree_sha256:
        raise SourcePreparationError(f"retained build source differs from its manifest: {source_directory}")
    lock = _manifest_path(root, value.get("build_lock"), "build lock")
    lock_digest = value.get("build_lock_sha256")
    if not isinstance(lock_digest, str) or _sha256(lock) != lock_digest:
        raise SourcePreparationError(f"retained build lock differs from its manifest: {lock}")
    artifacts_raw = value.get("selected_artifacts")
    if not isinstance(artifacts_raw, list):
        raise SourcePreparationError("installation manifest build artifacts must be an array")
    artifacts = tuple(_artifact_from_json(item, root) for item in artifacts_raw)
    return BuildProvenance(
        distribution=str(value["distribution"]), source_directory=source_directory,
        wheel_name=str(value["wheel_name"]), wheel_version=str(value["wheel_version"]),
        source_tree_sha256=source_tree_sha256, backend=str(value["backend"]),
        backend_path=tuple(str(item) for item in value["backend_path"]),
        static_requirements=tuple(value["static_requirements"]), dynamic_requirements=tuple(value["dynamic_requirements"]),
        config_settings=tuple((str(key), str(item)) for key, item in value["config_settings"]),
        build_lock=lock, build_lock_sha256=lock_digest, selected_artifacts=artifacts,
        uv_version=str(value["uv_version"]), python_version=str(value["python_version"]),
    )


def _prepare_source(
    request: RunRequest,
    name: str,
    source: SourceInput,
    context: dict[str, Any],
    workspace: Path,
    stack: tuple[str, ...],
) -> WheelArtifact:
    canonical = canonicalize_name(name)
    cached = context["wheels"].get(canonical)
    if cached is not None:
        return cached
    if canonical in stack:
        raise SourcePreparationError(f"cyclic source build requirements: {' -> '.join((*stack, canonical))}")
    snapshot = context["snapshots"][canonical]
    if snapshot.wheel is not None:
        artifact = _copy_wheel(snapshot.wheel, workspace / "artifacts" / "dependencies")
    else:
        if snapshot.project_root is None:
            raise SourcePreparationError(f"source {canonical!r} has no prepared project root")
        artifact, build = _build_project(
            snapshot.project_root,
            canonical,
            request=request,
            context=context,
            workspace=workspace,
            stack=(*stack, canonical),
        )
        context["builds"].append(build)
    if canonicalize_name(artifact.name) != canonical:
        raise SourcePreparationError(f"prepared source for {canonical!r} built distribution {artifact.name!r}")
    context["wheels"][canonical] = artifact
    context["provenance"].append(SourceProvenance(
        distribution=canonical,
        kind=snapshot.kind,
        locator=snapshot.locator,
        repository=snapshot.repository,
        revision=snapshot.revision,
        subdirectory=snapshot.subdirectory,
        captured_path=None,
        captured_entry=None,
        source_sha256=snapshot.source_sha256,
        snapshot=snapshot.snapshot,
        snapshot_sha256=snapshot.snapshot_sha256,
        project_directory=snapshot.project_root,
        project_tree_sha256=_tree_sha256(snapshot.project_root) if snapshot.project_root is not None else None,
        wheel=artifact.path,
        wheel_sha256=artifact.sha256,
        wheel_name=artifact.name,
        wheel_version=artifact.version,
    ))
    return artifact


def _build_project(
    project_root: Path,
    distribution: str,
    *,
    request: RunRequest,
    context: dict[str, Any],
    workspace: Path,
    stack: tuple[str, ...],
) -> tuple[WheelArtifact, BuildProvenance]:
    try:
        project = tomllib.loads((project_root / "pyproject.toml").read_text(encoding="utf-8"))
        build_system = project["build-system"]
    except (OSError, KeyError, TypeError, tomllib.TOMLDecodeError) as error:
        raise SourcePreparationError(f"{distribution!r} source has no valid PEP 517 build-system table") from error
    if not isinstance(build_system, dict):
        raise SourcePreparationError(f"{distribution!r} source has an invalid PEP 517 build-system table")
    backend = build_system.get("build-backend")
    static_raw = build_system.get("requires", [])
    backend_path = build_system.get("backend-path", [])
    if not isinstance(backend, str) or not backend or not isinstance(static_raw, list) or any(not isinstance(item, str) for item in static_raw):
        raise SourcePreparationError(f"{distribution!r} source requires build-backend and string build-system.requires")
    if not isinstance(backend_path, list) or any(not isinstance(item, str) for item in backend_path):
        raise SourcePreparationError(f"{distribution!r} source backend-path must be an array of strings")
    for item in backend_path:
        target = (project_root / item).resolve()
        if not target.is_relative_to(project_root.resolve()):
            raise SourcePreparationError(f"{distribution!r} backend-path escapes its verified source root")
    target = _target_info(request.python, workspace)
    static = _requirements_with_authorized_sources(tuple(static_raw), request, context, workspace, stack)
    build_key = hashlib.sha256((distribution + str(project_root)).encode()).hexdigest()[:16]
    execution_root = workspace / "build-execution" / build_key
    execution_root.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(project_root, execution_root, symlinks=True)
    static_python, _static_artifacts = _resolve_build_closure(
        static, request=request, target=target, workspace=workspace / "build-stages" / f"{build_key}-static", label=f"{build_key}-static",
    )
    caller = _backend_caller(execution_root, backend, backend_path, static_python, workspace)
    try:
        dynamic_result = caller.get_requires_for_build_wheel(config_settings={})
    except Exception as error:
        raise SourcePreparationError(f"PEP 517 get_requires_for_build_wheel failed for {distribution!r}: {error}") from error
    if not isinstance(dynamic_result, (list, tuple)) or any(not isinstance(item, str) for item in dynamic_result):
        raise SourcePreparationError(f"{distribution!r} build backend returned invalid dynamic requirements")
    dynamic = _requirements_with_authorized_sources(tuple(dynamic_result), request, context, workspace, stack)
    source_tree_sha256 = _tree_sha256(execution_root)
    build_source = workspace / "build-sources" / build_key
    build_source.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(execution_root, build_source, symlinks=True)
    complete = tuple(dict.fromkeys((*static, *dynamic)))
    build_python, selected = _resolve_build_closure(
        complete, request=request, target=target, workspace=workspace / "build-stages" / f"{build_key}-final", label=f"{build_key}-final",
    )
    output = workspace / "built" / build_key
    output.mkdir(parents=True, exist_ok=False)
    final_caller = _backend_caller(execution_root, backend, backend_path, build_python, workspace)
    try:
        wheel_name = final_caller.build_wheel(str(output), config_settings={})
    except Exception as error:
        raise SourcePreparationError(f"PEP 517 build_wheel failed for {distribution!r}: {error}") from error
    if not isinstance(wheel_name, str) or Path(wheel_name).name != wheel_name or not wheel_name.endswith(".whl"):
        raise SourcePreparationError(f"{distribution!r} build backend returned an invalid wheel filename")
    built = output / wheel_name
    if not built.is_file() or len(tuple(output.glob("*.whl"))) != 1:
        raise SourcePreparationError(f"{distribution!r} build backend did not produce exactly one wheel")
    artifact = _copy_wheel(built, workspace / "artifacts" / "built")
    final_directory = workspace / "build-stages" / f"{build_key}-final" / "build-closures" / f"{build_key}-final"
    lock_path = final_directory / ("pylock.effective.toml" if complete else "pylock.build.toml")
    uv_version = _uv_version(workspace)
    build = BuildProvenance(
        distribution=distribution,
        wheel_name=artifact.name,
        wheel_version=artifact.version,
        source_directory=build_source.resolve(),
        source_tree_sha256=source_tree_sha256,
        backend=backend,
        backend_path=tuple(backend_path),
        static_requirements=static,
        dynamic_requirements=dynamic,
        config_settings=(),
        build_lock=lock_path.resolve(),
        build_lock_sha256=_sha256(lock_path),
        selected_artifacts=tuple(selected),
        uv_version=uv_version,
        python_version=target.version,
    )
    return artifact, build


def _backend_caller(project_root: Path, backend: str, backend_path: Sequence[str], python: Path, workspace: Path) -> Any:
    try:
        from pyproject_hooks import BuildBackendHookCaller
    except ImportError as error:
        raise SourcePreparationError("PEP 517 preparation requires the standard pyproject-hooks frontend") from error

    safe_env = _safe_build_environment(workspace)

    def runner(cmd: Sequence[str], cwd: str, extra_environ: Mapping[str, str] | None = None) -> None:
        argv = (str(python), *tuple(cmd)[1:])
        environment = dict(safe_env)
        if extra_environ:
            environment.update(extra_environ)
        try:
            result = subprocess.run(argv, cwd=cwd, env=environment, capture_output=True, text=True, check=False)
        except OSError as error:
            raise SourcePreparationError(f"could not start PEP 517 backend hook: {error}", argv=argv) from error
        if result.returncode:
            raise SourcePreparationError(
                f"PEP 517 backend hook exited with status {result.returncode}: {result.stderr.strip() or result.stdout.strip()}",
                argv=argv,
                returncode=result.returncode,
                stdout=result.stdout,
                stderr=result.stderr,
            )

    return BuildBackendHookCaller(
        str(project_root), backend, backend_path=list(backend_path), runner=runner,
    )


def _uv_version(workspace: Path) -> str:
    uv = shutil.which("uv") or "uv"
    argv = (uv, "--version")
    try:
        result = subprocess.run(argv, cwd=workspace, env=_safe_build_environment(workspace), capture_output=True, text=True, check=False)
    except OSError as error:
        raise SourcePreparationError(f"could not inspect uv version: {error}", argv=argv) from error
    if result.returncode:
        raise SourcePreparationError(
            f"could not inspect uv version (status {result.returncode}): {result.stderr.strip()}",
            argv=argv, returncode=result.returncode, stdout=result.stdout, stderr=result.stderr,
        )
    return result.stdout.strip()


def _preflight_source(request: RunRequest, name: str, source: SourceInput, workspace: Path) -> _SourceSnapshot:
    canonical = canonicalize_name(name)
    path = source.path.resolve(strict=True)
    source_dir = workspace / "source-inputs" / canonical
    source_dir.parent.mkdir(parents=True, exist_ok=True)
    if source.kind == "wheel":
        if source.subdirectory is not None:
            raise SourcePreparationError(f"wheel input for {canonical!r} must not have a subdirectory")
        if not path.is_file() or _sha256(path) != source.sha256:
            raise SourcePreparationError(f"authorized wheel for {canonical!r} does not match its sha256")
        snapshot = source_dir.with_suffix(".whl")
        shutil.copyfile(path, snapshot)
        return _SourceSnapshot(canonical, "wheel", str(path), None, None, None, source.sha256 or "", snapshot, _sha256(snapshot), None, snapshot, source.sha256)
    if source.kind == "archive":
        if not path.is_file() or _sha256(path) != source.sha256:
            raise SourcePreparationError(f"authorized archive for {canonical!r} does not match its sha256")
        snapshot = source_dir.with_suffix(path.suffix or ".archive")
        shutil.copyfile(path, snapshot)
        extraction = workspace / "source-inputs" / f"{canonical}-tree"
        _extract_archive(snapshot, extraction, canonical)
        project_root = (extraction / source.subdirectory) if source.subdirectory else extraction
        if not project_root.resolve().is_relative_to(extraction.resolve()) or not project_root.is_dir():
            raise SourcePreparationError(f"authorized archive subdirectory for {canonical!r} is missing or escapes")
        if not (project_root / "pyproject.toml").is_file():
            raise SourcePreparationError(f"authorized archive for {canonical!r} has no pyproject.toml")
        return _SourceSnapshot(canonical, "archive", str(path), None, None, source.subdirectory, source.sha256 or "", snapshot, _sha256(snapshot), project_root, None, None)
    if source.kind != "git" or source.repository is None or source.revision is None:
        raise SourcePreparationError(f"unsupported or incomplete source input for {canonical!r}")
    if not path.is_dir():
        raise SourcePreparationError(f"authorized git source for {canonical!r} is not a checkout directory")
    root = path.resolve(strict=True)
    top = Path(_git(root, "rev-parse", "--show-toplevel", operation=f"identify {canonical} checkout")).resolve()
    revision = _git(root, "rev-parse", "HEAD", operation=f"read {canonical} revision")
    dirty = _git(root, "status", "--porcelain", "--untracked-files=all", operation=f"check {canonical} cleanliness")
    remote = _git(root, "remote", "get-url", "origin", operation=f"read {canonical} repository")
    if top != root or revision != source.revision or dirty or remote != source.repository or not _credential_free_locator(remote):
        raise SourcePreparationError(f"git source for {canonical!r} differs from its authorized repository, full commit, or clean state")
    _reject_gitlinks(root, revision, canonical)
    if source.subdirectory:
        parts = _relative_parts(source.subdirectory, canonical)
        subdirectory = "/".join(parts)
        project_candidate = root.joinpath(*parts)
        if not project_candidate.resolve().is_relative_to(root):
            raise SourcePreparationError(f"git source subdirectory for {canonical!r} escapes its checkout")
        if not project_candidate.is_dir():
            raise SourcePreparationError(f"git source subdirectory for {canonical!r} does not exist")
    else:
        subdirectory = None
    snapshot = source_dir.with_suffix(".tar")
    project_root, snapshot_digest = _git_snapshot(root, revision, subdirectory, snapshot, canonical)
    if not (project_root / "pyproject.toml").is_file():
        raise SourcePreparationError(f"git source for {canonical!r} has no pyproject.toml in the authorized subdirectory")
    return _SourceSnapshot(canonical, "git", str(path), source.repository, source.revision, source.subdirectory, snapshot_digest, snapshot, snapshot_digest, project_root, None, None)


def _materialize_sources(request: RunRequest, workspace: Path) -> tuple[dict[str, Any], Path, Path, Path]:
    base = workspace / "prepared-sources"
    base.mkdir(parents=True, exist_ok=False)
    roots: dict[str, tuple[Path, CapturedAddress]] = {
        "source": (request.source_root, request.source),
        "oracle": (request.oracle_root, request.oracle),
        "control": (request.control_root, request.control),
    }
    root_snapshots: dict[str, tuple[Path, Path, str, str]] = {}
    for label, (root, address) in roots.items():
        revision, repository = _verify_git_checkout(root, address, label)
        archive_path = base / "native-snapshots" / f"{label}.tar"
        snapshot_root, digest = _git_snapshot(root.resolve(), revision, None, archive_path, label)
        root_snapshots[label] = (archive_path, snapshot_root, digest, repository)
    inputs: dict[str, _SourceSnapshot] = {}
    for name, source in sorted(request.sources.items()):
        inputs[name] = _preflight_source(request, name, source, base)
    root_paths = tuple(root_snapshots[label][1] for label in ("source", "oracle", "control"))
    context: dict[str, Any] = {
        "snapshots": inputs,
        "wheels": {},
        "builds": [],
        "provenance": [],
        "root_snapshots": root_snapshots,
        "source_roots": root_paths,
    }
    return context, *root_paths


def prepare_sources(request: RunRequest, workspace: Path) -> PreparedSources:
    """Verify immutable inputs, snapshot source trees and build authorized wheels."""
    validate_execution_boundary(request)
    workspace = workspace.resolve()
    workspace.mkdir(parents=True, exist_ok=True)
    target = _target_info(request.python, workspace)
    context, source_root, oracle_root, control_root = _materialize_sources(request, workspace)
    root_artifact, root_build = _build_project(
        source_root,
        "root",
        request=request,
        context=context,
        workspace=workspace / "prepared-sources",
        stack=(),
    )
    root_build = replace(root_build, distribution=canonicalize_name(root_artifact.name))
    context["builds"].append(root_build)
    root_snapshot, root_project, root_digest, root_repository = context["root_snapshots"]["source"]
    context["provenance"].insert(0, SourceProvenance(
        distribution=canonicalize_name(root_artifact.name),
        kind="git",
        locator=f"{request.source.repository}@{request.source.revision}",
        repository=root_repository,
        revision=request.source.revision,
        subdirectory=None,
        captured_path=request.source.path,
        captured_entry=request.source.entry,
        source_sha256=root_digest,
        snapshot=root_snapshot,
        snapshot_sha256=root_digest,
        project_directory=root_project,
        project_tree_sha256=_tree_sha256(root_project),
        wheel=root_artifact.path,
        wheel_sha256=root_artifact.sha256,
        wheel_name=root_artifact.name,
        wheel_version=root_artifact.version,
    ))
    dependency_wheels: dict[str, Path] = {}
    for name, source in sorted(request.sources.items()):
        artifact = _prepare_source(request, name, source, context, workspace / "prepared-sources", ())
        dependency_wheels[name] = artifact.path
    runtime_sources = {
        name: SourceInput(kind="wheel", path=path.resolve(), sha256=context["wheels"][name].sha256)
        for name, path in dependency_wheels.items()
    }
    runtime_request = replace(request, sources=runtime_sources)
    runtime_requirements = derive_requirements(
        runtime_request,
        source_root,
        oracle_root,
        root_wheel=root_artifact.path,
        authorized_sources=request.sources,
    )
    authored_requirements = derive_requirements(
        runtime_request,
        source_root,
        oracle_root,
        root_wheel=root_artifact.path,
        authorized_sources=request.sources,
        rewrite_sources=False,
    )
    if not _target_version_satisfies(_wheel_metadata(root_artifact.path)[5], target):
        raise SourcePreparationError("built root wheel Requires-Python excludes the selected target")
    for name, artifact in context["wheels"].items():
        direct = request.sources[name]
        if direct.kind == "wheel" and artifact.sha256 != direct.sha256:
            raise SourcePreparationError(f"wheel source {name!r} changed while it was prepared")
    return PreparedSources(
        source_root=source_root.resolve(),
        authored_requirements=authored_requirements,
        oracle_root=oracle_root.resolve(),
        control_root=control_root.resolve(),
        root_wheel=root_artifact.path.resolve(),
        dependency_wheels=dependency_wheels,
        original_request=request,
        runtime_request=runtime_request,
        runtime_requirements=runtime_requirements,
        source_provenance=tuple(context["provenance"]),
        build_provenance=tuple(context["builds"]),
        workspace=workspace.resolve(),
    )


def _verify_original_source_record(record: Mapping[str, Any], source: SourceInput, wheel_url: str, lock_parent: Path) -> None:
    raw_source = record.get("source")
    if raw_source is None:
        return
    if not isinstance(raw_source, dict) or len(raw_source) != 1:
        raise SourcePreparationError("PEP 751 source record must contain exactly one source kind")
    kind, identity = next(iter(raw_source.items()))
    if kind == "registry":
        return
    if not isinstance(identity, (str, dict)):
        raise SourcePreparationError("PEP 751 source identity is malformed")
    fields = identity if isinstance(identity, dict) else {"url": identity}
    locator = fields.get("url") or fields.get("repository") or fields.get("path")
    if source.kind == "git":
        commit = fields.get("commit-id") or fields.get("commit") or fields.get("revision")
        if kind != "vcs" or locator != source.repository or commit not in (None, source.revision):
            raise SourcePreparationError("runtime lock VCS source differs from its authorized repository and commit")
        return
    if source.kind == "archive":
        if kind != "archive" or locator not in {source.path.as_uri(), str(source.path.resolve())}:
            raise SourcePreparationError("runtime lock archive source differs from its authorized source")
        digest = fields.get("hash") or fields.get("sha256")
        if digest is not None and str(digest).removeprefix("sha256:") != source.sha256:
            raise SourcePreparationError("runtime lock archive hash differs from its authorized source")
        return
    if source.kind == "wheel":
        selected_path = _lock_url_path(wheel_url, lock_parent)
        if selected_path != source.path.resolve() and str(locator) not in {source.path.as_uri(), str(source.path.resolve())}:
            raise SourcePreparationError("runtime lock wheel source differs from its authorized wheel")
        return
    raise SourcePreparationError("unsupported direct source kind in runtime lock")


def _target_for_request(request: RunRequest, prepared: PreparedSources, workspace: Path) -> _Target:
    return _target_info(request.python, workspace)


def materialize_lock(lock: Path, sources: PreparedSources, workspace: Path) -> FrozenInstallation:
    """Select and retain exact compatible wheel artifacts; prove their METADATA closure."""
    validate_execution_boundary(sources.original_request)
    lock = lock.resolve(strict=True)
    workspace = workspace.resolve()
    if sources.workspace.resolve() != workspace:
        raise SourcePreparationError("source preparation and lock materialization must share one retained workspace")
    workspace.mkdir(parents=True, exist_ok=True)
    package_root = workspace / "installation"
    package_root.mkdir(parents=True, exist_ok=False)
    target = _target_for_request(sources.runtime_request, sources, workspace)
    from scripts.dependency_verification.locks import validate_lock

    try:
        validate_lock(lock, sources.runtime_request)
    except ValueError as error:
        raise SourcePreparationError(f"runtime lock validation failed: {error}") from error
    original_lock = package_root / "pylock.original.toml"
    shutil.copyfile(lock, original_lock)
    document = tomllib.loads(original_lock.read_text(encoding="utf-8"))
    if document.get("lock-version") is None:
        raise SourcePreparationError("runtime lock is not a PEP 751 lock")
    requires_python = document.get("requires-python")
    if requires_python is not None and not _target_version_satisfies(str(requires_python), target):
        raise SourcePreparationError("runtime lock Requires-Python excludes the selected target")
    records = document.get("packages")
    if not isinstance(records, list):
        raise SourcePreparationError("runtime lock must contain a packages array")
    runtime_sources = sources.runtime_request.sources
    original_sources = sources.original_request.sources
    artifact_dir = package_root / "artifacts"
    selected_pairs = _materialize_lock_artifacts(
        lock,
        artifact_dir,
        target,
        source_map={name: _artifact(path) for name, path in sources.dependency_wheels.items()},
        target_markers={
            **target.environment,
            "extras": set(sources.runtime_request.extras).intersection(document.get("extras", [])),
            "dependency_groups": set(document.get("default-groups", [])),
        },
        allow_download=sources.original_request.input_class != "private",
    )
    selected: dict[str, WheelArtifact] = {}
    for record, artifact in selected_pairs:
        name = canonicalize_name(str(record["name"]))
        source = original_sources.get(name)
        runtime_source = runtime_sources.get(name)
        if runtime_source is not None:
            if source is not None:
                wheels = record.get("wheels", [])
                locations = [
                    wheel.get("url") or wheel.get("path")
                    for wheel in wheels
                    if isinstance(wheel, dict)
                    and (wheel.get("hashes") or {}).get("sha256") == artifact.sha256
                ]
                location = next(
                    (
                        value for value in locations
                        if isinstance(value, str)
                        and _lock_url_path(value, original_lock.parent) == runtime_source.path.resolve()
                    ),
                    locations[0] if locations and isinstance(locations[0], str) else None,
                )
                if not isinstance(location, str):
                    raise SourcePreparationError(f"runtime lock has no selected source location for {name!r}")
                _verify_original_source_record(
                    record,
                    runtime_source if source.kind == "wheel" else source,
                    location,
                    original_lock.parent,
                )
            selected_source = sources.dependency_wheels.get(name)
            if selected_source is None or artifact.sha256 != _sha256(selected_source):
                raise SourcePreparationError(f"runtime lock selected wheel for direct source {name!r} is not its prepared wheel")
        selected[name] = artifact
    if records and not selected:
        raise SourcePreparationError("runtime lock selects no packages for the target")
    root_artifact = _copy_wheel(sources.root_wheel, artifact_dir)
    effective_lock = _write_effective_lock(
        original_lock,
        selected_pairs,
        package_root / "pylock.effective.toml",
        root_artifact=root_artifact,
    )
    closure = _validate_closure(
        sources.root_wheel,
        selected,
        target=target,
        root_extras=tuple(sources.runtime_request.extras),
        runtime_requirements=sources.runtime_requirements,
        direct_sources=runtime_sources,
    )
    root_requires_python = _wheel_metadata(root_artifact.path)[5]
    fingerprint = request_fingerprint(
        sources.original_request,
        requires_python=str(root_requires_python or ""),
        target_tags=target.tags,
    )
    request_record = request_to_record(sources.original_request, root=workspace)
    if isinstance(sources.original_request.execution_boundary, Mapping):
        request_record["execution_boundary"] = dict(sources.original_request.execution_boundary)
    manifest = workspace / "installation.json"
    installation = FrozenInstallation(
        manifest_path=manifest,
        source_root=sources.source_root,
        oracle_root=sources.oracle_root,
        control_root=sources.control_root,
        request_fingerprint=fingerprint,
        target_python=target.python,
        target_version=target.version,
        target_tags=target.tags,
        original_lock=original_lock.resolve(),
        effective_lock=effective_lock.resolve(),
        original_lock_sha256=_sha256(original_lock),
        effective_lock_sha256=_sha256(effective_lock),
        root_wheel=root_artifact,
        selected_wheels=selected,
        source_provenance=sources.source_provenance,
        build_provenance=sources.build_provenance,
        metadata_closure=closure,
        runtime_requirements=sources.runtime_requirements,
        root_extras=tuple(sources.runtime_request.extras),
        target_environment=target.environment,
        request_record=request_record,
    )
    write_installation(installation, manifest)
    return installation


def _original_request_for_fingerprint(sources: PreparedSources) -> RunRequest:
    return sources.original_request
def write_installation(installation: FrozenInstallation, output: Path) -> Path:
    """Write a relocatable manifest for an already-retained installation capsule."""
    manifest = Path(output).absolute()
    root = manifest.parent.resolve()
    root.mkdir(parents=True, exist_ok=True)
    if _sha256(installation.original_lock) != installation.original_lock_sha256:
        raise SourcePreparationError("original lock bytes differ from the frozen installation")
    artifacts = (installation.root_wheel, *installation.selected_wheels.values())
    if any(_sha256(artifact.path) != artifact.sha256 for artifact in artifacts):
        raise SourcePreparationError("retained wheel bytes differ from the frozen installation")
    _validate_effective_lock(installation.effective_lock, installation.root_wheel, installation.selected_wheels)
    source_roots = {
        "source": {"path": _relative(installation.source_root, root), "tree_sha256": _tree_sha256(installation.source_root)},
        "oracle": {"path": _relative(installation.oracle_root, root), "tree_sha256": _tree_sha256(installation.oracle_root)},
        "control": {"path": _relative(installation.control_root, root), "tree_sha256": _tree_sha256(installation.control_root)},
    }
    artifacts = (installation.root_wheel, *installation.selected_wheels.values())
    files = _installation_files(
        root,
        roots=(installation.source_root, installation.oracle_root, installation.control_root),
        source_provenance=installation.source_provenance,
        build_provenance=installation.build_provenance,
        artifacts=artifacts,
        locks=(installation.original_lock, installation.effective_lock),
    )
    _validate_manifest_files(root, files)
    payload = {
        "schema_version": 1,
        "request_fingerprint": installation.request_fingerprint,
        "target": {
            "python": str(installation.target_python),
            "version": installation.target_version,
            "tags": list(installation.target_tags),
            "environment": dict(installation.target_environment),
        },
        "source_roots": source_roots,
        "original_lock": {
            "path": _relative(installation.original_lock, root),
            "sha256": _sha256(installation.original_lock),
        },
        "effective_lock": {
            "path": _relative(installation.effective_lock, root),
            "sha256": _sha256(installation.effective_lock),
        },
        "root_wheel": _artifact_to_json(installation.root_wheel, root),
        "selected_wheels": {
            name: _artifact_to_json(artifact, root)
            for name, artifact in sorted(installation.selected_wheels.items())
        },
        "source_provenance": [_source_to_json(item, root) for item in installation.source_provenance],
        "build_provenance": [_build_to_json(item, root) for item in installation.build_provenance],
        "runtime_requirements": list(installation.runtime_requirements),
        "root_extras": list(installation.root_extras),
        "metadata_closure": {
            name: list(values) for name, values in sorted(installation.metadata_closure.items())
        },
        "request_record": dict(installation.request_record),
        "files": files,
    }
    fd, temporary = tempfile.mkstemp(prefix=f".{manifest.name}.", suffix=".tmp", dir=root)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(json.dumps(payload, sort_keys=True, indent=2) + "\n")
        os.replace(temporary, manifest)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
    return manifest




def load_installation(path: Path, *, python: Path | None = None) -> FrozenInstallation:
    """Load a relocatable installation manifest and revalidate every retained binding."""
    manifest = path.resolve(strict=True)
    root = manifest.parent.resolve()
    try:
        payload = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise SourcePreparationError(f"installation manifest is unreadable: {manifest}") from error
    if not isinstance(payload, dict) or payload.get("schema_version") != 1:
        raise SourcePreparationError("unsupported installation manifest schema")
    retained_files = _validate_manifest_files(root, payload.get("files"))
    target_value = payload.get("target")
    if not isinstance(target_value, dict):
        raise SourcePreparationError("installation manifest has no target identity")
    target_python = Path(str(target_value.get("python", "")))
    target_version = str(target_value.get("version", ""))
    target_tags = target_value.get("tags")
    raw_environment = target_value.get("environment")
    if (
        not str(target_python)
        or not target_version
        or not isinstance(target_tags, list)
        or not target_tags
        or any(not isinstance(tag, str) or not tag for tag in target_tags)
        or len(set(target_tags)) != len(target_tags)
        or not isinstance(raw_environment, dict)
        or any(not isinstance(key, str) or not isinstance(value, str) for key, value in raw_environment.items())
    ):
        raise SourcePreparationError("installation manifest target identity is incomplete")
    target_environment = {str(key): str(value) for key, value in raw_environment.items()}
    try:
        major_minor = tuple(int(part) for part in target_environment["python_version"].split("."))
    except (KeyError, ValueError) as error:
        raise SourcePreparationError("installation manifest target marker environment is incomplete") from error
    if len(major_minor) != 2 or target_environment.get("python_full_version") != target_version:
        raise SourcePreparationError("installation manifest target marker environment is inconsistent")
    if python is None:
        target = _Target(
            target_python,
            target_version,
            major_minor,
            MappingProxyType(target_environment),
            tuple(target_tags),
        )
    else:
        target = _target_info(python, root)
        if (
            target.version != target_version
            or target.tags != tuple(target_tags)
            or dict(target.environment) != target_environment
        ):
            raise SourcePreparationError("installation target interpreter or compatibility environment changed")
        target_python = target.python
    roots = payload.get("source_roots")
    if not isinstance(roots, dict):
        raise SourcePreparationError("installation manifest source roots are missing")
    resolved_roots: dict[str, Path] = {}
    for key in ("source", "oracle", "control"):
        value = roots.get(key)
        if not isinstance(value, dict):
            raise SourcePreparationError(f"installation manifest {key} root is missing")
        source_root = _manifest_path(root, value.get("path"), f"{key} root")
        if not source_root.is_dir() or _tree_sha256(source_root) != value.get("tree_sha256"):
            raise SourcePreparationError(f"retained {key} source tree differs from its manifest")
        resolved_roots[key] = source_root
    original = payload.get("original_lock")
    effective = payload.get("effective_lock")
    if not isinstance(original, dict) or not isinstance(effective, dict):
        raise SourcePreparationError("installation manifest lock bindings are missing")
    original_path = _manifest_path(root, original.get("path"), "original lock")
    effective_path = _manifest_path(root, effective.get("path"), "effective lock")
    if _sha256(original_path) != original.get("sha256") or _sha256(effective_path) != effective.get("sha256"):
        raise SourcePreparationError("retained lock bytes differ from the installation manifest")
    root_artifact = _artifact_from_json(payload.get("root_wheel"), root)
    raw_selected = payload.get("selected_wheels")
    if not isinstance(raw_selected, dict):
        raise SourcePreparationError("installation manifest selected wheels are missing")
    selected: dict[str, WheelArtifact] = {}
    for name, value in raw_selected.items():
        canonical = canonicalize_name(name)
        if canonical in selected:
            raise SourcePreparationError("installation manifest selected wheel names are duplicated")
        selected[canonical] = _artifact_from_json(value, root)
    _validate_effective_lock(effective_path, root_artifact, selected)
    provenance_raw = payload.get("source_provenance")
    builds_raw = payload.get("build_provenance")
    if not isinstance(provenance_raw, list) or not isinstance(builds_raw, list):
        raise SourcePreparationError("installation manifest source/build provenance is missing")
    provenance = tuple(_source_from_json(item, root) for item in provenance_raw)
    builds = tuple(_build_from_json(item, root) for item in builds_raw)
    runtime_requirements = payload.get("runtime_requirements")
    root_extras = payload.get("root_extras")
    closure_raw = payload.get("metadata_closure")
    if (
        not isinstance(runtime_requirements, list)
        or any(not isinstance(item, str) for item in runtime_requirements)
        or not isinstance(root_extras, list)
        or any(not isinstance(item, str) for item in root_extras)
        or not isinstance(closure_raw, dict)
        or any(not isinstance(values, list) or any(not isinstance(item, str) for item in values) for values in closure_raw.values())
    ):
        raise SourcePreparationError("installation manifest metadata-closure evidence is incomplete")
    direct_sources = {
        canonicalize_name(item.distribution): SourceInput(
            kind="wheel",
            path=item.wheel,
            sha256=item.wheel_sha256,
        )
        for item in provenance
        if item.wheel_name and canonicalize_name(item.wheel_name) != canonicalize_name(root_artifact.name)
    }
    closure = _validate_closure(
        root_artifact.path,
        selected,
        target=target,
        root_extras=tuple(root_extras),
        runtime_requirements=tuple(runtime_requirements),
        direct_sources=direct_sources,
    )
    recorded_closure = {
        str(name): tuple(sorted(values))
        for name, values in closure_raw.items()
    }
    if closure != recorded_closure:
        raise SourcePreparationError("retained wheel metadata closure differs from the installation manifest")
    fingerprint = payload.get("request_fingerprint")
    request_record = payload.get("request_record")
    if not isinstance(fingerprint, str) or not re.fullmatch(r"[0-9a-f]{64}", fingerprint):
        raise SourcePreparationError("installation manifest request fingerprint is invalid")
    if not isinstance(request_record, dict) or request_record.get("schema_version") != 1:
        raise SourcePreparationError("installation manifest original request provenance is missing")
    expected_files = _installation_files(
        root,
        roots=tuple(resolved_roots.values()),
        source_provenance=provenance,
        build_provenance=builds,
        artifacts=(root_artifact, *selected.values()),
        locks=(original_path, effective_path),
    )
    if expected_files != retained_files:
        raise SourcePreparationError("installation manifest retained-file map does not exactly cover its inputs")
    return FrozenInstallation(
        manifest_path=manifest,
        source_root=resolved_roots["source"],
        oracle_root=resolved_roots["oracle"],
        control_root=resolved_roots["control"],
        request_fingerprint=fingerprint,
        target_python=target_python,
        target_version=target_version,
        target_tags=tuple(target_tags),
        original_lock=original_path,
        effective_lock=effective_path,
        original_lock_sha256=str(original["sha256"]),
        effective_lock_sha256=str(effective["sha256"]),
        root_wheel=root_artifact,
        selected_wheels=selected,
        source_provenance=provenance,
        build_provenance=builds,
        metadata_closure=closure,
        target_environment=target_environment,
        request_record=request_record,
        runtime_requirements=tuple(runtime_requirements),
        root_extras=tuple(root_extras),
    )

def _validate_build_lock(build: BuildProvenance) -> None:
    if _sha256(build.build_lock) != build.build_lock_sha256:
        raise SourcePreparationError("retained build lock differs from its provenance")
    document = tomllib.loads(build.build_lock.read_text(encoding="utf-8"))
    records = document.get("packages")
    if document.get("lock-version") is None or not isinstance(records, list):
        raise SourcePreparationError("retained build lock is not a PEP 751 lock")
    expected = {canonicalize_name(item.name): item for item in build.selected_artifacts}
    actual: set[str] = set()
    for record in records:
        if not isinstance(record, dict) or not isinstance(record.get("name"), str):
            raise SourcePreparationError("retained build lock package record is invalid")
        name = canonicalize_name(record["name"])
        artifact = expected.get(name)
        if artifact is None or name in actual or str(record.get("version")) != artifact.version:
            raise SourcePreparationError("retained build lock package identities differ from build provenance")
        wheels = record.get("wheels")
        if not isinstance(wheels, list) or len(wheels) != 1 or not isinstance(wheels[0], dict):
            raise SourcePreparationError(f"retained build lock package {name!r} must have exactly one wheel")
        wheel = wheels[0]
        hashes = wheel.get("hashes")
        if (
            not isinstance(wheel.get("path"), str)
            or _lock_url_path(wheel["path"], build.build_lock.parent) != artifact.path.resolve()
            or not isinstance(hashes, dict)
            or hashes.get("sha256") != artifact.sha256
            or record.get("source") is not None
        ):
            raise SourcePreparationError(f"retained build lock wheel binding differs for {name!r}")
        actual.add(name)
    if actual != set(expected):
        raise SourcePreparationError("retained build lock does not include exactly its selected artifacts")


def rebuild_wheel(build: BuildProvenance, *, output: Path, python: Path) -> WheelArtifact:
    """Rebuild one retained PEP 517 source tree from its locked build closure only."""
    source_directory = build.source_directory.resolve(strict=True)
    if _tree_sha256(source_directory) != build.source_tree_sha256:
        raise SourcePreparationError("retained build source tree differs from its provenance")
    _validate_build_lock(build)
    try:
        project = tomllib.loads((source_directory / "pyproject.toml").read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as error:
        raise SourcePreparationError("retained build source has no valid pyproject.toml") from error
    system = project.get("build-system")
    if (
        not isinstance(system, dict)
        or system.get("build-backend") != build.backend
        or tuple(system.get("backend-path", ())) != build.backend_path
    ):
        raise SourcePreparationError("retained PEP 517 backend identity differs from build provenance")
    for relative in build.backend_path:
        backend_directory = (source_directory / relative).resolve()
        if not backend_directory.is_relative_to(source_directory) or not backend_directory.is_dir():
            raise SourcePreparationError("retained PEP 517 backend path escapes its source tree")
    output = Path(output).absolute()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.mkdir(parents=True, exist_ok=True)
    try:
        with tempfile.TemporaryDirectory(prefix=".frozen-build-", dir=output.parent) as temporary:
            workspace = Path(temporary)
            execution_source = workspace / "source"
            shutil.copytree(source_directory, execution_source, symlinks=True)
            target = _target_info(python, workspace)
            if target.version != build.python_version:
                raise SourcePreparationError("rebuild Python version differs from the retained build target")
            for artifact in build.selected_artifacts:
                if _sha256(artifact.path) != artifact.sha256:
                    raise SourcePreparationError(f"retained build artifact bytes differ: {artifact.path}")
                if not set(artifact.tags).intersection(target.tags):
                    raise SourcePreparationError(f"retained build artifact is incompatible with the selected Python: {artifact.name}")
            environment = workspace / "environment"
            argv = (str(target.python), "-m", "venv", "--without-pip", str(environment))
            try:
                result = subprocess.run(
                    argv,
                    cwd=workspace,
                    env=_safe_build_environment(workspace),
                    capture_output=True,
                    text=True,
                    check=False,
                )
            except OSError as error:
                raise SourcePreparationError(f"could not create frozen build environment: {error}", argv=argv) from error
            if result.returncode:
                raise SourcePreparationError(
                    f"could not create frozen build environment (status {result.returncode}): {result.stderr.strip()}",
                    argv=argv,
                    returncode=result.returncode,
                    stdout=result.stdout,
                    stderr=result.stderr,
                )
            build_python = _venv_python(environment)
            if build.selected_artifacts:
                sync_lock(build.build_lock, python=build_python, workspace=workspace)
            wheel_directory = workspace / "wheels"
            wheel_directory.mkdir()
            caller = _backend_caller(
                execution_source,
                build.backend,
                build.backend_path,
                build_python,
                workspace,
            )
            try:
                wheel_name = caller.build_wheel(
                    str(wheel_directory),
                    config_settings=dict(build.config_settings),
                )
            except Exception as error:
                raise SourcePreparationError(f"PEP 517 wheel rebuild failed for {build.distribution!r}: {error}") from error
            if not isinstance(wheel_name, str) or Path(wheel_name).name != wheel_name or not wheel_name.endswith(".whl"):
                raise SourcePreparationError("retained PEP 517 backend returned an invalid rebuilt wheel filename")
            built = wheel_directory / wheel_name
            if not built.is_file() or len(tuple(wheel_directory.glob("*.whl"))) != 1:
                raise SourcePreparationError("retained PEP 517 backend did not produce exactly one rebuilt wheel")
            rebuilt = _artifact(built)
            if (
                canonicalize_name(rebuilt.name) != canonicalize_name(build.distribution)
                or rebuilt.name != build.wheel_name
                or rebuilt.version != build.wheel_version
            ):
                raise SourcePreparationError("rebuilt wheel identity differs from its retained source provenance")
            destination = output / wheel_name
            if destination.exists():
                if _sha256(destination) != rebuilt.sha256:
                    raise SourcePreparationError("rebuilt wheel destination already contains different bytes")
            else:
                shutil.copyfile(built, destination)
            return WheelArtifact(
                rebuilt.name,
                rebuilt.version,
                destination.resolve(),
                rebuilt.sha256,
                rebuilt.tags,
            )
    except SourcePreparationError:
        raise
    except Exception as error:
        raise SourcePreparationError(f"frozen PEP 517 rebuild failed for {build.distribution!r}: {error}") from error
