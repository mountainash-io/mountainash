"""The §12.3 construction outcome table (acceptance A11).

This module is also the upgrade gate for Polars and PyArrow: it asserts outcomes only,
so a library bump that changes any row fails here. Every row runs through every input
shape; Task 4 extends ``SHAPES`` to all handlers. Change a row only with an owner decision.
"""
from __future__ import annotations

import datetime as dt
import enum
import math
import pathlib
import uuid
import zoneinfo
from decimal import Decimal

import numpy as np
import polars as pl
import pyarrow as pa
import pytest

from mountainash.core.errors import PydataConstructionError
from mountainash.pydata.ingress import arrow_construction
from mountainash.pydata.ingress.arrow_construction import build_table, rows_to_columns

UTC = dt.timezone.utc
LONDON = zoneinfo.ZoneInfo("Europe/London")
NAIVE = dt.datetime(2020, 1, 1, 12)
AWARE = dt.datetime(2020, 1, 1, 12, tzinfo=UTC)


class Color(enum.Enum):
    RED = 1


def construct(shape: str, values: list, declared=None):
    """Deliver ``values`` as column ``v`` through ``shape``; returns (result, column name)."""
    if shape == "columns":
        return build_table({"v": values}, len(values), declared), "v"
    if shape == "rows":
        columns, count = rows_to_columns([{"v": value} for value in values])
        return build_table(columns, count, declared), "v"
    raise AssertionError(shape)


SHAPES = ("columns", "rows")


def normalised(values: list) -> list:
    return ["nan" if isinstance(v, float) and math.isnan(v) else v for v in values]


INFERRED = [
    pytest.param([1, None, 3], pa.int64(), [1, None, 3], id="ints-with-nulls"),
    pytest.param([1] * 200 + [2.5], pa.float64(), [1.0] * 200 + [2.5], id="late-float-after-200-ints"),
    pytest.param([float("nan"), None, 1.0], pa.float64(), ["nan", None, 1.0], id="nan-and-null-stay-distinct"),
    pytest.param([True, None, False], pa.bool_(), [True, None, False], id="bool-only"),
    pytest.param(["a", None, "é"], pa.string(), ["a", None, "é"], id="text-only"),
    pytest.param([b"a", None], pa.binary(), [b"a", None], id="bytes-only"),
    pytest.param([Decimal("1.23"), Decimal("45.6")], pa.decimal128(4, 2), [Decimal("1.23"), Decimal("45.6")],
                 id="decimal-smallest-precision"),
    pytest.param([Decimal("0.05"), Decimal("100")], pa.decimal128(5, 2), [Decimal("0.05"), Decimal("100")],
                 id="decimal-scale-from-one-value-digits-from-another"),
    pytest.param([Decimal("1.23"), 123], pa.decimal128(5, 2), [Decimal("1.23"), Decimal("123")], id="decimal-and-int"),
    pytest.param([Decimal(10) ** 39], pa.decimal256(40, 0), [Decimal(10) ** 39], id="decimal-above-38-digits"),
    pytest.param([dt.date(2020, 1, 1)], pa.date32(), [dt.date(2020, 1, 1)], id="date"),
    pytest.param([dt.time(1, 2, 3)], pa.time64("us"), [dt.time(1, 2, 3)], id="naive-time"),
    pytest.param([dt.timedelta(days=1)], pa.duration("us"), [dt.timedelta(days=1)], id="timedelta"),
    pytest.param([NAIVE], pa.timestamp("us"), [NAIVE], id="naive-datetime"),
    pytest.param([AWARE, None], pa.timestamp("us", tz="UTC"), [AWARE, None], id="aware-one-zone"),
    pytest.param([dt.datetime(2020, 1, 1, tzinfo=dt.timezone(dt.timedelta(hours=5)))],
                 pa.timestamp("us", tz="+05:00"), [dt.datetime(2019, 12, 31, 19, tzinfo=UTC)],
                 id="aware-one-offset-keeps-the-offset"),
    pytest.param([np.int32(1), None], pa.int32(), [1, None], id="numpy-int32"),
    pytest.param([np.int32(1), 2], pa.int64(), [1, 2], id="numpy-and-python-int-promote"),
    pytest.param([[1], [2.5]], pa.list_(pa.float64()), [[1.0], [2.5]], id="nested-list-promotion"),
    pytest.param([[1, None], None, []], pa.list_(pa.int64()), [[1, None], None, []], id="list-null-element-null-and-empty"),
    pytest.param([{"b": 1}, {"a": 2, "b": 3}], pa.struct([("b", pa.int64()), ("a", pa.int64())]),
                 [{"b": 1, "a": None}, {"b": 3, "a": 2}], id="struct-keys-union-first-seen-order"),
    pytest.param([None, None], pa.null(), [None, None], id="all-null"),
]


@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("values, expected_type, expected", INFERRED)
def test_undeclared_column_follows_the_table(shape, values, expected_type, expected):
    result, name = construct(shape, values)
    assert isinstance(result, pa.Table)
    column = result.column(name)
    assert column.type == expected_type
    assert normalised(column.to_pylist()) == expected


ERRORS = [
    pytest.param([1.5, 2**53 + 1], int, 1, id="int-beyond-2-53-with-float"),
    pytest.param([1, 2**63], int, 1, id="int-at-or-above-2-63"),
    pytest.param([True, 1], int, 1, id="bool-and-int"),
    pytest.param([1, "002", None], str, 1, id="text-and-number"),
    pytest.param([b"a", "b"], str, 1, id="bytes-and-text"),
    pytest.param([None, Decimal("NaN")], Decimal, 1, id="decimal-nan"),
    pytest.param([Decimal("1"), 1.5], float, 1, id="decimal-and-float"),
    pytest.param([Decimal(10) ** 80], Decimal, 0, id="decimal-beyond-decimal256"),
    pytest.param([AWARE, dt.datetime(2020, 1, 1, 12, tzinfo=LONDON)], dt.datetime, 1, id="aware-in-two-zones"),
    pytest.param([NAIVE, AWARE], dt.datetime, 1, id="naive-and-aware"),
    pytest.param([dt.date(2020, 1, 1), NAIVE], dt.datetime, 1, id="date-and-datetime"),
]


@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("values, python_type, row", ERRORS)
def test_unrepresentable_mix_is_a_typed_error_naming_column_type_and_row(shape, values, python_type, row):
    with pytest.raises(PydataConstructionError) as caught:
        construct(shape, values)
    assert isinstance(caught.value, ValueError)
    assert caught.value.column == "v"
    assert caught.value.python_type is python_type
    assert caught.value.row == row


def test_nested_mix_names_the_nested_path_and_the_top_level_row():
    with pytest.raises(PydataConstructionError) as caught:
        build_table({"v": [None, [1], ["a"]]}, 3)
    assert (caught.value.column, caught.value.python_type, caught.value.row) == ("v[]", str, 2)


DECLARED = [
    pytest.param([None] * 200 + ["x"], pa.string(), [None] * 200 + ["x"], id="late-non-null-string"),
    pytest.param([None, None], pa.string(), [None, None], id="all-null-keeps-the-declared-type"),
    pytest.param([2**53 + 1, 2.0], pa.int64(), [2**53 + 1, 2], id="integral-float-beside-a-big-int-is-exact"),
    pytest.param([1, 2], pa.decimal128(5, 2), [Decimal("1"), Decimal("2")], id="int-into-decimal"),
    pytest.param([5, None], pa.int32(), [5, None], id="int-in-range"),
    pytest.param([2**63], pa.uint64(), [2**63], id="uint64-above-2-63"),
    pytest.param([AWARE, dt.datetime(2020, 1, 1, 12, tzinfo=LONDON)], pa.timestamp("us", tz="UTC"),
                 [AWARE, AWARE], id="declared-tz-converts-several-zones-exactly"),
]


@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("values, declared, expected", DECLARED)
def test_declared_type_applies_when_the_value_is_exactly_representable(shape, values, declared, expected):
    result, name = construct(shape, values, {"v": declared})
    column = result.column(name)
    assert column.type == declared
    assert column.to_pylist() == expected


DECLARED_ERRORS = [
    pytest.param([1.5], pa.int64(), float, id="fractional-float-into-int"),
    pytest.param(["1"], pa.int64(), str, id="text-into-int"),
    pytest.param([1], pa.string(), int, id="number-into-text"),
    pytest.param([True], pa.int64(), bool, id="bool-into-int"),
    pytest.param([b"a"], pa.string(), bytes, id="bytes-into-text"),
    pytest.param([1], pa.bool_(), int, id="number-into-bool"),
    pytest.param(["2020-01-01"], pa.date32(), str, id="text-into-date"),
    pytest.param([NAIVE], pa.timestamp("us", tz="UTC"), dt.datetime, id="naive-into-tz-aware"),
    pytest.param([AWARE], pa.timestamp("us"), dt.datetime, id="aware-into-naive"),
    pytest.param([Decimal("1.234")], pa.decimal128(5, 2), Decimal, id="decimal-losing-scale"),
    pytest.param([0.1], pa.float32(), float, id="float-inexact-in-float32"),
    pytest.param([300], pa.int8(), int, id="int-out-of-range"),
    pytest.param([2**53 + 1], pa.float64(), int, id="big-int-inexact-as-double"),
]


@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("values, declared, python_type", DECLARED_ERRORS)
def test_declared_type_never_converts_leniently(shape, values, declared, python_type):
    with pytest.raises(PydataConstructionError) as caught:
        construct(shape, values, {"v": declared})
    assert (caught.value.column, caught.value.python_type, caught.value.row) == ("v", python_type, 0)


OBJECTS = [
    pytest.param(uuid.uuid4(), id="uuid"),
    pytest.param(pathlib.Path("x"), id="path"),
    pytest.param(Color.RED, id="enum-member"),
    pytest.param(object(), id="arbitrary-object"),
    pytest.param(dt.time(1, tzinfo=UTC), id="aware-time"),
    pytest.param([uuid.uuid4()], id="list-holding-objects"),
]


@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("value", OBJECTS)
def test_unrepresentable_values_stay_original_objects_in_a_polars_object_column(shape, value):
    result, name = construct(shape, [value, value])
    assert isinstance(result, pl.DataFrame)
    assert result.schema[name] == pl.Object
    assert all(kept is value for kept in result[name].to_list())


def test_enum_members_and_leading_nulls_survive_in_an_object_column():
    # Polars' list constructor unwraps Enum members and fails on a leading None beside one.
    column = [None, Color.RED, [1, 2], uuid.uuid4()]
    result = build_table({"v": column}, len(column))
    assert result.schema["v"] == pl.Object
    assert [kept is original for kept, original in zip(result["v"].to_list(), column)] == [True] * 4


def test_object_column_keeps_its_position_among_arrow_columns():
    marker = uuid.uuid4()
    result = build_table({"a": [1, 2], "o": [marker, None], "c": ["x", "y"]}, 2)
    assert result.columns == ["a", "o", "c"]
    assert result.schema == {"a": pl.Int64, "o": pl.Object, "c": pl.String}
    assert result["o"].to_list()[0] is marker


def test_objects_are_refused_when_the_caller_cannot_hold_them():
    with pytest.raises(PydataConstructionError) as caught:
        build_table({"v": [uuid.uuid4()]}, 1, allow_objects=False)
    assert caught.value.column == "v"


def test_object_under_a_declared_type_is_an_error_not_an_object_column():
    with pytest.raises(PydataConstructionError):
        build_table({"v": [uuid.uuid4()]}, 1, {"v": pa.string()})


def test_sparse_row_keys_are_never_dropped_and_keep_first_seen_order():
    columns, count = rows_to_columns([{"a": 1}, {"b": 2}, {"c": 3, "a": 4}])
    result = build_table(columns, count)
    assert result.column_names == ["a", "b", "c"]
    assert result.to_pylist() == [
        {"a": 1, "b": None, "c": None}, {"a": None, "b": 2, "c": None}, {"a": 4, "b": None, "c": 3},
    ]


def test_non_string_row_keys_are_a_typed_error():
    with pytest.raises(PydataConstructionError):
        rows_to_columns([{1: "x"}])


@pytest.mark.parametrize("columns, rows, shape_after", [
    ({}, 0, (0, 0)),
    ({}, 1, (1, 0)),
    ({"v": []}, 0, (0, 1)),
])
def test_empty_inputs_keep_their_row_and_column_counts(columns, rows, shape_after):
    result = build_table(columns, rows)
    assert (result.num_rows, result.num_columns) == shape_after
    if columns:
        assert result.schema.field("v").type == pa.null()


def test_empty_declared_column_keeps_the_declared_type():
    result = build_table({"v": []}, 0, {"v": pa.string()})
    assert result.schema.field("v").type == pa.string()


def test_fallback_types_only_a_column_with_no_value():
    result = build_table(
        {"empty": [None, None], "full": [dt.time(1), None]}, 2,
        fallback={"empty": pa.string(), "full": pa.string()},
    )
    assert result.schema.field("empty").type == pa.string()
    assert result.schema.field("full").type == pa.time64("us")


def test_text_beyond_the_int32_offset_range_selects_large_types_by_exact_utf8_size(monkeypatch):
    monkeypatch.setattr(arrow_construction, "_OFFSET_LIMIT", 8)
    kinds = {
        "ascii_over": build_table({"v": ["abcde", "fghij"]}, 2).schema.field("v").type,
        "ascii_under": build_table({"v": ["abc", "de"]}, 2).schema.field("v").type,
        "multibyte_over": build_table({"v": ["éééé", "éé"]}, 2).schema.field("v").type,  # 6 characters, 12 bytes
        "bytes_over": build_table({"v": [b"abcde", b"fghij"]}, 2).schema.field("v").type,
    }
    assert kinds == {
        "ascii_over": pa.large_string(), "ascii_under": pa.string(),
        "multibyte_over": pa.large_string(), "bytes_over": pa.large_binary(),
    }


def test_numpy_time_scalars_keep_their_unit_and_refuse_mixed_units():
    stamp = np.datetime64("2020-01-01T00:00:00.000000000")
    assert build_table({"v": [stamp]}, 1).schema.field("v").type == pa.timestamp("ns")
    with pytest.raises(PydataConstructionError):
        build_table({"v": [stamp, np.datetime64("2020-01-01T00:00:00")]}, 2)


def test_declared_struct_refuses_a_key_it_does_not_declare():
    declared = {"v": pa.struct([("a", pa.int64())])}
    assert build_table({"v": [{"a": 1}, None]}, 2, declared).to_pylist() == [{"v": {"a": 1}}, {"v": None}]
    with pytest.raises(PydataConstructionError):
        build_table({"v": [{"a": 1, "z": 2}]}, 1, declared)
