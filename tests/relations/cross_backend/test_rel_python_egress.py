"""Python and frame outputs of a relation use the shared owners on every backend (A3, A6, A7, A9).

The Python collection terminals read the result's own Arrow export (Polars-native results are read
as Polars, so Object columns keep their instances); frame terminals use native endpoints or family
export/import. No terminal hops a non-Polars source through Polars first.
"""
from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass
from typing import Optional

import narwhals as nw
import pandas as pd
import polars as pl
import pytest
from pydantic import BaseModel

import mountainash as ma
from fixtures.backend_registry import ALL_BACKENDS

DATA = {"id": [1, 2, 3], "label": ["a", None, "c"], "score": [1.5, None, 3.0]}
ROWS = [
    {"id": 1, "label": "a", "score": 1.5},
    {"id": 2, "label": None, "score": None},
    {"id": 3, "label": "c", "score": 3.0},
]


@dataclass
class Row:
    id: int
    label: Optional[str] = None
    score: Optional[float] = None


class RowModel(BaseModel):
    id: int
    label: Optional[str] = None
    score: Optional[float] = None


@pytest.fixture
def relation(backend_name, backend_factory):
    return ma.relation(backend_factory.create(DATA, backend_name)).sort("id")


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
class TestPythonTerminalsAgreeOnEveryBackend:
    def test_dicts_and_dictionary_of_lists_and_tuples(self, relation):
        assert relation.to_dicts() == ROWS
        assert relation.to_dict() == {"id": [1, 2, 3], "label": ["a", None, "c"], "score": [1.5, None, 3.0]}
        assert relation.to_tuples() == [(1, "a", 1.5), (2, None, None), (3, "c", 3.0)]

    def test_named_and_typed_named_tuples(self, relation):
        named = relation.to_named_tuples()
        assert [tuple(row) for row in named] == [(1, "a", 1.5), (2, None, None), (3, "c", 3.0)]
        assert named[0]._fields == ("id", "label", "score")
        typed = relation.to_typed_named_tuples()
        assert typed[0].__annotations__ == {"id": int, "label": str, "score": float}

    def test_indexed_collections(self, relation):
        assert relation.to_index_of_dicts("id")[2] == [{"id": 2, "label": None, "score": None}]
        assert relation.to_index_of_tuples(["id"])[3] == [(3, "c", 3.0)]
        assert relation.to_index_of_named_tuples("id")[1][0].label == "a"

    def test_models_are_rebuilt_from_the_same_values(self, relation):
        assert relation.to_dataclasses(Row) == [Row(1, "a", 1.5), Row(2, None, None), Row(3, "c", 3.0)]
        assert relation.to_pydantic(RowModel) == [
            RowModel(id=1, label="a", score=1.5), RowModel(id=2), RowModel(id=3, label="c", score=3.0),
        ]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_temporal_values_arrive_as_python_date_and_datetime(backend_name, backend_factory):
    source = backend_factory.create({"d": [dt.date(2024, 3, 15)], "t": [dt.datetime(2024, 3, 15, 1, 2, 3)]}, backend_name)
    row = ma.relation(source).to_dicts()[0]
    assert type(row["d"]) is dt.date
    assert type(row["t"]) is dt.datetime


def test_a_pandas_result_keeps_its_native_object_and_index_in_series_dictionaries():
    frame = pd.DataFrame({"a": [1.5, 2.5]}, index=pd.Index([10, 20], name="key"))
    series = ma.relation(frame).to_dict_of_series_pandas()
    assert list(series["a"].index) == [10, 20] and series["a"].index.name == "key"


def test_to_narwhals_wraps_native_results_in_place_and_lazy_on_request():
    pandas_backed = ma.relation(pd.DataFrame({"a": [1]})).to_narwhals()
    assert pandas_backed.implementation == nw.Implementation.PANDAS
    polars_backed = ma.relation(pl.DataFrame({"a": [1]})).to_narwhals()
    assert polars_backed.implementation == nw.Implementation.POLARS
    assert isinstance(ma.relation(pl.DataFrame({"a": [1]})).to_narwhals(as_lazy=True), nw.LazyFrame)


def test_to_narwhals_from_ibis_is_polars_backed_and_eager_by_default():
    import ibis

    table = ibis.duckdb.connect().create_table("t", ibis.memtable({"a": [1, 2]}).to_pyarrow())
    frame = ma.relation(table).to_narwhals()
    assert isinstance(frame, nw.DataFrame) and frame.implementation == nw.Implementation.POLARS
    assert frame.to_dict(as_series=False) == {"a": [1, 2]}


def test_python_terminals_read_an_ibis_source_exactly_once():
    import ibis

    connection = ibis.duckdb.connect()
    table = connection.create_table("t", ibis.memtable(DATA).to_pyarrow())
    calls: list[str] = []
    original = type(connection).to_pyarrow

    def counted(self, *args, **kwargs):
        calls.append("to_pyarrow")
        return original(self, *args, **kwargs)

    type(connection).to_pyarrow = counted
    try:
        assert ma.relation(table).to_dicts() == [
            {"id": 1, "label": "a", "score": 1.5},
            {"id": 2, "label": None, "score": None},
            {"id": 3, "label": "c", "score": 3.0},
        ]
    finally:
        type(connection).to_pyarrow = original
    assert calls == ["to_pyarrow"]


def test_a_polars_lazy_source_is_collected_once_for_python_output():
    runs: list[int] = []

    def counted(frame: pl.DataFrame) -> pl.DataFrame:
        runs.append(1)
        return frame

    lazy = pl.LazyFrame(DATA).map_batches(counted)
    assert ma.relation(lazy).to_dicts() == ROWS
    assert len(runs) == 1


class TestObjectColumnsStayNativeAndNeverBecomePointerBytes:
    def test_python_outputs_return_the_original_instances(self):
        marker = uuid.uuid4()
        relation = ma.relation(pl.DataFrame([pl.Series("o", [marker], dtype=pl.Object), pl.Series("n", [1])]))
        assert relation.to_dicts()[0]["o"] is marker
        assert relation.to_tuples()[0][0] is marker
        assert relation.to_dict()["o"][0] is marker
        assert relation.to_named_tuples()[0].o is marker

    def test_a_python_source_with_an_object_column_round_trips_through_to_dicts(self):
        marker = uuid.uuid4()
        assert ma.relation([{"id": marker, "n": 1}]).to_dicts()[0]["id"] is marker

    def test_narwhals_over_polars_keeps_the_object_column(self):
        marker = uuid.uuid4()
        relation = ma.relation(pl.DataFrame([pl.Series("o", [marker], dtype=pl.Object)]))
        assert relation.to_narwhals().to_native()["o"].to_list()[0] is marker
