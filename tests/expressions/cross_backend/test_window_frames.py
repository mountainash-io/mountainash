"""Cross-backend: .over(rows_between=...) row frames (backlog 398)."""

from __future__ import annotations

import sqlite3
import statistics

import duckdb
import polars as pl
import pytest

import mountainash as ma
from fixtures.backend_registry import ALL_BACKENDS
from fixtures.call_expectations import expect_call_failure
from fixtures.xsd_protection_routes import ENGINE_RAISES
from fixtures.window_oracle import window_order
from mountainash.core.types import BackendCapabilityError
from ibis.common.exceptions import OperationNotDefinedError, UnsupportedOperationError
from narwhals.exceptions import InvalidOperationError

POLARS = ("polars", "polars-lazy")
NARWHALS = ("pandas", "narwhals-polars", "narwhals-pandas", "narwhals-lazy", "narwhals-pyarrow")

# ``o`` is a unique ordering key, in physical order within each ``g``.
DATA = {"id": [1, 2, 3, 4, 5, 6], "g": [1, 1, 1, 1, 2, 2], "o": [1, 2, 3, 4, 5, 6], "v": [1, 2, 3, 4, 10, 20]}
FRAMES = [(-1, 0), (-1, 1), (-2, -1), (None, 0), (0, None), (0, 1), (1, 2), (None, None)]
MATRIX_FRAMES = [(-1, 0), (None, 0), (0, None), (1, 2), (-2, -1), (0, 0)]

# Unsorted physical order, nulls in ``v``, two sort keys per row. Keys are unique within each ``g``.
SHAPES = {
    "id": [1, 2, 3, 4, 5, 6, 7],
    "g": [1, 1, 1, 1, 2, 2, 2],
    "a": [1, 1, 2, 2, 1, 1, 2],
    "b": [4, 3, 2, 1, 9, 8, 7],
    "o": [3, 1, 4, 2, 6, 5, 7],
    "v": [3, 1, None, 2, 10, None, 20],
    "s": ["b", "a", "c", "d", "e", "f", "g"],
}


def _approx(values):
    return [None if x is None else pytest.approx(x) for x in values]


def _oracle(data, key, values, reduce, frame, *, empty=None, by="g"):
    """SQL ROWS BETWEEN: rows of each partition ordered by ``key(i)``; ``None`` bounds are unbounded.

    ``reduce`` receives the frame's values in order; an empty frame gives ``empty``.
    """
    lo, hi = frame
    out = [None] * len(data["id"])
    for group in set(data[by]) if by else {None}:
        rows = sorted((i for i in range(len(data["id"])) if not by or data[by][i] == group), key=key)
        for position, row in enumerate(rows):
            start = 0 if lo is None else max(position + lo, 0)
            stop = len(rows) if hi is None else max(position + hi + 1, 0)
            window = [values[i] for i in rows[start:stop]]
            out[row] = reduce(window) if window else empty
    return out


def _run(backend_name, backend_factory, expr, data=DATA):
    df = backend_factory.create(data, backend_name)
    return ma.relation(df).select(ma.col("id"), expr.alias("x")).sort("id").to_dict()["x"]


def _check(backend_name, backend_factory, expr, expected, data=DATA, *, sqlite_error=False, narwhals_error="rows_between"):
    """Polars and Ibis give exact values; every Narwhals dialect refuses the expression with a declared gate
    (``narwhals_error`` is the message it must match, or None for any ``BackendCapabilityError``)."""
    if backend_name in NARWHALS:
        with pytest.raises(BackendCapabilityError, match=narwhals_error):
            _run(backend_name, backend_factory, expr, data)
        return
    with expect_call_failure(
        when=sqlite_error and backend_name == "ibis-sqlite",
        reason="SQLite cannot use this aggregate as a window function",
        errors=(sqlite3.OperationalError,),
    ):
        assert _run(backend_name, backend_factory, expr, data) == _approx(expected)


def _by_o(data):
    return lambda i: data["o"][i]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
class TestFramedWindows:
    @pytest.mark.parametrize("frame", FRAMES, ids=str)
    def test_sum_over_every_frame_shape(self, backend_name, backend_factory, frame):
        expr = ma.col("v").sum().over("g", order_by="o", rows_between=frame)
        _check(backend_name, backend_factory, expr, _oracle(DATA, _by_o(DATA), DATA["v"], sum, frame))

    def test_frame_with_unsorted_input(self, backend_name, backend_factory):
        data = {"id": [1, 2, 3, 4], "g": [1, 1, 1, 1], "o": [3, 1, 4, 2], "v": [3, 1, 4, 2]}
        expr = ma.col("v").sum().over("g", order_by="o", rows_between=(-1, 0))
        _check(backend_name, backend_factory, expr, [5, 1, 7, 3], data)

    def test_other_aggregates_with_frame(self, backend_name, backend_factory):
        for method, reduce, frame in (("min", min, (None, 0)), ("max", max, (0, 1))):
            expr = getattr(ma.col("v"), method)().over("g", order_by="o", rows_between=frame)
            _check(backend_name, backend_factory, expr, _oracle(DATA, _by_o(DATA), DATA["v"], reduce, frame))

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

    def test_narwhals_refusal_message_names_the_parameter(self, backend_name, backend_factory):
        if backend_name not in NARWHALS:
            return  # Polars and Ibis apply the frame; the value tests above assert it
        expr = ma.col("v").sum().over("g", order_by="o", rows_between=(0, 1))
        with pytest.raises(BackendCapabilityError, match="rows_between") as caught:
            _run(backend_name, backend_factory, expr)
        assert caught.value.function_key is not None


def _mean(window):
    return statistics.mean(window)


def _sample_stdev(window):
    return statistics.stdev(window) if len(window) > 1 else None


def _sample_variance(window):
    return statistics.variance(window) if len(window) > 1 else None


# name: (builder, reduce over the frame's values, value of an empty frame, SQLite cannot window it)
AGGREGATES = {
    "sum": (lambda c: c.sum(), sum, None, False),
    "avg": (lambda c: c.mean(), _mean, None, False),
    "min": (lambda c: c.min(), min, None, False),
    "max": (lambda c: c.max(), max, None, False),
    "count": (lambda c: c.count(), len, 0, False),
    "std_dev": (lambda c: c.std_dev(), _sample_stdev, None, True),
    "variance": (lambda c: c.variance(), _sample_variance, None, True),
    "n_unique": (lambda c: c.n_unique(), lambda w: len(set(w)), 0, True),
    "any_value": (lambda c: c.any_value(), lambda w: w[0], None, False),
    "first_value": (lambda c: c.first_value(), lambda w: w[0], None, False),
    "last_value": (lambda c: c.last_value(), lambda w: w[-1], None, False),
    "nth_value": (lambda c: c.nth_value(2), lambda w: w[1] if len(w) > 1 else None, None, False),
}


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
class TestFramedAggregateMatrix:
    @pytest.mark.parametrize("frame", MATRIX_FRAMES, ids=str)
    @pytest.mark.parametrize("name", sorted(AGGREGATES))
    def test_aggregate_over_frame(self, backend_name, backend_factory, name, frame):
        build, reduce, empty, sqlite_error = AGGREGATES[name]
        expr = build(ma.col("v")).over("g", order_by="o", rows_between=frame)
        expected = _oracle(DATA, _by_o(DATA), DATA["v"], reduce, frame, empty=empty)
        _check(backend_name, backend_factory, expr, expected, sqlite_error=sqlite_error)

    def test_count_records_counts_rows_and_an_empty_frame_is_zero(self, backend_name, backend_factory):
        data = {"id": [1, 2, 3, 4], "g": [1, 1, 1, 1], "o": [1, 2, 3, 4], "v": [1, None, 3, 4]}
        expr = ma.len().over("g", order_by="o", rows_between=(-2, -1))
        _check(backend_name, backend_factory, expr, [0, 1, 2, 2], data)

    def test_aggregates_over_null_values(self, backend_name, backend_factory):
        v = SHAPES["v"]
        non_null = lambda w: [x for x in w if x is not None]  # noqa: E731
        for build, reduce, empty in (
            (lambda c: c.min(), lambda w: min(non_null(w)) if non_null(w) else None, None),
            (lambda c: c.max(), lambda w: max(non_null(w)) if non_null(w) else None, None),
            (lambda c: c.count(), lambda w: len(non_null(w)), 0),
            (lambda c: c.first_value(), lambda w: w[0], None),
            (lambda c: c.last_value(), lambda w: w[-1], None),
        ):
            expr = build(ma.col("v")).over("g", order_by="o", rows_between=(-1, 0))
            _check(backend_name, backend_factory, expr, _oracle(SHAPES, _by_o(SHAPES), v, reduce, (-1, 0), empty=empty), SHAPES)

    def test_empty_frame_is_null_but_counts_are_zero(self, backend_name, backend_factory):
        frame = (-2, -1)
        for expr, expected in (
            (ma.col("v").sum(), [None, 1, 3, 5, None, 10]),
            (ma.col("v").count(), [0, 1, 2, 2, 0, 1]),
            (ma.col("v").sum().is_null(), [True, False, False, False, True, False]),
            (ma.coalesce(ma.col("v").sum(), 0), [0, 1, 3, 5, 0, 10]),
        ):
            _check(backend_name, backend_factory, expr.over("g", order_by="o", rows_between=frame), expected)


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
class TestFrameOrderingAndShape:
    FRAME = (-1, 1)

    def test_descending_order(self, backend_name, backend_factory):
        expr = ma.col("s").first_value().over("g", order_by="-o", rows_between=self.FRAME)
        expected = _oracle(SHAPES, lambda i: -SHAPES["o"][i], SHAPES["s"], lambda w: w[0], self.FRAME)
        _check(backend_name, backend_factory, expr, expected, SHAPES)

    def test_two_keys_with_mixed_directions(self, backend_name, backend_factory):
        expr = ma.col("s").last_value().over("g", order_by=["a", "-b"], rows_between=self.FRAME)
        expected = _oracle(SHAPES, lambda i: (SHAPES["a"][i], -SHAPES["b"][i]), SHAPES["s"], lambda w: w[-1], self.FRAME)
        _check(backend_name, backend_factory, expr, expected, SHAPES)

    def test_no_order_by_uses_physical_row_order(self, backend_name, backend_factory):
        expr = ma.col("s").last_value().over("g", rows_between=self.FRAME)
        expected = _oracle(SHAPES, lambda i: i, SHAPES["s"], lambda w: w[-1], self.FRAME)
        _check(backend_name, backend_factory, expr, expected, SHAPES)

    def test_no_partition(self, backend_name, backend_factory):
        expr = ma.col("s").min().over(order_by="o", rows_between=self.FRAME)
        expected = _oracle(SHAPES, _by_o(SHAPES), SHAPES["s"], min, self.FRAME, by=None)
        _check(backend_name, backend_factory, expr, expected, SHAPES)

    def test_neither_partition_nor_order(self, backend_name, backend_factory):
        expr = ma.col("s").max().over(rows_between=self.FRAME)
        expected = _oracle(SHAPES, lambda i: i, SHAPES["s"], max, self.FRAME, by=None)
        _check(backend_name, backend_factory, expr, expected, SHAPES)

    def test_composite_expressions_apply_the_frame_to_each_aggregate(self, backend_name, backend_factory):
        v = DATA["v"]
        frame = (-1, 0)
        mean = _oracle(DATA, _by_o(DATA), v, _mean, frame)
        total = _oracle(DATA, _by_o(DATA), v, sum, frame)
        for expr, expected in (
            (ma.col("v") - ma.col("v").mean(), [x - m for x, m in zip(v, mean)]),
            (ma.col("v").sum() * ma.col("o"), [t * o for t, o in zip(total, DATA["o"])]),
            (ma.col("v").sum() + 1, [t + 1 for t in total]),
            (ma.when(ma.col("v") > 2).then(ma.col("v").sum()).otherwise(-1), [t if x > 2 else -1 for x, t in zip(v, total)]),
        ):
            _check(backend_name, backend_factory, expr.over("g", order_by="o", rows_between=frame), expected)

    def test_frame_counts_rows_of_the_relation_it_runs_on(self, backend_name, backend_factory):
        frame = (-1, 0)
        kept = {key: [x for x, keep in zip(values, [v > 1 for v in DATA["v"]]) if keep] for key, values in DATA.items()}
        expected = _oracle(kept, _by_o(kept), kept["v"], sum, frame)
        if backend_name in NARWHALS:
            return  # refusal is asserted by the aggregate tests
        df = backend_factory.create(DATA, backend_name)
        windowed = ma.col("v").sum().over("g", order_by="o", rows_between=frame).alias("x")
        before = ma.relation(df).filter(ma.col("v") > 1).select(ma.col("id"), windowed).sort("id").to_dict()["x"]
        assert before == _approx(expected)
        after = (
            ma.relation(df).select(ma.col("id"), ma.col("v"), windowed).filter(ma.col("v") > 1).sort("id").to_dict()["x"]
        )
        assert after == _approx(_oracle(DATA, _by_o(DATA), DATA["v"], sum, frame)[1:])


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
class TestFrameEdgeInputs:
    def test_single_row_partition(self, backend_name, backend_factory):
        data = {"id": [1, 2, 3], "g": [1, 2, 2], "o": [1, 1, 2], "v": [5, 6, 7]}
        for frame, expected in (((-1, 0), [5, 6, 13]), ((0, 0), [5, 6, 7]), ((1, 2), [None, 7, None]), ((None, None), [5, 13, 13])):
            expr = ma.col("v").sum().over("g", order_by="o", rows_between=frame)
            _check(backend_name, backend_factory, expr, expected, data)

    def test_frame_over_zero_rows(self, backend_name, backend_factory):
        df = backend_factory.create(DATA, backend_name)
        windowed = ma.col("v").sum().over("g", order_by="o", rows_between=(-1, 0)).alias("x")
        none_left = ma.relation(df).filter(ma.col("v") > 100).select(ma.col("id"), windowed)
        if backend_name in NARWHALS:
            with pytest.raises(BackendCapabilityError, match="rows_between"):
                none_left.to_dict()
            return
        assert none_left.to_dict()["x"] == []


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", POLARS)
def test_offsets_beyond_any_partition_are_unbounded_on_polars(backend_name, backend_factory):
    """Polars clamps frame bounds to 2**40 rows (rolling offsets are i64); a larger offset means unbounded."""
    huge = 10**30
    for frame, same_as in (((-huge, 0), (None, 0)), ((0, huge), (0, None)), ((-huge, huge), (None, None))):
        expr = ma.col("v").sum().over("g", order_by="o", rows_between=frame)
        assert _run(backend_name, backend_factory, expr) == _oracle(DATA, _by_o(DATA), DATA["v"], sum, same_as)


# Nullable sort keys: null keys sort after the others in either direction (SortField.nulls_last defaults to True)
# on Polars and Ibis, so a frame selects the same rows on both.
NULL_KEYS = {
    "id": [1, 2, 3, 4, 5, 6],
    "g": [1, 1, 1, 1, 1, 1],
    "a": [2, None, 1, None, 3, 1],
    "b": [1, 2, 3, 4, 5, 6],
    "v": [10, 20, 30, 40, 50, 60],
}
NULL_ORDERS = {
    "a": ("a", [("a", False, True)]),
    "-a": ("-a", [("a", True, True)]),
    "a,b": (["a", "b"], [("a", False, True), ("b", False, True)]),
    "-a,b": (["-a", "b"], [("a", True, True), ("b", False, True)]),
    "a,-b": (["a", "-b"], [("a", False, True), ("b", True, True)]),
}


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
class TestFrameNullSortKeys:
    @pytest.mark.parametrize("order", sorted(NULL_ORDERS))
    def test_frame_follows_the_null_placement_oracle(self, backend_name, backend_factory, order):
        order_by, keys = NULL_ORDERS[order]
        position = {row: place for place, row in enumerate(window_order(NULL_KEYS, keys))}
        for build, reduce, frame in (
            (lambda c: c.sum(), sum, (-1, 0)),
            (lambda c: c.sum(), sum, (None, 0)),
            (lambda c: c.max(), max, (0, 1)),
            (lambda c: c.first_value(), lambda w: w[0], (-1, 1)),
        ):
            expr = build(ma.col("v")).over("g", order_by=order_by, rows_between=frame)
            expected = _oracle(NULL_KEYS, position.__getitem__, NULL_KEYS["v"], reduce, frame)
            _check(backend_name, backend_factory, expr, expected, NULL_KEYS)

    def test_rows_tied_on_a_null_key_may_swap_but_keep_their_frames(self, backend_name, backend_factory):
        """Rows tied on every key have no defined order in SQL: compare per key value as a multiset."""
        data = {"id": [1, 2, 3, 4], "g": [1, 1, 1, 1], "a": [None, 5, None, 3], "v": [7, 20, 7, 40]}
        expr = ma.col("v").sum().over("g", order_by="a", rows_between=(-1, 0))
        keys = [("a", False, True)]
        position = {row: place for place, row in enumerate(window_order(data, keys))}
        expected = _oracle(data, position.__getitem__, data["v"], sum, (-1, 0))
        if backend_name in NARWHALS:
            with pytest.raises(BackendCapabilityError, match="rows_between"):
                _run(backend_name, backend_factory, expr, data)
            return
        actual = _run(backend_name, backend_factory, expr, data)
        assert sorted(zip(map(str, data["a"]), actual)) == sorted(zip(map(str, data["a"]), expected))


# Aggregates with no executable Polars lowering, framed or not: name -> (builder, Ibis engine errors by route).
# Their Ibis errors are pre-existing (the public entry points do not dispatch there either); only Polars and
# Narwhals carry a declared refusal for the frame.
UNLOWERED = {
    "corr": (
        lambda: ma.corr(ma.col("v"), ma.col("o")),
        {"ibis-duckdb": UnsupportedOperationError, "ibis-sqlite": OperationNotDefinedError},
    ),
    "median": (lambda: ma.median(0, ma.col("v")), {"ibis-duckdb": TypeError, "ibis-sqlite": TypeError}),
    "quantile": (
        lambda: ma.quantile(0.5, 0, 0, "linear"),
        {"ibis-duckdb": TypeError, "ibis-sqlite": TypeError},
    ),
}


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
class TestUnloweredAggregates:
    @pytest.mark.parametrize("name", sorted(UNLOWERED))
    def test_framed_correlation_median_and_quantile_are_refused_or_fail_natively(
        self, backend_name, backend_factory, name
    ):
        build, ibis_errors = UNLOWERED[name]
        expr = build().over("g", order_by="o", rows_between=(-1, 0))
        if backend_name in POLARS:
            with pytest.raises(BackendCapabilityError, match="correlation, median or quantile"):
                _run(backend_name, backend_factory, expr)
        elif backend_name in NARWHALS:
            with pytest.raises(BackendCapabilityError, match="rows_between"):
                _run(backend_name, backend_factory, expr)
        else:
            with pytest.raises(ibis_errors[backend_name]):
                _run(backend_name, backend_factory, expr)


# Window functions the compiler reaches through ``.sum()`` below. Ibis rejects each natively, in different ways
# (engine error, its rank-plus-frame refusal, or an AttributeError for ``first_value().sum()``).
INNER_WINDOW_CALLS = {
    "lag": lambda: ma.col("v").lag(1),
    "lead": lambda: ma.col("v").lead(1),
    "cum_sum": lambda: ma.col("v").cum_sum(),
    "diff": lambda: ma.col("v").diff(),
    "row_number": lambda: ma.col("v").row_number(),
    "dense_rank": lambda: ma.col("v").dense_rank(),
    "forward_fill": lambda: ma.col("v").forward_fill(),
    "first_value": lambda: ma.col("v").first_value(),
    "nth_value": lambda: ma.col("v").nth_value(2),
}
INNER_VALUE_ACCESS_CALLS = {
    **{name: INNER_WINDOW_CALLS[name] for name in ("lag", "first_value", "nth_value")},
    "lead": lambda: ma.col("v").lead(1),
    "last_value": lambda: ma.col("v").last_value(),
    "percent_rank": lambda: ma.col("v").percent_rank(),
    "cume_dist": lambda: ma.col("v").cume_dist(),
    "ntile": lambda: ma.col("v").ntile(2),
}
IBIS_REJECTIONS = (duckdb.BinderException, sqlite3.OperationalError, BackendCapabilityError, AttributeError)


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
class TestNestedFrameCalls:
    """SQL rejects a window call nested inside another (DuckDB BinderException, SQLite OperationalError)."""

    def _run_nested(self, backend_name, backend_factory, expr, narwhals_error="rows_between"):
        if backend_name in POLARS:
            with pytest.raises(BackendCapabilityError, match="nested"):
                _run(backend_name, backend_factory, expr)
        elif backend_name in NARWHALS:
            with pytest.raises(BackendCapabilityError, match=narwhals_error):
                _run(backend_name, backend_factory, expr)
        else:
            with pytest.raises(IBIS_REJECTIONS):
                _run(backend_name, backend_factory, expr)

    def test_aggregate_nested_in_an_aggregate_is_refused(self, backend_name, backend_factory):
        expr = (ma.col("v") - ma.col("v").mean()).sum().over("g", order_by="o", rows_between=(-1, 0))
        self._run_nested(backend_name, backend_factory, expr)

    def test_aggregate_nested_in_first_value_is_refused(self, backend_name, backend_factory):
        expr = (ma.col("v") - ma.col("v").mean()).first_value().over("g", order_by="o", rows_between=(-1, 0))
        self._run_nested(backend_name, backend_factory, expr)

    @pytest.mark.parametrize("name", sorted(INNER_WINDOW_CALLS))
    def test_window_function_nested_in_a_framed_aggregate_is_refused(self, backend_name, backend_factory, name):
        expr = INNER_WINDOW_CALLS[name]().sum().over("g", order_by="o", rows_between=(-1, 0))
        self._run_nested(backend_name, backend_factory, expr)

    @pytest.mark.parametrize("outer", ["first_value", "last_value", "nth_value"])
    @pytest.mark.parametrize("name", sorted(INNER_VALUE_ACCESS_CALLS))
    def test_window_function_nested_in_framed_value_access_is_refused(self, backend_name, backend_factory, name, outer):
        """``first_value`` and friends carry their own window spec (no enclosing OverNode): the nested-call
        refusal, not the missing-``.over()`` check, must see the call beneath them."""
        call = INNER_VALUE_ACCESS_CALLS[name]()
        build = {"first_value": lambda e: e.first_value(), "last_value": lambda e: e.last_value(), "nth_value": lambda e: e.nth_value(2)}
        expr = build[outer](call).over("g", order_by="o", rows_between=(-1, 0))
        # Narwhals has no percent_rank, cume_dist or ntile: its own declared refusal comes first.
        narwhals_error = None if name in ("percent_rank", "cume_dist", "ntile") else "rows_between"
        self._run_nested(backend_name, backend_factory, expr, narwhals_error)

    def test_window_function_beside_a_framed_aggregate_is_not_nested(self, backend_name, backend_factory):
        v, frame = DATA["v"], (-1, 0)
        total = _oracle(DATA, _by_o(DATA), v, sum, frame)
        lagged = _oracle(DATA, _by_o(DATA), v, lambda w: w[0], (-1, -1))  # the previous row's value, NULL at the start
        expr = (ma.col("v").lag(1) + ma.col("v").sum()).over("g", order_by="o", rows_between=frame)
        # Narwhals refuses the frame, and narwhals-pyarrow first refuses a partitioned lag (NW-WIN-06).
        _check(
            backend_name, backend_factory, expr,
            [None if p is None else p + t for p, t in zip(lagged, total)], narwhals_error=None,
        )

    def test_sibling_aggregates_are_not_nested(self, backend_name, backend_factory):
        expr = (ma.col("v") - ma.col("v").mean() + ma.col("v").max()).over("g", order_by="o", rows_between=(-1, 0))
        mean = _oracle(DATA, _by_o(DATA), DATA["v"], _mean, (-1, 0))
        top = _oracle(DATA, _by_o(DATA), DATA["v"], max, (-1, 0))
        _check(backend_name, backend_factory, expr, [x - m + t for x, m, t in zip(DATA["v"], mean, top)])


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", POLARS)
def test_unframed_nested_aggregate_still_works_on_polars(backend_name, backend_factory):
    """The nested-call refusal applies only under a frame."""
    expr = (ma.col("v") - ma.col("v").mean()).sum().over("g")
    assert _run(backend_name, backend_factory, expr) == _approx([0.0, 0.0, 0.0, 0.0, 0.0, 0.0])


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
class TestProtectedParseInsideAFrame:
    """A throw-mode parse inside a framed window never turns an invalid lexical into a silent NULL (backlog 408):
    Polars raises its own engine error, Ibis the declared protection error, Narwhals the frame refusal."""

    BAD = {"id": [1, 2, 3, 4, 5], "k": [1, 1, 1, 1, 1], "o": [1, 2, 3, 4, 5], "v": ["P1D", "P2D", "bogus", "P3D", "P4D"]}

    @pytest.mark.parametrize("frame", [(-1, 0), (1, 2), (-2, -1), (None, 0)], ids=str)
    @pytest.mark.parametrize("verb", ["select", "with_columns"])
    def test_invalid_lexical_is_never_silent(self, backend_name, backend_factory, frame, verb):
        expr = ma.col("v").dt.parse_xsd_duration(field_name="v").max().over("k", order_by="o", rows_between=frame)
        rel = ma.relation(backend_factory.create(self.BAD, backend_name))
        with pytest.raises(pl.exceptions.PolarsError if backend_name in ENGINE_RAISES else BackendCapabilityError):
            getattr(rel, verb)(expr.alias("x")).to_dicts()


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", POLARS)
class TestPolarsOnlyAggregates:
    def test_product_over_frame(self, backend_name, backend_factory):
        for frame in ((-1, 0), (None, 0), (1, 2)):
            expr = ma.col("v").product().over("g", order_by="o", rows_between=frame)
            expected = _oracle(DATA, _by_o(DATA), DATA["v"], _product, frame)
            assert _run(backend_name, backend_factory, expr) == expected

    def test_bool_aggregates_over_frame(self, backend_name, backend_factory):
        frame = (-1, 0)
        flags = [x > 2 for x in DATA["v"]]
        for build, reduce in ((lambda c: c.all(), all), (lambda c: c.any(), any)):
            expr = build(ma.col("v") > 2).over("g", order_by="o", rows_between=frame)
            assert _run(backend_name, backend_factory, expr) == _oracle(DATA, _by_o(DATA), flags, reduce, frame)

    def test_mode_over_frame_without_ties(self, backend_name, backend_factory):
        data = {"id": [1, 2, 3, 4], "g": [1, 1, 1, 1], "o": [1, 2, 3, 4], "v": [7, 7, 7, 9]}
        expr = ma.col("v").mode().over("g", order_by="o", rows_between=(-2, 0))
        assert _run(backend_name, backend_factory, expr, data) == [7, 7, 7, 7]


def _product(window):
    out = 1
    for x in window:
        out *= x
    return out
