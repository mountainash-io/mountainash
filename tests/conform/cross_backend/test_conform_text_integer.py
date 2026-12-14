"""Text -> INTEGER is a lexical integer ``[+-]?[0-9]+`` within range on all nine routes (443, 444)."""
from __future__ import annotations

import pyarrow as pa
import pytest

import mountainash as ma
from fixtures.backend_registry import ALL_BACKENDS, REGISTRY
from fixtures.call_expectations import expect_call_failure
from fixtures.conform_helpers import DISCARD_ROW, DISCARD_VALUE, conform_column, conformed
from mountainash.conform import IntegerOverflowConversionError, InvalidTextConversionError
from mountainash.core.dtypes import MountainashDtype
from mountainash.typespec import FieldDefinition, UniversalType

INTEGER = FieldDefinition(type=UniversalType.INTEGER)
I8 = FieldDefinition(type=UniversalType.INTEGER, dtype=MountainashDtype.I8)
I32 = FieldDefinition(type=UniversalType.INTEGER, dtype=MountainashDtype.I32)
U8 = FieldDefinition(type=UniversalType.INTEGER, dtype=MountainashDtype.U8)

PANDAS_ROUTES = {"pandas", "narwhals-pandas"}
# item 445: a null reaching the integer cast on the pandas routes (Arrow string -> numpy integer) raises
NULL_CAST_QUIRK = {
    "when": None,  # filled per call
    "reason": "item 445: numpy-backed pandas cannot cast a null to integer (ValueError: cannot convert float NaN)",
    "errors": (ValueError,),
}


def null_cast_quirk(backend_name):
    return expect_call_failure(**{**NULL_CAST_QUIRK, "when": backend_name in PANDAS_ROUTES})


INVALID = [
    "1.5", "2.0", "1e3", " 2 ", "2 ", " 2", "\t2\n", "0x10", "1_000", "abc",
    "12abc", "+", "-", " ", "٣", ".5",
]
# the last one is 21 digit characters: the documented 20-digit limit classifies it out of range
OVERFLOW = ["9223372036854775808", "-9223372036854775809", "99999999999999999999", "000000000000000000009"]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_valid_lexical_integers_convert(backend_name):
    values = ["12", "+7", "-0", "007", "-9223372036854775808", "9223372036854775807"]
    assert conformed(backend_name, values, INTEGER, typed=pa.string()) == [12, 7, 0, 7, -(2**63), 2**63 - 1]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
@pytest.mark.parametrize("bad", INVALID)
def test_invalid_text_raises_typed(backend_name, bad):
    with pytest.raises(InvalidTextConversionError):
        conformed(backend_name, [bad, "1"], INTEGER, typed=pa.string())


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_empty_text_is_missing_by_default_and_invalid_when_not_a_sentinel(backend_name):
    with null_cast_quirk(backend_name):
        assert conformed(backend_name, ["", "1"], INTEGER, typed=pa.string()) == [None, 1]
    no_sentinels = FieldDefinition(type=UniversalType.INTEGER, missing_values=[])
    with pytest.raises(InvalidTextConversionError):
        conformed(backend_name, ["", "1"], no_sentinels, typed=pa.string())


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
@pytest.mark.parametrize("bad", OVERFLOW)
def test_out_of_range_text_raises_overflow(backend_name, bad):
    with pytest.raises(IntegerOverflowConversionError):
        conformed(backend_name, [bad], INTEGER, typed=pa.string())


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_narrow_width_text(backend_name):
    assert conformed(backend_name, ["127", "-128"], I8, typed=pa.string()) == [127, -128]
    for bad in ("128", "-129", "300"):
        with pytest.raises(IntegerOverflowConversionError):
            conformed(backend_name, [bad], I8, typed=pa.string())
    assert conformed(backend_name, ["255", "0", "-0"], U8, typed=pa.string()) == [255, 0, 0]
    with pytest.raises(IntegerOverflowConversionError):
        conformed(backend_name, ["-1"], U8, typed=pa.string())


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_discard_value_nulls_and_discard_row_drops(backend_name):
    values = ["1", "1.5", "abc", " 2 ", "9223372036854775808", "7"]
    with null_cast_quirk(backend_name):
        assert conformed(backend_name, values, INTEGER, contract=DISCARD_VALUE, typed=pa.string()) == [
            1, None, None, None, None, 7,
        ]
    assert conformed(backend_name, values, INTEGER, contract=DISCARD_ROW, typed=pa.string()) == [1, 7]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_declared_rounding_does_not_apply_to_text(backend_name):
    field = FieldDefinition(type=UniversalType.INTEGER, rounding="half_to_even")
    with pytest.raises(InvalidTextConversionError):
        conformed(backend_name, ["1.5"], field, typed=pa.string())


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_nulls_sentinels_and_group_char(backend_name):
    field = FieldDefinition(type=UniversalType.INTEGER, missing_values=["NA"], group_char=",")
    with null_cast_quirk(backend_name):
        assert conformed(backend_name, ["NA", "1,000", "5"], field, typed=pa.string()) == [None, 1000, 5]
    assert conformed(backend_name, ["1,000", "5"], field, typed=pa.string()) == [1000, 5]
    with null_cast_quirk(backend_name):
        assert conformed(backend_name, [None, "5"], INTEGER, typed=pa.string()) == [None, 5]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_native_target_and_declared_dtype_use_the_same_check(backend_name):
    with pytest.raises(InvalidTextConversionError):
        conformed(backend_name, ["1.5"], I32, typed=pa.string())


@pytest.mark.cross_backend
def test_bare_cast_of_text_is_untouched():
    """Guard rail: only conform changes; DuckDB's own text cast keeps its engine semantics."""
    duck = REGISTRY["ibis-duckdb"].build({"x": ["1.5"]}, "t")
    out = ma.relation(duck).select(ma.col("x").cast("i64").name.alias("x")).to_polars()["x"].to_list()
    assert out == [2]


@pytest.mark.parametrize("dialect", ["sqlite", "duckdb"])
def test_text_integer_guard_sql_has_no_regex_or_udf(dialect):
    import ibis

    backend_name = "ibis-sqlite" if dialect == "sqlite" else "ibis-duckdb"
    relation = conform_column(backend_name, ["1"], INTEGER, typed=pa.string())
    sql = ibis.to_sql(relation.to_ibis(), dialect=dialect).upper()
    for banned in ("REGEX", "_IBIS", "LPAD"):
        assert banned not in sql
