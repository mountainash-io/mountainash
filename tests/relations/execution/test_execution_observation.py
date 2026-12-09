"""Execution observation (item 375)."""
import logging
import threading

import pytest

import mountainash as ma
from mountainash.core.constants import CONST_BACKEND
from mountainash.relations.core.execution.observation import (
    KINDS, ExecutionEvent, observe_executions, record,
)


def test_counts_have_all_kinds_and_total():
    with observe_executions() as obs:
        record("result_fetch", CONST_BACKEND.POLARS, "polars")
        record("transfer", CONST_BACKEND.IBIS, "ibis-duckdb")
    assert obs.counts == {"source_prepare": 0, "result_fetch": 1, "transfer": 1, "diagnostic_view": 0}
    assert obs.total == 2
    assert obs.events == (
        ExecutionEvent("result_fetch", CONST_BACKEND.POLARS, "polars"),
        ExecutionEvent("transfer", CONST_BACKEND.IBIS, "ibis-duckdb"),
    )
    assert tuple(obs.counts) == KINDS


def test_nested_collectors_both_record():
    with observe_executions() as outer:
        record("result_fetch", CONST_BACKEND.POLARS, "polars")
        with observe_executions() as inner:
            record("transfer", CONST_BACKEND.POLARS, "polars")
    assert inner.total == 1
    assert outer.total == 2


def test_no_collector_records_nothing_but_logs(caplog):
    with caplog.at_level(logging.DEBUG, logger="mountainash.relations.execution"):
        record("result_fetch", CONST_BACKEND.POLARS, "polars")
    assert "execution kind=result_fetch" in caplog.text
    with observe_executions() as obs:
        pass
    assert obs.total == 0


def test_collector_reset_on_exception():
    with pytest.raises(RuntimeError):
        with observe_executions() as obs:
            raise RuntimeError
    record("result_fetch", CONST_BACKEND.POLARS, "polars")
    assert obs.total == 0


def test_thread_isolation():
    seen = {}

    def other():
        record("result_fetch", CONST_BACKEND.POLARS, "polars")

    with observe_executions() as obs:
        t = threading.Thread(target=other)
        t.start()
        t.join()
        seen["total"] = obs.total
    assert seen["total"] == 0


def test_top_level_export():
    assert ma.observe_executions is observe_executions


# -- recording points: ground truth ----------------------------------------
# Polars + Ibis-DuckDB only: these compare observed counts with native
# instrumentation, which is backend-specific (spec, Testing).

import ibis  # noqa: E402
import polars as pl  # noqa: E402


@pytest.fixture
def native_truth(monkeypatch):
    from ibis.backends.duckdb import Backend as DuckDB

    truth = {"n": 0}
    orig_collect, orig_rel = pl.LazyFrame.collect, DuckDB._to_duckdb_relation

    def collect(self, *a, **k):
        truth["n"] += 1
        return orig_collect(self, *a, **k)

    def rel(self, *a, **k):
        truth["n"] += 1
        return orig_rel(self, *a, **k)

    monkeypatch.setattr(pl.LazyFrame, "collect", collect)
    monkeypatch.setattr(DuckDB, "_to_duckdb_relation", rel)
    return truth


DATA = {"id": [1, 2], "x": [3, 4]}


def _source(kind):
    if kind == "polars":
        return pl.DataFrame(DATA)
    return ibis.duckdb.connect().create_table("t", pl.DataFrame(DATA).to_arrow())


def _observe(fn):
    with observe_executions() as obs:
        fn()
    return obs


@pytest.mark.parametrize("kind", ["polars", "ibis-duckdb"])
@pytest.mark.parametrize(
    "terminal", ["to_polars", "collect", "to_pyarrow", "to_pandas", "to_ibis", "to_dicts"],
)
def test_terminal_counts_equal_native_truth(kind, terminal, native_truth):
    rel = ma.relation(_source(kind)).filter(ma.col("x") > 0)
    obs = _observe(lambda: getattr(rel, terminal)())
    assert obs.total == native_truth["n"]
    assert obs.counts["transfer"] == 0


@pytest.mark.parametrize(
    ("left", "right", "terminal", "expected"),
    [
        ("polars", "ibis-duckdb", "to_polars", {"transfer": 1, "result_fetch": 1}),
        ("polars", "ibis-duckdb", "collect", {"transfer": 1, "result_fetch": 1}),
        ("ibis-duckdb", "polars", "collect", {"transfer": 1, "result_fetch": 0}),
    ],
)
def test_cross_backend_join_transfers(left, right, terminal, expected, native_truth):
    rel = ma.relation(_source(left)).join(ma.relation(_source(right)), on="id")
    obs = _observe(lambda: getattr(rel, terminal)())
    assert {k: obs.counts[k] for k in expected} == expected
    assert obs.total == native_truth["n"]


def test_ibis_collect_is_deferred():
    obs = _observe(lambda: ma.relation(_source("ibis-duckdb")).collect())
    assert obs.total == 0


def test_result_unchanged_without_collector():
    rel = ma.relation(_source("polars"))
    assert rel.to_polars().equals(pl.DataFrame(DATA))
