"""Dtype-sensitive `ma.sum_horizontal` parity against native `pl.sum_horizontal` (backlog 397).

Known cell failures are strict, fixture-owned expectations (never skips). A strict XPASS
means the gap closed: reconcile the capability facts under
capabilities/*/extensions_mountainash/arithmetic.py (strict-xpass-reconciliation.md).
"""

from __future__ import annotations

import datetime
import sqlite3
from decimal import Decimal

import polars as pl
import pyarrow as pa
import pytest
from polars.testing import assert_series_equal

import mountainash as ma
from fixtures.backend_registry import ALL_BACKENDS
from fixtures.call_expectations import expect_call_failure
from mountainash.core.types import BackendCapabilityError

pytestmark = pytest.mark.cross_backend

BOOL = pa.table({"a": [True, None, False, None], "b": [True, True, None, None]})
DECIMAL = pa.table({
    "a": pa.array([None, Decimal("1.25"), Decimal("3.50"), None], pa.decimal128(10, 2)),
    "b": pa.array([Decimal("10.50"), None, None, None], pa.decimal128(10, 2)),
})
DECIMAL_NEAR_MAX = pa.table({
    "a": pa.array([Decimal("9" * 35 + ".99"), None], pa.decimal128(37, 2)),
    "b": pa.array([Decimal("1.00"), None], pa.decimal128(37, 2)),
})
DECIMAL_MIXED_SCALE = pa.table({
    "a": pa.array([Decimal("1.25"), Decimal("2.50"), None], pa.decimal128(10, 2)),
    "b": pa.array([Decimal("1.234"), Decimal("-0.155"), None], pa.decimal128(10, 3)),
})
DECIMAL_AND_INT = pa.table({
    "a": pa.array([Decimal("1.25"), None, None], pa.decimal128(10, 2)),
    "b": pa.array([3, 4, None], pa.int64()),
})
DECIMAL_AND_FLOAT = pa.table({
    "a": pa.array([Decimal("1.25"), None, None], pa.decimal128(10, 2)),
    "f": pa.array([1.234, 2.5, None], pa.float64()),
})
INT8_FLOAT32 = pa.table({
    "i": pa.array([2, None, None], pa.int8()),
    "f": pa.array([1.5, 2.5, None], pa.float32()),
})
UINT64 = pa.table({
    "a": pa.array([2**63 + 5, None, None], pa.uint64()),
    "b": pa.array([1, 2, None], pa.uint64()),
})
FLOATS = pa.table({
    "a": [float("inf"), None, float("-inf"), float("nan")],
    "b": [float("-inf"), 1.0, float("-inf"), 1.0],
})
DURATION = pa.table({
    "a": pa.array([datetime.timedelta(seconds=1), None, None], pa.duration("us")),
    "b": pa.array([datetime.timedelta(seconds=2), datetime.timedelta(seconds=3), None], pa.duration("us")),
})
def _narrow_int_table(width):
    return pa.table({
        "a": pa.array([1, None, 3, None], width),
        "b": pa.array([10, 20, None, None], width),
    })




# Arrow-backed Narwhals cannot sum Booleans natively; the exact native error differs by mode.
BOOL_ARROW_ERRORS = {
    True: {"pandas": pa.ArrowInvalid, "narwhals-pandas": pa.ArrowInvalid, "narwhals-pyarrow": pa.ArrowInvalid},
    False: {"pandas": TypeError, "narwhals-pandas": TypeError, "narwhals-pyarrow": pa.ArrowNotImplementedError},
}


def _oracle(table, *names, ignore_nulls=True):
    return pl.from_arrow(table).select(pl.sum_horizontal(*names, ignore_nulls=ignore_nulls).alias("r"))["r"]


def _actual(frame, *names, ignore_nulls=True):
    expr = ma.sum_horizontal(*(ma.col(n) for n in names), ignore_nulls=ignore_nulls)
    return ma.relation(frame).select(expr.name.alias("r")).to_polars()["r"]


def _assert_values(actual, oracle):
    """Values (NaN-aware) must match Polars in every non-gap cell, whatever the dtype."""
    assert_series_equal(actual, oracle, check_dtypes=False)


def _assert_dtype(actual, oracle):
    assert actual.dtype == oracle.dtype, f"{actual.dtype} != {oracle.dtype}"


def _assert_parity(frame, table, *names, ignore_nulls=True):
    actual, oracle = _actual(frame, *names, ignore_nulls=ignore_nulls), _oracle(table, *names, ignore_nulls=ignore_nulls)
    _assert_values(actual, oracle)
    _assert_dtype(actual, oracle)


@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
class TestSumHorizontalTypes:
    @pytest.mark.parametrize("width", [pa.int8(), pa.int16(), pa.int32()], ids=["int8", "int16", "int32"])
    def test_narrow_integer_columns_keep_their_dtype(self, backend_name, typed_frame, width):
        table = _narrow_int_table(width)
        frame = typed_frame(table)
        actual, oracle = _actual(frame, "a", "b"), _oracle(table, "a", "b")
        _assert_values(actual, oracle)
        with expect_call_failure(
            when=backend_name.startswith("ibis"),
            reason="Ibis widens the sum of two same-width signed integers by one step (DuckDB Int8->Int16, Int16->Int32, Int32->Int64; SQLite always Int64) and the typed zero cannot narrow it back; Polars keeps the operand dtype",
            errors=(AssertionError,),
        ):
            _assert_dtype(actual, oracle)

    @pytest.mark.parametrize("ignore_nulls", [True, False])
    def test_boolean_operands_sum_as_integers(self, backend_name, typed_frame, ignore_nulls):
        frame = typed_frame(BOOL)
        oracle = _oracle(BOOL, "a", "b", ignore_nulls=ignore_nulls)
        native_error = BOOL_ARROW_ERRORS[ignore_nulls].get(backend_name)
        with expect_call_failure(
            when=native_error is not None,
            reason=(
                "Narwhals cannot sum Arrow-backed Booleans natively: nw.sum_horizontal (ignore_nulls=True) raises "
                "ArrowInvalid (could not convert 0 to boolean); the + fold used for ignore_nulls=False has no add "
                "for (bool, bool) (pandas TypeError; PyArrow ArrowNotImplementedError)"
            ),
            errors=(native_error,),
        ):
            actual = _actual(frame, "a", "b", ignore_nulls=ignore_nulls)
            _assert_values(actual, oracle)
            with expect_call_failure(
                when=backend_name.startswith("ibis"),
                reason="Boolean operands are cast to int64 on Ibis; Polars sums Booleans to UInt32 (result dtype int64 vs uint32)",
                errors=(AssertionError,),
            ):
                _assert_dtype(actual, oracle)

    @pytest.mark.parametrize("table", [DECIMAL, DECIMAL_NEAR_MAX], ids=["decimal", "decimal-near-max"])
    def test_decimal_widens_to_precision_38_like_polars(self, backend_name, typed_frame, table):
        with expect_call_failure(
            when=backend_name == "ibis-sqlite",
            reason="SQLite cannot store fixed-precision Decimal (sqlite3.ProgrammingError binding decimal.Decimal)",
            errors=(sqlite3.ProgrammingError,),
        ):
            actual, oracle = _actual(typed_frame(table), "a", "b"), _oracle(table, "a", "b")
            _assert_values(actual, oracle)
            with expect_call_failure(
                when=backend_name in {"pandas", "narwhals-pandas", "narwhals-pyarrow"} and table is DECIMAL,
                reason="Narwhals nw.sum_horizontal on Arrow-backed decimals returns decimal(p+1, s) (decimal(11, 2)) where Polars returns decimal(38, s)",
                errors=(AssertionError,),
            ):
                _assert_dtype(actual, oracle)

    @pytest.mark.parametrize("ignore_nulls", [True, False])
    @pytest.mark.parametrize("table", [DECIMAL_MIXED_SCALE, DECIMAL_AND_INT], ids=["mixed-scale", "decimal-and-integer"])
    def test_mixed_decimal_operands_keep_every_digit(self, backend_name, typed_frame, table, ignore_nulls):
        """Operands of different scale (or decimal with integer) must not round to the first operand's scale."""
        with expect_call_failure(
            when=backend_name == "ibis-sqlite",
            reason="SQLite cannot store fixed-precision Decimal (sqlite3.ProgrammingError binding decimal.Decimal)",
            errors=(sqlite3.ProgrammingError,),
        ):
            actual = _actual(typed_frame(table), "a", "b", ignore_nulls=ignore_nulls)
            oracle = _oracle(table, "a", "b", ignore_nulls=ignore_nulls)
            _assert_values(actual, oracle)
            with expect_call_failure(
                when=backend_name in {"pandas", "narwhals-pandas", "narwhals-pyarrow"},
                reason="Narwhals nw.sum_horizontal on Arrow-backed decimals returns decimal(p+1, s) (not widened to decimal(38, s)); the values are right",
                errors=(AssertionError,),
            ):
                _assert_dtype(actual, oracle)

    @pytest.mark.parametrize("ignore_nulls", [True, False])
    @pytest.mark.parametrize("operands", ["column", "literal-last", "literal-first"])
    def test_decimal_with_float_operands_sum_as_float64(self, backend_name, typed_frame, operands, ignore_nulls):
        """Polars promotes decimal + float to Float64; the decimal scale must not truncate the float."""
        make = {
            "column": (lambda: (ma.col("a"), ma.col("f")), lambda: (pl.col("a"), pl.col("f"))),
            "literal-last": (lambda: (ma.col("a"), ma.lit(1.234)), lambda: (pl.col("a"), pl.lit(1.234))),
            "literal-first": (lambda: (ma.lit(1.234), ma.col("a")), lambda: (pl.lit(1.234), pl.col("a"))),
        }[operands]
        oracle = pl.from_arrow(DECIMAL_AND_FLOAT).select(
            pl.sum_horizontal(*make[1](), ignore_nulls=ignore_nulls).alias("r")
        )["r"]
        with expect_call_failure(
            when=backend_name == "ibis-sqlite",
            reason="SQLite cannot store fixed-precision Decimal (sqlite3.ProgrammingError binding decimal.Decimal)",
            errors=(sqlite3.ProgrammingError,),
        ):
            expr = ma.sum_horizontal(*make[0](), ignore_nulls=ignore_nulls)
            actual = ma.relation(typed_frame(DECIMAL_AND_FLOAT)).select(expr.name.alias("r")).to_polars()["r"]
            _assert_values(actual, oracle)
            _assert_dtype(actual, oracle)

    @pytest.mark.parametrize("ignore_nulls", [True, False])
    @pytest.mark.parametrize("placement", ["between", "first", "last"])
    def test_large_integer_literal_beside_int8_and_float32(self, backend_name, typed_frame, placement, ignore_nulls):
        """Polars folds left to right: Int8 + 1000000001 is Int32, and Int32 + Float32 is Float64."""
        order = {
            "between": lambda i, v, f: (i, v, f),
            "first": lambda i, v, f: (v, i, f),
            "last": lambda i, v, f: (i, f, v),
        }[placement]
        oracle = pl.from_arrow(INT8_FLOAT32).select(
            pl.sum_horizontal(*order(pl.col("i"), pl.lit(1000000001), pl.col("f")), ignore_nulls=ignore_nulls).alias("r")
        )["r"]
        with expect_call_failure(
            when=backend_name in {"pandas", "narwhals-pandas", "narwhals-pyarrow"},
            reason="Arrow-backed Narwhals casts the integer literal to the Float32 column's type and fails (ArrowInvalid: Integer value not in range -16777216 to 16777216) instead of promoting to Float64",
            errors=(pa.ArrowInvalid,),
        ):
            expr = ma.sum_horizontal(*order(ma.col("i"), ma.lit(1000000001), ma.col("f")), ignore_nulls=ignore_nulls)
            actual = ma.relation(typed_frame(INT8_FLOAT32)).select(expr.name.alias("r")).to_polars()["r"]
            _assert_values(actual, oracle)
            with expect_call_failure(
                when=backend_name == "ibis-sqlite" and placement == "last",
                reason="SQLite stores Float32 as a double, so a Float32 result reads back as Float64 (a plain ma.col('f') select returns Float64 too)",
                errors=(AssertionError,),
            ):
                _assert_dtype(actual, oracle)

    def test_uint64_above_the_int64_range(self, backend_name, typed_frame):
        with expect_call_failure(
            when=backend_name == "ibis-sqlite",
            reason="SQLite has no UInt64: the column resolves to unknown(ubigint) so no typed zero exists (BackendCapabilityError)",
            errors=(BackendCapabilityError,),
        ):
            _assert_parity(typed_frame(UINT64), UINT64, "a", "b")

    def test_infinities_and_nan_follow_ieee(self, backend_name, typed_frame):
        with expect_call_failure(
            when=backend_name in {"pandas", "narwhals-pandas"},
            reason="pandas-backed Narwhals treats a NaN operand as missing, so the sum of an Arrow float NaN is null where Polars returns NaN",
            errors=(AssertionError,),
        ):
            with expect_call_failure(
                when=backend_name == "ibis-sqlite",
                reason="SQLite stores NaN as NULL and evaluates -inf + inf as NULL, so the null-skipping fold returns inf/-inf where Polars returns NaN",
                errors=(AssertionError,),
            ):
                _assert_parity(typed_frame(FLOATS), FLOATS, "a", "b")

    def test_duration_operands(self, backend_name, typed_frame):
        with expect_call_failure(
            when=backend_name in {"pandas", "narwhals-pandas"},
            reason="pandas ArrowDtype duration cannot take nw.sum_horizontal's integer zero (TypeError: Invalid value '0' for dtype 'duration[us][pyarrow]')",
            errors=(TypeError,),
        ):
            with expect_call_failure(
                when=backend_name == "ibis-duckdb",
                reason="Ibis cannot export a DuckDB INTERVAL as an Arrow duration; a plain ma.col(...) select of the same column fails identically, so this is the pre-existing egress gap, not the sum",
                errors=(pa.ArrowNotImplementedError,),
            ):
                with expect_call_failure(
                    when=backend_name == "ibis-sqlite",
                    reason="SQLite has no duration type (sqlite3.ProgrammingError binding Timedelta)",
                    errors=(sqlite3.ProgrammingError,),
                ):
                    _assert_parity(typed_frame(DURATION), DURATION, "a", "b")


NULL_LITERAL_FRAME = pa.table({"a": pa.array([1, None, 3], pa.int64())})
NULL_LITERAL_ERRORS = {
    # (backend, typed, ignore_nulls) -> exact native error where the cell genuinely fails
    **{(b, True, i): TypeError for b in ("pandas", "narwhals-pandas") for i in (True, False)},
    ("narwhals-pyarrow", False, True): pa.ArrowInvalid,
}


def _null_literal_oracle(typed, ignore_nulls):
    def lit():
        return pl.lit(None, dtype=pl.Int64) if typed else pl.lit(None)

    series = pl.DataFrame({"a": [1]}).select(pl.sum_horizontal(lit(), lit(), ignore_nulls=ignore_nulls).alias("r"))["r"]
    return series


@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
class TestSumHorizontalAllNullLiterals:
    @pytest.mark.parametrize("ignore_nulls", [True, False])
    @pytest.mark.parametrize("typed", [False, True], ids=["untyped-null", "typed-null-int64"])
    def test_all_null_literal_operands_match_polars(self, backend_name, typed_frame, typed, ignore_nulls):
        """Untyped nulls sum to a null of dtype Null; Int64-typed nulls sum to 0 (ignore_nulls) or null."""
        frame = typed_frame(NULL_LITERAL_FRAME)
        oracle = _null_literal_oracle(typed, ignore_nulls)

        def operand():
            return ma.lit(None).cast("int64") if typed else ma.lit(None)

        error = NULL_LITERAL_ERRORS.get((backend_name, typed, ignore_nulls))
        with expect_call_failure(
            when=error is not None and (typed or backend_name == "narwhals-pyarrow"),
            reason=(
                "pandas cannot materialise a typed null literal: a plain ma.lit(None).cast('int64') select fails "
                "identically (TypeError: int() argument must be ... not 'NoneType'), so this is the pre-existing "
                "cast gap, not the sum"
                if typed
                else "Narwhals-PyArrow nw.sum_horizontal cannot take null literals (ArrowInvalid: Invalid null value)"
            ),
            errors=(error,),
        ):
            expr = ma.sum_horizontal(operand(), operand(), ignore_nulls=ignore_nulls)
            actual = ma.relation(frame).select(expr.name.alias("r")).to_polars()["r"]
            with expect_call_failure(
                when=backend_name in {"pandas", "narwhals-pandas"} and not typed and ignore_nulls,
                reason="pandas-backed Narwhals nw.sum_horizontal turns all-null literals into integer 0 (Int64) where Polars returns a null of dtype Null",
                errors=(AssertionError,),
            ):
                # Literal-only calls broadcast differently per backend: compare the one distinct value + dtype.
                assert set(actual.to_list()) == set(oracle.to_list())
                assert actual.dtype == oracle.dtype, f"{actual.dtype} != {oracle.dtype}"
