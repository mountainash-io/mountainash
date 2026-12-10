"""Cross-backend: .over(rows_between=...) frames (backlog 398 part 1)."""

from __future__ import annotations

import pytest

import mountainash as ma
from fixtures.backend_registry import ALL_BACKENDS
from fixtures.call_expectations import expect_call_failure
from mountainash.core.types import BackendCapabilityError
from narwhals.exceptions import InvalidOperationError

POLARS = ("polars", "polars-lazy")
NARWHALS = ("pandas", "narwhals-polars", "narwhals-pandas", "narwhals-lazy", "narwhals-pyarrow")

DATA = {"g": [1, 1, 1, 1, 2, 2], "o": [1, 2, 3, 4, 5, 6], "v": [1, 2, 3, 4, 10, 20]}
GROUPS = ([1, 2, 3, 4], [10, 20])
FRAMES = [(-1, 0), (-1, 1), (-2, -1), (None, 0), (0, None), (0, 1), (1, 2), (None, None)]


def _oracle(reduce, lo, hi):
    """SQL ROWS BETWEEN oracle: lo/hi signed offsets, None = unbounded; empty frame -> None."""
    out = []
    for vals in GROUPS:
        for i in range(len(vals)):
            start = 0 if lo is None else max(i + lo, 0)
            stop = len(vals) if hi is None else max(i + hi + 1, 0)
            window = vals[start:stop]
            out.append(reduce(window) if window else None)
    return out


def _run(backend_name, backend_factory, expr, data=DATA):
    df = backend_factory.create(data, backend_name)
    return ma.relation(df).select(ma.col("o"), expr.alias("x")).sort("o").to_dict()["x"]


def _check(backend_name, backend_factory, expr, expected, data=DATA):
    """Ibis: exact values. Polars: strict xfail until part 2. Narwhals: declared refusal."""
    if backend_name in NARWHALS:
        with pytest.raises(BackendCapabilityError, match="rows_between"):
            _run(backend_name, backend_factory, expr, data)
        return
    with expect_call_failure(
        when=backend_name in POLARS,
        reason="398 part 2: Polars row-frame lowering is not implemented; framed windows are refused",
        errors=(BackendCapabilityError,),
    ):
        assert _run(backend_name, backend_factory, expr, data) == expected


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
class TestFramedWindows:
    @pytest.mark.parametrize("frame", FRAMES, ids=str)
    def test_sum_over_every_frame_shape(self, backend_name, backend_factory, frame):
        expr = ma.col("v").sum().over("g", order_by="o", rows_between=frame)
        _check(backend_name, backend_factory, expr, _oracle(sum, *frame))

    def test_frame_with_unsorted_input(self, backend_name, backend_factory):
        data = {"g": [1, 1, 1, 1], "o": [3, 1, 4, 2], "v": [3, 1, 4, 2]}
        expr = ma.col("v").sum().over("g", order_by="o", rows_between=(-1, 0))
        _check(backend_name, backend_factory, expr, [1, 3, 5, 7], data)

    def test_other_aggregates_with_frame(self, backend_name, backend_factory):
        for method, reduce, frame in (("min", min, (None, 0)), ("max", max, (0, 1))):
            expr = getattr(ma.col("v"), method)().over("g", order_by="o", rows_between=frame)
            _check(backend_name, backend_factory, expr, _oracle(reduce, *frame))

    def test_first_value_with_frame(self, backend_name, backend_factory):
        expr = ma.col("v").first_value().over("g", order_by="o", rows_between=(-1, 0))
        _check(backend_name, backend_factory, expr, [1, 1, 2, 3, 10, 10])

    def test_unframed_and_cumulative_not_refused(self, backend_name, backend_factory):
        assert _run(backend_name, backend_factory, ma.col("v").sum().over("g")) == [10, 10, 10, 10, 30, 30]
        # cum_sum keeps its builder-set frame (intrinsic); same wrapper as test_window_cumulative.py::TestCumSum
        with expect_call_failure(
            when=backend_name == "narwhals-lazy",
            reason="order-dependent window operations raise on narwhals-lazy",
            errors=(InvalidOperationError,),
        ):
            df = backend_factory.create({"v": [1, 2, 3, 4]}, backend_name)
            out = ma.relation(df).select(ma.col("v").cum_sum().alias("x")).to_dict()["x"]
            assert out == [1, 3, 6, 10]

    def test_refusal_message_names_the_parameter(self, backend_name, backend_factory):
        if backend_name not in POLARS + NARWHALS:
            return  # Ibis routes are not refusal routes; the table test above asserts their values
        expr = ma.col("v").sum().over("g", order_by="o", rows_between=(0, 1))
        with pytest.raises(BackendCapabilityError, match="rows_between") as caught:
            _run(backend_name, backend_factory, expr)
        assert caught.value.function_key is not None
