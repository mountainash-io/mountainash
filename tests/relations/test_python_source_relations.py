"""Python data as a relation source (acceptance A2, A4, A9): Arrow construction, import and relation use."""
from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass

import polars as pl
import pyarrow as pa
import pytest

import mountainash as ma
from fixtures.backend_registry import ALL_BACKENDS
from mountainash.core.errors import BackendConversionError, PydataConstructionError

ROWS = [{"id": 1, "label": "a", "amount": 1.5}, {"id": 2, "label": None, "amount": None}]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_a_python_source_joins_an_anchor_of_every_backend(backend_name, backend_factory):
    anchor = backend_factory.create({"id": [1, 2, 3], "n": [10, 20, 30]}, backend_name)
    joined = ma.relation(anchor).join(ma.relation(ROWS), on="id", how="inner").to_polars().sort("id")
    assert joined.select("id", "n", "label").to_dicts() == [
        {"id": 1, "n": 10, "label": "a"}, {"id": 2, "n": 20, "label": None},
    ]
    assert joined["amount"].to_list() == [1.5, None]


def test_typed_empty_nested_and_null_values_survive_the_arrow_import():
    rows = [{"tags": [], "meta": {"k": None}, "when": None}, {"tags": ["x", None], "meta": None, "when": None}]
    frame = ma.relation(rows).to_polars()
    assert frame["tags"].to_list() == [[], ["x", None]]
    assert frame["meta"].to_list() == [{"k": None}, None]
    assert frame["when"].dtype == pl.Null


def test_late_values_are_never_lost_or_retyped_by_position():
    rows = [{"v": 1}] * 150 + [{"v": 2.5}, {"v": None, "extra": "late"}]
    frame = ma.relation(rows).to_polars()
    assert frame.schema == {"v": pl.Float64, "extra": pl.String}
    assert frame["v"].to_list()[-2] == 2.5
    assert frame["extra"].to_list()[-1] == "late"


def test_one_row_with_no_columns_is_one_row():
    assert ma.relation([{}]).to_polars().shape == (1, 0)
    assert ma.relation([]).to_polars().shape == (0, 0)


def test_python_objects_stay_original_objects_in_a_relation():
    marker = uuid.uuid4()
    frame = ma.relation([{"id": marker, "n": 1}]).filter(ma.col("n") == 1).to_polars()
    assert frame["id"].to_list()[0] is marker


@pytest.mark.parametrize("terminal", ["to_pyarrow", "to_ibis"])
def test_an_object_source_cannot_leave_polars_as_arrow(terminal):
    with pytest.raises(BackendConversionError):
        getattr(ma.relation([{"id": uuid.uuid4()}]), terminal)()


def test_an_inexact_mix_is_a_typed_error_when_the_relation_executes_not_when_it_is_built():
    relation = ma.relation([{"v": 1}, {"v": "x"}])  # deferred: building raises nothing
    with pytest.raises(PydataConstructionError) as caught:
        relation.to_polars()
    assert (caught.value.column, caught.value.row) == ("v", 1)


@dataclass
class Event:
    id: int
    at: dt.datetime
    clock: dt.time | None = None


def test_dataclass_sources_with_aware_datetimes_and_aware_times():
    aware = dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc)
    frame = ma.relation([Event(1, aware, dt.time(1, tzinfo=dt.timezone.utc)), Event(2, aware)]).to_polars()
    assert frame.schema["at"] == pl.Datetime("us", "UTC")
    assert frame.schema["clock"] == pl.Object
    assert frame["id"].to_list() == [1, 2]


def test_schema_inspection_of_a_dataclass_source_never_reads_its_row_values():
    reads: list[str] = []

    @dataclass
    class Spy:
        id: int
        label: str

        def __getattribute__(self, name):
            if name in ("id", "label"):
                reads.append(name)
            return object.__getattribute__(self, name)

    relation = ma.relation([Spy(1, "a")])
    assert list(relation.schema) == ["id", "label"]
    assert relation.columns == ["id", "label"]
    assert reads == []
    assert relation.to_dicts() == [{"id": 1, "label": "a"}]
    assert reads  # the values are read only when the plan executes


def test_relation_over_an_arrow_table_keeps_a_supplied_connection():
    import ibis

    con = ibis.duckdb.connect()
    table = pa.table({"id": pa.array([], pa.int64()), "label": pa.array([], pa.string())})
    relation = ma.from_arrow(table, target=con)
    assert relation.to_pyarrow().schema.types == [pa.int64(), pa.string()]
    assert relation.compile().get_backend() is con
