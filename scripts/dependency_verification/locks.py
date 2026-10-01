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
from packaging.utils import InvalidWheelFilename, canonicalize_name, parse_wheel_filename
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
    if not isinstance(document.get("created-by"), str) or not document["created-by"]:
        raise ValueError("PEP 751 lock requires a nonempty created-by field")
    if not isinstance(document.get("packages"), list):
        raise ValueError("PEP 751 lock must contain a packages array")
    return document, raw

def _target_markers(request: RunRequest, workspace: Path) -> tuple[dict[str, str], frozenset[str]]:
    info = target_metadata(request.python, workspace=workspace)
    markers = {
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
    return markers, frozenset(str(tag) for tag in info["tags"])


def _selected(record: dict[str, Any], markers: dict[str, Any]) -> bool:
    marker = record.get("marker")
    if marker is None:
        return True
    if not isinstance(marker, str):
        raise ValueError("lock package marker must be a string")
    return Marker(marker).evaluate(markers, context="lock_file")


def _source_kind(record: dict[str, Any]) -> tuple[str, str | None]:
    if "source" in record:
        raise ValueError("packages.source is not a PEP 751 field")
    source_kinds = [kind for kind in ("vcs", "archive", "directory") if kind in record]
    if len(source_kinds) > 1:
        raise ValueError("lock package has conflicting PEP 751 source kinds")
    if source_kinds:
        kind = source_kinds[0]
        source = record[kind]
        if not isinstance(source, dict):
            raise ValueError(f"lock package {kind} source must be a table")
        identity = source.get("url") or source.get("repository") or source.get("path")
        return kind, identity if isinstance(identity, str) else None
    index = record.get("index")
    if index is not None and not isinstance(index, str):
        raise ValueError("lock package index must be a URL string")
    return "registry", index


def _validate_hashes(
    record: dict[str, Any], request: RunRequest, authorized: Any, lock: Path
) -> None:
    wheels = record.get("wheels")
    if not isinstance(wheels, list) or not wheels:
        raise ValueError(f"lock package {record.get('name')!r} has no wheel artifacts")
    authorized_path = authorized.path.resolve() if authorized is not None and authorized.kind == "wheel" else None
    for wheel in wheels:
        if not isinstance(wheel, dict):
            raise ValueError("lock wheel entry must be a table")
        local_path: Path | None = None
        if "path" in wheel:
            relative_path = wheel["path"]
            if not isinstance(relative_path, str) or not relative_path:
                raise ValueError("lock wheel path must be a nonempty string")
            local_path = Path(relative_path)
            if not local_path.is_absolute():
                local_path = lock.parent / local_path
            local_path = local_path.resolve()
        else:
            url = wheel.get("url")
            if not isinstance(url, str):
                raise ValueError("lock wheel entry must contain a URL or path")
            parsed = urlsplit(url)
            if parsed.username is not None or parsed.password is not None:
                raise ValueError("lock wheel URLs must not contain credentials")
            if parsed.scheme == "file":
                if parsed.netloc not in {"", "localhost"}:
                    raise ValueError("lock file wheel URL must refer to a local file")
                local_path = Path(unquote(parsed.path)).resolve()
            elif parsed.scheme != "https":
                raise ValueError("lock wheel URLs must use credential-free HTTPS or an authorized local file")

        if local_path is not None:
            if not local_path.is_file():
                raise ValueError("lock wheel path does not identify a file")
            authorized_local = authorized_path == local_path
            listed = any(
                local_path.is_relative_to(link.resolve()) if link.is_dir() else local_path == link.resolve()
                for link in request.find_links
            )
            if not authorized_local and not listed:
                raise ValueError("lock local wheel is outside authorized prepared inputs and find-links")

        hashes = wheel.get("hashes")
        digest = hashes.get("sha256") if isinstance(hashes, dict) else None
        if not isinstance(digest, str) or len(digest) != 64 or any(char not in "0123456789abcdef" for char in digest):
            raise ValueError("every wheel artifact requires a lowercase sha256 hash")
        if local_path is not None:
            actual = hashlib.sha256(local_path.read_bytes()).hexdigest()
            if digest != actual:
                raise ValueError("lock wheel hash differs from its local artifact")


def _reject_yanked(
    record: dict[str, Any],
    request: RunRequest,
    index: str | None,
    target_tags: frozenset[str],
) -> None:
    if request.mode == "reference":
        return
    indexes = (index,) if index is not None else request.indexes
    if not indexes:
        return

    selected_wheels: list[tuple[str, str]] = []
    for wheel in record["wheels"]:
        if "path" in wheel:
            continue
        parsed = urlsplit(wheel["url"])
        if parsed.scheme != "https":
            continue
        filename = wheel.get("name") or Path(unquote(parsed.path)).name
        if not isinstance(filename, str) or not filename:
            continue
        try:
            wheel_tags = {str(tag) for tag in parse_wheel_filename(filename)[3]}
        except InvalidWheelFilename:
            wheel_tags = set()
        if wheel_tags and not wheel_tags.intersection(target_tags):
            continue
        selected_wheels.append((filename, wheel["url"]))
    if not selected_wheels:
        return

    from scripts.dependency_verification.boundary import discover_releases

    name = canonicalize_name(record["name"])
    version = Version(record["version"])
    releases = tuple(
        artifact
        for configured_index in indexes
        for artifact in discover_releases(configured_index, name)
    )
    for filename, url in selected_wheels:
        matching = [
            artifact for artifact in releases
            if Version(artifact.version) == version and artifact.filename == filename
        ]
        exact = [artifact for artifact in matching if artifact.source == url]
        if exact:
            matching = exact
        if any(artifact.yanked for artifact in matching):
            raise ValueError(f"automatic yanked selection is prohibited for {name!r}")



def validate_lock(lock: Path, request: RunRequest) -> None:
    """Validate selected PEP 751 wheel records against request target and sources."""
    document, _ = _read_lock(lock)
    target_markers, target_tags = _target_markers(request, lock.parent)

    environment_markers = {
        **target_markers,
        "extras": set(request.extras),
        "dependency_groups": set(),
    }
    supported_extras = document.get("extras", [])
    if not isinstance(supported_extras, list) or any(not isinstance(item, str) for item in supported_extras):
        raise ValueError("lock extras must be an array of strings")
    # Root extras were expanded into requirements; only declared lock extras
    # participate in PEP 751 marker selection.
    environment_markers["extras"] = set(request.extras).intersection(supported_extras)
    default_groups = document.get("default-groups", [])
    if not isinstance(default_groups, list) or any(not isinstance(item, str) for item in default_groups):
        raise ValueError("lock default-groups must be an array of strings")
    environment_markers["dependency_groups"] = set(default_groups)

    if "environments" in document:
        environments = document["environments"]
        if not isinstance(environments, list) or any(not isinstance(item, str) for item in environments):
            raise ValueError("lock environments must be an array of marker strings")
        environment_context = {
            **target_markers,
            "extras": set(),
            "dependency_groups": set(),
        }
        if not any(Marker(marker).evaluate(environment_context, context="lock_file") for marker in environments):
            raise ValueError("lock environments exclude the selected target")

    requires_python = document.get("requires-python")
    if requires_python is not None:
        if not isinstance(requires_python, str):
            raise ValueError("lock Requires-Python must be a string")
        try:
            supported = SpecifierSet(requires_python)
        except Exception as error:
            raise ValueError("lock has invalid Requires-Python") from error
        if not supported.contains(Version(target_markers["python_full_version"]), prereleases=True):
            raise ValueError("lock Requires-Python excludes the selected target")
    raw_packages = document["packages"]
    if any(not isinstance(item, dict) for item in raw_packages):
        raise ValueError("every lock package record must be a table")
    selected: dict[str, dict[str, Any]] = {}
    configured_indexes = {index.rstrip("/") for index in request.indexes}
    for record in raw_packages:
        if not _selected(record, environment_markers):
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
        kind, identity = _source_kind(record)
        authorized = request.sources.get(canonical)
        if authorized is None and kind != "registry":
            raise ValueError(f"unauthorized direct source for {canonical!r}")
        if authorized is not None and (authorized.kind != "wheel" or kind != "registry"):
            raise ValueError(f"runtime lock for {canonical!r} must use its prepared wheel reference")
        if (
            kind == "registry"
            and identity is not None
            and request.mode != "reference"
            and identity.rstrip("/") not in configured_indexes
        ):
            raise ValueError(f"lock registry for {canonical!r} is not one of the configured indexes")
        _validate_hashes(record, request, authorized, lock)
        _reject_yanked(record, request, identity if kind == "registry" else None, target_tags)
        selected[canonical] = record
    if not selected and raw_packages:
        raise ValueError("lock contains no package records selected for the target")


def _stable_lock_key(value: Any) -> str:
    if isinstance(value, dict):
        return "{" + ",".join(f"{key!r}:{_stable_lock_key(value[key])}" for key in sorted(value)) + "}"
    if isinstance(value, list):
        return "[" + ",".join(_stable_lock_key(item) for item in value) + "]"
    return f"{type(value).__name__}:{value!r}"


def _package_map(path: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    document, _ = _read_lock(path)
    grouped: dict[str, list[dict[str, Any]]] = {}
    for record in document["packages"]:
        if not isinstance(record, dict) or not isinstance(record.get("name"), str):
            raise ValueError("lock package records require names")
        name = canonicalize_name(record["name"])
        value = {key: record[key] for key in sorted(record) if key != "name"}
        if isinstance(record.get("wheels"), list):
            value["wheels"] = sorted(record["wheels"], key=_stable_lock_key)
        grouped.setdefault(name, []).append(value)
    result: dict[str, Any] = {}
    for name, records in grouped.items():
        records.sort(key=_stable_lock_key)
        result[name] = records[0] if len(records) == 1 else records
    metadata = {
        key: document[key]
        for key in (
            "lock-version", "requires-python", "environments", "extras",
            "dependency-groups", "default-groups", "created-by",
        )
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
        if old == new:
            continue
        if not isinstance(old, dict) or not isinstance(new, dict):
            changed[name] = {
                "records": {
                    "before": old if isinstance(old, list) else [old],
                    "after": new if isinstance(new, list) else [new],
                }
            }
            continue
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


def resolve(request: RunRequest, output: Path):
    """Prepare immutable inputs, resolve once, and emit a frozen installation capsule."""
    import json
    import shutil

    from packaging.requirements import Requirement

    from scripts.dependency_verification.requests import request_to_record
    from scripts.dependency_verification.sources import materialize_lock, prepare_sources
    from scripts.dependency_verification.toolchain import _run_process

    output = output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    if (output / "resolution.json").exists():
        raise FileExistsError(f"resolution already exists: {output}")
    try:
        if request.mode == "boundary":
            return _resolve_boundary(request, output)
        prepared = prepare_sources(request, output)
        requirements = output / "requirements.txt"
        requirements.write_text("\n".join(prepared.runtime_requirements) + "\n", encoding="utf-8")
        (output / "requirements.authored.txt").write_text(
            "\n".join(prepared.authored_requirements) + "\n", encoding="utf-8",
        )
        runtime_lock = resolve_runtime_lock(prepared.runtime_request, requirements, output / "pylock.runtime.toml")
        installed = materialize_lock(runtime_lock, prepared, output)
        target = target_metadata(request.python, workspace=output / "target-observation")
        marker_environment = {key: value for key, value in target.items() if key != "tags"}
        roots = tuple(
            Requirement(value) for value in prepared.runtime_requirements
        )
        minimized = tuple(sorted({
            canonicalize_name(item.name) for item in roots
            if request.mode == "minimum" and (
                item.marker is None or item.marker.evaluate({**marker_environment, "extra": ""})
            )
        }))
        differences = compare_locks(request.reference_lock, installed.original_lock) if request.reference_lock else {}
        tool = _run_process(
            (shutil.which("uv") or "uv", "--version"),
            workspace=output / "tool-observation", operation="version",
        ).stdout.strip()
        receipt = ResolutionReceipt(
            installed.request_fingerprint, tool, installed.target_version,
            installed.original_lock, installed.effective_lock,
            "lowest-direct" if request.mode == "minimum" else "highest" if request.mode == "candidate" else "reference",
            minimized, tuple(request.upgrades), prepared, tuple(installed.build_provenance), differences,
        )
        record = {
            "schema_version": 1, "status": "prepared", "mode": request.mode,
            "request": request_to_record(request, root=output),
            "request_fingerprint": receipt.request_fingerprint,
            "tool_identity": tool,
            "target": {"version": installed.target_version, "tags": installed.target_tags},
            "runtime_policy": receipt.runtime_policy, "minimized": minimized, "upgrades": receipt.upgrades,
            "runtime_lock": installed.original_lock.relative_to(output).as_posix(),
            "effective_lock": installed.effective_lock.relative_to(output).as_posix(),
            "installation": "installation.json", "dependency_differences": differences,
        }
        (output / "resolution.json").write_text(json.dumps(record, sort_keys=True, indent=2) + "\n")
        return receipt
    except (Exception, KeyboardInterrupt) as error:
        record = {
            "schema_version": 1, "status": "failed", "mode": request.mode,
            "attempt_id": request.attempt_id, "error": str(error), "error_type": type(error).__name__,
            "returncode": getattr(error, "returncode", None),
            "stdout": getattr(error, "stdout", None), "stderr": getattr(error, "stderr", None),
        }
        (output / "resolution.json").write_text(json.dumps(record, sort_keys=True, indent=2) + "\n")
        raise


def _resolve_boundary(request: RunRequest, output: Path):
    import json
    from dataclasses import asdict

    from mountainash.core.capabilities import CapabilityRegistry, load_all_capability_declarations
    from mountainash.core.capabilities.capture_codec import encode_capture
    from scripts.dependency_verification.requests import request_to_record

    from scripts.dependency_verification.boundary import (
        failed_comparison_plan,
        plan_boundaries,
        prepare_comparison_environment,
        resolve_boundary_sides,
    )

    load_all_capability_declarations()
    catalogue = CapabilityRegistry.capture()
    try:
        environment, installation = prepare_comparison_environment(request, output)
        requirements = tuple((installation.parent / "requirements.authored.txt").read_text().splitlines())
        plan = plan_boundaries(
            request, catalogue, environment, output / "planning",
            requirements=requirements, comparison_installation=installation,
        )
    except (Exception, KeyboardInterrupt) as error:
        plan = failed_comparison_plan(request, catalogue, error)
    sides = resolve_boundary_sides(plan, request, output / "sides") if plan.comparison_failure is None else ()
    positions = {id(value): index for index, value in enumerate(plan.declarations)}

    def release(value):
        record = asdict(value)
        record["wheel_tags"] = sorted(map(str, value.wheel_tags)) if value.wheel_tags is not None else None
        return record

    record = {
        "schema_version": 1, "mode": "boundary",
        "request": request_to_record(request, root=output),
        "status": "failed" if plan.comparison_failure else "partial" if plan.discovery_failures or any(item.error for item in sides) else "prepared",
        "native": json.loads(encode_capture((plan.declarations, plan.comparison_environment), authority=request.control)),
        "dispositions": [
            {**item, "declaration": positions[id(item["declaration"])]}
            for item in plan.dispositions
        ],
        "comparison_binding": asdict(plan.comparison_binding) if plan.comparison_binding else None,
        "comparison_failure": plan.comparison_failure,
        "releases": plan.releases, "exclusions": plan.exclusions,
        "discovery_failures": plan.discovery_failures,
        "proposals": [
            {"pair_id": item.pair_id, "declaration": positions[id(item.declaration)],
             "coordinate": item.coordinate, "left": release(item.left), "right": release(item.right),
             "disposition": item.disposition}
            for item in plan.proposals
        ],
        "sides": [
            {"pair_id": item.pair_id, "side": item.side, "artifact": release(item.artifact),
             "lock": item.lock.relative_to(output).as_posix() if item.lock else None,
             "installation": item.installation.relative_to(output).as_posix() if item.installation else None,
             "request": item.request.relative_to(output).as_posix() if item.request else None,
             "error": item.error}
            for item in sides
        ],
    }
    (output / "resolution.json").write_text(json.dumps(record, sort_keys=True, indent=2) + "\n")
    return plan
