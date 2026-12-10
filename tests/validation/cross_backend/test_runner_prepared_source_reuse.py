"""Validating an untouched snapshot reuses it as the prepared source (item 435)."""
import pytest

import mountainash as ma
from fixtures.backend_registry import ALL_BACKENDS
from mountainash.validation import RowRule, ValidationRunner

DATA = {"id": [1, 2, 3, 4], "x": [1, 2, 3, 4]}
N = 5


def _checks(failing=0):
    return [
        RowRule(id=f"c{i}", expr=(ma.col("x") > 100) if i < failing else (ma.col("x") > 0))
        for i in range(N)
    ]


def _summary(result):
    return result.check_summaries.select("check_id", "status", "fail_count").to_dicts()


@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
@pytest.mark.parametrize("failing", [0, 2])
def test_snapshot_is_prepared_once(backend_name, failing, backend_factory):
    source = ma.relation(backend_factory.create(DATA, backend_name))
    expected = ValidationRunner().validate_relation(source, _checks(failing))
    with ma.observe_executions() as outer:
        captured = source.snapshot()
        result = ValidationRunner().validate_relation(captured, _checks(failing))
    # Ibis reads the captured table once into the logical snapshot.
    read = 1 if backend_name.startswith("ibis") else 0
    assert outer.total == 1 + read + N + failing
    assert result.execution_counts["source_prepare"] == read
    assert _summary(result) == _summary(expected)
    assert captured.to_polars().to_dict(as_series=False) == DATA


@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_scope_close_still_releases_after_run(backend_name, backend_factory):
    from mountainash.relations.core.errors import MaterializationScopeClosedError

    source = ma.relation(backend_factory.create(DATA, backend_name))
    with ma.materialization_scope() as scope:
        captured = scope.snapshot(source)
        assert ValidationRunner().validate_relation(captured, _checks()).passes
    with pytest.raises(MaterializationScopeClosedError):
        captured.to_polars()


@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_closed_snapshot_reports_errors(backend_name, backend_factory):
    source = ma.relation(backend_factory.create(DATA, backend_name))
    with ma.materialization_scope() as scope:
        captured = scope.snapshot(source)
    result = ValidationRunner().validate_relation(captured, _checks())
    assert result.check_summaries["status"].to_list() == ["error"] * N
    assert all("MaterializationScopeClosedError" in e for e in result.check_summaries["error"])
    assert result.execution_counts["source_prepare"] == 0


@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_derived_snapshot_is_prepared(backend_name, backend_factory):
    captured = ma.relation(backend_factory.create(DATA, backend_name)).snapshot()
    result = ValidationRunner().validate_relation(captured.filter(ma.col("x") > 1), _checks(2))
    assert result.execution_counts["source_prepare"] == 1
    assert result.check_summaries["fail_count"].to_list() == [3, 3, 0, 0, 0]


@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_plan_conform_is_prepared(backend_name, backend_factory):
    from mountainash.datacontracts.compiler import compile_datacontract
    from mountainash.typespec.spec import FieldDefinition, TableSchema
    from mountainash.typespec.universal_types import UniversalType

    plan = compile_datacontract(TableSchema(fields={
        "id": FieldDefinition(type=UniversalType.INTEGER),
        "x": FieldDefinition(type=UniversalType.INTEGER),
    }))
    captured = ma.relation(backend_factory.create(DATA, backend_name)).snapshot()
    result = ValidationRunner().validate_relation(captured, plan=plan)
    assert result.passes
    assert result.execution_counts["source_prepare"] == 1


# -- native ground truth: Polars + Ibis-DuckDB (spec, Tests) ----------------

import ibis  # noqa: E402
import polars as pl  # noqa: E402


@pytest.fixture
def native_truth(monkeypatch):
    from ibis.backends.duckdb import Backend as DuckDB

    import mountainash.relations.core.owned_copy as owned_copy

    truth = {"queries": 0, "copies": 0}
    orig_collect, orig_rel = pl.LazyFrame.collect, DuckDB._to_duckdb_relation
    orig_copy = owned_copy.owned_ibis_table

    def collect(self, *a, **k):
        truth["queries"] += 1
        return orig_collect(self, *a, **k)

    def rel(self, *a, **k):
        truth["queries"] += 1
        return orig_rel(self, *a, **k)

    def copy(expr):
        truth["copies"] += 1
        return orig_copy(expr)

    monkeypatch.setattr(pl.LazyFrame, "collect", collect)
    monkeypatch.setattr(DuckDB, "_to_duckdb_relation", rel)
    monkeypatch.setattr(owned_copy, "owned_ibis_table", copy)
    return truth


def _native(kind):
    if kind == "polars":
        return pl.DataFrame(DATA)
    return ibis.duckdb.connect().create_table("t", pl.DataFrame(DATA).to_arrow())


@pytest.mark.parametrize("kind", ["polars", "duckdb"])
def test_native_ground_truth(kind, native_truth):
    source = _native(kind)
    native_truth.update(queries=0, copies=0)
    captured = ma.relation(source).snapshot()
    native_truth.update(queries=0)
    with ma.observe_executions() as obs:
        ValidationRunner().validate_relation(captured, _checks(2))
    read = 1 if kind == "duckdb" else 0  # logical-snapshot read of the table
    assert obs.total == native_truth["queries"] == read + N + 2
    assert native_truth["copies"] == (1 if kind == "duckdb" else 0)  # the snapshot's own


def test_duckdb_source_stays_in_place():
    from mountainash.relations.core.materialization import MaterializationScope
    from mountainash.validation.prepared import prepare_validation_input

    from mountainash.core.capabilities.policy import _new_execution_context

    captured = ma.relation(_native("duckdb")).snapshot()
    leaf = captured._node.dataframe
    scope = MaterializationScope()
    try:
        prepared = prepare_validation_input(
            captured, scope=scope, execution_context=_new_execution_context(leaf),
        )
    finally:
        scope.close()
    assert prepared.native.value is leaf
    assert prepared.native.value_identity.family.value == "ibis"


def test_backend_override_is_not_reused():
    captured = ma.relation(_native("duckdb")).snapshot()
    result = ValidationRunner().validate_relation(captured, _checks(2), backend="polars")
    assert result.execution_counts["source_prepare"] == 1
    assert result.check_summaries["fail_count"].to_list()[:2] == [4, 4]
