"""Subprocess contracts for verification-only pytest outcome capture."""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest
pytest_plugins = ["pytester"]


ROOT = Path(__file__).resolve().parents[2]
PLUGIN = ROOT / "tests" / "plugins" / "outcome_classes.py"


def _outcome_module():
    spec = importlib.util.spec_from_file_location("outcome_classes_contract", PLUGIN)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run_pytest(pytester, test_source: str, *, extra: str = "", setup=None, oracle_root=None, conftest_source=None):
    """Run pytest with a uniquely imported plugin in a child interpreter."""
    pytester.makepyfile(test_case=test_source)
    if conftest_source is not None:
        pytester.makeconftest(conftest_source)
    output = pytester.path / "verification-events.jsonl"
    setup_path = pytester.path / "setup.json"
    if setup is not None:
        setup_path.write_text(json.dumps(setup), encoding="utf-8")
    oracle_root = Path(oracle_root or ROOT).resolve()
    runner = pytester.path / "run_verification.py"
    runner.write_text(
        "import importlib.util, sys\n"
        "from pathlib import Path\n"
        f"plugin_path = Path({str(PLUGIN)!r})\n"
        "spec = importlib.util.spec_from_file_location('verification_plugin_unique', plugin_path)\n"
        "plugin = importlib.util.module_from_spec(spec)\n"
        "sys.modules[spec.name] = plugin\n"
        "spec.loader.exec_module(plugin)\n"
        f"args = ['-q', {str(pytester.path)!r}, '--verification-output', {str(output)!r}, '--verification-oracle-root', {str(oracle_root)!r}]\n"
        + (f"args += {extra!r}.split()\n" if extra else "")
        + (f"args += ['--verification-setup', {str(setup_path)!r}]\n" if setup is not None else "")
        + "import pytest\n"
        + "raise SystemExit(pytest.main(args, plugins=[plugin]))\n",
        encoding="utf-8",
    )
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(ROOT / "src"), str(ROOT), env.get("PYTHONPATH", "")]))
    for key in (
        "COVERAGE_PROCESS_START", "COVERAGE_PROCESS_CONFIG", "COVERAGE_FILE",
        "COV_CORE_SOURCE", "COV_CORE_CONFIG", "COV_CORE_DATAFILE", "COV_CORE_CONTEXT",
    ):
        env.pop(key, None)
    result = subprocess.run(
        [sys.executable, str(runner)], cwd=pytester.path, env=env,
        text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=20,
    )
    events = [json.loads(line) for line in output.read_text().splitlines()] if output.exists() else []
    return result, events


def _classes(events):
    return {event["nodeid"]: event["class"] for event in events if event.get("event") == "outcome"}


def test_subprocess_classifies_real_pytest_outcomes_and_preserves_exit_status(pytester):
    result, events = _run_pytest(pytester, '''
import pytest

def test_plain_pass():
    assert 2 + 2 == 4

def test_plain_failure():
    assert 2 + 2 == 5

@pytest.mark.xfail(reason="documented limitation", strict=True)
def test_strict_xfail():
    assert False

@pytest.mark.xfail(reason="fixed upstream", strict=True)
def test_strict_xpass():
    assert True

def test_optional_skip():
    pytest.skip("optional local tool unavailable")
''')
    classes = _classes(events)
    assert classes["test_case.py::test_plain_pass"] == "pass"
    assert classes["test_case.py::test_plain_failure"] == "fail"
    assert classes["test_case.py::test_strict_xfail"] == "expected_limitation"
    assert classes["test_case.py::test_strict_xpass"] == "unexpected_improvement"
    assert classes["test_case.py::test_optional_skip"] == "skipped"
    assert result.returncode == 1
    completion = next(event for event in events if event.get("event") == "completion")
    assert completion["exit_status"] == result.returncode


def test_required_setup_skip_is_not_misreported_as_optional_skip(pytester):
    result, events = _run_pytest(
        pytester,
        'import pytest\ndef test_requires_declared_dependency():\n    pytest.skip("dependency unavailable")\n',
        setup={"required_failures": [{"kind": "distribution", "name": "not-installed", "reason": "required", "required": True, "status": "missing"}]},
    )
    classes = _classes(events)
    assert classes["test_case.py::test_requires_declared_dependency"] == "setup_failure"
    assert result.returncode == 0


def test_teardown_failure_overrides_call_stage_pass(pytester):
    result, events = _run_pytest(pytester, '''
import pytest

@pytest.fixture
def resource():
    yield object()
    raise RuntimeError("teardown broke")

def test_call_pass_teardown_fails(resource):
    assert resource is not None
''')
    classes = _classes(events)
    assert classes["test_case.py::test_call_pass_teardown_fails"] == "fail"
    assert result.returncode == 1
    phases = [event.get("when") for event in events if event.get("event") == "report" and event.get("nodeid") == "test_case.py::test_call_pass_teardown_fails"]
    assert phases == ["setup", "call", "teardown"]


def test_real_pytest_timeout_is_structurally_classified(pytester):
    result, events = _run_pytest(
        pytester,
        'import time\ndef test_slow_case():\n    time.sleep(2)\n',
        extra="-p timeout --timeout=0.1",
    )
    classes = _classes(events)
    assert classes["test_case.py::test_slow_case"] == "inconclusive"
    assert result.returncode != 0
    completion = next(event for event in events if event.get("event") == "completion")
    assert completion["exit_status"] == result.returncode
    timeout_report = next(event for event in events if event.get("event") == "report" and event.get("when") == "call")
    assert timeout_report["exception"]["type"]
    assert timeout_report["exception"]["module"]
    assert timeout_report["exception"]["frames"]

def test_test_code_importerror_stays_a_semantic_failure(pytester):
    result, events = _run_pytest(pytester, '''
def test_ordinary_test_importerror():
    raise ImportError("broken test implementation")
''')
    assert result.returncode == 1
    outcomes = _classes(events)
    assert outcomes["test_case.py::test_ordinary_test_importerror"] == "fail"



def test_missing_module_from_fixture_setup_is_inconclusive(pytester):
    result, events = _run_pytest(
        pytester,
        """
def test_fixture_requirement(missing_fixture):
    assert missing_fixture
""",
        conftest_source="""
import pytest

@pytest.fixture
def missing_fixture():
    import mountainash_verification_missing_fixture_canary
""",
    )
    assert result.returncode == 1
    assert _classes(events)["test_case.py::test_fixture_requirement"] == "inconclusive"
    setup_report = next(event for event in events if event.get("event") == "report" and event.get("when") == "setup")
    assert setup_report["exception"]["type"] == "ModuleNotFoundError"
    assert setup_report["exception"]["frames"]

def test_collector_failure_is_recorded_without_a_test_node(pytester):
    result, events = _run_pytest(pytester, '''def test_invalid(:
    pass
''')
    assert result.returncode != 0
    assert _classes(events) == {}
    assert any(event.get("event") == "collection" and event.get("outcome") == "failed" for event in events)


def test_backend_boundary_filters_selectors_aliases_and_keeps_unparametrized(pytester):
    source = '''
import pytest

@pytest.mark.parametrize("backend_name", ["polars", "narwhals-polars", "narwhals", "ibis-duckdb", "ibis"])
def test_backend(backend_name):
    assert backend_name

@pytest.mark.parametrize("temporal_backend_name", ["polars", "ibis-duckdb", "ibis"])
def test_temporal(temporal_backend_name):
    assert temporal_backend_name

@pytest.mark.parametrize("backend", ["polars", "narwhals", "ibis"])
def test_legacy(backend):
    assert backend

def test_unparametrized():
    assert True
'''
    result, events = _run_pytest(pytester, source, extra="--verification-backends narwhals-polars,polars")
    assert result.returncode == 0
    outcomes = _classes(events)
    selected = set(outcomes)
    assert "test_case.py::test_backend[narwhals]" in selected
    assert "test_case.py::test_backend[narwhals-polars]" in selected
    assert "test_case.py::test_legacy[narwhals]" in selected
    assert "test_case.py::test_backend[ibis]" not in selected
    assert "test_case.py::test_temporal[ibis]" not in selected
    assert "test_unparametrized" in " ".join(selected)
    excluded = [event for event in events if event.get("event") == "deselected"]
    assert any("test_case.py::test_backend[ibis]" in event["nodeid"] for event in excluded)


def test_backend_boundary_keeps_ibis_alias_and_excludes_both_narwhals_forms(pytester):
    result, events = _run_pytest(
        pytester,
        'import pytest\n@pytest.mark.parametrize("backend_name", ["ibis-duckdb", "ibis", "narwhals", "narwhals-polars"])\ndef test_matrix(backend_name):\n    assert backend_name\n',
        extra="--verification-backends ibis-duckdb",
    )
    assert result.returncode == 0
    selected = set(_classes(events))
    assert "test_case.py::test_matrix[ibis]" in selected
    assert "test_case.py::test_matrix[ibis-duckdb]" in selected
    assert not any("narwhals" in nodeid for nodeid in selected)


def test_polars_only_boundary_excludes_both_unrelated_legacy_aliases(pytester):
    result, events = _run_pytest(
        pytester,
        'import pytest\n@pytest.mark.parametrize("backend", ["polars", "narwhals", "ibis"])\ndef test_matrix(backend):\n    assert backend\n\ndef test_unparametrized():\n    assert True\n',
        extra="--verification-backends polars",
    )
    assert result.returncode == 0
    selected = set(_classes(events))
    assert "test_case.py::test_matrix[polars]" in selected
    assert "test_case.py::test_unparametrized" in selected
    assert "test_case.py::test_matrix[narwhals]" not in selected
    assert "test_case.py::test_matrix[ibis]" not in selected


def test_backend_labels_come_from_selected_oracle_root(pytester):
    oracle_root = pytester.path / "selected-oracle"
    registry_path = oracle_root / "tests" / "fixtures" / "backend_registry.py"
    registry_path.parent.mkdir(parents=True)
    registry_path.write_text("REGISTRY = {'oracle-only': object()}\n", encoding="utf-8")
    result, events = _run_pytest(
        pytester,
        """
import pytest
@pytest.mark.parametrize("backend", ["oracle-only", "polars"])
def test_matrix(backend):
    assert backend
""",
        extra="--verification-backends oracle-only",
        oracle_root=oracle_root,
    )
    assert result.returncode == 0
    selected = set(_classes(events))
    assert "test_case.py::test_matrix[oracle-only]" in selected
    assert "test_case.py::test_matrix[polars]" not in selected

def test_unknown_requested_backend_is_configuration_failure(pytester):
    result, events = _run_pytest(
        pytester,
        'def test_unparametrized():\n    assert True\n',
        extra="--verification-backends imaginary-backend",
    )
    assert result.returncode != 0
    assert any(event.get("event") == "configuration_error" for event in events)



def test_finalize_keeps_original_exit_for_interrupted_partial_journal():
    finalize_events = _outcome_module().finalize_events
    final = finalize_events(
        [
            {"event": "setup_fact", "required": True, "status": "missing", "kind": "distribution", "name": "not-installed"},
            {"event": "report", "nodeid": "test_first.py::test_done", "when": "teardown", "outcome": "passed"},
            {"event": "outcome", "nodeid": "test_first.py::test_done", "class": "pass"},
        ],
        exit_status=2,
        interrupted="hard_exit",
    )
    assert final["exit_status"] == 2
    assert final["interrupted"] == "hard_exit"
    assert final["outcomes"]["test_first.py::test_done"] == "pass"
    assert final["incomplete"] is True
    assert final["setup_facts"] == [{"event": "setup_fact", "required": True, "status": "missing", "kind": "distribution", "name": "not-installed"}]


def test_process_exit_preserves_completed_outcome_without_junit(pytester):
    result, events = _run_pytest(pytester, '''
import os

def test_a_completed_before_exit():
    assert True

def test_b_exit_abruptly():
    os._exit(17)
''')
    assert result.returncode == 17
    assert _classes(events)["test_case.py::test_a_completed_before_exit"] == "pass"
    final = _outcome_module().finalize_events(events, result.returncode, "hard_exit")
    assert final["exit_status"] == 17
    assert final["outcomes"]["test_case.py::test_a_completed_before_exit"] == "pass"
    assert final["outcomes"]["test_case.py::test_b_exit_abruptly"] == "inconclusive"
    assert final["incomplete"] is True



