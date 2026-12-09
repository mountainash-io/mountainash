"""The Ibis `sum_horizontal` result-type function mirrors Polars' supertype rules.

Ibis-specific on purpose (it exercises a private, pure dtype function with no
cross-backend equivalent); the oracle is native `pl.sum_horizontal` itself, so every
expectation below is probe-derived, never hand-guessed. End-to-end values are covered
cross-backend in cross_backend/test_sum_horizontal_types.py.
"""

from __future__ import annotations

import itertools
from decimal import Decimal

import ibis
import polars as pl
import pytest

from mountainash.core.capabilities.policy import _new_execution_context
from mountainash.core.constants import CONST_BACKEND
from mountainash.core.types import BackendCapabilityError
from mountainash.expressions.core.expression_system.expsys_base import get_expression_system

POLARS_TO_IBIS = {
    "bool": (pl.Boolean, "boolean"),
    "i8": (pl.Int8, "int8"),
    "i16": (pl.Int16, "int16"),
    "i32": (pl.Int32, "int32"),
    "i64": (pl.Int64, "int64"),
    "u8": (pl.UInt8, "uint8"),
    "u16": (pl.UInt16, "uint16"),
    "u32": (pl.UInt32, "uint32"),
    "u64": (pl.UInt64, "uint64"),
    "f32": (pl.Float32, "float32"),
    "f64": (pl.Float64, "float64"),
    "d10_2": (pl.Decimal(10, 2), "decimal(10, 2)"),
    "d10_3": (pl.Decimal(10, 3), "decimal(10, 3)"),
    "d38_2": (pl.Decimal(38, 2), "decimal(38, 2)"),
}


def _series(name, dtype):
    if dtype == pl.Boolean:
        value = True
    elif isinstance(dtype, pl.Decimal):
        value = Decimal("1.25")
    elif dtype in (pl.Float32, pl.Float64):
        value = 1.5
    else:
        value = 1
    return pl.Series(name, [value], dtype=dtype)


def _polars_result(*dtypes):
    frame = pl.DataFrame({f"c{i}": _series(f"c{i}", d) for i, d in enumerate(dtypes)})
    return frame.select(pl.sum_horizontal(*frame.columns).alias("r"))["r"].dtype


def _system():
    context = _new_execution_context(None, family_override=CONST_BACKEND.IBIS)
    return get_expression_system(CONST_BACKEND.IBIS)(dialect="ibis-duckdb", execution_context=context)


def _ibis(name):
    return ibis.dtype(POLARS_TO_IBIS[name][1])


PAIRS = [
    pair
    for pair in itertools.combinations_with_replacement(POLARS_TO_IBIS, 2)
    # Polars itself cannot sum a Boolean with a Decimal (no common supertype); two Booleans
    # are the documented int64-vs-uint32 gap (see test_boolean_only_operands_sum_as_int64).
    if not ({"bool"} & set(pair) and any(n.startswith("d") for n in pair)) and pair != ("bool", "bool")
]
INT128 = {frozenset({s, u}) for s in ("i8", "i16", "i32", "i64") for u in ("u64",)}


@pytest.mark.parametrize("pair", PAIRS, ids=["+".join(p) for p in PAIRS])
def test_result_dtype_of_two_columns_matches_polars(pair):
    first, second = pair
    dtypes = [_ibis(first), _ibis(second)]
    kinds = ["boolean" if n == "bool" else "other" for n in pair]
    if frozenset(pair) in INT128:
        with pytest.raises(BackendCapabilityError, match="Int128"):
            _system()._sum_result_dtype(dtypes, kinds)
        return
    expected = _polars_result(POLARS_TO_IBIS[first][0], POLARS_TO_IBIS[second][0])
    result = _system()._sum_result_dtype(dtypes, kinds)
    assert ibis.dtype(result) == ibis.dtype(_polars_to_ibis_dtype(expected)), f"{result} != {expected}"
    # Order of operands must not change the result type.
    assert _system()._sum_result_dtype(dtypes[::-1], kinds) == result


def _polars_to_ibis_dtype(dtype):
    if isinstance(dtype, pl.Decimal):
        return f"decimal({dtype.precision}, {dtype.scale})"
    return {
        pl.Boolean: "boolean", pl.Int8: "int8", pl.Int16: "int16", pl.Int32: "int32", pl.Int64: "int64",
        pl.UInt8: "uint8", pl.UInt16: "uint16", pl.UInt32: "uint32", pl.UInt64: "uint64",
        pl.Float32: "float32", pl.Float64: "float64",
    }[dtype]


LITERALS = {"float": pl.lit(1.5), "integer": pl.lit(2)}


# A Boolean beside an integer literal is excluded: Polars types that literal as its own
# Int32, which has no column dtype to mirror (literal-only/Boolean-only shapes use int64).
COLUMN_LITERAL_CASES = [
    (column, literal)
    for column in ("i8", "u8", "u64", "i64", "f32", "f64", "d10_2", "d10_3", "bool")
    for literal in ("float", "integer")
    if (column, literal) != ("bool", "integer")
]


@pytest.mark.parametrize("column, literal", COLUMN_LITERAL_CASES)
def test_result_dtype_of_a_column_and_a_literal_matches_polars(column, literal):
    polars_dtype, ibis_dtype = POLARS_TO_IBIS[column]
    frame = pl.DataFrame({"c": _series("c", polars_dtype)})
    expected = frame.select(pl.sum_horizontal(pl.col("c"), LITERALS[literal]).alias("r"))["r"].dtype
    result = _system()._sum_result_dtype([ibis.dtype(ibis_dtype), None], ["other", literal])
    assert ibis.dtype(result) == ibis.dtype(_polars_to_ibis_dtype(expected)), f"{result} != {expected}"


def test_non_numeric_operands_have_no_typed_zero():
    with pytest.raises(BackendCapabilityError, match="typed zero"):
        _system()._sum_result_dtype([ibis.dtype("string"), ibis.dtype("string")], ["other", "other"])
    with pytest.raises(BackendCapabilityError, match="typed zero"):
        _system()._sum_result_dtype([ibis.dtype("int64"), ibis.dtype("string")], ["other", "other"])


def test_boolean_only_operands_sum_as_int64():
    # Polars returns UInt32; Ibis widens a UInt32 sum to UInt64, so Booleans stay int64 (a documented gap).
    assert _polars_result(pl.Boolean, pl.Boolean) == pl.UInt32
    assert _system()._sum_result_dtype([ibis.dtype("boolean")] * 2, ["boolean"] * 2) == ibis.dtype("int64")


def _frame_for(first, second):
    table = pl.DataFrame({
        "a": pl.concat([_series("a", POLARS_TO_IBIS[first][0]), pl.Series("a", [None, None], dtype=POLARS_TO_IBIS[first][0])]),
        "b": pl.concat([_series("b", POLARS_TO_IBIS[second][0]), pl.Series("b", [None, None], dtype=POLARS_TO_IBIS[second][0])]),
    })
    return table


@pytest.mark.parametrize("pair", [p for p in PAIRS if frozenset(p) not in INT128], ids=["+".join(p) for p in PAIRS if frozenset(p) not in INT128])
def test_end_to_end_values_of_every_supported_pair_match_polars_on_duckdb(pair):
    """Values (not dtype: same-width widening is a documented Ibis gap) of every dtype pair on a real DuckDB table."""
    import mountainash as ma
    from polars.testing import assert_series_equal

    table = _frame_for(*pair)
    connection = ibis.duckdb.connect()
    try:
        frame = connection.create_table("t", table.to_arrow())
        for ignore_nulls in (True, False):
            expected = table.select(pl.sum_horizontal("a", "b", ignore_nulls=ignore_nulls).alias("r"))["r"]
            actual = ma.relation(frame).select(
                ma.sum_horizontal(ma.col("a"), ma.col("b"), ignore_nulls=ignore_nulls).name.alias("r")
            ).to_polars()["r"]
            assert_series_equal(actual, expected, check_dtypes=False)
    finally:
        connection.disconnect()
