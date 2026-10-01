"""PEP 751 runtime-lock policy, validation and comparison."""

from __future__ import annotations

import hashlib
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal
from urllib.parse import unquote, urlsplit

from packaging.markers import Marker, default_environment
from packaging.specifiers import SpecifierSet
from packaging.utils import canonicalize_name
from packaging.version import InvalidVersion, Version

from scripts.dependency_verification.requests import RunRequest, target_metadata
from scripts.dependency_verification.toolchain import compile_lock


@dataclass(frozen=True)
class ResolutionReceipt:
    request_fingerprint: str
    tool_identity: str
    target_python: str
    runtime_lock: Path
    effective_lock: Path | None
    runtime_policy: Literal["reference", "lowest-direct", "highest"]
    minimized: tuple[str, ...]
    upgrades: tuple[str, ...]
    source_receipt: object | None
    build_receipts: tuple[object, ...]
    dependency_differences: dict[str, Any]


def resolve_runtime_lock(request: RunRequest, requirements: Path, output: Path) -> Path:
    """Apply the explicit request's resolver policy; never builds source inputs."""
    if request.mode == "reference":
        if request.reference_lock is None or not request.reference_lock.is_file():
            raise ValueError("reference mode requires an existing runtime lock")
        return request.reference_lock
    if request.mode == "boundary":
        raise ValueError("boundary lock policy is composed by the boundary planner")
    if not requirements.is_file():
        raise FileNotFoundError(requirements)
    if request.mode == "minimum":
        resolution_mode = "minimum"
        upgrades: tuple[str, ...] = ()
        preferences = None
    elif request.mode == "candidate":
        resolution_mode = "candidate"
        upgrades = tuple(dict.fromkeys(canonicalize_name(name) for name in request.upgrades))
        preferences = request.reference_lock
    else:
        raise ValueError(f"unsupported runtime lock mode: {request.mode!r}")
    result = compile_lock(
        requirements, output, python=request.python, mode=resolution_mode, upgrades=upgrades,
        preferences=preferences, indexes=request.indexes, find_links=request.find_links,
        constraints=request.constraints, offline=False, workspace=output.parent,
    )
    validate_lock(result, request)
    return result


def _read_lock(path: Path) -> tuple[dict[str, Any], bytes]:
    raw = path.read_bytes()
    try:
        document = tomllib.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        raise ValueError(f"invalid PEP 751 lock: {path}") from error
    if document.get("lock-version") != "1.0":
        raise ValueError(f"unsupported PEP 751 lock version: {document.get('lock-version')!r}")
    if not isinstance(document.get("packages"), list):
        raise ValueError("PEP 751 lock must contain a packages array")
    return document, raw

def _target_markers(request: RunRequest, workspace: Path) -> dict[str, str]:
    info = target_metadata(request.python, workspace=workspace)
    return {
        **default_environment(),
        **{
            key: str(info[key])
            for key in (
                "implementation_name", "implementation_version", "os_name", "platform_machine",
                "platform_python_implementation", "platform_release", "platform_system",
                "platform_version", "python_full_version", "python_version", "sys_platform",
            )
        },
    }


def _selected(record: dict[str, Any], markers: dict[str, str]) -> bool:
    marker = record.get("marker")
    if marker is None:
        return True
    if not isinstance(marker, str):
        raise ValueError("lock package marker must be a string")
    return Marker(marker).evaluate(markers)


def _source_kind(record: dict[str, Any]) -> tuple[str, str | None]:
    source = record.get("source")
    if source is None:
        return "registry", None
    if not isinstance(source, dict) or len(source) != 1:
        raise ValueError("lock package source must have exactly one PEP 751 source kind")
    kind, value = next(iter(source.items()))
    if kind not in {"registry", "vcs", "archive", "directory"}:
        raise ValueError(f"unsupported PEP 751 source kind: {kind!r}")
    if isinstance(value, str):
        identity = value
    elif isinstance(value, dict):
        identity = value.get("url") or value.get("repository") or value.get("path")
    else:
        identity = None
    return kind, identity if isinstance(identity, str) else None


def _validate_hashes(
    record: dict[str, Any], request: RunRequest, authorized: Any
) -> None:
    wheels = record.get("wheels")
    if not isinstance(wheels, list) or not wheels:
        raise ValueError(f"lock package {record.get('name')!r} has no wheel artifacts")
    authorized_path = authorized.path.resolve() if authorized is not None and authorized.kind == "wheel" else None
    for wheel in wheels:
        if not isinstance(wheel, dict) or not isinstance(wheel.get("url"), str):
            raise ValueError("lock wheel entry must contain a URL")
        parsed = urlsplit(wheel["url"])
        if parsed.username is not None or parsed.password is not None or parsed.scheme not in {"https", "file"}:
            raise ValueError("lock wheel URLs must use credential-free HTTPS or an authorized local file")
        if parsed.scheme == "file":
            wheel_path = Path(unquote(parsed.path)).resolve()
            authorized_local = authorized_path == wheel_path
            listed = any(wheel_path.is_relative_to(link.resolve()) for link in request.find_links if link.is_dir())
            if not authorized_local and not listed:
                raise ValueError("lock file wheel is outside authorized prepared inputs and find-links")
        hashes = wheel.get("hashes")
        digest = hashes.get("sha256") if isinstance(hashes, dict) else None
        if not isinstance(digest, str) or len(digest) != 64 or any(char not in "0123456789abcdef" for char in digest):
            raise ValueError("every wheel artifact requires a lowercase sha256 hash")
        if parsed.scheme == "file" and authorized_path == Path(unquote(parsed.path)).resolve():
            actual = hashlib.sha256(authorized_path.read_bytes()).hexdigest()
            if digest != actual:
                raise ValueError("lock wheel hash differs from its authorized prepared artifact")


def validate_lock(lock: Path, request: RunRequest) -> None:
    """Validate selected PEP 751 wheel records against request target and sources."""
    document, _ = _read_lock(lock)
    environment = _target_markers(request, lock.parent)
    requires_python = document.get("requires-python")
    if requires_python is not None:
        from packaging.specifiers import SpecifierSet

        try:
            supported = SpecifierSet(requires_python)
        except Exception as error:
            raise ValueError("lock has invalid Requires-Python") from error
        if not supported.contains(Version(environment["python_full_version"]), prereleases=True):
            raise ValueError("lock Requires-Python excludes the selected target")
    raw_packages = document["packages"]
    if any(not isinstance(item, dict) for item in raw_packages):
        raise ValueError("every lock package record must be a table")
    selected: dict[str, dict[str, Any]] = {}
    for record in raw_packages:
        if not _selected(record, environment):
            continue
        name = record.get("name")
        version = record.get("version")
        if not isinstance(name, str) or not name or not isinstance(version, str):
            raise ValueError("selected lock packages require name and version")
        canonical = canonicalize_name(name)
        if canonical in selected:
            raise ValueError(f"duplicate selected distribution {canonical!r}")
        try:
            parsed_version = Version(version)
        except InvalidVersion as error:
            raise ValueError(f"invalid locked version for {canonical!r}") from error
        if parsed_version.is_prerelease and request.mode != "reference":
            raise ValueError(f"automatic prerelease selection is prohibited for {canonical!r}")
        if record.get("yanked") and request.mode != "reference":
            raise ValueError(f"automatic yanked selection is prohibited for {canonical!r}")
        kind, identity = _source_kind(record)
        authorized = request.sources.get(canonical)
        if authorized is None and kind != "registry":
            raise ValueError(f"unauthorized direct source for {canonical!r}")
        if authorized is not None:
            if authorized.kind != "wheel" or kind != "registry":
                raise ValueError(f"runtime lock for {canonical!r} must use its prepared wheel reference")
            if identity is not None and request.indexes and request.mode != "reference":
                if identity.rstrip("/") not in {index.rstrip("/") for index in request.indexes}:
                    raise ValueError(f"lock registry for {canonical!r} is not one of the configured indexes")
        elif kind == "registry" and identity is not None and request.indexes and request.mode != "reference":
            if identity.rstrip("/") not in {index.rstrip("/") for index in request.indexes}:
                raise ValueError(f"lock registry for {canonical!r} is not one of the configured indexes")
        _validate_hashes(record, request, authorized)
        selected[canonical] = record
    if not selected and raw_packages:
        raise ValueError("lock contains no package records selected for the target")
def _package_map(path: Path) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    document, _ = _read_lock(path)
    result: dict[str, dict[str, Any]] = {}
    for record in document["packages"]:
        if not isinstance(record, dict) or not isinstance(record.get("name"), str):
            raise ValueError("lock package records require names")
        name = canonicalize_name(record["name"])
        value = {key: record[key] for key in sorted(record) if key != "name"}
        if isinstance(record.get("wheels"), list):
            value["wheels"] = sorted(
                record["wheels"],
                key=lambda wheel: (
                    wheel.get("url", ""),
                    tuple(sorted(wheel.get("hashes", {}).items())) if isinstance(wheel.get("hashes"), dict) else (),
                ),
            )
        if name in result:
            raise ValueError(f"duplicate package records while comparing lock for {name!r}")
        result[name] = value
    metadata = {
        key: document[key]
        for key in ("lock-version", "requires-python", "environments", "created-by")
        if key in document
    }
    return result, metadata


def compare_locks(left: Path, right: Path) -> dict[str, Any]:
    """Report full package, dependency, source, artifact and target changes."""
    before, left_metadata = _package_map(left)
    after, right_metadata = _package_map(right)
    added = {name: after[name] for name in sorted(after.keys() - before.keys())}
    removed = {name: before[name] for name in sorted(before.keys() - after.keys())}
    changed: dict[str, dict[str, Any]] = {}
    for name in sorted(before.keys() & after.keys()):
        old, new = before[name], after[name]
        differences = {
            key: {"before": old.get(key), "after": new.get(key)}
            for key in old.keys() | new.keys()
            if old.get(key) != new.get(key)
        }
        if differences:
            changed[name] = differences
    metadata = {
        key: {"before": left_metadata.get(key), "after": right_metadata.get(key)}
        for key in left_metadata.keys() | right_metadata.keys()
        if left_metadata.get(key) != right_metadata.get(key)
    }
    return {"added": added, "removed": removed, "changed": changed, "metadata": metadata}
