"""Text -> INTEGER is a lexical integer ``[+-]?[0-9]+`` within range on all nine routes (443, 444)."""
from __future__ import annotations

import pyarrow as pa
import pytest

import mountainash as ma
from fixtures.backend_registry import ALL_BACKENDS, REGISTRY
from fixtures.conform_helpers import DISCARD_ROW, DISCARD_VALUE, conform_column, conformed
from mountainash.conform import IntegerOverflowConversionError, InvalidTextConversionError
from mountainash.core.dtypes import MountainashDtype
from mountainash.typespec import FieldDefinition, UniversalType

INTEGER = FieldDefinition(type=UniversalType.INTEGER)


def _integer(dtype):
    return FieldDefinition(type=UniversalType.INTEGER, dtype=dtype)


# valid (incl. both int64 bounds), fractional, exponent, padded, prefixed, separated, junk, out of range, null
MIXED = [
    "12", "+7", "-0", "-9223372036854775808", "9223372036854775807",
    "1.5", "2.0", "1e3", " 2 ", "\t2\n", "0x10", "1_000", "abc", "+",
    "9223372036854775808", "-9223372036854775809", None,
]
VALID = [12, 7, 0, -(2**63), 2**63 - 1]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_discard_policies_cover_every_input_class(backend_name):
    assert conformed(backend_name, MIXED, INTEGER, contract=DISCARD_VALUE, typed=pa.string()) == (
        VALID + [None] * (len(MIXED) - len(VALID))
    )
    assert conformed(backend_name, MIXED, INTEGER, contract=DISCARD_ROW, typed=pa.string()) == VALID + [None]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
@pytest.mark.parametrize("bad", ["1.5", " 2 ", "abc"])
def test_invalid_text_raises_typed(backend_name, bad):
    with pytest.raises(InvalidTextConversionError):
        conformed(backend_name, [bad, "1"], INTEGER, typed=pa.string())


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_coerce_converts_valid_text_and_keeps_nulls(backend_name):
    assert conformed(backend_name, [None, "5", "+7", "007"], INTEGER, typed=pa.string()) == [None, 5, 7, 7]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
@pytest.mark.parametrize("bad", ["9223372036854775808"])
def test_out_of_range_text_raises_overflow(backend_name, bad):
    with pytest.raises(IntegerOverflowConversionError):
        conformed(backend_name, [bad], INTEGER, typed=pa.string())


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_leading_zeros_do_not_count_toward_the_range(backend_name):
    long = ["0" * 20 + "9", "-" + "0" * 30 + "9223372036854775808", "+" + "0" * 40 + "12", None]
    assert conformed(backend_name, long, INTEGER, typed=pa.string()) == [9, -(2**63), 12, None]
    over = ["0" * 30 + "9223372036854775808", "1" + "0" * 20, "9" * 30, "0 " + "0" * 19 + "9", "0" * 101 + "9", "7"]
    assert conformed(backend_name, over, INTEGER, contract=DISCARD_VALUE, typed=pa.string()) == [None] * 5 + [7]
    with pytest.raises(IntegerOverflowConversionError):
        conformed(backend_name, ["1" + "0" * 20], INTEGER, typed=pa.string())


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_declared_widths(backend_name):
    i8, i16, u8 = _integer(MountainashDtype.I8), _integer(MountainashDtype.I16), _integer(MountainashDtype.U8)
    assert conformed(backend_name, ["127", "-128"], i8, typed=pa.string()) == [127, -128]
    assert conformed(backend_name, ["32767", "-32768"], i16, typed=pa.string()) == [32767, -32768]
    assert conformed(backend_name, ["255", "-0"], u8, typed=pa.string()) == [255, 0]
    for field, bad in ((i8, "128"), (i16, "-32769"), (u8, "-1")):
        with pytest.raises(IntegerOverflowConversionError):
            conformed(backend_name, [bad], field, typed=pa.string())


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_rounding_policy_does_not_apply_to_text(backend_name):
    field = FieldDefinition(type=UniversalType.INTEGER, rounding="half_to_even")
    with pytest.raises(InvalidTextConversionError):
        conformed(backend_name, ["1.5"], field, typed=pa.string())


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_empty_text_is_missing_unless_not_a_sentinel(backend_name):
    assert conformed(backend_name, ["", "1"], INTEGER, typed=pa.string()) == [None, 1]
    with pytest.raises(InvalidTextConversionError):
        conformed(backend_name, ["", "1"], FieldDefinition(type=UniversalType.INTEGER, missing_values=[]), typed=pa.string())


@pytest.mark.cross_backend
def test_bare_cast_of_text_is_untouched():
    """Guard rail: only conform changes; DuckDB's own text cast keeps its engine semantics."""
    duck = REGISTRY["ibis-duckdb"].build({"x": ["1.5"]}, "t")
    out = ma.relation(duck).select(ma.col("x").cast("i64").name.alias("x")).to_polars()["x"].to_list()
    assert out == [2]


def test_text_integer_guard_sql_has_no_regex_or_udf_on_sqlite():
    import ibis

    relation = conform_column("ibis-sqlite", ["1"], INTEGER, typed=pa.string())
    sql = ibis.to_sql(relation.to_ibis(), dialect="sqlite").upper()
    for banned in ("REGEX", "_IBIS", "LPAD"):
        assert banned not in sql
