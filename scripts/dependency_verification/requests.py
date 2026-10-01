"""Validated inputs for repository-local dependency verification."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import tomllib
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Literal, Mapping
from urllib.parse import urlsplit

from packaging.markers import Marker, default_environment
from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet
from packaging.utils import canonicalize_name
from packaging.version import Version

from mountainash.core.capabilities.capture import CapturedAddress
from mountainash.core.capabilities.capture_codec import decode_capture, encode_capture
from mountainash.core.capabilities.schema import InformationLayer

@dataclass(frozen=True)
class SourceInput:
    """Authorized source description plus a local acquisition location."""

    kind: Literal["git", "archive", "wheel"]
    path: Path
    repository: str | None = None
    revision: str | None = None
    subdirectory: str | None = None
    sha256: str | None = None

    def __post_init__(self) -> None:
        if self.kind not in {"git", "archive", "wheel"}:
            raise ValueError(f"unsupported source kind: {self.kind!r}")
        if not isinstance(self.path, Path):
            raise TypeError("source input path must be a Path")
        if self.repository is not None:
            _credential_free_url(self.repository, "source repository")
        if self.kind == "git":
            if self.repository is None or self.revision is None or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", self.revision):
                raise ValueError("git sources require a credential-free repository and full immutable revision")
            if self.sha256 is not None:
                raise ValueError("git source identity must not include an archive digest")
        else:
            if self.sha256 is None or not re.fullmatch(r"[0-9a-f]{64}", self.sha256):
                raise ValueError(f"{self.kind} sources require an exact sha256")
            if self.revision is not None:
                raise ValueError(f"{self.kind} source identity must not include a git revision")
        if self.subdirectory is not None and (self.subdirectory.startswith("/") or ".." in Path(self.subdirectory).parts):
            raise ValueError("source subdirectory must remain inside its acquisition root")


@dataclass(frozen=True)
class WitnessRequest:
    witness_id: str
    kind: Literal["pytest", "probe"]
    path: str
    argv: tuple[str, ...]
    subjects: tuple[object, ...]
    backends: tuple[object, ...]
    required: bool
    oracle: str
    reason: str | None = None

    def __post_init__(self) -> None:
        if not self.witness_id or self.kind not in {"pytest", "probe"} or not self.path:
            raise ValueError("witness requires stable id, supported kind and source-relative path")
        if Path(self.path).is_absolute() or ".." in Path(self.path).parts:
            raise ValueError("witness path must stay relative to its source root")
        if type(self.argv) is not tuple or any(type(arg) is not str for arg in self.argv):
            raise TypeError("witness argv must be a tuple of strings")


@dataclass(frozen=True)
class RunRequest:
    source: CapturedAddress
    oracle: CapturedAddress
    control: CapturedAddress
    source_root: Path
    oracle_root: Path
    control_root: Path
    modules: tuple[object, ...]
    subjects: tuple[object, ...]
    backends: tuple[object, ...]
    layer: InformationLayer
    mode: Literal["reference", "minimum", "candidate", "boundary"]
    python: Path
    extras: tuple[str, ...]
    hatch_entries: tuple[str, ...]
    hatch_environment: str
    sources: Mapping[str, SourceInput]
    indexes: tuple[str, ...]
    find_links: tuple[Path, ...]
    constraints: Path | None
    upgrades: tuple[str, ...]
    witnesses: tuple[WitnessRequest, ...]
    reference_lock: Path | None
    attempt_id: str
    input_class: Literal["public", "private"]
    execution_boundary: object

    def __post_init__(self) -> None:
        for field_name in ("source", "oracle", "control"):
            if type(getattr(self, field_name)) is not CapturedAddress:
                raise TypeError(f"{field_name} must be a native CapturedAddress")
        if self.layer not in tuple(InformationLayer):
            raise TypeError("layer must be a native InformationLayer")
        if self.mode not in {"reference", "minimum", "candidate", "boundary"}:
            raise ValueError(f"unsupported request mode: {self.mode!r}")
        if self.mode == "boundary" and self.reference_lock is None:
            raise ValueError("boundary mode requires a reference lock")
        if self.input_class not in {"public", "private"}:
            raise ValueError("input_class must be public or private")
        if not self.attempt_id or not self.hatch_environment:
            raise ValueError("request requires an attempt id and Hatch environment name")
        for index in self.indexes:
            _credential_free_url(index, "index URL")
        normalized_sources: dict[str, SourceInput] = {}
        for name, source in self.sources.items():
            canonical = canonicalize_name(name)
            if canonical in normalized_sources:
                raise ValueError(f"conflicting source selections for canonical distribution {canonical!r}")
            normalized_sources[canonical] = source
        object.__setattr__(self, "sources", MappingProxyType(normalized_sources))
        for name in ("source_root", "oracle_root", "control_root", "python"):
            if not isinstance(getattr(self, name), Path):
                raise TypeError(f"{name} must be a Path")
        if any(not isinstance(module, str) or not module for module in self.modules):
            raise TypeError("module names must be nonempty strings")
        if type(self.modules) is not tuple or type(self.subjects) is not tuple or type(self.backends) is not tuple:
            raise TypeError("modules, subjects and backends must be tuples")
        if type(self.extras) is not tuple or any(not isinstance(item, str) or not item for item in self.extras):
            raise TypeError("extras must be a tuple of names")
        if len({canonicalize_name(item) for item in self.extras}) != len(self.extras):
            raise ValueError("duplicate project extras are not allowed")
        if type(self.hatch_entries) is not tuple or len(self.hatch_entries) != len(set(self.hatch_entries)):
            raise ValueError("Hatch entries must be a tuple of unique selected names")
        if type(self.sources) is not MappingProxyType:
            raise TypeError("sources must be a mapping")
        if self.constraints is not None and not isinstance(self.constraints, Path):
            raise TypeError("constraints must be one Path or None")


def _credential_free_url(value: str, label: str) -> None:
    parsed = urlsplit(value)
    if not parsed.scheme or not parsed.netloc or parsed.username is not None or parsed.password is not None:
        raise ValueError(f"{label} must be an absolute credential-free URL")


def _contained_path(raw: str, parent: Path, label: str) -> Path:
    path = (parent / raw).resolve()
    try:
        path.relative_to(parent.resolve())
    except ValueError as error:
        raise ValueError(f"{label} escapes the request directory") from error
    return path


def _decode_native(value: object, expected: type | None, label: str) -> object:
    if not isinstance(value, dict):
        raise ValueError(f"{label} must use a native capture codec envelope")
    decoded = decode_capture(json.dumps(value, separators=(",", ":")).encode("utf-8"))
    if expected is not None and type(decoded.value) is not expected:
        raise ValueError(f"{label} capture contains {type(decoded.value).__name__}, expected {expected.__name__}")
    return decoded.value

def target_metadata(python: Path, *, workspace: Path) -> dict[str, object]:
    """Read selected interpreter markers and tags with the retained tool subprocess boundary."""
    import packaging
    from scripts.dependency_verification.toolchain import _run_process

    packaging_root = str(Path(packaging.__file__).resolve().parent.parent)
    script = (
        f"import sys; sys.path.insert(0, {json.dumps(packaging_root)}); "
        "import json, os, platform, sys, sysconfig; "
        "from packaging.tags import sys_tags; "
        "print(json.dumps({'python_full_version': platform.python_version(), "
        "'python_version': f'{sys.version_info.major}.{sys.version_info.minor}', "
        "'implementation_name': sys.implementation.name, "
        "'implementation_version': platform.python_version(), "
        "'platform_python_implementation': platform.python_implementation(), "
        "'platform_release': platform.release(), 'platform_system': platform.system(), "
        "'platform_version': platform.version(), 'sys_platform': sys.platform, "
        "'os_name': os.name, 'platform_machine': platform.machine(), "
        "'sysconfig_platform': sysconfig.get_platform(), "
        "'tags': [str(tag) for tag in sys_tags()]}))"
    )
    result = _run_process(
        (str(python), "-I", "-c", script),
        workspace=workspace,
        operation="target-metadata",
    )
    metadata = json.loads(result.stdout)
    required = {
        "implementation_name", "implementation_version", "os_name", "platform_machine",
        "platform_python_implementation", "platform_release", "platform_system",
        "platform_version", "python_full_version", "python_version", "sys_platform",
        "sysconfig_platform", "tags",
    }
    if not isinstance(metadata, dict) or required - metadata.keys() or not metadata["tags"]:
        raise ValueError("selected Python interpreter returned incomplete target metadata or tags")
    metadata["tags"] = tuple(metadata["tags"])
    return metadata
def _encode_native(value: object, authority: CapturedAddress) -> dict[str, object]:
    return json.loads(encode_capture(value, authority=authority))


def _record_path(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return str(path.resolve())


def request_to_record(request: RunRequest, *, root: Path) -> dict[str, object]:
    """Encode this request's versioned wire record using native capture envelopes."""
    root = root.resolve()
    authority = request.source
    return {
        "schema_version": 1,
        "source": _encode_native(request.source, request.source),
        "oracle": _encode_native(request.oracle, request.oracle),
        "control": _encode_native(request.control, request.control),
        "source_root": _record_path(request.source_root, root),
        "oracle_root": _record_path(request.oracle_root, root),
        "control_root": _record_path(request.control_root, root),
        "modules": list(request.modules),
        "subjects": [_encode_native(item, authority) for item in request.subjects],
        "backends": [_encode_native(item, authority) for item in request.backends],
        "layer": _encode_native(request.layer, authority),
        "mode": request.mode,
        "python": str(request.python),
        "extras": list(request.extras),
        "hatch_entries": list(request.hatch_entries),
        "hatch_environment": request.hatch_environment,
        "sources": {
            name: {
                "kind": source.kind,
                "path": _record_path(source.path, root),
                "repository": source.repository,
                "revision": source.revision,
                "subdirectory": source.subdirectory,
                "sha256": source.sha256,
            }
            for name, source in sorted(request.sources.items())
        },
        "indexes": list(request.indexes),
        "find_links": [_record_path(path, root) for path in request.find_links],
        "constraints": _record_path(request.constraints, root) if request.constraints else None,
        "upgrades": list(request.upgrades),
        "witnesses": [
            {
                "witness_id": witness.witness_id,
                "kind": witness.kind,
                "path": witness.path,
                "argv": list(witness.argv),
                "subjects": [_encode_native(item, authority) for item in witness.subjects],
                "backends": [_encode_native(item, authority) for item in witness.backends],
                "required": witness.required,
                "oracle": witness.oracle,
                "reason": witness.reason,
            }
            for witness in request.witnesses
        ],
        "reference_lock": _record_path(request.reference_lock, root) if request.reference_lock else None,
        "attempt_id": request.attempt_id,
        "input_class": request.input_class,
        "execution_boundary": request.execution_boundary,
    }


def request_from_record(record: dict[str, object], *, root: Path) -> RunRequest:
    """Reconstruct the Task4 request record without checking acquired checkout state."""
    if type(record) is not dict or record.get("schema_version") != 1:
        raise ValueError("unsupported request schema version")
    allowed = {
        "schema_version", "source", "oracle", "control", "source_root", "oracle_root", "control_root",
        "modules", "subjects", "backends", "layer", "mode", "python", "extras", "hatch_entries",
        "hatch_environment", "sources", "indexes", "find_links", "constraints", "upgrades", "witnesses",
        "reference_lock", "attempt_id", "input_class", "execution_boundary",
    }
    unknown = record.keys() - allowed
    missing = allowed - record.keys() - {"schema_version"}
    if unknown or missing:
        raise ValueError(f"invalid request fields (unknown={sorted(unknown)}, missing={sorted(missing)})")
    root = root.resolve()

    def path(value: str) -> Path:
        return (root / value).resolve() if not Path(value).is_absolute() else Path(value).resolve()

    def executable(value: str) -> Path:
        executable_path = Path(value).expanduser()
        return executable_path if executable_path.is_absolute() else root / executable_path

    source = _decode_native(record["source"], CapturedAddress, "source")
    oracle = _decode_native(record["oracle"], CapturedAddress, "oracle")
    control = _decode_native(record["control"], CapturedAddress, "control")
    sources = {
        name: SourceInput(
            kind=source_record["kind"], path=path(source_record["path"]),
            repository=source_record.get("repository"), revision=source_record.get("revision"),
            subdirectory=source_record.get("subdirectory"), sha256=source_record.get("sha256"),
        )
        for name, source_record in record["sources"].items()
    }
    witnesses = tuple(
        WitnessRequest(
            witness_id=item["witness_id"], kind=item["kind"], path=item["path"],
            argv=tuple(item["argv"]), subjects=tuple(_decode_native(value, None, "witness subject") for value in item["subjects"]),
            backends=tuple(_decode_native(value, None, "witness backend") for value in item["backends"]),
            required=item["required"], oracle=item["oracle"], reason=item.get("reason"),
        )
        for item in record["witnesses"]
    )
    return RunRequest(
        source=source, oracle=oracle, control=control,
        source_root=path(record["source_root"]), oracle_root=path(record["oracle_root"]),
        control_root=path(record["control_root"]), modules=tuple(record["modules"]),
        subjects=tuple(_decode_native(value, None, "subject") for value in record["subjects"]),
        backends=tuple(_decode_native(value, None, "backend") for value in record["backends"]),
        layer=_decode_native(record["layer"], InformationLayer, "layer"), mode=record["mode"],
        python=executable(record["python"]), extras=tuple(record["extras"]),
        hatch_entries=tuple(record["hatch_entries"]), hatch_environment=record["hatch_environment"],
        sources=sources, indexes=tuple(record["indexes"]),
        find_links=tuple(path(value) for value in record["find_links"]),
        constraints=path(record["constraints"]) if record["constraints"] else None,
        upgrades=tuple(record["upgrades"]), witnesses=witnesses,
        reference_lock=path(record["reference_lock"]) if record["reference_lock"] else None,
        attempt_id=record["attempt_id"], input_class=record["input_class"],
        execution_boundary=record["execution_boundary"],
    )


def _verify_checkout(root: Path, address: CapturedAddress, label: str) -> None:
    if not root.is_dir():
        raise ValueError(f"{label} acquired root is not a directory")
    root = root.resolve()
    captured_path = (root / address.path).resolve()
    if not captured_path.is_relative_to(root):
        raise ValueError(f"{label} captured path escapes its acquired root")
    if address.revision is not None:
        try:
            top = subprocess.run(
                ["git", "-C", str(root), "rev-parse", "--show-toplevel"],
                check=True, capture_output=True, text=True,
            ).stdout.strip()
            revision = subprocess.run(
                ["git", "-C", str(root), "rev-parse", "HEAD"],
                check=True, capture_output=True, text=True,
            ).stdout.strip()
            dirty = subprocess.run(
                ["git", "-C", str(root), "status", "--porcelain", "--untracked-files=all"],
                check=True, capture_output=True, text=True,
            ).stdout
            remote = subprocess.run(
                ["git", "-C", str(root), "remote", "get-url", "origin"],
                check=True, capture_output=True, text=True,
            ).stdout.strip()
        except (OSError, subprocess.CalledProcessError) as error:
            raise ValueError(f"{label} must be an identified git checkout") from error
        if Path(top).resolve() != root or revision != address.revision:
            raise ValueError(f"{label} checkout does not match its captured immutable revision")
        if dirty:
            raise ValueError(f"{label} checkout is dirty or has untracked files")
        if remote != address.repository:
            raise ValueError(f"{label} checkout repository differs from its captured identity")
    elif address.artifact is None or not captured_path.is_file() or captured_path.read_bytes() != address.artifact:
        raise ValueError(f"{label} retained artifact differs from its acquired input")


def load_request(path: Path) -> RunRequest:
    """Load a request record, then verify immutable source and checkout identity."""
    path = path.resolve(strict=True)
    payload = json.loads(path.read_text(encoding="utf-8"))
    if type(payload) is not dict:
        raise ValueError("request must be a JSON object")
    parent = path.parent
    for field in ("source_root", "oracle_root", "control_root"):
        _contained_path(payload[field], parent, field)
    for value in payload["sources"].values():
        _contained_path(value["path"], parent, "source input")
    request = request_from_record(payload, root=parent)
    if not request.python.is_file() or not os.access(request.python, os.X_OK):
        raise ValueError("target interpreter must be an executable file")
    target_metadata(request.python, workspace=parent)
    _verify_checkout(request.source_root, request.source, "source")
    _verify_checkout(request.oracle_root, request.oracle, "oracle")
    _verify_checkout(request.control_root, request.control, "control")
    for name, source in request.sources.items():
        if source.kind == "git":
            _verify_checkout(source.path, CapturedAddress(source.repository, ".", ".", revision=source.revision), f"dependency {name}")
            if source.subdirectory and not (source.path / source.subdirectory).resolve().is_relative_to(source.path.resolve()):
                raise ValueError(f"dependency {name!r} subdirectory escapes its checkout")
            remote = subprocess.run(
                ["git", "-C", str(source.path), "remote", "get-url", "origin"], check=True, capture_output=True, text=True
            ).stdout.strip()
            if remote != source.repository:
                raise ValueError(f"dependency {name!r} checkout repository differs from its authorization")
        elif hashlib.sha256(source.path.read_bytes()).hexdigest() != source.sha256:
            raise ValueError(f"dependency {name!r} acquired artifact hash differs from its authorization")
    return request

def _metadata_for_wheel(path: Path) -> tuple[object, tuple[Requirement, ...], str | None, frozenset[str]]:
    if not path.is_file() or path.suffix != ".whl":
        raise ValueError("root input must be a verified wheel")
    try:
        with zipfile.ZipFile(path) as archive:
            metadata_paths = [name for name in archive.namelist() if name.endswith(".dist-info/METADATA")]
            if len(metadata_paths) != 1:
                raise ValueError("root wheel must contain exactly one METADATA file")
            raw_metadata = archive.read(metadata_paths[0])
    except (OSError, zipfile.BadZipFile, UnicodeDecodeError) as error:
        raise ValueError("root wheel metadata is unreadable") from error
    from packaging.metadata import Metadata

    metadata = Metadata.from_email(raw_metadata)
    requirements = tuple(metadata.requires_dist or ())
    extras = frozenset(canonicalize_name(item) for item in (metadata.provides_extra or ()))
    return metadata, requirements, metadata.requires_python, extras


def _requirement_identity(requirement: Requirement) -> tuple[object, ...]:
    return (
        canonicalize_name(requirement.name), tuple(sorted(canonicalize_name(item) for item in requirement.extras)),
        str(requirement.specifier), requirement.url, str(requirement.marker) if requirement.marker else None,
    )


def _marker_active(
    requirement: Requirement, *, extras: tuple[str | None, ...], environment: dict[str, str] | None = None
) -> bool:
    if requirement.marker is None:
        return True
    env = {**default_environment(), **(environment or {})}
    return any(requirement.marker.evaluate({**env, "extra": extra or ""}) for extra in extras)


def _parse_project(path: Path) -> dict[str, object]:
    try:
        return tomllib.loads((path / "pyproject.toml").read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as error:
        raise ValueError(f"invalid project configuration at {path}") from error
def _check_static_project(project: dict[str, object], metadata: object, requirements: tuple[Requirement, ...]) -> None:
    project_table = project.get("project")
    if not isinstance(project_table, dict):
        raise ValueError("source pyproject.toml has no [project]")
    declared = project_table.get("dynamic", [])
    dynamic = set(declared) if isinstance(declared, list) else set()
    expected_name = canonicalize_name(str(project_table.get("name", "")))
    expected_version = project_table.get("version")
    if expected_name != canonicalize_name(metadata.name):
        raise ValueError("source project name does not match root wheel metadata")
    if expected_version is not None and str(expected_version) != str(metadata.version):
        raise ValueError("source project version does not match root wheel metadata")
    python = project_table.get("requires-python")
    if python is not None and (
        metadata.requires_python is None
        or SpecifierSet(str(python)) != SpecifierSet(str(metadata.requires_python))
    ):
        raise ValueError("source Requires-Python does not match root wheel metadata")
    if "dependencies" not in dynamic and "dependencies" in project_table:
        authored = project_table["dependencies"]
        if not isinstance(authored, list):
            raise ValueError("project dependencies must be an array")
        actual = {_requirement_identity(item) for item in requirements if not item.marker or "extra" not in str(item.marker)}
        expected = {_requirement_identity(Requirement(item)) for item in authored}
        if expected != actual:
            raise ValueError("static project dependencies do not match root wheel metadata")

    if "optional-dependencies" not in dynamic and "optional-dependencies" in project_table:
        optional = project_table["optional-dependencies"]
        if not isinstance(optional, dict):
            raise ValueError("project optional-dependencies must be a table")
        expected_extras = {canonicalize_name(name) for name in optional}
        actual_extras = {canonicalize_name(name) for name in (metadata.provides_extra or ())}
        if expected_extras != actual_extras:
            raise ValueError("static optional-dependency extras do not match root wheel metadata")
        for extra, declarations in optional.items():
            canonical_extra = canonicalize_name(extra)
            if not isinstance(declarations, list):
                raise ValueError(f"optional dependency group {extra!r} must be an array")
            expected: set[tuple[object, ...]] = set()
            for value in declarations:
                requirement = Requirement(value)
                marker = Marker(
                    f"({requirement.marker}) and extra == '{canonical_extra}'"
                    if requirement.marker is not None
                    else f"extra == '{canonical_extra}'"
                )
                expected.add((*_requirement_payload(requirement), str(marker)))
            actual = {
                (*_requirement_payload(requirement), str(requirement.marker))
                for requirement in requirements
                if requirement.marker is not None
                and re.search(
                    rf"\bextra\s*==\s*(['\"]){re.escape(canonical_extra)}\1",
                    str(requirement.marker),
                )
            }
            if expected != actual:
                raise ValueError(f"static optional dependencies for {extra!r} do not match root wheel metadata")

def _requirement_payload(requirement: Requirement) -> tuple[object, ...]:
    return (
        canonicalize_name(requirement.name),
        tuple(sorted(canonicalize_name(item) for item in requirement.extras)),
        str(requirement.specifier),
        requirement.url,
    )


def _hatch_dependencies(project: dict[str, object], environment: str, selected: tuple[str, ...]) -> tuple[str, ...]:
    envs: object = project.get("envs")
    if not isinstance(envs, dict):
        tool = project.get("tool", {})
        hatch = tool.get("hatch", {}) if isinstance(tool, dict) else {}
        envs = hatch.get("envs", {}) if isinstance(hatch, dict) else {}
    env = envs.get(environment, {}) if isinstance(envs, dict) else {}
    if not isinstance(env, dict):
        raise ValueError(f"Hatch environment {environment!r} is not defined")
    configured = env.get("dependencies", [])
    if not isinstance(configured, list) or any(not isinstance(item, str) for item in configured):
        raise ValueError("selected Hatch dependencies must be an array of requirement strings")
    by_name: dict[str, str] = {}
    for original in configured:
        requirement = Requirement(original)
        name = canonicalize_name(requirement.name)
        if name in by_name and by_name[name] != original:
            raise ValueError(f"conflicting Hatch requirements for {name!r}")
        by_name[name] = original
    missing = set(selected) - set(by_name)
    if missing:
        raise ValueError(f"selected Hatch dependency entries do not exist: {', '.join(sorted(missing))}")
    return tuple(by_name[name] for name in selected)


def _hatch_configuration(oracle_root: Path, project: dict[str, object]) -> dict[str, object]:
    path = oracle_root / "hatch.toml"
    if not path.is_file():
        return project
    try:
        value = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as error:
        raise ValueError(f"invalid Hatch configuration at {path}") from error
    return value


def direct_source_matches(source: SourceInput, url: str) -> bool:
    """Return whether a direct requirement locator names this authorized source."""
    parsed = urllib.parse.urlsplit(url)
    if parsed.username is not None or parsed.password is not None:
        return False
    if parsed.scheme == "file":
        if parsed.netloc not in {"", "localhost"} or parsed.query:
            return False
        if source.kind == "git":
            fragment = urllib.parse.parse_qs(parsed.fragment, keep_blank_values=True)
            if set(fragment) - {"rev", "subdirectory"}:
                return False
            revision = fragment.get("rev", [None])[0]
            subdirectory = fragment.get("subdirectory", [None])[0]
            if revision is not None and revision != source.revision:
                return False
            if subdirectory is not None and subdirectory != source.subdirectory:
                return False
        elif parsed.fragment:
            return False
        path = Path(urllib.request.url2pathname(parsed.path)).resolve()
        return path == source.path.resolve()
    if source.kind == "wheel":
        return False
    if source.kind == "archive":
        return url in {source.path.as_uri(), str(source.path.resolve())}
    scheme = parsed.scheme.removeprefix("git+")
    repository = urllib.parse.urlunsplit((scheme, parsed.netloc, parsed.path, parsed.query, ""))
    fragment = urllib.parse.parse_qs(parsed.fragment)
    revision = parsed.path.rsplit("@", 1)[1] if "@" in parsed.path else None
    expected_revision = fragment.get("rev", [revision])[0]
    expected_subdir = fragment.get("subdirectory", [None])[0]
    return repository == source.repository and expected_revision == source.revision and expected_subdir == source.subdirectory


def canonical_requirements(requirements: tuple[str, ...]) -> tuple[str, ...]:
    """Deduplicate semantically identical roots while rejecting source ambiguity."""
    result: list[str] = []
    seen: set[tuple[object, ...]] = set()
    direct_sources: dict[str, str] = {}
    for text in requirements:
        requirement = Requirement(text)
        name = canonicalize_name(requirement.name)
        if requirement.url is not None:
            previous = direct_sources.setdefault(name, requirement.url)
            if previous != requirement.url:
                raise ValueError(f"conflicting source selections for canonical distribution {name!r}")
        identity = _requirement_identity(requirement)
        if identity not in seen:
            seen.add(identity)
            result.append(text)
    return tuple(result)


def derive_requirements(
    request: RunRequest,
    source_root: Path,
    oracle_root: Path,
    *,
    root_wheel: Path,
    authorized_sources: Mapping[str, SourceInput] | None = None,
    rewrite_sources: bool = True,
) -> tuple[str, ...]:
    """Derive resolver inputs from captured configuration and verified wheel metadata."""
    project = _parse_project(source_root)
    oracle = _hatch_configuration(oracle_root, _parse_project(oracle_root))
    metadata, root_requirements, requires_python, metadata_extras = _metadata_for_wheel(root_wheel)
    _check_static_project(project, metadata, root_requirements)
    target = target_metadata(request.python, workspace=source_root.parent)
    marker_environment = {
        **default_environment(),
        **{
            key: str(target[key])
            for key in (
                "implementation_name", "implementation_version", "os_name", "platform_machine",
                "platform_python_implementation", "platform_release", "platform_system",
                "platform_version", "python_full_version", "python_version", "sys_platform",
            )
        },
    }
    if requires_python and not SpecifierSet(requires_python).contains(
        Version(str(target["python_full_version"])), prereleases=True
    ):
        raise ValueError("root wheel Requires-Python excludes the selected target")
    root_name = canonicalize_name(metadata.name)
    root_version = Version(str(metadata.version))
    project_table = project["project"]
    dynamic_fields = set(project_table.get("dynamic", ()))
    optional = project_table.get("optional-dependencies", {})
    if not isinstance(optional, dict):
        raise ValueError("project optional-dependencies must be a table")
    optional_by_name = (
        {canonicalize_name(name): name for name in optional}
        if "optional-dependencies" not in dynamic_fields
        else {name: name for name in metadata_extras}
    )
    selected = [canonicalize_name(extra) for extra in request.extras]
    hatch = _hatch_dependencies(oracle, request.hatch_environment, request.hatch_entries)
    roots: list[str] = []
    pending = list(selected)
    for text in hatch:
        expanded = text.replace("{root:uri}", oracle_root.resolve().as_uri()).replace(
            "{root}", str(oracle_root.resolve())
        )
        requirement = Requirement(expanded)
        if not _marker_active(requirement, extras=(None,), environment=marker_environment):
            continue
        if canonicalize_name(requirement.name) == root_name:
            if not requirement.specifier.contains(root_version, prereleases=True):
                raise ValueError("Hatch self-reference excludes this captured root wheel")
            pending.extend(requirement.extras)
        else:
            roots.append(expanded)
    result: list[str] = []
    seen: set[tuple[object, ...]] = set()
    active_extras = set(selected)
    visited: set[str] = set()
    runtime_sources = {canonicalize_name(name): source for name, source in request.sources.items()}
    source_oracles = {
        canonicalize_name(name): source for name, source in (authorized_sources or request.sources).items()
    }

    def activate_extra(name: str) -> None:
        canonical = canonicalize_name(name)
        if canonical not in optional_by_name or canonical not in metadata_extras:
            raise ValueError(f"unknown or unbuilt project extra {name!r}")
        if canonical not in active_extras:
            active_extras.add(canonical)
            pending.append(canonical)

    def retain(text: str, *, hatch_authored: bool = False) -> None:
        requirement = Requirement(text)
        # Selection already evaluated the root's extras and target markers.
        # They are not extra selectors on this standalone resolver root.
        requirement.marker = None
        text = str(requirement)
        name = canonicalize_name(requirement.name)
        source = runtime_sources.get(name)
        if requirement.url is not None:
            original_source = source_oracles.get(name)
            if (
                not hatch_authored
                or original_source is None
                or not direct_source_matches(original_source, requirement.url)
            ):
                raise ValueError(f"direct source for {name!r} is not authorized")
            if source is None:
                raise ValueError(f"prepared wheel for direct source {name!r} is missing")
            if rewrite_sources and source is not None:
                if source.kind != "wheel" or source.path.suffix != ".whl" or not source.path.is_file():
                    raise ValueError("raw VCS, directory and archive inputs must be prepared as verified wheels first")
                digest = hashlib.sha256(source.path.read_bytes()).hexdigest()
                if digest != source.sha256:
                    raise ValueError(f"prepared wheel for {name!r} differs from its authorized sha256")
                extras = f"[{','.join(sorted(requirement.extras))}]" if requirement.extras else ""
                marker = f"; {requirement.marker}" if requirement.marker else ""
                text = f"{requirement.name}{extras} @ {source.path.as_uri()}{marker}"
            requirement = Requirement(text)
        identity = _requirement_identity(requirement)
        if identity not in seen:
            seen.add(identity)
            result.append(text)

    for extra in selected:
        if extra not in optional_by_name or extra not in metadata_extras:
            raise ValueError(f"unknown or unbuilt project extra {extra!r}")
    for requirement in root_requirements:
        if canonicalize_name(requirement.name) == root_name and not requirement.marker:
            raise ValueError("root wheel has an unconditional self-dependency")
        if _marker_active(requirement, extras=(None,), environment=marker_environment):
            retain(str(requirement))
    while pending:
        extra = canonicalize_name(pending.pop())
        if extra in visited:
            continue
        if extra not in optional_by_name or extra not in metadata_extras:
            raise ValueError(f"unknown or unbuilt project extra {extra!r}")
        visited.add(extra)
        authored = optional.get(optional_by_name[extra], [])
        if not isinstance(authored, list):
            raise ValueError(f"optional dependency group {extra!r} must be an array")
        for text in authored:
            requirement = Requirement(text)
            if not _marker_active(requirement, extras=(extra,), environment=marker_environment):
                continue
            if canonicalize_name(requirement.name) == root_name:
                if not requirement.specifier.contains(root_version, prereleases=True):
                    raise ValueError("self-extra version constraints exclude this captured root wheel")
                for child in requirement.extras:
                    activate_extra(child)
            else:
                retain(text)
        for requirement in root_requirements:
            if requirement.marker and _marker_active(
                requirement, extras=(extra,), environment=marker_environment
            ):
                if canonicalize_name(requirement.name) == root_name:
                    if not requirement.specifier.contains(root_version, prereleases=True):
                        raise ValueError("wheel self-extra version constraints exclude this captured root wheel")
                    for child in requirement.extras:
                        activate_extra(child)
                else:
                    retain(str(requirement))
    for text in roots:
        retain(text, hatch_authored=True)
    return canonical_requirements(tuple(result))
def request_fingerprint(request: RunRequest, *, requires_python: str, target_tags: tuple[str, ...]) -> str:
    """Hash all resolution-affecting request inputs, including local policy bytes."""
    def content_digest(path: Path) -> str | None:
        if path.is_file():
            return hashlib.sha256(path.read_bytes()).hexdigest()
        if not path.is_dir():
            return None
        digest = hashlib.sha256()
        for child in sorted(item for item in path.rglob("*") if item.is_file()):
            digest.update(child.relative_to(path).as_posix().encode("utf-8"))
            digest.update(hashlib.sha256(child.read_bytes()).digest())
        return digest.hexdigest()

    constraints = content_digest(request.constraints) if request.constraints is not None else None
    reference_lock = content_digest(request.reference_lock) if request.reference_lock is not None else None
    canonical = {
        "source": _address_value(request.source), "oracle": _address_value(request.oracle),
        "control": _address_value(request.control), "python": str(request.python),
        "mode": request.mode, "extras": sorted(request.extras), "hatch_entries": sorted(request.hatch_entries),
        "hatch_environment": request.hatch_environment,
        "sources": {name: _source_value(value) for name, value in sorted(request.sources.items())},
        "indexes": request.indexes,
        "find_links": [
            {"path": str(path.resolve()), "content_sha256": content_digest(path)}
            for path in request.find_links
        ],
        "constraints_sha256": constraints, "reference_lock_sha256": reference_lock,
        "upgrades": sorted(request.upgrades), "requires_python": requires_python,
        "target_tags": sorted(target_tags),
    }
    data = json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def _address_value(address: CapturedAddress) -> dict[str, object]:
    return {
        "repository": address.repository, "path": address.path, "entry": address.entry,
        "revision": address.revision, "artifact_sha256": hashlib.sha256(address.artifact).hexdigest() if address.artifact is not None else None,
    }


def _source_value(source: SourceInput) -> dict[str, object]:
    return {
        "kind": source.kind, "path": str(source.path.resolve()), "repository": source.repository,
        "revision": source.revision, "subdirectory": source.subdirectory, "sha256": source.sha256,
    }
