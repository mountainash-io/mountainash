"""Verification-only pytest outcome journaling and backend selection."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import sys
from typing import Any

import pytest


_SELECTOR_NAMES = ("backend_name", "temporal_backend_name", "backend")
_ALIASES = {"ibis": "ibis-duckdb", "narwhals": "narwhals-polars"}


def _registry(oracle_root: Path) -> dict[str, Any]:
    """Load the registry that belongs to the selected test-oracle checkout."""
    path = oracle_root / "tests" / "fixtures" / "backend_registry.py"
    spec = importlib.util.spec_from_file_location("verification_target_backend_registry", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load oracle backend registry at {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module.REGISTRY


def _write(config, event: dict[str, Any]) -> None:
    path = config.getoption("--verification-output", default=None)
    if not path:
        return
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(event, sort_keys=True, separators=(",", ":"), default=str) + "\n")
        stream.flush()


def _exception_evidence(excinfo) -> dict[str, Any] | None:
    if excinfo is None:
        return None
    exception_type = excinfo.type
    frames = []
    tb = excinfo.tb
    while tb is not None:
        code = tb.tb_frame.f_code
        frames.append({
            "file": code.co_filename,
            "line": tb.tb_lineno,
            "function": code.co_name,
            "module": tb.tb_frame.f_globals.get("__name__"),
        })
        tb = tb.tb_next
    value = excinfo.value
    evidence = {
        "type": exception_type.__name__,
        "module": exception_type.__module__,
        "name": getattr(exception_type, "__qualname__", exception_type.__name__),
        "frames": frames,
    }
    if isinstance(value, ImportError):
        evidence["import_error"] = True
        evidence["import_name"] = value.name
        evidence["import_path"] = value.path
    return evidence


def _report_event(report, evidence=None) -> dict[str, Any]:
    event = {
        "event": "report",
        "nodeid": report.nodeid,
        "when": report.when,
        "outcome": report.outcome,
        "wasxfail": getattr(report, "wasxfail", None),
    }
    if evidence is not None:
        event["exception"] = evidence
    return event


def _is_timeout(event: dict[str, Any]) -> bool:
    exc = event.get("exception") or {}
    frames = exc.get("frames") or []
    return any(
        frame.get("module", "").startswith("pytest_timeout")
        or frame.get("file", "").replace("\\", "/").endswith("/pytest_timeout.py")
        for frame in frames
    )



def _is_test_code_origin(event: dict[str, Any]) -> bool:
    exc = event.get("exception") or {}
    return any(
        (frame.get("module") or "").split(".")[-1].startswith("test_")
        or Path(frame.get("file", "")).name.startswith("test_")
        for frame in exc.get("frames", [])
    )


def _required_import_missing(events: list[dict[str, Any]], event: dict[str, Any]) -> bool:
    exc = event.get("exception") or {}
    imported = exc.get("import_name")
    if not imported:
        return False
    return any(
        fact.get("event") == "setup_fact"
        and fact.get("required") is True
        and fact.get("status") in {"failed", "missing", "invalid"}
        and fact.get("backend") in (None, event.get("backend"))
        and imported in {fact.get("module"), fact.get("name")}
        for fact in events
    )

def _required_setup_failed(events: list[dict[str, Any]], reports: list[dict[str, Any]]) -> bool:
    required = [e for e in events if e.get("event") == "setup_fact" and e.get("required") is True and e.get("status") in {"failed", "missing", "invalid"}]
    for report in reports:
        if report.get("outcome") in {"skipped", "xfailed"}:
            node_backend = report.get("backend")
            if any(fact.get("backend") in (None, node_backend) for fact in required):
                return True
        if report.get("outcome") == "failed" and _required_import_missing(events, report):
            return True
    return False

def _classify_node(events: list[dict[str, Any]], nodeid: str) -> tuple[str, str | None, str | None]:
    reports = [e for e in events if e.get("event") == "report" and e.get("nodeid") == nodeid]
    if not reports:
        return "inconclusive", "test did not produce a completed report", None
    latest = reports[-1]
    exceptions = [e for e in reports if e.get("exception")]
    if _required_setup_failed(events, reports):
        return "setup_failure", "required setup fact failed", latest.get("backend")
    timeout_event = next((e for e in exceptions if _is_timeout(e)), None)
    if timeout_event is not None:
        return "inconclusive", "pytest-timeout interruption identified from exception frames", latest.get("backend")
    if any((e.get("exception") or {}).get("import_error") is True or (e.get("exception") or {}).get("type") == "ImportError" for e in exceptions):
        if not any(_is_test_code_origin(e) for e in exceptions):
            return "inconclusive", "import failure has no test-code origin or matching required setup evidence", latest.get("backend")
    # A semantic failure in any phase outranks a strict XPASS elsewhere (e.g.
    # teardown), while a pure pytest strict-XPASS remains improvement evidence.
    strict_xpass = any(e.get("strict_xpass") is True for e in reports)
    if any(e.get("outcome") == "failed" and e.get("strict_xpass") is not True for e in reports):
        return "fail", "pytest reported a failed phase", latest.get("backend")
    if strict_xpass:
        return "unexpected_improvement", "pytest reported strict XPASS", latest.get("backend")
    xfail = next((e for e in reversed(reports) if e.get("outcome") == "skipped" and e.get("wasxfail") is not None), None)
    if xfail is not None:
        return "expected_limitation", str(xfail.get("wasxfail")), xfail.get("backend")
    skip = next((e for e in reversed(reports) if e.get("outcome") == "skipped"), None)
    if skip is not None:
        return "skipped", str(skip.get("reason") or "pytest skipped the test"), skip.get("backend")
    return "pass", None, latest.get("backend")


def finalize_events(events: list[dict], exit_status: int | None, interrupted: str | None) -> dict:
    """Reduce append-only pytest events into §6.3 outcome data."""
    event_list = list(events)
    completion = next((event for event in reversed(event_list) if event.get("event") == "completion"), None)
    incomplete = interrupted is not None or completion is None
    latest_by_node = {}
    for event in event_list:
        if event.get("event") in {"test_start", "report", "outcome"} and event.get("nodeid"):
            latest_by_node[event["nodeid"]] = event
    stage_events = [event for event in event_list if event.get("event") == "stage"]
    stages = {event["stage"]: event for event in stage_events if event.get("stage")}
    collector_failures = [event for event in event_list if event.get("event") == "collection" and event.get("outcome") == "failed"]
    outcomes = {}
    details = {}
    reports_by_node = {}
    for nodeid, last in latest_by_node.items():
        reports = [event for event in event_list if event.get("event") == "report" and event.get("nodeid") == nodeid]
        if reports:
            klass, reason, backend = _classify_node(event_list, nodeid)
        else:
            klass, reason, backend = last.get("class", "inconclusive"), last.get("reason"), last.get("backend")
        if incomplete and not any(event.get("when") == "teardown" for event in reports) and klass != "setup_failure":
            klass, reason = "inconclusive", "process ended before this test completed teardown"
        reports_by_node[nodeid] = reports
        outcomes[nodeid] = klass
        detail = {"class": klass}
        if reason:
            detail["reason"] = reason
        if backend:
            detail["backend"] = backend
        details[nodeid] = detail
    exclusions = [event for event in event_list if event.get("event") == "deselected"]
    config_errors = [event for event in event_list if event.get("event") == "configuration_error"]
    totals: dict[str, int] = {}
    for klass in outcomes.values():
        totals[klass] = totals.get(klass, 0) + 1
    pytest_status = exit_status if exit_status is not None else (completion.get("exit_status") if completion else None)
    return {
        "outcomes": outcomes,
        "details": details,
        "totals": totals,
        "exclusions": exclusions,
        "configuration_errors": config_errors,
        "setup_facts": [event for event in event_list if event.get("event") == "setup_fact"],
        "reports": reports_by_node,
        "exit_status": pytest_status,
        "interrupted": interrupted or (completion.get("interrupted") if completion else None),
        "incomplete": incomplete,
        "stages": stages,
        "collector_failures": collector_failures,
    }


def pytest_addoption(parser):
    group = parser.getgroup("dependency verification")
    group.addoption("--verification-output", metavar="PATH", help="append verification outcome events to PATH")
    group.addoption("--verification-backends", metavar="LABELS", help="comma-separated canonical backend labels")
    group.addoption("--verification-setup", metavar="PATH", help="JSON preflight facts for this verification run")
    group.addoption("--verification-oracle-root", metavar="PATH", help="selected test-oracle checkout root")


def pytest_configure(config):
    config._verification_events = []
    config._verification_reports = {}
    config._verification_backends = None
    output = config.getoption("--verification-output")
    if output:
        Path(output).parent.mkdir(parents=True, exist_ok=True)
    setup_path = config.getoption("--verification-setup")
    if setup_path:
        try:
            setup = json.loads(Path(setup_path).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            event = {"event": "configuration_error", "reason": f"cannot read structured setup facts: {type(exc).__name__}"}
            config._verification_events.append(event)
            _write(config, event)
            raise pytest.UsageError(event["reason"]) from exc
        facts = setup.get("required_failures", []) if isinstance(setup, dict) else []
        for fact in facts:
            event = {"event": "setup_fact", **fact}
            config._verification_events.append(event)
            _write(config, event)

    requested = config.getoption("--verification-backends")
    if requested is not None:
        labels = [label.strip() for label in requested.split(",") if label.strip()]
        try:
            oracle_root = config.getoption("--verification-oracle-root") or config.rootpath
            config._verification_oracle_root = Path(oracle_root).resolve()
            registry = _registry(config._verification_oracle_root)
        except Exception as exc:
            event = {"event": "configuration_error", "reason": "target backend registry could not be loaded", "exception": {"type": type(exc).__name__, "module": type(exc).__module__, "message": str(exc)}}
            config._verification_events.append(event)
            _write(config, event)
            raise pytest.UsageError(event["reason"]) from exc
        unknown = sorted(set(labels) - set(registry) - set(_ALIASES))
        if unknown or not labels:
            event = {"event": "configuration_error", "unknown_backends": unknown, "reason": "unknown or empty verification backend selection"}
            config._verification_events.append(event)
            _write(config, event)
            raise pytest.UsageError(event["reason"] + (": " + ", ".join(unknown) if unknown else ""))
        config._verification_backends = {_ALIASES.get(label, label) for label in labels}


def pytest_collection_modifyitems(config, items):
    selected = getattr(config, "_verification_backends", None)
    if selected is None:
        return
    kept, deselected = [], []
    config._verification_deselection_reasons = {}
    for item in items:
        params = getattr(getattr(item, "callspec", None), "params", {})
        selected_values = [params[name] for name in _SELECTOR_NAMES if name in params]
        canonical = {_ALIASES.get(str(value), str(value)) for value in selected_values}
        if not selected_values or canonical & selected:
            kept.append(item)
        else:
            deselected.append(item)
            config._verification_deselection_reasons[item.nodeid] = {
                "reason": "backend outside requested verification boundary",
                "backends": sorted(canonical),
            }
    items[:] = kept
    if deselected:
        config.hook.pytest_deselected(items=deselected)


def pytest_deselected(items):
    config = _ACTIVE_CONFIG
    if config is None:
        return
    reasons = getattr(config, "_verification_deselection_reasons", {})
    for item in items:
        detail = reasons.get(item.nodeid, {"reason": "deselected by another pytest plugin"})
        event = {"event": "deselected", "nodeid": item.nodeid, **detail}
        config._verification_events.append(event)
        _write(config, event)


def pytest_collectreport(report):
    event = {"event": "collection", "nodeid": report.nodeid, "outcome": report.outcome}
    if report.failed:
        event["reason"] = "collection failed"
    config = getattr(report, "_verification_config", None)
    # Collection reports have no config attribute across supported pytest versions;
    # pytest_sessionstart binds the active config for this process.
    config = config or _ACTIVE_CONFIG
    if config is not None:
        config._verification_events.append(event)
        _write(config, event)


_ACTIVE_CONFIG = None


def pytest_sessionstart(session):
    global _ACTIVE_CONFIG
    _ACTIVE_CONFIG = session.config


def pytest_runtest_logstart(nodeid, location):
    config = _ACTIVE_CONFIG
    if config is None:
        return
    event = {"event": "test_start", "nodeid": nodeid}
    config._verification_events.append(event)
    _write(config, event)


def _is_strict_xpass(report, item, call) -> bool:
    if not report.failed or call.excinfo is not None:
        return False
    # pytest's strict xfail machinery turns a successful call into a failed
    # report. The strict marker plus absence of a call exception distinguishes
    # that exact pytest outcome from an ordinary failure.
    return any(marker.kwargs.get("strict") is True for marker in item.iter_markers(name="xfail"))


def pytest_runtest_makereport(item, call):
    outcome = yield
    report = outcome.get_result()
    evidence = _exception_evidence(call.excinfo)
    strict_xpass = _is_strict_xpass(report, item, call)
    event = _report_event(report, evidence)
    event["strict_xpass"] = strict_xpass
    params = getattr(getattr(item, "callspec", None), "params", {})
    selector = next((params[name] for name in _SELECTOR_NAMES if name in params), None)
    if selector is not None:
        event["backend"] = _ALIASES.get(str(selector), str(selector))
    if report.skipped:
        event["reason"] = str(getattr(report, "longrepr", ""))
    config = item.config
    config._verification_reports.setdefault(report.nodeid, []).append(event)


pytest_runtest_makereport = pytest.hookimpl(hookwrapper=True)(pytest_runtest_makereport)


def pytest_runtest_logreport(report):
    config = _ACTIVE_CONFIG
    if config is None:
        return
    report_events = getattr(config, "_verification_reports", {}).get(report.nodeid, [])
    event = report_events[-1] if report_events and report_events[-1].get("when") == report.when else _report_event(report)
    config._verification_events.append(event)
    _write(config, event)
    # Classify from the complete, per-node phase history rather than the last
    # report; teardown success must never erase a failed call/setup phase.
    classification_events = [
        prior for prior in config._verification_events if prior.get("event") != "report"
    ] + report_events
    klass, reason, backend = _classify_node(classification_events, report.nodeid)
    outcome_event = {"event": "outcome", "nodeid": report.nodeid, "class": klass}
    if backend is not None:
        outcome_event["backend"] = backend
    if reason:
        outcome_event["reason"] = reason
    config._verification_events.append(outcome_event)
    _write(config, outcome_event)


def pytest_sessionfinish(session, exitstatus):
    config = session.config
    completion = {"event": "completion", "exit_status": int(exitstatus), "interrupted": getattr(config, "_verification_interrupted", None)}
    config._verification_events.append(completion)
    _write(config, completion)


def pytest_keyboard_interrupt(excinfo):
    config = _ACTIVE_CONFIG
    if config is not None:
        config._verification_interrupted = "keyboard_interrupt"
        event = {"event": "interruption", "kind": "keyboard_interrupt", "exception": _exception_evidence(excinfo)}
        config._verification_events.append(event)
        _write(config, event)


def pytest_unconfigure(config):
    global _ACTIVE_CONFIG
    if _ACTIVE_CONFIG is config:
        _ACTIVE_CONFIG = None
