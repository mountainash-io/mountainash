"""Observe and execute oracle witnesses against an installed Mountainash target."""

from __future__ import annotations

import ast
import base64
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from mountainash.core.capabilities.capture import CapturedAddress, CapturedAssertion, Environment, EnvironmentCoordinate
from mountainash.core.capabilities.capture_codec import decode_capture, encode_capture
from mountainash.core.capabilities.declarations import QualifiedCapabilityKey, QualifiedInformationKey
from mountainash.core.capabilities.gaps import GapKey
from mountainash.core.capabilities.identity import BackendIdentity
from mountainash.core.capabilities.observations import (
    ObservationCapture,
    ObservationOutcome,
    PointObservation,
    assess_observation,
)
from mountainash.core.capabilities.schema import (
    CompositionTarget,
    EntrypointStageTarget,
    ExternalEntrypointTarget,
    OperationTarget,
    ProtocolMethodTarget,
)

from .requests import RunRequest, WitnessRequest


@dataclass(frozen=True)
class ProcessExit:
    stage: str
    argv: tuple[str, ...]
    returncode: int
    signal: int | None
    stdout: str = ""
    stderr: str = ""


@dataclass(frozen=True)
class WorkerEvent:
    witness_id: str
    kind: str
    nodeid: str | None
    phase: str
    outcome: ObservationOutcome
    detail: str | None
    argv: tuple[str, ...]
    breadth: str
    stdout: str = ""
    stderr: str = ""
    backend: BackendIdentity | None = None
    backend_label: str | None = None


@dataclass(frozen=True)
class WorkerReceipt:
    environment: Environment | None
    observations: ObservationCapture
    distributions: tuple[tuple[str, str | None], ...]
    import_origins: tuple[tuple[str, str | None], ...]
    events: tuple[WorkerEvent, ...]
    requested: tuple[str, ...]
    collected: tuple[str, ...]
    deselected: tuple[str, ...]
    started: tuple[str, ...]
    completed: tuple[str, ...]
    process_exits: tuple[ProcessExit, ...]
    exit_status: int | None
    complete: bool
    source: CapturedAddress
    oracle: CapturedAddress
    control: CapturedAddress


class WorkerSetupError(RuntimeError):
    """The target interpreter cannot provide a trustworthy execution setup."""

    def __init__(self, message: str, *, process: ProcessExit | None = None) -> None:
        super().__init__(message)
        self.process = process


def _clean_environment() -> dict[str, str]:
    env = dict(os.environ)
    for name in tuple(env):
        if name.startswith(("PYTEST_", "COVERAGE_", "MA_BACKEND_")) or name in {"PYTHONPATH", "PYTHONHOME"}:
            env.pop(name, None)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


_ENVIRONMENT_PROGRAM = r'''import base64, importlib.metadata as md, json, platform, sqlite3, sys
from pathlib import Path
import mountainash
from mountainash.core.capabilities.capture import CapturedAddress, CapturedAssertion
from mountainash.core.capabilities.capture_codec import encode_capture, decode_capture
from mountainash.core.capabilities.observations import ObservationCapture
from mountainash.core.capabilities.registry import CapabilityRegistry
from mountainash.core.capabilities.catalogue import CatalogueQuery, InformationQuery, PolicyQuery

dist = md.distribution("mountainash")
root = Path(dist.locate_file(".")).resolve()
modules = [
    ("mountainash", mountainash),
    ("mountainash.core.capabilities.capture", __import__("mountainash.core.capabilities.capture", fromlist=["__file__"])),
    ("mountainash.core.capabilities.capture_codec", __import__("mountainash.core.capabilities.capture_codec", fromlist=["__file__"])),
    ("mountainash.core.capabilities.observations", __import__("mountainash.core.capabilities.observations", fromlist=["__file__"])),
]
origins = [(name, str(Path(module.__file__).resolve())) for name, module in modules]
for name, value in origins:
    if not Path(value).is_relative_to(root):
        raise RuntimeError(f"Mountainash import is outside its target distribution: {name}={value}")
repository = dist.metadata.get("Home-page")
for value in dist.metadata.get_all("Project-URL", []):
    label, separator, url = value.partition(",")
    if separator and label.strip().casefold() in {"source", "repository"}:
        repository = url.strip()
        break
codec_path = Path(modules[2][1].__file__).resolve()
authority = CapturedAddress(repository or str(root), codec_path.relative_to(root).as_posix(), "worker-native-declarations", artifact=codec_path.read_bytes())
catalogue = CapabilityRegistry.capture()
selected = catalogue.search(CatalogueQuery(
    information=InformationQuery(),
    policies=PolicyQuery(),
    scopes=catalogue.scopes,
))
declarations = []
for record in (*(selected.information or ()), *(selected.policies or ())):
    addresses = []
    for origin in record.origins:
        address = origin.captured
        if address is None:
            module = sys.modules.get(origin.module)
            filename = getattr(module, "__file__", None)
            if filename is None:
                raise RuntimeError(f"native declaration source is unavailable: {origin.module}:{origin.entry}")
            address = CapturedAddress(
                origin.module.split(".")[0],
                origin.module.replace(".", "/") + ".py",
                origin.entry,
                artifact=Path(filename).read_bytes(),
            )
        addresses.append(address)
    if not addresses:
        raise RuntimeError(f"native declaration has no captured source: {record.key!r}")
    declarations.append(CapturedAssertion("capability", record.key, record, addresses[0], tuple(addresses[1:])))
Path("native-declarations.capture").write_bytes(encode_capture(tuple(declarations), authority=authority))
encoded = encode_capture(ObservationCapture((), ()), authority=authority)
if type(decode_capture(encoded).value) is not ObservationCapture:
    raise RuntimeError("installed Mountainash capture codec has an incompatible schema")
packages = sorted((item.metadata.get("Name") or "", item.version or "") for item in md.distributions())
coordinates = [{"kind":"package", "name":name, "version":version or None, "label":name} for name, version in packages if name]
coordinates.extend([
    {"kind":"interpreter", "name":platform.python_implementation(), "version":platform.python_version(), "label":platform.python_implementation()},
    {"kind":"platform", "name":sys.platform, "version":platform.platform(), "label":sys.platform},
])
connection = sqlite3.connect(":memory:")
coordinates.append({"kind":"engine", "name":"sqlite", "version":connection.execute("select sqlite_version()").fetchone()[0], "label":"sqlite"})
connection.close()
try:
    import duckdb
    connection = duckdb.connect()
    coordinates.append({"kind":"engine", "name":"duckdb", "version":connection.execute("select version()").fetchone()[0], "label":"duckdb"})
    connection.close()
except ImportError:
    pass
print(json.dumps({"coordinates":coordinates,"distributions":packages,"origins":origins,"codec_path":str(codec_path),"codec_source":base64.b64encode(codec_path.read_bytes()).decode("ascii"),"repository":repository or str(root)},sort_keys=True))
'''




def _run_environment_query(
    request: RunRequest, python: Path, *, output: Path
) -> tuple[Environment, tuple[tuple[str, str | None], ...], tuple[tuple[str, str | None], ...], ProcessExit]:
    output.mkdir(parents=True, exist_ok=True)
    argv = (str(python), "-I", "-c", _ENVIRONMENT_PROGRAM)
    result = subprocess.run([str(python), "-I", "-c", _ENVIRONMENT_PROGRAM], cwd=output, env=_clean_environment(), text=True, capture_output=True, check=False)
    process = ProcessExit("environment", argv, result.returncode, -result.returncode if result.returncode < 0 else None, result.stdout, result.stderr)
    if result.returncode:
        raise WorkerSetupError(f"target environment query failed ({result.returncode}): {result.stderr.strip()}", process=process)
    try:
        payload = json.loads(result.stdout)
        coordinates = [EnvironmentCoordinate(item["kind"], item["name"], item["version"], item["label"]) for item in payload["coordinates"]]
        distributions = tuple((str(name), str(version) if version else None) for name, version in payload["distributions"])
        origins = tuple((str(name), str(path) if path is not None else None) for name, path in payload["origins"])
        codec_source = base64.b64decode(payload["codec_source"], validate=True)
        codec_path = output / "native-codec-authority.py"
        codec_path.write_bytes(codec_source)
        (output / "native-codec-authority.json").write_text(
            json.dumps({"repository": payload["repository"], "path": payload["codec_path"], "artifact": codec_path.name}, sort_keys=True, indent=2) + "\n",
            encoding="utf-8",
        )
        _reject_checkout_import(request, origins)
        if "ibis-duckdb" in _requested_dialects(request) and not any(item.kind == "engine" and item.name == "duckdb" for item in coordinates):
            coordinates.append(EnvironmentCoordinate("engine", "duckdb", None, "duckdb"))
    except (json.JSONDecodeError, KeyError, TypeError, ValueError) as error:
        raise WorkerSetupError("target returned an invalid or untrusted environment record", process=process) from error
    except WorkerSetupError as error:
        error.process = process
        raise
    return Environment(tuple(coordinates)), distributions, origins, process


def _requested_dialects(request: RunRequest) -> set[str]:
    backends = (*request.backends, *(backend for witness in request.witnesses for backend in witness.backends))
    return {backend.dialect for backend in backends if type(backend) is BackendIdentity and backend.dialect}


def _reject_checkout_import(request: RunRequest, origins: tuple[tuple[str, str | None], ...]) -> None:
    for _, raw_origin in origins:
        if raw_origin is None:
            continue
        origin = Path(raw_origin).resolve()
        for root in (request.source_root, request.oracle_root, request.control_root):
            try:
                origin.relative_to(root.resolve())
            except ValueError:
                continue
            raise WorkerSetupError(f"target imported Mountainash from an acquisition/control tree: {origin}")


def observe_environment(request: RunRequest, *, python: Path, output: Path) -> Environment:
    """Observe an already installed target without running requested witnesses."""
    environment, distributions, origins, _ = _run_environment_query(request, python, output=output)
    output.mkdir(parents=True, exist_ok=True)
    record = {
        "coordinates": [
            {"kind": item.kind, "name": item.name, "version": item.version, "original_label": item.original_label}
            for item in environment.coordinates
        ],
        "distributions": distributions,
        "import_origins": origins,
    }
    (output / "environment.json").write_text(json.dumps(record, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    return environment


def _helper_is_pinned(oracle_root: Path) -> bool:
    helper = oracle_root / "tests" / "fixtures" / "call_expectations.py"
    try:
        tree = ast.parse(helper.read_text(encoding="utf-8"), filename=str(helper))
    except (OSError, SyntaxError, UnicodeError):
        return False
    function = next(
        (node for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "expect_call_failure"),
        None,
    )
    if function is None:
        return False
    calls: set[tuple[str, str]] = set()
    exact_exception_guard = False
    for node in ast.walk(function):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name):
            calls.add((node.func.value.id, node.func.attr))
        if isinstance(node, ast.Compare) and isinstance(node.left, ast.Call) and isinstance(node.left.func, ast.Name) and node.left.func.id == "type":
            exact_exception_guard = True
    return {("pytest", "xfail"), ("pytest", "fail")} <= calls and exact_exception_guard


def _helper_xpass_line(oracle_root: Path) -> int | None:
    helper = oracle_root / "tests" / "fixtures" / "call_expectations.py"
    try:
        tree = ast.parse(helper.read_text(encoding="utf-8"), filename=str(helper))
    except (OSError, SyntaxError, UnicodeError):
        return None
    function = next((node for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "expect_call_failure"), None)
    if function is None:
        return None
    strict_lines = []
    for node in ast.walk(function):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        if not (isinstance(node.func.value, ast.Name) and node.func.value.id == "pytest" and node.func.attr == "fail"):
            continue
        if node.args and isinstance(node.args[0], ast.JoinedStr):
            literal = "".join(part.value for part in node.args[0].values if isinstance(part, ast.Constant) and isinstance(part.value, str))
            if literal.startswith("[XPASS(strict)]"):
                strict_lines.append(node.lineno)
    return strict_lines[0] if len(strict_lines) == 1 else None


def _traceback_is_helper_xpass(report: dict[str, object], oracle_root: Path) -> bool:
    if not _helper_is_pinned(oracle_root):
        return False
    helper = str((oracle_root / "tests" / "fixtures" / "call_expectations.py").resolve()).replace("\\", "/")
    xpass_line = _helper_xpass_line(oracle_root)
    frames = report.get("traceback_frames")
    if xpass_line is None or not isinstance(frames, (tuple, list)):
        return False
    return any(
        isinstance(frame, dict)
        and str(frame.get("path", "")).replace("\\", "/") == helper
        and frame.get("function") == "expect_call_failure"
        and frame.get("lineno") == xpass_line
        for frame in frames
    )


def classify_pytest_report(report: dict[str, object], *, oracle_root: Path) -> ObservationOutcome:
    """Classify one pytest phase using report semantics and pinned helper identity."""
    phase, outcome, wasxfail = report.get("phase"), report.get("outcome"), report.get("wasxfail")
    if outcome == "failed" and (wasxfail or report.get("strict_xpass") is True):
        return ObservationOutcome.UNEXPECTED_IMPROVEMENT
    if outcome == "failed" and phase == "call" and _traceback_is_helper_xpass(report, oracle_root):
        return ObservationOutcome.UNEXPECTED_IMPROVEMENT
    if outcome == "skipped":
        return ObservationOutcome.EXPECTED_LIMITATION if wasxfail else ObservationOutcome.SKIPPED
    if outcome == "passed":
        return ObservationOutcome.PASS
    if outcome == "failed":
        detail = str(report.get("longrepr") or "")
        if phase == "setup":
            return ObservationOutcome.SETUP_FAILURE
        if phase == "teardown":
            return ObservationOutcome.FAIL
        if phase == "call" and any(marker in detail for marker in ("AssertionError", "BackendCapabilityError", "UnsupportedBackendType", "Failed: ")):
            return ObservationOutcome.FAIL
    return ObservationOutcome.INCONCLUSIVE


def _load_journal(path: Path) -> list[dict[str, object]]:
    if not path.is_file():
        return []
    events: list[dict[str, object]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line:
            event = json.loads(line)
            if type(event) is dict:
                events.append(event)
    return events


def _control_scripts(request: RunRequest) -> tuple[Path, Path]:
    control_package = request.control_root / "scripts" / "dependency_verification"
    worker_source = Path(__file__).resolve()
    plugin_source = Path(__file__).with_name("pytest_events.py").resolve()
    retained_worker = control_package / "worker.py"
    retained_plugin = control_package / "pytest_events.py"
    if not retained_worker.is_file() or not retained_plugin.is_file():
        raise WorkerSetupError("control export is missing worker or pytest journal source")
    if hashlib.sha256(retained_worker.read_bytes()).digest() != hashlib.sha256(worker_source.read_bytes()).digest():
        raise WorkerSetupError("running worker bytes differ from the captured control export")
    if hashlib.sha256(retained_plugin.read_bytes()).digest() != hashlib.sha256(plugin_source.read_bytes()).digest():
        raise WorkerSetupError("pytest journal plugin differs from the captured control export")
    return retained_worker, retained_plugin


def _case_backend(raw_events: list[dict[str, object]], nodeid: str, witness: WitnessRequest, request: RunRequest) -> tuple[BackendIdentity | None, str | None]:
    parameters = next((event.get("backend_parameters") for event in raw_events if event.get("event") == "case_metadata" and event.get("nodeid") == nodeid), None)
    if not isinstance(parameters, dict):
        return None, None
    labels = tuple(value for value in parameters.values() if isinstance(value, str))
    candidates = witness.backends or request.backends
    matches = tuple(backend for backend in candidates if type(backend) is BackendIdentity and backend.dialect is not None and backend.dialect in labels)
    return (matches[0], matches[0].dialect) if len(matches) == 1 else (None, labels[0] if len(labels) == 1 else None)


def _matches_witness_path(nodeid: str, path: str) -> bool:
    return nodeid == path or nodeid.startswith(path + "[") or nodeid.startswith(path + "::")


def _backend_is_requested(raw_events: list[dict[str, object]], nodeid: str, witness: WitnessRequest, request: RunRequest) -> bool:
    metadata = next(
        (
            event.get("backend_parameters")
            for event in raw_events
            if event.get("event") in {"case_metadata", "deselected"} and event.get("nodeid") == nodeid
        ),
        None,
    )
    if not isinstance(metadata, dict):
        return True
    labels = {value for value in metadata.values() if isinstance(value, str)}
    candidates = witness.backends or request.backends
    requested = {backend.dialect for backend in candidates if type(backend) is BackendIdentity and backend.dialect}
    return not requested or not labels or bool(labels.intersection(requested))


def _selected_native_declarations(path: Path) -> tuple[CapturedAssertion, ...]:
    decoded = decode_capture(path.read_bytes())
    declarations = decoded.value
    if type(declarations) is not tuple or any(
        type(declaration) is not CapturedAssertion for declaration in declarations
    ):
        raise WorkerSetupError("installed target declaration capture has an incompatible native schema")
    return declarations


def _oracle_require_observations(oracle_root: Path):
    path = oracle_root / "tests" / "fixtures" / "capability_observations.py"
    spec = importlib.util.spec_from_file_location("_ma_oracle_capability_observations", path)
    if spec is None or spec.loader is None:
        raise WorkerSetupError(f"oracle observation helper is unavailable: {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    helper = getattr(module, "require_observations", None)
    if not callable(helper):
        raise WorkerSetupError(f"oracle observation helper lacks require_observations: {path}")
    return helper


def _roundtrip_target_capture(
    request: RunRequest,
    *,
    python: Path,
    output: Path,
    capture: ObservationCapture,
) -> ObservationCapture:
    output.mkdir(parents=True, exist_ok=True)
    source = output / "native-capture-input.json"
    result_path = output / "native-capture-roundtrip.json"
    local_authority = CapturedAddress(
        request.control.repository,
        "scripts/dependency_verification/worker.py",
        "native-capture-input",
        artifact=Path(__file__).read_bytes(),
    )
    source.write_bytes(encode_capture(capture, authority=local_authority))
    program = r'''import importlib.metadata as md, json, sys
from pathlib import Path
from mountainash.core.capabilities.capture import CapturedAddress
from mountainash.core.capabilities.capture_codec import decode_capture, encode_capture
from mountainash.core.capabilities.observations import ObservationCapture
dist = md.distribution("mountainash")
root = Path(dist.locate_file(".")).resolve()
codec = __import__("mountainash.core.capabilities.capture_codec", fromlist=["__file__"])
codec_path = Path(codec.__file__).resolve()
if not codec_path.is_relative_to(root):
    raise RuntimeError("installed codec origin is outside the target distribution")
value = decode_capture(Path(sys.argv[1]).read_bytes()).value
if type(value) is not ObservationCapture:
    raise RuntimeError("installed codec rejected the actual worker capture schema")
repository = dist.metadata.get("Home-page") or str(root)
for entry in dist.metadata.get_all("Project-URL", []):
    label, separator, url = entry.partition(",")
    if separator and label.strip().casefold() in {"source", "repository"}:
        repository = url.strip()
        break
authority = CapturedAddress(repository, codec_path.relative_to(root).as_posix(), "worker-capture-roundtrip", artifact=codec_path.read_bytes())
Path(sys.argv[2]).write_bytes(encode_capture(value, authority=authority))
'''
    process = subprocess.run(
        [str(python), "-I", "-c", program, str(source), str(result_path)],
        cwd=output,
        env=_clean_environment(),
        text=True,
        capture_output=True,
        check=False,
    )
    if process.returncode:
        raise WorkerSetupError(
            f"installed Mountainash codec rejected actual worker evidence ({process.returncode}): {process.stderr.strip()}",
            process=ProcessExit("native-codec", (str(python), "-I", "-c", program, str(source), str(result_path)), process.returncode, -process.returncode if process.returncode < 0 else None, process.stdout, process.stderr),
        )
    decoded = decode_capture(result_path.read_bytes())
    if type(decoded.value) is not ObservationCapture:
        raise WorkerSetupError("installed Mountainash codec round-trip did not preserve the actual evidence shape")
    return decoded.value


def _point_observation(request: RunRequest, witness: WitnessRequest, event: WorkerEvent, *, raw_evidence: bytes, environment: Environment) -> PointObservation:
    evidence = CapturedAddress(request.oracle.repository, f"worker/{request.attempt_id}/{witness.witness_id}.jsonl", "pytest-event-journal", artifact=raw_evidence)
    return PointObservation(
        f"{request.attempt_id}:{witness.witness_id}:{event.nodeid}:{event.phase}",
        witness.subjects or request.subjects,
        event.backend,
        request.layer,
        "pytest-call",
        request.source,
        request.oracle,
        environment,
        event.outcome,
        (evidence,),
    )


def _pytest_bootstrap(control_root: Path, plugin_source: Path) -> Path:
    control_root.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(plugin_source, control_root / "pytest_events.py")
    bootstrap = control_root / "run_pytest.py"
    bootstrap.write_text(
        "import importlib.util, sys\n"
        f"sys.path.insert(0, {str(control_root)!r})\n"
        "if importlib.util.find_spec('pytest_jsonreport') is None:\n"
        "    print('required pytest JSON-report plugin is missing', file=sys.stderr)\n"
        "    raise SystemExit(78)\n"
        "import pytest, pytest_events\n"
        "raise SystemExit(pytest.main(sys.argv[1:], plugins=[pytest_events]))\n",
        encoding="utf-8",
    )
    return bootstrap


def _pytest_witness(
    witness: WitnessRequest,
    *,
    python: Path,
    oracle_root: Path,
    output: Path,
    control_root: Path,
    plugin_source: Path,
) -> tuple[list[dict[str, object]], ProcessExit, tuple[str, ...], tuple[str, ...], tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
    path = oracle_root / witness.path.split("::", 1)[0]
    if not path.is_file():
        raise WorkerSetupError(f"requested pytest path does not exist: {path}")
    journal = output / "journals" / f"{witness.witness_id}.jsonl"
    json_report = output / "reports" / f"{witness.witness_id}.json"
    junit = output / "reports" / f"{witness.witness_id}.xml"
    journal.parent.mkdir(parents=True, exist_ok=True)
    json_report.parent.mkdir(parents=True, exist_ok=True)
    bootstrap = _pytest_bootstrap(control_root / "pytest", plugin_source)
    args = [
        str(oracle_root / witness.path),
        *witness.argv,
        f"--ma-journal={journal}",
        f"--ma-requested={witness.witness_id}:{witness.path}",
        f"--ma-attempt-id={request.attempt_id}",
        "--json-report",
        f"--json-report-file={json_report}",
        f"--junitxml={junit}",
    ]
    if not any(arg.startswith("--ma-backend-scope") for arg in witness.argv):
        args.append("--ma-backend-scope=full")
    command = (str(python), "-I", str(bootstrap), *args)
    result = subprocess.run(command, cwd=oracle_root, env=_clean_environment(), text=True, capture_output=True, check=False)
    process = ProcessExit(witness.witness_id, command, result.returncode, -result.returncode if result.returncode < 0 else None, result.stdout, result.stderr)
    events = _load_journal(journal)
    collected_event = next((event for event in reversed(events) if event.get("event") == "collection" and event.get("outcome") == "completed"), {})
    collected = tuple(str(item) for item in collected_event.get("items", ()))
    deselected = tuple(str(event.get("nodeid")) for event in events if event.get("event") == "deselected")
    started = tuple(str(event.get("nodeid")) for event in events if event.get("event") == "started")
    completed = tuple(str(event.get("nodeid")) for event in events if event.get("event") == "completed")
    return events, process, collected, deselected, started, completed, command


def _probe_witness(
    request: RunRequest,
    witness: WitnessRequest,
    *,
    python: Path,
    oracle_root: Path,
    output: Path,
) -> tuple[WorkerEvent, ProcessExit | None]:
    path = oracle_root / witness.path
    command = (str(python), "-I", str(path), *witness.argv)
    if not path.is_file():
        message = f"probe source unavailable in oracle export: {path}"
        return WorkerEvent(witness.witness_id, "probe", None, "process", ObservationOutcome.SETUP_FAILURE, message, command, "aggregate"), None
    result = subprocess.run(command, cwd=output, env=_clean_environment(), text=True, capture_output=True, check=False)
    if result.returncode == 0:
        outcome = ObservationOutcome.PASS
    elif "AssertionError" in result.stderr:
        outcome = ObservationOutcome.FAIL
    elif "No module named" in result.stderr:
        outcome = ObservationOutcome.SETUP_FAILURE
    else:
        outcome = ObservationOutcome.INCONCLUSIVE
    probe_dir = output / "probes"
    probe_dir.mkdir(parents=True, exist_ok=True)
    (probe_dir / f"{witness.witness_id}.stdout").write_text(result.stdout, encoding="utf-8")
    (probe_dir / f"{witness.witness_id}.stderr").write_text(result.stderr, encoding="utf-8")
    process = ProcessExit(witness.witness_id, command, result.returncode, -result.returncode if result.returncode < 0 else None, result.stdout, result.stderr)
    return WorkerEvent(witness.witness_id, "probe", None, "process", outcome, None, command, "aggregate", result.stdout, result.stderr), process


def _failed_setup_receipt(
    request: RunRequest,
    error: WorkerSetupError,
    *,
    outcome: ObservationOutcome = ObservationOutcome.SETUP_FAILURE,
) -> WorkerReceipt:
    process = error.process
    event = WorkerEvent("setup", "worker", None, "setup", outcome, str(error), process.argv if process else (), "requested", process.stdout if process else "", process.stderr if process else "")
    return WorkerReceipt(None, ObservationCapture((), ()), (), (), (event,), tuple(f"{item.witness_id}:{item.path}" for item in request.witnesses), (), (), (), (), (process,) if process else (), process.returncode if process else None, False, request.source, request.oracle, request.control)


def _append_exit_status(current: int, new: int) -> int:
    return new if current == 0 and new != 0 else current


def execute_witnesses(request: RunRequest, *, python: Path, oracle_root: Path, output: Path) -> WorkerReceipt:
    """Run requested witnesses in the installed target, retaining partial evidence."""
    output.mkdir(parents=True, exist_ok=True)
    if oracle_root.resolve() != request.oracle_root.resolve():
        return _failed_setup_receipt(request, WorkerSetupError("provided oracle root disagrees with the immutable request acquisition root"))
    if (oracle_root / "src" / "mountainash").exists() or (oracle_root / "mountainash").is_dir():
        return _failed_setup_receipt(request, WorkerSetupError("oracle export contains a Mountainash package that could shadow the installed target"))
    try:
        _, plugin_source = _control_scripts(request)
        environment, distributions, origins, environment_exit = _run_environment_query(request, python, output=output / "environment")
    except WorkerSetupError as error:
        return _failed_setup_receipt(request, error)
    except OSError as error:
        return _failed_setup_receipt(request, WorkerSetupError(f"worker setup could not launch or read control/target input: {error}"))
    except KeyboardInterrupt:
        return _failed_setup_receipt(
            request,
            WorkerSetupError("worker interrupted while observing the target environment"),
            outcome=ObservationOutcome.INCONCLUSIVE,
        )
    try:
        declarations = _selected_native_declarations(output / "environment" / "native-declarations.capture")
        require_observations = _oracle_require_observations(oracle_root)
    except (OSError, RuntimeError, TypeError, ValueError) as error:
        return _failed_setup_receipt(request, WorkerSetupError(f"native declaration capture failed: {error}"))
    events: list[WorkerEvent] = []
    exits = [environment_exit]
    requested = tuple(f"{item.witness_id}:{item.path}" for item in request.witnesses)
    collected: list[str] = []
    deselected: list[str] = []
    started: list[str] = []
    completed: list[str] = []
    points: list[PointObservation] = []
    complete = True
    exit_status = environment_exit.returncode
    (output / "journals").mkdir(parents=True, exist_ok=True)
    for witness in request.witnesses:
        if witness.kind == "probe":
            try:
                event, process = _probe_witness(request, witness, python=python, oracle_root=oracle_root, output=output)
            except OSError as error:
                events.append(WorkerEvent(witness.witness_id, "probe", None, "setup", ObservationOutcome.SETUP_FAILURE, str(error), (), "requested"))
                complete = False
                continue
            except KeyboardInterrupt:
                events.append(WorkerEvent(witness.witness_id, "probe", None, "interrupted", ObservationOutcome.INCONCLUSIVE, "worker interrupted while awaiting probe subprocess", (), "requested"))
                complete = False
                break
            events.append(event)
            if process is None:
                complete = False
                continue
            exits.append(process)
            exit_status = _append_exit_status(exit_status, process.returncode)
            if process.signal is not None:
                complete = False
            continue
        try:
            raw_events, process, selected, dropped, begun, done, argv = _pytest_witness(
                witness, python=python, oracle_root=oracle_root, output=output, control_root=output / "control", plugin_source=plugin_source
            )
        except WorkerSetupError as error:
            if error.process:
                exits.append(error.process)
                exit_status = _append_exit_status(exit_status, error.process.returncode)
            events.append(WorkerEvent(witness.witness_id, "pytest", None, "setup", ObservationOutcome.SETUP_FAILURE, str(error), error.process.argv if error.process else (), "requested", error.process.stdout if error.process else "", error.process.stderr if error.process else ""))
            complete = False
            continue
        except OSError as error:
            events.append(WorkerEvent(witness.witness_id, "pytest", None, "setup", ObservationOutcome.SETUP_FAILURE, str(error), (), "requested"))
            complete = False
            continue
        except KeyboardInterrupt:
            events.append(WorkerEvent(witness.witness_id, "pytest", None, "interrupted", ObservationOutcome.INCONCLUSIVE, "worker interrupted while awaiting pytest subprocess", (), "requested"))
            complete = False
            break
        exits.append(process)
        exit_status = _append_exit_status(exit_status, process.returncode)
        collected.extend(selected)
        deselected.extend(dropped)
        started.extend(begun)
        completed.extend(done)
        journal_path = output / "journals" / f"{witness.witness_id}.jsonl"
        requested_nodes = {
            node
            for node in (*selected, *dropped)
            if _matches_witness_path(node, witness.path)
            and _backend_is_requested(raw_events, node, witness, request)
        }
        relevant_dropped = requested_nodes.intersection(dropped)
        calls = {
            str(event.get("nodeid"))
            for event in raw_events
            if event.get("event") == "report"
            and event.get("phase") == "call"
            and event.get("nodeid") in requested_nodes
        }
        collection_failed = any(event.get("event") == "collection" and event.get("outcome") == "failed" for event in raw_events)
        if witness.required and (not requested_nodes or not requested_nodes.issubset(set(begun)) or not requested_nodes.issubset(set(done)) or relevant_dropped or calls != requested_nodes or collection_failed):
            complete = False
        if not raw_events and process.returncode != 0:
            detail = process.stderr or process.stdout or "pytest exited before producing a journal"
            events.append(WorkerEvent(witness.witness_id, "pytest", None, "setup", ObservationOutcome.SETUP_FAILURE, detail, argv, "requested", process.stdout, process.stderr))
        for raw in raw_events:
            if raw.get("event") == "report":
                nodeid = str(raw.get("nodeid")) if raw.get("nodeid") is not None else None
                actual_backend, backend_label = _case_backend(raw_events, nodeid or "", witness, request)
                outcome = classify_pytest_report(raw, oracle_root=oracle_root)
                event = WorkerEvent(witness.witness_id, "pytest", nodeid, str(raw.get("phase")), outcome, str(raw.get("longrepr")) if raw.get("longrepr") else None, argv, "exact" if "::" in witness.path else "aggregate", backend=actual_backend, backend_label=backend_label)
                events.append(event)
                subjects_known = bool(witness.subjects or request.subjects)
                exact_case = nodeid is not None and _matches_witness_path(nodeid, witness.path)
                if exact_case and subjects_known and actual_backend is None:
                    detail = f"native subjects were requested but backend fixture metadata {backend_label!r} did not identify one requested backend"
                    events.append(WorkerEvent(witness.witness_id, "pytest", nodeid, "attribution", ObservationOutcome.INCONCLUSIVE, detail, argv, "unattributed", backend_label=backend_label))
                    if witness.required:
                        complete = False
                elif exact_case and subjects_known and raw.get("phase") == "call":
                    try:
                        points.append(_point_observation(request, witness, event, raw_evidence=raw_bytes, environment=environment))
                    except (TypeError, ValueError) as error:
                        detail = f"native point attribution rejected the supplied subjects/backend/layer: {error}"
                        events.append(WorkerEvent(witness.witness_id, "pytest", nodeid, "attribution", ObservationOutcome.INCONCLUSIVE, detail, argv, "unattributed", backend=actual_backend, backend_label=backend_label))
                        if witness.required:
                            complete = False
            elif raw.get("event") == "interrupted" or (raw.get("event") == "collection" and raw.get("outcome") == "failed"):
                detail = str(raw.get("longrepr") or raw.get("error") or "collection or interruption")
                events.append(WorkerEvent(witness.witness_id, "pytest", str(raw.get("nodeid")) if raw.get("nodeid") else None, str(raw.get("event")), ObservationOutcome.INCONCLUSIVE, detail, argv, "requested"))
                if raw.get("event") == "interrupted":
                    complete = False
        if process.signal is not None:
            complete = False
    assessments = []
    for observation in points:
        for declaration in declarations:
            try:
                assessment = assess_observation(
                    observation,
                    declaration,
                    assessed_by=request.control,
                )
            except ValueError:
                continue
            try:
                require_observations(declaration.payload.assertion.applicability, observation.environment)
            except AssertionError as error:
                detail = f"required native observation is missing or unknown for {declaration.key!r}: {error}"
                events.append(WorkerEvent(
                    request.attempt_id,
                    "verification",
                    None,
                    "native-observation",
                    ObservationOutcome.INCONCLUSIVE,
                    detail,
                    (),
                    "exact",
                ))
                complete = False
                continue
            assessments.append(assessment)
    observations = ObservationCapture(tuple(points), tuple(assessments))
    if points:
        try:
            observations = _roundtrip_target_capture(
                request,
                python=python,
                output=output / "native-codec",
                capture=observations,
            )
        except (WorkerSetupError, ValueError) as error:
            process = error.process if isinstance(error, WorkerSetupError) else None
            if process is not None:
                exits.append(process)
                exit_status = _append_exit_status(exit_status, process.returncode)
            events.append(WorkerEvent(
                request.attempt_id,
                "setup",
                None,
                "unsupported",
                ObservationOutcome.SETUP_FAILURE,
                str(error),
                process.argv if process else (),
                "requested",
                process.stdout if process else "",
                process.stderr if process else "",
            ))
            complete = False
    return WorkerReceipt(
        environment,
        observations,
        distributions,
        origins,
        tuple(events),
        requested,
        tuple(collected),
        tuple(deselected),
        tuple(started),
        tuple(completed),
        tuple(exits),
        exit_status,
        complete,
        request.source,
        request.oracle,
        request.control,
    )
