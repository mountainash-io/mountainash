"""Execution observation (item 375)."""
import logging
import threading

import pytest

import mountainash as ma
from mountainash.core.constants import CONST_BACKEND
from mountainash.relations.core.execution.observation import (
    ExecutionEvent, observe_executions, record,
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



# -- recording points: ground truth ----------------------------------------
# Polars + Ibis-DuckDB only: these compare observed counts with native
# instrumentation, which is backend-specific (spec, Testing).

import ibis  # noqa: E402
import polars as pl  # noqa: E402


@pytest.fixture
def native_truth(monkeypatch):
    from ibis.backends.duckdb import Backend as DuckDB

    truth = {"n": 0}
    orig_collect, orig_sink = pl.LazyFrame.collect, pl.LazyFrame.sink_batches
    orig_rel = DuckDB._to_duckdb_relation

    def collect(self, *a, **k):
        truth["n"] += 1
        return orig_collect(self, *a, **k)

    def sink_batches(self, *a, **k):
        truth["n"] += 1
        return orig_sink(self, *a, **k)

    def rel(self, *a, **k):
        truth["n"] += 1
        return orig_rel(self, *a, **k)

    monkeypatch.setattr(pl.LazyFrame, "collect", collect)
    monkeypatch.setattr(pl.LazyFrame, "sink_batches", sink_batches)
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


TERMINALS = {
    "to_polars": lambda rel: rel.to_polars(),
    "collect": lambda rel: rel.collect(),
    "to_pyarrow": lambda rel: rel.to_pyarrow(),
    "to_pandas": lambda rel: rel.to_pandas(),
    "to_ibis": lambda rel: rel.to_ibis(),
    "to_dicts": lambda rel: rel.to_dicts(),
    "to_narwhals": lambda rel: rel.to_narwhals(),
    "to_narwhals_lazy": lambda rel: rel.to_narwhals(as_lazy=True),
}


@pytest.mark.parametrize("kind", ["polars", "ibis-duckdb"])
@pytest.mark.parametrize("terminal", TERMINALS)
def test_terminal_counts_equal_native_truth(kind, terminal, native_truth):
    rel = ma.relation(_source(kind)).filter(ma.col("x") > 0)
    obs = _observe(lambda: TERMINALS[terminal](rel))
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


def _structured():
    from mountainash.typespec.spec import FieldDefinition, TableSchema
    from mountainash.typespec.universal_types import UniversalType

    spec = TableSchema(
        fields_match="open", fields={"payload": FieldDefinition(type=UniversalType.OBJECT)},
    )
    source = pl.DataFrame({"payload": ['{"a":1,"nested":{"ok":true}}', "{}"]})
    return ma.relation(source).conform(spec, contract={"data_type": "coerce"})


@pytest.mark.parametrize("terminal", ["to_polars", "to_dicts"])
def test_structured_terminal_counts_once(terminal, native_truth):
    obs = _observe(lambda: TERMINALS[terminal](_structured()))
    assert obs.counts["result_fetch"] == 1
    assert obs.total == native_truth["n"] == 1


def test_rejected_collect_records_nothing(native_truth):
    from mountainash.relations.core.errors import LogicalTerminalRequired

    with observe_executions() as obs:
        with pytest.raises(LogicalTerminalRequired):
            _structured().collect()
    assert obs.total == native_truth["n"] == 0


def test_snapshot_and_capture_count_each_evaluation(native_truth):
    rel = ma.relation(_source("polars")).filter(ma.col("x") > 0)
    assert _observe(rel.snapshot).total == native_truth["n"] == 1
    native_truth["n"] = 0
    with ma.materialization_scope() as scope:
        obs = _observe(lambda: scope.capture(rel, rel.filter(ma.col("x") > 3)))
    assert obs.counts["result_fetch"] == native_truth["n"] == 2


def test_fingerprint_counts_once(native_truth):
    rel = ma.relation(_source("polars"))
    obs = _observe(lambda: rel.fingerprint(keys=["id"], columns=["x"]))
    assert obs.counts["result_fetch"] == native_truth["n"] == 1


def test_native_lazy_to_eager_move_counts_transfer(native_truth):
    from mountainash.relations.core.execution.location import ExecutionLocation, IdentityTokens
    from mountainash.relations.core.execution.transport import TransportSession
    from mountainash.relations.core.materialization import ExecutionForm

    destination = ExecutionLocation(
        CONST_BACKEND.NARWHALS, "narwhals-polars", ExecutionForm.EAGER, "bound",
    )
    with TransportSession(IdentityTokens()) as session:
        obs = _observe(lambda: session.transfer_native(
            pl.DataFrame(DATA).lazy().filter(pl.col("x") > 0), destination,
        ))
    assert obs.counts["transfer"] == native_truth["n"] == 1


def test_residue_discharge_counts_source_evaluation():
    from unittest.mock import patch

    from ibis.backends.duckdb import Backend

    from mountainash.core.capabilities import CapabilityLevel, CapabilityRegistry
    from mountainash.core.capabilities.applicability import unbounded
    from mountainash.core.capabilities.declarations import (
        BoundSegment, CapabilityKey, CapabilityPolicyRule, CapabilitySegment, Domain,
    )
    from mountainash.core.capabilities.identity import Dialect, Scope
    from mountainash.core.capabilities.schema import PolicyAction, PolicyConsumer
    from mountainash.expressions.core.expression_system.function_keys.enums import (
        FKEY_MOUNTAINASH_SCALAR_DATETIME as FK,
    )
    from mountainash.typespec.spec import FieldDefinition, TableSchema
    from mountainash.typespec.universal_types import UniversalType

    table = ibis.duckdb.connect().create_table(
        "t", pl.DataFrame({"id": [1], "year": ["2024"]}).to_arrow(),
    )
    spec = TableSchema(fields_match="open", fields={"year": FieldDefinition(type=UniversalType.YEAR)})
    inserts = []
    original_insert = Backend.insert

    def insert(self, *a, **k):
        inserts.append(1)
        return original_insert(self, *a, **k)

    prior = CapabilityRegistry.snapshot()
    try:
        CapabilityRegistry.reset()
        CapabilityRegistry.register_segment(BoundSegment(
            "mountainash.expressions.backends.capabilities.ibis.dialects."
            "ibis_duckdb.extensions_mountainash.datetime",
            Scope(CONST_BACKEND.IBIS, Dialect("ibis-duckdb")),
            CapabilitySegment(Domain.DATETIME, policies=(CapabilityPolicyRule(
                key=CapabilityKey(FK.PARSE_XSD_PARTIAL_DATE, "*"),
                level=CapabilityLevel.UNSUPPORTED,
                message="Null emergence in year parser",
                consumer=PolicyConsumer.RESULT_PROTECTION,
                action=PolicyAction.DETECT_NON_NULL_TO_NULL,
                applicability=unbounded,
            ),)),
        ))
        with (
            ma.capability_policy(ma.CapabilityPolicy.checked()),
            patch.object(Backend, "insert", insert),
        ):
            obs = _observe(lambda: ma.relation(table).conform(spec).select("id").collect())
    finally:
        CapabilityRegistry.restore(prior)
    assert inserts
    assert obs.counts["source_prepare"] == len(inserts)
