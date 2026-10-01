"""Replay retained verification inputs without resolving or repairing them."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tomllib
import uuid
from dataclasses import dataclass, replace
from pathlib import Path

from mountainash.core.capabilities.capture import CapturedAddress, CapturedAssertion, Environment
from mountainash.core.capabilities.capture_codec import encode_capture
from mountainash.core.capabilities.observations import (
    DeclarationAssessment,
    ObservationCapture,
    assess_observation,
)
from packaging.utils import canonicalize_name

from scripts.dependency_verification.bundle import RunReceipt, environment_identity, load_run, retained_path


@dataclass(frozen=True)
class ReplayReceipt:
    """One installation reconstruction or an explicit explanation of why it was unavailable."""

    status: str
    original_run_id: str | None
    original_environment_id: str | None
    environment_id: str | None
    environment: Environment | None
    artifacts: tuple[tuple[str, str, str], ...]
    rerun: bool
    rebuilt: bool
    identical: bool | None
    run: RunReceipt | None
    reason: str | None
    differences: tuple[str, ...]
    output: Path


def reassess(
    bundle: Path,
    declaration: CapturedAssertion,
    *,
    assessed_by: CapturedAddress,
    output: Path,
    exception_types: tuple[type[Exception], ...] = (),
) -> ObservationCapture:
    """Decode a retained run, append new native assessments, and persist a separate artifact."""
    original = load_run(bundle, exception_types=exception_types)
    observations = original.observations
    reassessments: list[DeclarationAssessment] = []
    for observation in observations.observations:
        try:
            reassessments.append(
                assess_observation(
                    observation, declaration, assessed_by=assessed_by, kind="reassessment"
                )
            )
        except ValueError as error:
            if str(error) != "declaration is unrelated to the observed subject, layer, or backend":
                raise
    if not reassessments:
        raise ValueError("declaration is unrelated to all retained observations")
    updated = ObservationCapture(observations.observations, observations.assessments + tuple(reassessments))
    output = output.resolve()
    if output.is_relative_to(original.root):
        raise ValueError("reassessment artifact must be outside the retained bundle")
    if output.exists():
        raise FileExistsError(f"refusing to replace reassessment artifact: {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(f".{output.name}.tmp")
    temporary.write_bytes(encode_capture(updated, authority=assessed_by))
    temporary.replace(output)
    return updated


def _unavailable(
    output: Path,
    reason: str,
    *,
    run: RunReceipt | None = None,
    rebuilt: bool = False,
) -> ReplayReceipt:
    return ReplayReceipt(
        status="unavailable",
        original_run_id=run.run_id if run else None,
        original_environment_id=run.environment_id if run else None,
        environment_id=None,
        environment=None,
        artifacts=(),
        rerun=False,
        rebuilt=rebuilt,
        identical=None,
        run=None,
        reason=reason,
        differences=(),
        output=output,
    )


def _artifact_set(frozen: object) -> tuple[tuple[str, str, str], ...]:
    items = [frozen.root_wheel, *frozen.selected_wheels.values()]
    return tuple(sorted((item.name, item.version, item.sha256) for item in items))


def _identity(environment: Environment | None, artifacts: tuple[tuple[str, str, str], ...], build_ids: tuple[str, ...]) -> str | None:
    if type(environment) is not Environment:
        return None
    return environment_identity(environment, artifacts=artifacts, build_identities=build_ids)


def _target_python(base_python: Path, workspace: Path) -> Path:
    base_python = base_python.resolve(strict=True)
    if not base_python.is_file():
        raise FileNotFoundError(base_python)
    target = workspace / "environment"
    workspace.mkdir(parents=True, exist_ok=True)
    environment = workspace / ".venv-command"
    environment.mkdir(exist_ok=True)
    env = {
        "PATH": os.defpath,
        "HOME": str(environment / "home"),
        "TMPDIR": str(environment / "tmp"),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    Path(env["HOME"]).mkdir(exist_ok=True)
    Path(env["TMPDIR"]).mkdir(exist_ok=True)
    subprocess.run(
        (str(base_python), "-m", "venv", "--without-pip", str(target)),
        cwd=workspace,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    return target / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def _rebuild_installation(frozen: object, workspace: Path, python: Path) -> object:
    """Rebuild retained source projects, then bind and reload a derived installation capsule."""
    from scripts.dependency_verification.sources import (
        FrozenInstallation,
        _target_info,
        _validate_closure,
        load_installation,
        rebuild_wheel,
        write_installation,
    )

    if type(frozen) is not FrozenInstallation:
        raise TypeError("rebuilding requires a validated FrozenInstallation")
    if not frozen.build_provenance:
        raise ValueError("retained source/build closure is unavailable for rebuilding")

    workspace.mkdir(parents=True, exist_ok=False)
    from scripts.dependency_verification.runner import _retain_installation

    capsule = workspace / "derived-capsule"
    copied = _retain_installation(frozen, capsule)
    rebuild_root = capsule / "rebuilt-wheels"
    rebuild_root.mkdir()
    expected = {canonicalize_name(copied.root_wheel.name): copied.root_wheel}
    expected.update({canonicalize_name(item.name): item for item in copied.selected_wheels.values()})
    rebuilt: dict[str, object] = {}
    for index, build in enumerate(copied.build_provenance):
        artifact = rebuild_wheel(build, output=rebuild_root / str(index), python=python)
        name = canonicalize_name(artifact.name)
        original_artifact = expected.get(name)
        if original_artifact is None or artifact.version != original_artifact.version:
            raise ValueError(f"rebuilt wheel identity differs from retained package {name!r}")
        destination = rebuild_root / artifact.path.name
        if artifact.path.resolve() != destination.resolve():
            shutil.copyfile(artifact.path, destination)
        rebuilt[name] = replace(artifact, path=destination.resolve())
    if not rebuilt:
        raise ValueError("retained source/build closure contains no rebuildable wheels")

    import tomli_w

    document = tomllib.loads(copied.effective_lock.read_text(encoding="utf-8"))
    packages = document.get("packages")
    if not isinstance(packages, list):
        raise ValueError("retained effective lock has no package records")
    found: set[str] = set()
    lock = capsule / "pylock.rebuilt.toml"
    for record in packages:
        name = canonicalize_name(str(record.get("name", "")))
        artifact = rebuilt.get(name)
        if artifact is None:
            continue
        relative = os.path.relpath(artifact.path, lock.parent).replace(os.sep, "/")
        record["wheels"] = [{
            "path": relative,
            "hashes": {"sha256": artifact.sha256},
        }]
        found.add(name)
    missing = set(rebuilt) - found
    if missing:
        raise ValueError("retained effective lock does not contain rebuilt packages: " + ", ".join(sorted(missing)))
    lock.write_text(tomli_w.dumps(document), encoding="utf-8")

    root_wheel = rebuilt.get(canonicalize_name(copied.root_wheel.name), copied.root_wheel)
    selected = dict(copied.selected_wheels)
    for key, item in tuple(selected.items()):
        if canonicalize_name(item.name) in rebuilt:
            selected[key] = rebuilt[canonicalize_name(item.name)]
    installation_record = json.loads(copied.manifest_path.read_text(encoding="utf-8"))
    closure = _validate_closure(
        root_wheel.path,
        selected,
        target=_target_info(python, workspace),
        root_extras=tuple(installation_record["root_extras"]),
        runtime_requirements=tuple(installation_record["runtime_requirements"]),
        direct_sources={},
    )
    derived = replace(
        copied,
        effective_lock=lock,
        effective_lock_sha256=hashlib.sha256(lock.read_bytes()).hexdigest(),
        root_wheel=root_wheel,
        selected_wheels=selected,
        metadata_closure=closure,
    )
    manifest = write_installation(derived, capsule / frozen.manifest_path.name)
    return load_installation(manifest, python=python)


def _input_differences(original: RunReceipt, *, rerun: bool) -> tuple[str, ...]:
    request = original.request
    differences: list[str] = []
    if rerun:
        differences.append("rerun is a new witness attempt; it does not repeat or overwrite original results")
    for label, address in (
        ("source", request.source), ("oracle", request.oracle), ("control", request.control),
    ):
        content = address.revision or hashlib.sha256(address.artifact or b"").hexdigest()
        differences.append(f"{label} retained input: {address.repository}@{content}:{address.path}#{address.entry}")
    witness_filters = tuple(
        (item.witness_id, item.kind, item.path, item.argv, item.required)
        for item in request.witnesses
    )
    differences.append(
        "retained filters: "
        f"modules={request.modules!r}; subjects={request.subjects!r}; backends={request.backends!r}; "
        f"layer={request.layer.value}; extras={request.extras!r}; hatch_entries={request.hatch_entries!r}; "
        f"witnesses={witness_filters!r}"
    )


def _address_record(address: CapturedAddress) -> dict[str, str | None]:
    return {
        "repository": address.repository,
        "revision": address.revision,
        "path": address.path,
        "entry": address.entry,
        "artifact_sha256": (
            hashlib.sha256(address.artifact).hexdigest()
            if address.artifact is not None else None
        ),
    }


def _persist_replay_receipt(
    receipt: ReplayReceipt,
    original: RunReceipt,
    *,
    build_identities: tuple[str, ...],
) -> None:
    environment_capture = (
        "environment.capture.json" if environment is not None else None
    )
    if environment is not None:
        (receipt.output / environment_capture).write_bytes(
            encode_capture(environment, authority=original.request.control)
        )
    record = {
        "schema_version": 1,
        "status": receipt.status,
        "original_run_id": receipt.original_run_id,
        "original_environment_id": receipt.original_environment_id,
        "environment_id": receipt.environment_id,
        "environment_capture": environment_capture,
        "observed_authority": {
            "source": _address_record(original.request.source),
            "oracle": _address_record(original.request.oracle),
            "control": _address_record(original.request.control),
        },
        "artifacts": [list(item) for item in receipt.artifacts],
        "artifact_qualification": (
            "rebuilt from retained source/build closure" if receipt.rebuilt
            else "reconstructed from retained verified wheel artifacts"
        ),
        "build_qualification": (
            "rebuilt from retained source/build provenance" if receipt.rebuilt
            else "retained build identities" if build_identities
            else "no retained build identities"
        ),
        "rebuilt": receipt.rebuilt,
        "identical": receipt.identical,
        "differences": list(receipt.differences),
        "rerun": receipt.rerun,
        "rerun_run": "rerun/run.json" if receipt.run is not None else None,
    }
    path = receipt.output / "replay.json"
    path.write_text(json.dumps(record, sort_keys=True, indent=2) + "\n", encoding="utf-8")


def replay(
    bundle: Path,
    output: Path,
    *,
    python: Path,
    rerun: bool = False,
    rebuild: bool = False,
) -> ReplayReceipt:
    """Reconstruct only from validated retained inputs; never resolve or download replacements."""
    from scripts.dependency_verification.sources import load_installation
    from scripts.dependency_verification.toolchain import sync_lock

    bundle = bundle.resolve()
    bundle_root = bundle if bundle.is_dir() else bundle.parent
    output = output.resolve()
    if output == bundle_root or output.is_relative_to(bundle_root):
        return _unavailable(output, "replay output must not modify the retained bundle")
    if output.exists():
        return _unavailable(output, f"replay output already exists: {output}")
    try:
        original = load_run(bundle)
    except Exception as error:
        return _unavailable(output, str(error))
    from scripts.dependency_verification.sources import validate_execution_boundary

    try:
        validate_execution_boundary(original.request)
    except Exception as error:
        return _unavailable(output, str(error), run=original)
    if original.installation is None:
        return _unavailable(output, "bundle has no retained installation manifest", run=original)
    try:
        manifest_path = retained_path(original.root, original.installation)
        frozen = load_installation(manifest_path, python=Path(python))
    except Exception as error:
        return _unavailable(output, f"retained installation unavailable: {error}", run=original)

    try:
        output.mkdir(parents=True, exist_ok=False)
        workspace = output / "reconstruction"
        if rebuild:
            prepared = _rebuild_installation(frozen, workspace, Path(python))

        else:
            prepared = frozen
        if rerun:
            from scripts.dependency_verification.runner import run

            request = replace(
                original.request,
                python=Path(python),
                source_root=prepared.source_root,
                oracle_root=prepared.oracle_root,
                control_root=prepared.control_root,
                attempt_id=f"{original.request.attempt_id}-replay-{uuid.uuid4().hex}",
            )
            replayed_run = run(request, prepared.original_lock, output / "rerun", prepared=prepared)
            environment = replayed_run.environment
            actual_artifacts = replayed_run.artifacts
            build_ids = replayed_run.build_identities
        else:
            target_python = _target_python(Path(python), workspace)
            sync_lock(prepared.effective_lock, python=target_python, workspace=workspace)
            from scripts.dependency_verification.worker import observe_environment

            request = replace(
                original.request,
                python=target_python,
                source_root=prepared.source_root,
                oracle_root=prepared.oracle_root,
                control_root=prepared.control_root,
            )
            environment = observe_environment(request, python=target_python, output=workspace / "observation")
            actual_artifacts = _artifact_set(prepared)
            build_ids = original.build_identities
            replayed_run = None
    except Exception as error:
        return _unavailable(output, str(error), run=original, rebuilt=rebuild)

    identity = _identity(environment, tuple(actual_artifacts), tuple(build_ids))
    identical = identity is not None and identity == original.environment_id
    status = (
        ("rebuilt_identical" if identical else "rebuilt_nonidentical")
        if rebuild else ("reconstructed" if identical else "reconstructed_nonidentical")
    )
    receipt = ReplayReceipt(
        status=status,
        original_run_id=original.run_id,
        original_environment_id=original.environment_id,
        environment_id=identity,
        environment=environment,
        artifacts=tuple(actual_artifacts),
        rerun=rerun,
        rebuilt=rebuild,
        identical=identical,
        run=replayed_run,
        reason=None,
        differences=_input_differences(original, rerun=rerun),
        output=output,
    )
    _persist_replay_receipt(receipt, original, build_identities=tuple(build_ids))
    return receipt
