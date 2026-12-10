"""Cross-backend: all-null sort keys give a null rank across the rank family (backlog 376)."""

from __future__ import annotations

import pytest

import mountainash as ma
from fixtures.backend_registry import ALL_BACKENDS
from fixtures.call_expectations import expect_call_failure
from mountainash.core.types import BackendCapabilityError

NARWHALS = ("pandas", "narwhals-polars", "narwhals-pandas", "narwhals-lazy", "narwhals-pyarrow")


def _col(backend_name, backend_factory, data, expr):
    df = backend_factory.create(data, backend_name)
    out = ma.relation(df).select(ma.col("id"), expr.alias("x")).sort("id").to_dict()["x"]
    return [None if v is None or v != v else v for v in out]  # NaN (pandas) -> None


def _approx(values):
    return [None if v is None else pytest.approx(v) for v in values]


def _partitioned(backend_name):
    """narwhals-pyarrow refuses a partitioned non-aggregating window (existing gate, NW-WIN-06)."""
    return expect_call_failure(
        when=backend_name == "narwhals-pyarrow",
        reason="NW-WIN-06: Narwhals PyArrow .over(partition_by=...) accepts only elementary aggregations",
        errors=(BackendCapabilityError,),
    )


UNIQUE = {"id": [1, 2, 3, 4, 5], "v": [5, None, 7, 3, None]}
TIES = {"id": [1, 2, 3, 4, 5], "v": [5, None, 7, 5, None]}
NULL_PARTITION = {"id": [1, 2, 3, 4], "g": [1, 1, 2, 2], "v": [None, None, 4, 2]}  # typed: g=1 is all null


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
class TestNullKeyRanks:
    def test_dense_rank_asc_and_desc(self, backend_name, backend_factory):
        asc = _col(backend_name, backend_factory, UNIQUE, ma.col("v").dense_rank().over(order_by="v"))
        desc = _col(backend_name, backend_factory, UNIQUE,
                    ma.col("v").dense_rank(descending=True).over(order_by="-v"))
        assert asc == [2, None, 3, 1, None]
        assert desc == [2, None, 1, 3, None]

    def test_dense_rank_with_ties(self, backend_name, backend_factory):
        got = _col(backend_name, backend_factory, TIES, ma.col("v").dense_rank().over(order_by="v"))
        assert got == [1, None, 2, 1, None]

    def test_rank_min_with_ties(self, backend_name, backend_factory):
        got = _col(backend_name, backend_factory, TIES, ma.col("v").rank(method="min").over(order_by="v"))
        assert got == [1, None, 3, 1, None]

    def test_row_number_unique_keys(self, backend_name, backend_factory):
        got = _col(backend_name, backend_factory, UNIQUE, ma.col("v").row_number().over(order_by="v"))
        assert got == [2, None, 3, 1, None]

    def test_descending_nulls_do_not_shift_ranks(self, backend_name, backend_factory):
        data = {"id": [1, 2, 3, 4], "v": [None, 5, None, 7]}
        got = _col(backend_name, backend_factory, data, ma.col("v").row_number(descending=True).over(order_by="-v"))
        assert got == [None, 2, None, 1]

    def test_all_null_partition_is_all_null(self, backend_name, backend_factory):
        with _partitioned(backend_name):
            got = _col(backend_name, backend_factory, NULL_PARTITION, ma.col("v").dense_rank().over("g"))
            assert got == [None, None, 2, 1]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
class TestNullKeyDistribution:
    """percent_rank / cume_dist / ntile: ranked over the non-null rows only."""

    def _run(self, backend_name, backend_factory, data, expr, expected):
        if backend_name in NARWHALS:
            with pytest.raises(BackendCapabilityError):
                _col(backend_name, backend_factory, data, expr)
            return
        assert _col(backend_name, backend_factory, data, expr) == _approx(expected)

    def test_percent_rank(self, backend_name, backend_factory):
        self._run(backend_name, backend_factory, UNIQUE, ma.col("v").percent_rank().over(order_by="v"),
                  [0.5, None, 1.0, 0.0, None])

    def test_percent_rank_ties_and_single_ranked_row(self, backend_name, backend_factory):
        self._run(backend_name, backend_factory, TIES, ma.col("v").percent_rank().over(order_by="v"),
                  [0.0, None, 1.0, 0.0, None])
        one = {"id": [1, 2], "v": [4, None]}
        self._run(backend_name, backend_factory, one, ma.col("v").percent_rank().over(order_by="v"), [0.0, None])

    def test_cume_dist_with_ties(self, backend_name, backend_factory):
        self._run(backend_name, backend_factory, TIES, ma.col("v").cume_dist().over(order_by="v"),
                  [2 / 3, None, 1.0, 2 / 3, None])

    def test_ntile_uneven_and_fewer_rows_than_buckets(self, backend_name, backend_factory):
        self._run(backend_name, backend_factory, UNIQUE, ma.col("v").ntile(2).over(order_by="v"),
                  [1, None, 2, 1, None])
        ten = {"id": list(range(1, 11)), "v": list(range(10, 0, -1))}
        self._run(backend_name, backend_factory, ten, ma.col("v").ntile(4).over(order_by="v"),
                  [4, 4, 3, 3, 2, 2, 2, 1, 1, 1])
        two = {"id": [1, 2], "v": [9, 8]}
        self._run(backend_name, backend_factory, two, ma.col("v").ntile(5).over(order_by="v"), [2, 1])

    def test_all_null_partition_distribution(self, backend_name, backend_factory):
        for expr, expected in (
            (ma.col("v").percent_rank().over("g", order_by="v"), [None, None, 1.0, 0.0]),
            (ma.col("v").cume_dist().over("g", order_by="v"), [None, None, 1.0, 0.5]),
            (ma.col("v").ntile(2).over("g", order_by="v"), [None, None, 2, 1]),
        ):
            self._run(backend_name, backend_factory, NULL_PARTITION, expr, expected)

    def test_frame_on_rank_function_is_ignored(self, backend_name, backend_factory):
        """A frame never reaches the denominators: percent_rank is the unframed result."""
        expr = ma.col("v").percent_rank().over(order_by="v", rows_between=(-1, 0))
        self._run(backend_name, backend_factory, UNIQUE, expr, [0.5, None, 1.0, 0.0, None])

    def test_composed_over_keeps_rank_ordering(self, backend_name, backend_factory):
        data = {"id": [1, 2, 3, 4], "a": [1, 1, 2, 2], "b": [2, None, 1, 3]}
        expr = (ma.col("a").percent_rank() + 0).over(order_by=["a", "b"])
        # ranked order (1,NULL) < (1,2) < (2,1) < (2,3)
        self._run(backend_name, backend_factory, data, expr, [1 / 3, 0.0, 2 / 3, 1.0])


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
class TestMixedRankAndFrame:
    """A framed window cannot carry a rank function and a framed aggregate together (Ibis refuses; others already do)."""

    V = {"id": [1, 2, 3, 4], "v": [1, 2, 3, 4]}
    FRAME = (-1, 0)

    def _mixed(self, backend_name, backend_factory, expr):
        if backend_name in ("ibis-duckdb", "ibis-sqlite"):
            with pytest.raises(BackendCapabilityError, match="rank function"):
                _col(backend_name, backend_factory, self.V, expr)
            return
        if backend_name in NARWHALS:  # percent_rank and framed windows are both refused
            with pytest.raises(BackendCapabilityError):
                _col(backend_name, backend_factory, self.V, expr)
            return
        with expect_call_failure(
            when=True,
            reason="398 part 2: Polars row-frame lowering is not implemented; framed windows are refused",
            errors=(BackendCapabilityError,),
        ):
            assert _col(backend_name, backend_factory, self.V, expr) == _approx([1.0, 10 / 3, 17 / 3, 8.0])

    def test_rank_plus_framed_sum_is_refused(self, backend_name, backend_factory):
        expr = (ma.col("v").percent_rank() + ma.col("v").sum()).over(order_by="v", rows_between=self.FRAME)
        self._mixed(backend_name, backend_factory, expr)

    def test_framed_sum_plus_rank_is_refused(self, backend_name, backend_factory):
        expr = (ma.col("v").sum() + ma.col("v").percent_rank()).over(order_by="v", rows_between=self.FRAME)
        self._mixed(backend_name, backend_factory, expr)

    def test_pure_rank_composite_ignores_the_frame(self, backend_name, backend_factory):
        expr = (ma.col("v").percent_rank() + 0).over(order_by="v", rows_between=self.FRAME)
        if backend_name in NARWHALS:
            with pytest.raises(BackendCapabilityError):
                _col(backend_name, backend_factory, self.V, expr)
            return
        assert _col(backend_name, backend_factory, self.V, expr) == _approx([0.0, 1 / 3, 2 / 3, 1.0])

    def test_pure_framed_aggregate_composite_still_works(self, backend_name, backend_factory):
        expr = (ma.col("v").sum() + 1).over(order_by="v", rows_between=self.FRAME)
        if backend_name in NARWHALS:
            with pytest.raises(BackendCapabilityError, match="rows_between"):
                _col(backend_name, backend_factory, self.V, expr)
            return
        with expect_call_failure(
            when=backend_name in ("polars", "polars-lazy"),
            reason="398 part 2: Polars row-frame lowering is not implemented; framed windows are refused",
            errors=(BackendCapabilityError,),
        ):
            assert _col(backend_name, backend_factory, self.V, expr) == [2, 4, 6, 8]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
class TestNullKeyMultiKey:
    """Several sort keys: unranked only when ALL keys are null; null keys of ranked rows sort first."""

    def _run(self, backend_name, backend_factory, data, order, expected):
        expr = ma.col("a").row_number().over(order_by=order)
        if backend_name in NARWHALS and backend_name not in ("narwhals-polars", "narwhals-lazy"):
            with pytest.raises(BackendCapabilityError):  # several keys: existing declared refusal
                _col(backend_name, backend_factory, data, expr)
            return
        assert _col(backend_name, backend_factory, data, expr) == expected

    def test_two_keys_partial_null_is_ranked(self, backend_name, backend_factory):
        data = {"id": [1, 2, 3, 4], "a": [1, 1, 2, 2], "b": [2, None, 1, 3]}
        self._run(backend_name, backend_factory, data, ["a", "b"], [2, 1, 3, 4])
        first_null = {"id": [1, 2], "a": [None, 1], "b": [5, 5]}
        self._run(backend_name, backend_factory, first_null, ["a", "b"], [1, 2])

    def test_two_keys_all_null_is_unranked(self, backend_name, backend_factory):
        data = {"id": [1, 2, 3], "a": [1, None, 2], "b": [1, None, None]}
        self._run(backend_name, backend_factory, data, ["a", "b"], [1, None, 2])

    def test_two_keys_descending_first_key(self, backend_name, backend_factory):
        data = {"id": [1, 2, 3, 4], "a": [None, 3, None, 5], "b": [None, 1, 2, 1]}
        # order -a, b among ranked rows: (None,2) first (null key first), then (5,1), then (3,1); (None,None) unranked
        self._run(backend_name, backend_factory, data, ["-a", "b"], [None, 3, 1, 2])
