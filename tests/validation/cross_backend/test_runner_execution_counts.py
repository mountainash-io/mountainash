"""Validation runs expose logical execution counts (item 375)."""
import pytest

import mountainash as ma
from fixtures.backend_registry import ALL_BACKENDS
from mountainash.validation import RowRule, ValidationRunner

DATA = {"id": [1, 2, 3, 4], "x": [1, 2, 3, 4]}
N = 20
KEYS = {"source_prepare", "result_fetch", "transfer", "diagnostic_view"}


def _checks(failing):
    return [
        RowRule(id=f"c{i}", expr=(ma.col("x") > 100) if i < failing else (ma.col("x") > 0))
        for i in range(N)
    ]


@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
@pytest.mark.parametrize("failing", [0, 10, 20])
def test_run_counts(backend_name, failing, backend_factory):
    data = backend_factory.create(DATA, backend_name)
    result = ValidationRunner().validate_relation(ma.relation(data), _checks(failing))
    assert result.execution_counts == {
        "source_prepare": 1, "result_fetch": N + failing, "transfer": 0, "diagnostic_view": 0,
    }


def test_outer_collector_sees_run(backend_factory):
    data = backend_factory.create(DATA, "polars")
    with ma.observe_executions() as outer:
        result = ValidationRunner().validate_relation(ma.relation(data), _checks(1))
    assert outer.counts == result.execution_counts


def test_preparation_failure_still_reports_counts(backend_factory):
    data = backend_factory.create(DATA, "polars")
    checks = [RowRule(id="c", expr=ma.col("x") > 0)]
    plan_breaking = ma.relation(data).with_columns(ma.col("missing").alias("y"))
    result = ValidationRunner().validate_relation(plan_breaking, checks)
    assert set(result.execution_counts) == KEYS
    assert result.check_summaries["status"].to_list() == ["error"]


def test_hand_built_result_defaults_empty():
    from mountainash.validation.result import ValidationResult

    assert ValidationResult(passes=True, validator_name="v").execution_counts == {}


@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_dag_results_attribute_every_execution(backend_name, backend_factory):
    from mountainash.relations.dag import RelationDAG

    dag = RelationDAG()
    dag.add("a", ma.relation(backend_factory.create(DATA, backend_name)))
    dag.add("b", ma.relation(backend_factory.create(DATA, backend_name)))
    with ma.observe_executions() as outer:
        result = ValidationRunner().validate_dag(dag, {"a": _checks(0), "b": _checks(5)})
    per_result = [result.results["a"], result.results["b"], result.fk_result]
    assert result.results["a"].execution_counts["result_fetch"] == N
    assert result.results["b"].execution_counts["result_fetch"] == N + 5
    assert {k: sum(r.execution_counts[k] for r in per_result) for k in KEYS} == outer.counts


def test_dag_fail_fast_fk_result_has_all_keys(backend_factory):
    from mountainash.relations.dag import RelationDAG

    dag = RelationDAG()
    dag.add("a", ma.relation(backend_factory.create(DATA, "polars")))
    result = ValidationRunner().validate_dag(dag, {"a": _checks(1)}, fail_fast=True)
    assert result.fk_result.execution_counts == dict.fromkeys(KEYS, 0)
