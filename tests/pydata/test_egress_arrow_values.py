"""Post-implementation review regressions: Python values read from Arrow match the previous Polars extraction."""
from __future__ import annotations

import datetime as dt

import polars as pl
import pyarrow as pa
import pytest
from pydantic import BaseModel

import mountainash as ma


def oracle(frame: pl.DataFrame) -> list[dict]:
    return frame.rows(named=True)


def test_map_columns_come_out_as_dictionaries_like_polars_rows():
    frame = pl.from_arrow(pa.table({"v": pa.array([[("a", 1)], None, []], type=pa.map_(pa.string(), pa.int64()))}))
    assert ma.relation(frame).to_dicts() == oracle(frame) == [{"v": {"a": 1}}, {"v": None}, {"v": {}}]


def test_a_dictionary_field_of_a_map_column_reaches_pydantic():
    class Model(BaseModel):
        v: dict[str, int]

    frame = pl.from_arrow(pa.table({"v": pa.array([[("a", 1)]], type=pa.map_(pa.string(), pa.int64()))}))
    assert ma.relation(frame).to_pydantic(Model, auto_derive_schema=False) == [Model(v={"a": 1})]


def test_negative_nanosecond_timestamps_round_down_like_polars():
    series = pl.Series("t", [-1, -1500, 1500, None], dtype=pl.Datetime("ns"))
    frame = pl.DataFrame({"t": series})
    assert ma.relation(frame).to_dicts() == oracle(frame)
    assert ma.relation(frame.to_arrow()).to_dicts() == oracle(frame)
    assert ma.relation(frame).to_dicts()[0]["t"] == dt.datetime(1969, 12, 31, 23, 59, 59, 999999)


def test_negative_nanosecond_timestamps_round_down_inside_lists_and_structs():
    frame = pl.DataFrame({
        "l": pl.Series([[-1, 1500], None, []], dtype=pl.List(pl.Datetime("ns"))),
        "s": pl.Series([{"t": -1}, None, {"t": 1500}], dtype=pl.Struct({"t": pl.Datetime("ns")})),
    })
    assert ma.relation(frame).to_dicts() == oracle(frame)
    sliced = pa.table({"v": frame.to_arrow().column("l")}).slice(1)
    assert ma.relation(sliced).to_dicts() == [{"v": None}, {"v": []}]


def test_negative_nanosecond_durations_still_truncate_like_polars():
    frame = pl.DataFrame({"d": pl.Series([-1, -1500, 1500], dtype=pl.Duration("ns"))})
    assert ma.relation(frame).to_dicts() == oracle(frame)


@pytest.mark.parametrize("source", ["dictionary", "map"])
def test_nanosecond_timestamps_inside_dictionaries_and_maps_become_python_datetimes(source):
    if source == "dictionary":
        column = pa.DictionaryArray.from_arrays(pa.array([0, 0]), pa.array([-1], type=pa.timestamp("ns")))
        expected = [dt.datetime(1969, 12, 31, 23, 59, 59, 999999)] * 2
    else:
        column = pa.array([[("a", 1500)]], type=pa.map_(pa.string(), pa.timestamp("ns")))
        expected = [{"a": dt.datetime(1970, 1, 1, 0, 0, 0, 1)}]
    values = [row["v"] for row in ma.relation(pa.table({"v": column})).to_dicts()]
    assert values == expected
    assert type(values[0] if source == "dictionary" else values[0]["a"]) is dt.datetime


@pytest.mark.parametrize("kind", ["map", "fixed-size-list", "large-list", "struct"])
def test_sliced_nested_columns_narrow_only_their_own_values(kind):
    ts = pa.timestamp("ns")
    column = {
        "map": pa.array([[("a", 5)], None, [("b", -1)]], type=pa.map_(pa.string(), ts)),
        "fixed-size-list": pa.array([[5], None, [-1]], type=pa.list_(ts, 1)),
        "large-list": pa.array([[5], None, [-1]], type=pa.large_list(ts)),
        "struct": pa.array([{"t": 5}, None, {"t": -1}], type=pa.struct([("t", ts)])),
    }[kind]
    last = dt.datetime(1969, 12, 31, 23, 59, 59, 999999)
    expected = {
        "map": {"b": last}, "fixed-size-list": [last], "large-list": [last], "struct": {"t": last},
    }[kind]
    values = [row["v"] for row in ma.relation(pa.table({"v": column}).slice(1)).to_dicts()]
    assert values == [None, expected]


def test_an_ordered_dictionary_of_nanosecond_timestamps_keeps_its_ordering_flag():
    column = pa.DictionaryArray.from_arrays(pa.array([0]), pa.array([-1], type=pa.timestamp("ns")), ordered=True)
    assert ma.relation(pa.table({"v": column})).to_dicts() == [{"v": dt.datetime(1969, 12, 31, 23, 59, 59, 999999)}]
