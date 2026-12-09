"""ma.sum_horizontal: Polars `pl.sum_horizontal` semantics on every backend (backlog 397)."""

from __future__ import annotations

import pyarrow as pa
import pytest

import mountainash as ma
from fixtures.backend_registry import ALL_BACKENDS
from fixtures.call_expectations import expect_call_failure

pytestmark = pytest.mark.cross_backend

INTS = pa.table({
    "a": pa.array([1, None, 3, None], pa.int64()),
    "b": pa.array([10, 20, None, None], pa.int64()),
})


@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
class TestSumHorizontal:
    def test_nulls_are_skipped_and_an_all_null_row_sums_to_zero(self, backend_name, typed_frame, collect_expr):
        frame = typed_frame(INTS)
        assert collect_expr(frame, ma.sum_horizontal(ma.col("a"), ma.col("b"))) == [11, 20, 3, 0]

    def test_int_and_float_operands_promote_like_polars(self, backend_name, typed_frame, collect_expr):
        frame = typed_frame(pa.table({
            "a": pa.array([1, None, 3, None], pa.int64()),
            "b": pa.array([1.5, 2.5, None, None], pa.float64()),
        }))
        assert collect_expr(frame, ma.sum_horizontal(ma.col("a"), ma.col("b"))) == [2.5, 2.5, 3.0, 0.0]

    def test_computed_and_literal_operands(self, backend_name, typed_frame, collect_expr):
        frame = typed_frame(INTS)
        expr = ma.sum_horizontal(ma.col("a") * 2, ma.col("b") + 1, ma.lit(5))
        assert collect_expr(frame, expr) == [18, 26, 11, 5]

    def test_a_horizontal_sum_nested_as_an_operand(self, backend_name, typed_frame, collect_expr):
        frame = typed_frame(INTS)
        inner = ma.sum_horizontal(ma.col("a"), ma.col("b"))  # [11, 20, 3, 0]
        assert collect_expr(frame, ma.sum_horizontal(inner, ma.col("b"))) == [21, 40, 3, 0]

    def test_null_literal_operand_is_ignored(self, backend_name, typed_frame, collect_expr):
        frame = typed_frame(INTS)
        with expect_call_failure(
            when=backend_name == "narwhals-pyarrow",
            reason="Narwhals-PyArrow nw.sum_horizontal cannot take a null literal (ArrowInvalid: Invalid null value)",
            errors=(pa.ArrowInvalid,),
        ):
            expr = ma.sum_horizontal(ma.col("a"), ma.lit(None), ma.col("b"))
            assert collect_expr(frame, expr) == [11, 20, 3, 0]

    def test_ignore_nulls_false_propagates_null(self, backend_name, typed_frame, collect_expr):
        frame = typed_frame(INTS)
        expr = ma.sum_horizontal(ma.col("a"), ma.col("b"), ignore_nulls=False)
        assert collect_expr(frame, expr) == [11, None, None, None]

    def test_null_literal_operand_with_ignore_nulls_false_nulls_every_row(self, backend_name, typed_frame, collect_expr):
        frame = typed_frame(INTS)
        expr = ma.sum_horizontal(ma.col("a"), ma.lit(None), ma.col("b"), ignore_nulls=False)
        assert collect_expr(frame, expr) == [None, None, None, None]

    def test_output_name_is_first_operand_and_alias_overrides_it(self, backend_name, typed_frame):
        frame = typed_frame(INTS)
        plain = ma.relation(frame).select(ma.sum_horizontal(ma.col("a"), ma.col("b"))).to_polars()
        named = ma.relation(frame).select(ma.sum_horizontal(ma.col("a"), ma.col("b")).alias("total")).to_polars()
        assert plain.columns == ["a"]
        assert named.columns == ["total"]
        assert named["total"].to_list() == [11, 20, 3, 0]

    def test_result_composes_into_further_expressions(self, backend_name, typed_frame, collect_expr):
        frame = typed_frame(INTS)
        expr = ma.sum_horizontal(ma.col("a"), ma.col("b")) > 10
        assert collect_expr(frame, expr) == [True, True, False, False]
