"""A DAG resource that is an untouched snapshot is not prepared again (item 435).

Polars + Ibis-DuckDB only: the assertions compare with native instrumentation
(owned copies, collects), which is backend-specific (spec, Tests).
"""
import ibis
import polars as pl
import pytest

import mountainash as ma
from mountainash.relations.dag import RelationDAG
from mountainash.validation import RowRule, ValidationRunner

DATA = {"id": [1, 2, 3], "x": [1, 2, 3]}
CHECKS = [RowRule(id="c", expr=ma.col("x") > 0)]


@pytest.fixture
def native(monkeypatch):
    import mountainash.relations.core.owned_copy as owned_copy

    seen = {"copies": 0, "collects": 0}
    orig_copy, orig_collect = owned_copy.owned_ibis_table, pl.LazyFrame.collect

    def copy(expr):
        seen["copies"] += 1
        return orig_copy(expr)

    def collect(self, *a, **k):
        seen["collects"] += 1
        return orig_collect(self, *a, **k)

    monkeypatch.setattr(owned_copy, "owned_ibis_table", copy)
    monkeypatch.setattr(pl.LazyFrame, "collect", collect)
    return seen


def _source(kind, con=None):
    if kind == "polars":
        return pl.DataFrame(DATA)
    return (con or ibis.duckdb.connect()).create_table("t", pl.DataFrame(DATA).to_arrow())


def _rows(value):
    if isinstance(value, pl.LazyFrame):
        value = value.collect()
    if not isinstance(value, pl.DataFrame):
        value = pl.from_arrow(value.to_pyarrow())
    return value.sort("id").to_dict(as_series=False)


@pytest.mark.parametrize("kind", ["polars", "duckdb"])
def test_snapshot_resource_validates_without_preparation(kind, native):
    captured = ma.relation(_source(kind)).snapshot()
    native.update(copies=0, collects=0)
    dag = RelationDAG()
    dag.add("s", captured)
    result = ValidationRunner().validate_dag(dag, {"s": CHECKS})
    assert result.results["s"].passes
    # Ibis reads the captured table once into the logical snapshot.
    assert result.results["s"].execution_counts["source_prepare"] == (1 if kind == "duckdb" else 0)
    assert native["copies"] == 0
    # Polars: the single check's own collect only; no validation collect.
    assert native["collects"] == (1 if kind == "polars" else 0)


@pytest.mark.parametrize("kind", ["polars", "duckdb"])
def test_snapshot_resource_collects_and_joins(kind, native):
    con = ibis.duckdb.connect() if kind == "duckdb" else None
    captured = ma.relation(_source(kind, con)).snapshot()
    other = (
        pl.DataFrame({"id": [1, 2, 3], "y": [7, 8, 9]}).lazy() if kind == "polars"
        else con.create_table("o", pl.DataFrame({"id": [1, 2, 3], "y": [7, 8, 9]}).to_arrow())
    )
    native.update(copies=0)
    dag = RelationDAG()
    dag.add("s", captured)
    dag.add("o", ma.relation(other))
    dag.add("j", dag.ref("o").join(dag.ref("s"), on="id"))
    assert _rows(dag.collect("s")) == DATA
    assert native["copies"] == 0
    assert _rows(dag.collect("j")) == {"id": [1, 2, 3], "y": [7, 8, 9], "x": [1, 2, 3]}
    result = ValidationRunner().validate_dag(dag, {"s": CHECKS, "j": CHECKS})
    assert result.passes
    assert result.results["s"].execution_counts["source_prepare"] == (1 if kind == "duckdb" else 0)


def test_snapshot_resource_on_another_connection_is_prepared(native):
    captured = ma.relation(_source("duckdb")).snapshot()
    other = ibis.duckdb.connect()
    native.update(copies=0)
    dag = RelationDAG()
    dag.add("s", captured)
    result = dag.collect("s", target=other)
    assert _rows(result) == DATA
    assert native["copies"] == 1
