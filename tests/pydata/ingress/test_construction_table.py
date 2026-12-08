"""The §12.3 construction outcome table (acceptance A11).

This module is also the upgrade gate for Polars and PyArrow: it asserts outcomes only,
so a library bump that changes any row fails here. Every row runs through every input
shape; Task 4 extends ``SHAPES`` to all handlers. Change a row only with an owner decision.
"""
from __future__ import annotations

from collections import namedtuple
import datetime as dt
import enum
import math
import pathlib
import uuid
import zoneinfo
from dataclasses import make_dataclass
from decimal import Decimal
from typing import Any

import numpy as np
import polars as pl
import pyarrow as pa
import pytest
from pydantic import create_model

from mountainash.core.dtypes import DecimalDtype, ListDtype, TimestampDtype
from mountainash.core.dtypes import MountainashDtype as D
from mountainash.core.errors import PydataConstructionError
from mountainash.pydata.ingress import arrow_construction
from mountainash.pydata.ingress.arrow_construction import build_table, rows_to_columns
from mountainash.pydata.ingress.pydata_ingress import PydataIngress
from mountainash.typespec.spec import FieldDefinition, TableSchema

UTC = dt.timezone.utc
LONDON = zoneinfo.ZoneInfo("Europe/London")
NAIVE = dt.datetime(2020, 1, 1, 12)
AWARE = dt.datetime(2020, 1, 1, 12, tzinfo=UTC)


class Color(enum.Enum):
    RED = 1


# --- Shape adapters: the public entry point through every handler shape.
RowDataclass = make_dataclass("RowDataclass", [("v", Any)])
RowModel = create_model("RowModel", v=(Any, ...))
RowTuple = namedtuple("RowTuple", ["v"])

DELIVERED = {  # shape -> (input builder, name of the single column)
    "columns": (lambda values: {"v": list(values)}, "v"),
    "rows": (lambda values: [{"v": value} for value in values], "v"),
    "dataclasses": (lambda values: [RowDataclass(value) for value in values], "v"),
    "pydantics": (lambda values: [RowModel(v=value) for value in values], "v"),
    "namedtuples": (lambda values: [RowTuple(value) for value in values], "v"),
    "tuples": (lambda values: [(value,) for value in values], "col_0"),
    "indexed": (lambda values: {"k": [{"v": value} for value in values]}, "v"),
    "collection": (lambda values: list(values), "value"),
}
SHAPES = tuple(DELIVERED)
COLUMN = {shape: column for shape, (_, column) in DELIVERED.items()}


def applicable(values: list) -> list[str]:
    """Dict (or tuple) values make ``{"v": [{...}]}`` indexed data and a list of dicts a list of rows."""
    structural = any(isinstance(v, (dict, tuple)) for v in values)
    return [s for s in SHAPES if not (structural and s in ("columns", "collection"))]


def construct(shape: str, values: list, declared=None):
    """Deliver ``values`` through ``shape`` to ``PydataIngress.convert``; returns (result, column name).

    ``declared`` is ``(canonical dtype, Arrow type)`` of the shape's single column.
    """
    build, name = DELIVERED[shape]
    source = None
    if declared:
        source = TableSchema(fields={name: FieldDefinition(dtype=declared[0])})
    return PydataIngress.convert(build(values), source_table_schema=source), name


def matrix(params: list) -> list:
    """Every case through every shape that can carry it."""
    return [
        pytest.param(shape, *param.values, id=f"{shape}-{param.id}")
        for param in params
        for shape in applicable(param.values[0])
    ]


def same_object(kept, original) -> bool:
    """Identity; a list is rebuilt by Pydantic's ``model_dump``, so its elements must be the same objects."""
    if kept is original:
        return True
    return isinstance(original, list) and len(kept) == len(original) and all(a is b for a, b in zip(kept, original))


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


@pytest.mark.parametrize("shape, values, expected_type, expected", matrix(INFERRED))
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
    pytest.param([2**63, 2**64], int, 0, id="first-offending-int-not-the-largest"),
    pytest.param([dt.datetime(2020, 1, 1, tzinfo=dt.timezone(dt.timedelta(hours=5, seconds=15)))], dt.datetime, 0,
                 id="aware-sub-minute-offset-has-no-arrow-zone"),
    pytest.param([None, Decimal("Infinity")], Decimal, 1, id="decimal-infinity"),
    pytest.param(["a", 1.5], float, 1, id="text-and-float"),
    pytest.param(["a", True], bool, 1, id="text-and-bool"),
    pytest.param(["a", dt.date(2020, 1, 1)], dt.date, 1, id="text-and-date"),
]


@pytest.mark.parametrize("shape, values, python_type, row", matrix(ERRORS))
def test_unrepresentable_mix_is_a_typed_error_naming_column_type_and_row(shape, values, python_type, row):
    with pytest.raises(PydataConstructionError) as caught:
        construct(shape, values)
    assert isinstance(caught.value, ValueError)
    assert caught.value.column == COLUMN[shape]
    assert caught.value.python_type is python_type
    assert caught.value.row == row


def test_nested_mix_names_the_nested_path_and_the_top_level_row():
    with pytest.raises(PydataConstructionError) as caught:
        build_table({"v": [None, [1], ["a"]]}, 3)
    assert (caught.value.column, caught.value.python_type, caught.value.row) == ("v[]", str, 2)


DECLARED = [
    pytest.param([None] * 200 + ["x"], D.STRING, pa.string(), [None] * 200 + ["x"], id="late-non-null-string"),
    pytest.param([None, None], D.STRING, pa.string(), [None, None], id="all-null-keeps-the-declared-type"),
    pytest.param([2**53 + 1, 2.0], D.I64, pa.int64(), [2**53 + 1, 2], id="integral-float-beside-a-big-int-is-exact"),
    pytest.param([1, 2], DecimalDtype(precision=5, scale=2), pa.decimal128(5, 2), [Decimal("1"), Decimal("2")],
                 id="int-into-decimal"),
    pytest.param([5, None], D.I32, pa.int32(), [5, None], id="int-in-range"),
    pytest.param([2**63], D.U64, pa.uint64(), [2**63], id="uint64-above-2-63"),
    pytest.param([2**63], DecimalDtype(precision=20, scale=0), pa.decimal128(20, 0), [2**63],
                 id="decimal-rescues-an-int-above-2-63"),
    pytest.param([[2.0, 3], None, []], ListDtype(D.I64), pa.list_(pa.int64()), [[2, 3], None, []],
                 id="nested-integral-floats-are-exact"),
    pytest.param([dt.datetime(2020, 1, 1, 12, 0, 0, 123000)], TimestampDtype(3, False, None), pa.timestamp("ms"),
                 [dt.datetime(2020, 1, 1, 12, 0, 0, 123000)], id="timestamp-ms-exact"),
    pytest.param([np.float32(0.5), None], D.FP32, pa.float32(), [0.5, None], id="numpy-float32-exact-in-float32"),
    pytest.param([AWARE, dt.datetime(2020, 1, 1, 12, tzinfo=LONDON)], TimestampDtype(6, True, "UTC"),
                 pa.timestamp("us", tz="UTC"), [AWARE, AWARE], id="declared-tz-converts-several-zones-exactly"),
]


@pytest.mark.parametrize("shape, values, dtype, arrow_type, expected", matrix(DECLARED))
def test_declared_type_applies_when_the_value_is_exactly_representable(shape, values, dtype, arrow_type, expected):
    result, name = construct(shape, values, (dtype, arrow_type))
    column = result.column(name)
    assert column.type == arrow_type
    assert column.to_pylist() == expected


DECLARED_ERRORS = [
    pytest.param([1.5], D.I64, pa.int64(), float, id="fractional-float-into-int"),
    pytest.param(["1"], D.I64, pa.int64(), str, id="text-into-int"),
    pytest.param([1], D.STRING, pa.string(), int, id="number-into-text"),
    pytest.param([True], D.I64, pa.int64(), bool, id="bool-into-int"),
    pytest.param([b"a"], D.STRING, pa.string(), bytes, id="bytes-into-text"),
    pytest.param([1], D.BOOL, pa.bool_(), int, id="number-into-bool"),
    pytest.param(["2020-01-01"], D.DATE, pa.date32(), str, id="text-into-date"),
    pytest.param([NAIVE], TimestampDtype(6, True, "UTC"), pa.timestamp("us", tz="UTC"), dt.datetime,
                 id="naive-into-tz-aware"),
    pytest.param([AWARE], TimestampDtype(6, False, None), pa.timestamp("us"), dt.datetime, id="aware-into-naive"),
    pytest.param([Decimal("1.234")], DecimalDtype(precision=5, scale=2), pa.decimal128(5, 2), Decimal,
                 id="decimal-losing-scale"),
    pytest.param([0.1], D.FP32, pa.float32(), float, id="float-inexact-in-float32"),
    pytest.param([300], D.I8, pa.int8(), int, id="int-out-of-range"),
    pytest.param([1.0], D.STRING, pa.string(), float, id="float-into-text"),
    pytest.param([True], D.STRING, pa.string(), bool, id="bool-into-text"),
    pytest.param([dt.date(2020, 1, 1)], D.STRING, pa.string(), dt.date, id="date-into-text"),
    pytest.param([0, 1, 2], D.BOOL, pa.bool_(), int, id="zero-one-two-into-bool"),
    pytest.param(["true"], D.BOOL, pa.bool_(), str, id="text-into-bool"),
    pytest.param(["2020-01-01T00:00:00"], TimestampDtype(6, False, None), pa.timestamp("us"), str,
                 id="text-into-datetime"),
    pytest.param([[1.5]], ListDtype(D.I64), pa.list_(pa.int64()), float, id="nested-fractional-float-into-int"),
    pytest.param([dt.datetime(2020, 1, 1, 12, 0, 0, 123456)], TimestampDtype(3, False, None), pa.timestamp("ms"),
                 dt.datetime, id="timestamp-ms-loses-precision"),
    pytest.param([np.float64(0.1)], D.FP32, pa.float32(), np.float64, id="numpy-float64-inexact-in-float32"),
    pytest.param([2**53 + 1], D.FP64, pa.float64(), int, id="big-int-inexact-as-double"),
]


@pytest.mark.parametrize("shape, values, dtype, arrow_type, python_type", matrix(DECLARED_ERRORS))
def test_declared_type_never_converts_leniently(shape, values, dtype, arrow_type, python_type):
    with pytest.raises(PydataConstructionError) as caught:
        construct(shape, values, (dtype, arrow_type))
    assert caught.value.column.startswith(COLUMN[shape])  # a nested path reads ``v[]``
    assert (caught.value.python_type, caught.value.row) == (python_type, 0)


OBJECTS = [
    pytest.param([uuid.uuid4()], id="uuid"),
    pytest.param([pathlib.Path("x")], id="path"),
    pytest.param([Color.RED], id="enum-member"),
    pytest.param([object()], id="arbitrary-object"),
    pytest.param([dt.time(1, tzinfo=UTC)], id="aware-time"),
    pytest.param([[uuid.uuid4()]], id="list-holding-objects"),
]


@pytest.mark.parametrize("shape, values", matrix(OBJECTS))
def test_unrepresentable_values_stay_original_objects_in_a_polars_object_column(shape, values):
    result, name = construct(shape, values * 2)
    assert isinstance(result, pl.DataFrame)
    assert result.schema[name] == pl.Object
    assert all(same_object(kept, values[0]) for kept in result[name].to_list())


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


def test_declared_struct_refuses_a_key_it_does_not_declare():  # rows asserted in the first-offender test
    declared = {"v": pa.struct([("a", pa.int64())])}
    assert build_table({"v": [{"a": 1}, None]}, 2, declared).to_pylist() == [{"v": {"a": 1}}, {"v": None}]
    with pytest.raises(PydataConstructionError):
        build_table({"v": [{"a": 1, "z": 2}]}, 1, declared)


@pytest.mark.parametrize("values, declared, python_type, row", [
    pytest.param([None, 128.0], pa.int8(), float, 1, id="integral-float-outside-int8"),
    pytest.param(["bad", 300], pa.int8(), str, 0, id="invalid-family-before-out-of-range-int"),
    pytest.param([300, "bad"], pa.int8(), int, 0, id="out-of-range-int-before-invalid-family"),
    pytest.param([1.0, -129.0], pa.int8(), float, 1, id="negative-integral-float-outside-int8"),
])
def test_the_earliest_declared_offender_wins_with_its_own_type_and_row(values, declared, python_type, row):
    with pytest.raises(PydataConstructionError) as caught:
        build_table({"v": values}, len(values), {"v": declared})
    assert (caught.value.column, caught.value.python_type, caught.value.row) == ("v", python_type, row)
    assert build_table({"v": [127.0, -128.0]}, 2, {"v": declared}).column("v").to_pylist() == [127, -128]


def test_declared_columns_survive_completely_empty_inputs_but_one_row_inputs_stay_columnless():
    declared = {"v": pa.string()}
    typed = build_table({}, 0, declared)
    assert (typed.num_rows, typed.column_names, typed.schema.field("v").type) == (0, ["v"], pa.string())
    assert (build_table({}, 1, declared).num_rows, build_table({}, 1, declared).num_columns) == (1, 0)


def test_first_offender_is_reported_for_objects_overflow_and_late_struct_keys():
    marker = uuid.uuid4()
    with pytest.raises(PydataConstructionError) as declared_object:
        build_table({"v": [None, marker]}, 2, {"v": pa.string()})
    assert (declared_object.value.column, declared_object.value.python_type, declared_object.value.row) == (
        "v", uuid.UUID, 1)
    with pytest.raises(PydataConstructionError) as refused:
        build_table({"v": [1, marker]}, 2, allow_objects=False)
    assert (refused.value.column, refused.value.python_type, refused.value.row) == ("v", uuid.UUID, 1)
    with pytest.raises(PydataConstructionError) as late_key:
        build_table({"v": [{"a": 1}, {"a": 2, "z": 3}]}, 2, {"v": pa.struct([("a", pa.int64())])})
    assert (late_key.value.column, late_key.value.python_type, late_key.value.row) == ("v", dict, 1)
    with pytest.raises(PydataConstructionError) as nested_key:  # the container's type, found while collecting keys
        build_table({"v": [None, [{"a": 1}], [{"a": 2, "z": 3}]]}, 3, {"v": pa.list_(pa.struct([("a", pa.int64())]))})
    assert (nested_key.value.column, nested_key.value.python_type, nested_key.value.row) == ("v[]", dict, 2)


@pytest.mark.parametrize("values, declared, python_type", [
    pytest.param([dt.time(1, 2, 3, 1000)], pa.time32("s"), dt.time, id="time-seconds-loses-milliseconds"),
    pytest.param([dt.timedelta(milliseconds=1, microseconds=1)], pa.duration("ms"), dt.timedelta,
                 id="duration-ms-loses-microseconds"),
    pytest.param([[dt.datetime(2020, 1, 1, 0, 0, 0, 1)]], pa.list_(pa.timestamp("s")), dt.datetime,
                 id="nested-timestamp-seconds-loses-microseconds"),
    pytest.param([np.float32(65520.0)], pa.float16(), np.float32, id="numpy-float-overflows-float16"),
    pytest.param([np.float32(0.1)], pa.float16(), np.float32, id="numpy-float32-inexact-in-float16"),
])
def test_declared_unit_and_width_never_lose_precision(values, declared, python_type):
    with pytest.raises(PydataConstructionError) as caught:
        build_table({"v": values}, 1, {"v": declared})
    assert (caught.value.column.split("[")[0], caught.value.python_type, caught.value.row) == ("v", python_type, 0)


def test_declared_units_that_hold_the_value_exactly_build():
    built = build_table({"t": [dt.time(1, 2, 3)], "d": [dt.timedelta(seconds=2)], "f": [np.float32(0.5)]}, 1,
                        {"t": pa.time32("s"), "d": pa.duration("s"), "f": pa.float16()})
    assert built.to_pylist() == [{"t": dt.time(1, 2, 3), "d": dt.timedelta(seconds=2), "f": 0.5}]
