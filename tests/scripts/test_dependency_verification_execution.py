"""Real pytest subprocess outcome reduction regressions."""


from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _run_pytest(tmp_path: Path, source: str) -> tuple[int, list[dict[str, object]], str]:
    case = tmp_path / "test_case.py"
    journal = tmp_path / "events.jsonl"
    case.write_text(source)
    env = dict(os.environ)
    for key in ("PYTEST_ADDOPTS", "PYTHONPATH", "MA_BACKEND_SCOPE", "COVERAGE_PROCESS_START", "COVERAGE_FILE"):
        env.pop(key, None)
    env["PYTHONPATH"] = str(ROOT)
    command = [
        sys.executable,
        "-m",
        "pytest",
        "-p",
        "scripts.dependency_verification.pytest_events",
        f"--ma-journal={journal}",
        "-q",
        str(case),
    ]
    process = subprocess.run(command, cwd=ROOT, env=env, text=True, capture_output=True)
    events = [json.loads(line) for line in journal.read_text().splitlines()] if journal.exists() else []
    return process.returncode, events, process.stdout + process.stderr


def _expect_exit(actual: int, expected: int, output: str) -> None:
    assert actual == expected, output


def _reports(events: list[dict[str, object]], phase: str) -> list[dict[str, object]]:
    return [event for event in events if event.get("event") == "report" and event.get("phase") == phase]


def test_setup_failure_is_not_misreported_as_call_failure(tmp_path):
    code, events, output = _run_pytest(tmp_path, """
import pytest
@pytest.fixture
def broken():
    raise RuntimeError('setup broke')
def test_case(broken):
    assert False
""")
    _expect_exit(code, 1, output)
    assert _reports(events, "setup")[0]["outcome"] == "failed"
    from scripts.dependency_verification.worker import classify_pytest_report
    from mountainash.core.capabilities.observations import ObservationOutcome
    assert classify_pytest_report(_reports(events, "setup")[0], oracle_root=ROOT) is ObservationOutcome.SETUP_FAILURE
    assert _reports(events, "call") == []
    assert any(event.get("event") == "started" and event.get("nodeid", "").endswith("test_case") for event in events)


def test_passing_call_and_failing_teardown_are_both_retained(tmp_path):
    code, events, output = _run_pytest(tmp_path, """
import pytest
@pytest.fixture
def resource():
    yield
    raise RuntimeError('teardown broke')
def test_case(resource):
    assert True
""")
    _expect_exit(code, 1, output)
    assert _reports(events, "call")[0]["outcome"] == "passed"
    assert _reports(events, "teardown")[0]["outcome"] == "failed"
    from scripts.dependency_verification.worker import classify_pytest_report
    from mountainash.core.capabilities.observations import ObservationOutcome
    assert classify_pytest_report(_reports(events, "call")[0], oracle_root=ROOT) is ObservationOutcome.PASS
    assert classify_pytest_report(_reports(events, "teardown")[0], oracle_root=ROOT) is ObservationOutcome.FAIL
    teardown = _reports(events, "teardown")[0]
    assert teardown.get("longrepr") and "teardown broke" in teardown["longrepr"]


def test_strict_marker_xpass_is_a_failed_unexpected_improvement(tmp_path):
    code, events, output = _run_pytest(tmp_path, """
import pytest
@pytest.mark.xfail(strict=True, reason='expected limitation')
def test_case():
    pass
""")
    _expect_exit(code, 1, output)
    report = _reports(events, "call")[0]
    assert report["outcome"] == "failed"
    from scripts.dependency_verification.worker import classify_pytest_report
    from mountainash.core.capabilities.observations import ObservationOutcome
    assert classify_pytest_report(report, oracle_root=ROOT) is ObservationOutcome.UNEXPECTED_IMPROVEMENT


def test_oracle_expect_call_failure_xpass_requires_pinned_helper_identity(tmp_path):
    code, events, output = _run_pytest(tmp_path, """
from tests.fixtures.call_expectations import expect_call_failure
def test_case():
    with expect_call_failure(
        reason="known call defect",
        errors=(ValueError,),
    ):
        pass
""")
    _expect_exit(code, 1, output)
    report = _reports(events, "call")[0]
    assert report["outcome"] == "failed"
    from scripts.dependency_verification.worker import classify_pytest_report
    from mountainash.core.capabilities.observations import ObservationOutcome
    assert classify_pytest_report(report, oracle_root=ROOT) is ObservationOutcome.UNEXPECTED_IMPROVEMENT



def test_unrelated_helper_body_failure_is_not_classified_as_xpass(tmp_path):
    code, events, output = _run_pytest(tmp_path, """
from tests.fixtures.call_expectations import expect_call_failure
def test_case():
    with expect_call_failure(
        reason="known call defect",
        errors=(ValueError,),
    ):
        raise AssertionError("unrelated operation failure")
""")
    _expect_exit(code, 1, output)
    report = _reports(events, "call")[0]
    assert report.get("longrepr") and "unrelated operation failure" in report["longrepr"]
    from scripts.dependency_verification.worker import classify_pytest_report
    from mountainash.core.capabilities.observations import ObservationOutcome
    assert classify_pytest_report(report, oracle_root=ROOT) is ObservationOutcome.FAIL


def test_parametrized_backend_cases_are_started_with_exact_metadata(tmp_path):
    code, events, output = _run_pytest(tmp_path, """
import pytest
@pytest.mark.parametrize("backend_name", ["ibis-duckdb", "ibis-sqlite"])
def test_case(backend_name):
    assert backend_name
""")
    _expect_exit(code, 0, output)
    started = {event["nodeid"] for event in events if event.get("event") == "started"}
    assert started == {
        "test_case.py::test_case[ibis-duckdb]",
        "test_case.py::test_case[ibis-sqlite]",
    }
    metadata = {event["nodeid"]: event["backend_parameters"] for event in events if event.get("event") == "case_metadata"}
    assert metadata["test_case.py::test_case[ibis-duckdb]"] == {"backend_name": "ibis-duckdb"}
    assert metadata["test_case.py::test_case[ibis-sqlite]"] == {"backend_name": "ibis-sqlite"}

def test_conditional_skip_is_retained_without_zero_skip_gate(tmp_path):
    code, events, output = _run_pytest(tmp_path, """
import pytest
@pytest.mark.skipif(True, reason='platform unavailable')
def test_case():
    assert False
""")
    _expect_exit(code, 0, output)
    assert _reports(events, "setup")[0]["outcome"] == "skipped"
    from scripts.dependency_verification.worker import classify_pytest_report
    from mountainash.core.capabilities.observations import ObservationOutcome
    assert classify_pytest_report(_reports(events, "setup")[0], oracle_root=ROOT) is ObservationOutcome.SKIPPED
    assert _reports(events, "call") == []


def test_collection_import_error_is_not_a_pass(tmp_path):
    code, events, output = _run_pytest(tmp_path, "import module_that_does_not_exist\ndef test_case(): pass\n")
    _expect_exit(code, 2, output)
    assert any(event.get("event") == "collection" and event.get("outcome") == "failed" for event in events)


def test_interruption_keeps_completed_witness_journal(tmp_path):
    case = tmp_path / "test_case.py"
    journal = tmp_path / "events.jsonl"
    case.write_text("def test_done(): pass\ndef test_interrupt():\n    import os, signal\n    os.kill(os.getpid(), signal.SIGINT)\n")
    env = dict(os.environ)
    for key in ("PYTEST_ADDOPTS", "PYTHONPATH", "MA_BACKEND_SCOPE", "COVERAGE_PROCESS_START", "COVERAGE_FILE"):
        env.pop(key, None)
    env["PYTHONPATH"] = str(ROOT)
    command = [
        sys.executable,
        "-m",
        "pytest",
        "-p",
        "scripts.dependency_verification.pytest_events",
        f"--ma-journal={journal}",
        "-q",
        str(case),
    ]
    process = subprocess.run(command, cwd=ROOT, env=env, text=True, capture_output=True)
    events = [json.loads(line) for line in journal.read_text().splitlines()] if journal.exists() else []
    assert process.returncode != 0, process.stdout + process.stderr
    assert any(event.get("event") == "report" and event.get("phase") == "call" and event.get("nodeid", "").endswith("test_done") and event.get("outcome") == "passed" for event in events)
    assert any(event.get("event") == "interrupted" for event in events), process.stdout + process.stderr
