"""Frozen installation execution and durable attempt finalization."""

from __future__ import annotations

import json
import hashlib
import os
import shutil
import tempfile
from dataclasses import asdict, replace
from pathlib import Path
from typing import TYPE_CHECKING

from packaging.utils import canonicalize_name

from mountainash.core.capabilities.observations import ObservationCapture

from scripts.dependency_verification.bundle import RunReceipt, file_digest, retained_path, write_run
from scripts.dependency_verification.requests import RunRequest
from scripts.dependency_verification.toolchain import _run_process, sync_lock

if TYPE_CHECKING:
    from scripts.dependency_verification.sources import FrozenInstallation


def failed_run(request: RunRequest, output: Path, error: BaseException) -> RunReceipt:
    """Retain setup failure without inventing an observed environment."""
    output = output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    if (output / "run.json").exists():
        raise FileExistsError(f"refusing to overwrite existing run: {output}")
    detail = {
        "attempt_id": request.attempt_id,
        "stage": "setup",
        "type": type(error).__name__,
        "error": str(error),
        "returncode": getattr(error, "returncode", None),
    }
    failure = output / "failure.json"
    failure.write_text(json.dumps(detail, sort_keys=True) + "\n", encoding="utf-8")
    manifest = {"failure.json": file_digest(failure)}
    log_directory = getattr(error, "log_directory", None)
    if log_directory is not None:
        destination = output / "failure-logs"
        destination.mkdir(exist_ok=True)
        for name in ("command.json", "stdout.txt", "stderr.txt"):
            source = retained_path(log_directory, name)
            if source.is_file():
                target = destination / name
                shutil.copyfile(source, target)
                manifest[target.relative_to(output).as_posix()] = file_digest(target)
    receipt = RunReceipt(
        request=request, environment=None, observations=ObservationCapture((), ()),
        artifacts=(), build_identities=(),
        stages=({"stage": "setup", "status": "failed", "detail": detail},),
        breadth={}, import_origins=(), process_exits=({"returncode": detail["returncode"]},),
        exit_status=detail["returncode"], complete=False, manifest=manifest,
        installation=None, limitations=("Setup failed before witness execution.",), root=output,
    )
    write_run(receipt, output)
    return receipt


def _retain_installation(prepared: FrozenInstallation, destination: Path) -> FrozenInstallation:
    from scripts.dependency_verification.sources import load_installation

    prepared = load_installation(prepared.manifest_path)
    record = json.loads(prepared.manifest_path.read_text())
    root = prepared.manifest_path.parent
    destination.mkdir(parents=True)
    for relative in record["files"]:
        retained_path(root, relative)
        source = root / relative
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        if source.is_symlink():
            target.symlink_to(os.readlink(source))
        else:
            shutil.copyfile(source, target)
    manifest = destination / "installation.json"
    shutil.copyfile(prepared.manifest_path, manifest)
    return load_installation(manifest)


def _export_oracle(request: RunRequest, source: Path, destination: Path) -> None:
    destination.mkdir(parents=True)
    names = {"tests", "scripts", "pytest.ini", "pyproject.toml", "conftest.py"}
    names.update(Path(item.path.split("::", 1)[0]).parts[0] for item in request.witnesses)
    names.discard("src")
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", ".pytest_cache", ".git", ".venv")
    for name in sorted(names):
        path = retained_path(source, name)
        if path.is_dir():
            shutil.copytree(path, destination / name, ignore=ignore, symlinks=True)
        elif path.is_file():
            shutil.copyfile(path, destination / name)
    for path in destination.rglob("*"):
        if path.is_symlink():
            retained_path(destination, path.relative_to(destination).as_posix())


def _source_identity(source: object) -> str:
    value = (
        source.distribution, source.kind, source.repository, source.revision,
        source.subdirectory, source.captured_path, source.captured_entry,
        source.source_sha256, source.snapshot_sha256, source.project_tree_sha256,
        source.wheel_sha256, source.wheel_name, source.wheel_version,
    )
    return hashlib.sha256(json.dumps(value, separators=(",", ":")).encode()).hexdigest()


def run(request: RunRequest, lock: Path, output: Path, *, prepared: FrozenInstallation) -> RunReceipt:
    """Install only supplied verified bytes, execute witnesses, and finalize evidence."""
    from scripts.dependency_verification.requests import request_from_record, target_metadata
    from scripts.dependency_verification.sources import validate_execution_boundary
    from scripts.dependency_verification.worker import execute_witnesses, observe_environment

    output = output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    if any(output.iterdir()):
        raise FileExistsError(f"run output must be empty: {output}")
    workspace = Path(tempfile.mkdtemp(prefix=".verification-", dir=output.parent))
    stages = []
    worker = None
    observed = None
    installed = None
    artifacts = ()
    build_identities = ()
    limitations = []
    retained_request = request

    def stage(name: str, status: str, detail: str | None = None) -> None:
        event = {"attempt_id": request.attempt_id, "stage": name, "status": status, "detail": detail}
        stages.append(event)
        with (output / "stages.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(event, sort_keys=True) + "\n")
            stream.flush()

    stage("attempt", "started")
    failure = None
    try:
        validate_execution_boundary(request)
        if file_digest(lock) != prepared.original_lock_sha256:
            raise ValueError("supplied run lock does not match the preparation manifest")
        original_request = request_from_record(prepared.request_record, root=prepared.manifest_path.parent)
        for field in (
            "source", "oracle", "control", "mode", "extras", "hatch_entries", "hatch_environment",
            "sources", "indexes", "find_links", "constraints", "reference_lock", "upgrades", "input_class",
        ):
            if getattr(request, field) != getattr(original_request, field):
                raise ValueError(f"run request {field} differs from the frozen installation")
        installed = _retain_installation(prepared, output / "installation")
        target = target_metadata(request.python, workspace=workspace)
        if target["python_full_version"] != installed.target_version:
            raise ValueError("selected interpreter differs from prepared target")
        if tuple(target["tags"]) != installed.target_tags:
            raise ValueError("selected interpreter compatibility tags differ from prepared target")
        if any(target.get(name) != value for name, value in installed.target_environment.items()):
            raise ValueError("selected interpreter marker environment differs from prepared target")
        selected = {**installed.selected_wheels, installed.root_wheel.name: installed.root_wheel}
        artifacts = tuple(sorted((item.name, item.version, item.sha256) for item in selected.values()))
        build_identities = tuple(sorted(
            [item.identity for item in installed.build_provenance]
            + [_source_identity(item) for item in installed.source_provenance if item.distribution in selected]
        ))
        oracle = workspace / "oracle"
        _export_oracle(request, installed.oracle_root, oracle)
        _export_oracle(request, installed.oracle_root, output / "oracle")
        retained_request = replace(
            request, source_root=installed.source_root, oracle_root=output / "oracle",
            control_root=installed.control_root,
        )
        execution_request = replace(retained_request, oracle_root=oracle)
        target_root = workspace / "venv"
        _run_process(
            (str(request.python), "-I", "-m", "venv", "--without-pip", str(target_root)),
            workspace=workspace, operation="create-target",
        )
        python = target_root / "bin" / "python"
        sync_lock(installed.effective_lock, python=python, workspace=workspace)
        observed = observe_environment(execution_request, python=python, output=output / "environment")
        actual = {item.name: item.version for item in observed.coordinates if item.kind == "package"}
        expected = {canonicalize_name(item.name): item.version for item in selected.values()}
        if actual != expected:
            raise ValueError(f"installed distribution selection differs: expected={expected!r}, actual={actual!r}")
        stage("installation", "complete")
        worker = execute_witnesses(
            execution_request, python=python, oracle_root=oracle, output=output / "witnesses"
        )
        events = []
        for item in worker.events:
            event = asdict(item)
            event["attempt_id"] = request.attempt_id
            event["outcome"] = item.outcome.value
            if item.backend is not None:
                from mountainash.core.capabilities.capture_codec import encode_capture

                event["backend"] = json.loads(encode_capture(item.backend, authority=request.control))
            events.append(event)
        (output / "witness-events.json").write_text(json.dumps(events, sort_keys=True) + "\n")
        stage("witnesses", "complete" if worker.complete else "incomplete")
    except (Exception, KeyboardInterrupt) as error:
        failure = error
        stage("execution", "failed", f"{type(error).__name__}: {error}")
        logs = getattr(error, "log_directory", None)
        if logs is not None and logs.is_dir():
            shutil.copytree(logs, output / "failure-logs")
        limitations.append(f"Execution stopped: {type(error).__name__}: {error}")
    finally:
        shutil.rmtree(workspace)
    manifest = {}
    for path in output.rglob("*"):
        if path.is_file():
            relative = path.relative_to(output).as_posix()
            retained_path(output, relative)
            manifest[relative] = file_digest(path)
    receipt = RunReceipt(
        request=retained_request,
        environment=worker.environment if worker is not None else observed,
        observations=worker.observations if worker is not None else ObservationCapture((), ()),
        artifacts=artifacts, build_identities=build_identities, stages=tuple(stages),
        breadth={name: getattr(worker, name) for name in ("requested", "collected", "deselected", "started", "completed")} if worker is not None else {},
        import_origins=worker.import_origins if worker is not None else (),
        process_exits=tuple(asdict(item) for item in worker.process_exits) if worker is not None else ({"returncode": getattr(failure, "returncode", None)},),
        exit_status=worker.exit_status if worker is not None else getattr(failure, "returncode", None),
        complete=failure is None and worker is not None and worker.complete,
        manifest=manifest, installation="installation/installation.json" if installed is not None else None,
        limitations=tuple(limitations), root=output,
    )
    write_run(receipt, output)
    return receipt
