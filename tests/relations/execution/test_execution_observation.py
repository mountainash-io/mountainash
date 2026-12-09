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
