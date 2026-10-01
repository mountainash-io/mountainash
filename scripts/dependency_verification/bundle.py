"""Canonical run evidence, confined retained files, and qualified comparisons."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

from mountainash.core.capabilities.capture import Environment
from mountainash.core.capabilities.capture_codec import decode_capture, encode_capture
from mountainash.core.capabilities.observations import ObservationCapture

from scripts.dependency_verification.requests import RunRequest


def _canonical(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def retained_path(root: Path, relative: str) -> Path:
    """Resolve only a relative, confined retained path, including symlink checks."""
    path = Path(relative)
    if path.is_absolute() or ".." in path.parts or not path.parts:
        raise ValueError(f"invalid retained path: {relative!r}")
    result = (root / path).resolve()
    if not result.is_relative_to(root.resolve()):
        raise ValueError(f"retained path escapes bundle: {relative!r}")
    return result


def environment_identity(
    environment: Environment,
    *,
    artifacts: tuple[tuple[str, str, str], ...],
    build_identities: tuple[str, ...] = (),
) -> str:
    """Identify observed coordinates and actual bytes, never acquisition paths."""
    coordinates = sorted({(item.kind, item.name, item.version) for item in environment.coordinates})
    return hashlib.sha256(_canonical({
        "coordinates": coordinates,
        "artifacts": sorted(artifacts),
        "build_identities": sorted(build_identities),
    })).hexdigest()


@dataclass(frozen=True)
class RunReceipt:
    request: RunRequest
    environment: Environment | None
    observations: ObservationCapture
    artifacts: tuple[tuple[str, str, str], ...]
    build_identities: tuple[str, ...]
    stages: tuple[dict, ...]
    breadth: dict
    import_origins: tuple[tuple[str, str | None], ...]
    process_exits: tuple[dict, ...]
    exit_status: int | None
    complete: bool
    manifest: dict[str, str]
    installation: str | None
    limitations: tuple[str, ...]
    root: Path

    @property
    def environment_id(self) -> str | None:
        if self.environment is None:
            return None
        return environment_identity(
            self.environment, artifacts=self.artifacts, build_identities=self.build_identities
        )

    @property
    def run_id(self) -> str | None:
        if self.environment is None:
            return None
        request = self.request
        witnesses = tuple(
            (item.witness_id, item.kind, item.path, item.argv, item.subjects,
             item.backends, item.required, item.oracle, item.reason)
            for item in request.witnesses
        )
        inputs = (
            request.source, request.oracle, request.control, request.mode,
            request.modules, request.subjects, request.backends, request.layer,
            tuple(sorted(request.extras)), tuple(sorted(request.hatch_entries)),
            request.hatch_environment, witnesses, request.attempt_id, self.environment_id,
        )
        return hashlib.sha256(encode_capture(inputs, authority=request.control)).hexdigest()


def _validate_manifest(root: Path, manifest: dict[str, str]) -> None:
    if type(manifest) is not dict:
        raise ValueError("run manifest must be a mapping")
    for relative, expected in manifest.items():
        if relative in {"run.json", "run.json.sha256"}:
            raise ValueError("run manifest cannot hash its own envelope")
        path = retained_path(root, relative)
        if not path.is_file() or file_digest(path) != expected:
            raise ValueError(f"missing or changed retained artifact: {relative}")


def write_run(receipt: RunReceipt, output: Path) -> Path:
    """Write one atomic canonical envelope and an external digest."""
    from scripts.dependency_verification.requests import request_to_record

    output = output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    _validate_manifest(output, receipt.manifest)
    native = (receipt.environment, receipt.observations)
    record = {
        "schema_version": 1,
        "request": request_to_record(receipt.request, root=output),
        "native": json.loads(encode_capture(native, authority=receipt.request.control)),
        "attempt_id": receipt.request.attempt_id,
        "run_id": receipt.run_id,
        "environment_id": receipt.environment_id,
        "artifacts": receipt.artifacts,
        "build_identities": receipt.build_identities,
        "stages": receipt.stages,
        "breadth": receipt.breadth,
        "import_origins": receipt.import_origins,
        "process_exits": receipt.process_exits,
        "exit_status": receipt.exit_status,
        "complete": receipt.complete,
        "manifest": receipt.manifest,
        "installation": receipt.installation,
        "limitations": receipt.limitations,
    }
    data = _canonical(record) + b"\n"
    for name, content in (
        ("run.json", data),
        ("run.json.sha256", (hashlib.sha256(data).hexdigest() + "\n").encode("ascii")),
    ):
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(dir=output, prefix=f".{name}-", delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, output / name)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
    return output / "run.json"


def load_run(path: Path, *, exception_types: tuple[type[Exception], ...] = ()) -> RunReceipt:
    """Validate retained bytes before decoding native evidence."""
    from scripts.dependency_verification.requests import request_from_record

    path = path / "run.json" if path.is_dir() else path
    root = path.parent.resolve()
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != path.with_name("run.json.sha256").read_text().strip():
        raise ValueError("run envelope digest mismatch")
    record = json.loads(data)
    if type(record) is not dict or record.get("schema_version") != 1:
        raise ValueError("unsupported run schema version")
    _validate_manifest(root, record["manifest"])
    decoded = decode_capture(_canonical(record["native"]), exception_types=exception_types)
    if type(decoded.value) is not tuple or len(decoded.value) != 2:
        raise ValueError("invalid native run payload")
    environment, observations = decoded.value
    if environment is not None and type(environment) is not Environment:
        raise ValueError("run environment must be a native Environment")
    if type(observations) is not ObservationCapture:
        raise ValueError("run observations must be a native ObservationCapture")
    request = request_from_record(record["request"], root=root)
    if decoded.authority != request.control:
        raise ValueError("run payload authority differs from captured control")
    receipt = RunReceipt(
        request=request, environment=environment, observations=observations,
        artifacts=tuple(tuple(item) for item in record["artifacts"]),
        build_identities=tuple(record["build_identities"]),
        stages=tuple(record["stages"]), breadth=record["breadth"],
        import_origins=tuple(tuple(item) for item in record["import_origins"]),
        process_exits=tuple(record["process_exits"]), exit_status=record["exit_status"],
        complete=record["complete"], manifest=record["manifest"],
        installation=record["installation"], limitations=tuple(record["limitations"]), root=root,
    )
    if (
        record["attempt_id"] != request.attempt_id
        or record["environment_id"] != receipt.environment_id
        or record["run_id"] != receipt.run_id
    ):
        raise ValueError("run identity does not match captured inputs")
    if receipt.installation is not None:
        retained_path(root, receipt.installation)
        if receipt.installation not in receipt.manifest:
            raise ValueError("installation manifest is not retained")
    return receipt


def compare_runs(left: RunReceipt, right: RunReceipt) -> dict:
    """Describe an environment transition; differences do not establish causation."""
    def coordinates(receipt: RunReceipt) -> dict:
        if receipt.environment is None:
            return {}
        return {(item.kind, item.name): item.version for item in receipt.environment.coordinates}

    before, after = coordinates(left), coordinates(right)
    changes = [
        {"kind": key[0], "name": key[1], "before": before.get(key), "after": after.get(key),
         "present_before": key in before, "present_after": key in after}
        for key in sorted(before.keys() | after.keys())
        if key not in before or key not in after or before[key] != after[key]
    ]
    old_artifacts = {item[0]: item[1:] for item in left.artifacts}
    new_artifacts = {item[0]: item[1:] for item in right.artifacts}
    return {
        "interpretation": "environment transition, not attribution of causation",
        "left_environment": left.environment_id,
        "right_environment": right.environment_id,
        "coordinates": changes,
        "artifacts": [
            {"name": name, "before": old_artifacts.get(name), "after": new_artifacts.get(name)}
            for name in sorted(old_artifacts.keys() | new_artifacts.keys())
            if old_artifacts.get(name) != new_artifacts.get(name)
        ],
        "build_identities_changed": sorted(left.build_identities) != sorted(right.build_identities),
        "source_changed": left.request.source != right.request.source,
        "oracle_changed": left.request.oracle != right.request.oracle,
        "control_changed": left.request.control != right.request.control,
        "breadth_changed": left.breadth != right.breadth,
        "exit_statuses": [left.exit_status, right.exit_status],
        "complete": [left.complete, right.complete],
    }
