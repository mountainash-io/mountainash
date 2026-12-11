"""Cross-backend: null sort keys order the same way in every window (backlog 398).

``SortField.nulls_last`` defaults to True: null keys sort after the others, in either direction, on Polars and Ibis.
"""

from __future__ import annotations

import pytest

import mountainash as ma
from fixtures.backend_registry import ALL_BACKENDS
from fixtures.call_expectations import expect_call_failure
from fixtures.window_oracle import rank_composite_order, window_order
from mountainash.core.constants import SortField
from mountainash.core.types import BackendCapabilityError

POLARS = ("polars", "polars-lazy")
IBIS = ("ibis-duckdb", "ibis-sqlite")
NARWHALS = ("pandas", "narwhals-polars", "narwhals-pandas", "narwhals-lazy", "narwhals-pyarrow")

# Nullable ascending key ``a`` (a=1 twice, broken by ``b``), a second key ``b``, and the values ``v`` to window.
DATA = {
    "id": [1, 2, 3, 4, 5, 6],
    "g": [1, 1, 1, 1, 1, 1],
    "a": [2, None, 1, None, 3, 1],
    "b": [1, 2, 3, 4, 5, 6],
    "v": [10, 20, 30, 40, 50, 60],
}


def _cumulative(data, keys):
    out, total = [None] * len(data["id"]), 0
    for i in window_order(data, keys):
        total += data["v"][i]
        out[i] = total
    return out


def _shifted(data, keys, n):
    """``lag(n)`` for n > 0, ``lead(-n)`` for n < 0, in window order."""
    rows, out = window_order(data, keys), [None] * len(data["id"])
    for position, i in enumerate(rows):
        source = position - n
        out[i] = data["v"][rows[source]] if 0 <= source < len(rows) else None
    return out


def _edge(data, keys, last):
    rows = window_order(data, keys)
    return [data["v"][rows[-1 if last else 0]]] * len(rows)


def _run(backend_name, backend_factory, expr, data=DATA):
    df = backend_factory.create(data, backend_name)
    out = ma.relation(df).select(ma.col("id"), expr.alias("x")).sort("id").to_dict()["x"]
    return [None if x is None or x != x else int(x) for x in out]


def _check(backend_name, backend_factory, expr, expected, data=DATA):
    """Polars and Ibis give the oracle's values. Narwhals windows have no null placement (engine default) and
    some shapes are refused; either way a Narwhals cell is a strict known failure."""
    with expect_call_failure(
        when=backend_name in NARWHALS,
        reason="Narwhals .over(order_by=) has no null placement option (engine default: nulls first), or the shape is refused",
        errors=(AssertionError, BackendCapabilityError),
    ):
        assert _run(backend_name, backend_factory, expr, data) == expected


A_ASC = [("a", False, True), ("b", False, True)]
A_DESC = [("a", True, True), ("b", False, True)]
MIXED = [("a", False, True), ("b", True, True)]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
class TestNullSortKeys:
    def test_cumulative_ascending_puts_null_keys_last(self, backend_name, backend_factory):
        expr = ma.col("v").cum_sum().over("g", order_by="a")
        _check(backend_name, backend_factory, expr, _cumulative(DATA, [("a", False, True)]))

    def test_cumulative_descending_puts_null_keys_last(self, backend_name, backend_factory):
        expr = ma.col("v").cum_sum().over("g", order_by="-a")
        _check(backend_name, backend_factory, expr, _cumulative(DATA, [("a", True, True)]))

    def test_lag_and_lead_over_two_keys(self, backend_name, backend_factory):
        for order, keys in ((["a", "b"], A_ASC), (["-a", "b"], A_DESC), (["a", "-b"], MIXED)):
            _check(backend_name, backend_factory, ma.col("v").lag(1).over("g", order_by=order), _shifted(DATA, keys, 1))
            _check(backend_name, backend_factory, ma.col("v").lead(1).over("g", order_by=order), _shifted(DATA, keys, -1))

    def test_first_and_last_value(self, backend_name, backend_factory):
        for expr, expected in (
            (ma.col("v").first_value().over("g", order_by=["a", "b"]), _edge(DATA, A_ASC, last=False)),
            (ma.col("v").last_value().over("g", order_by=["a", "b"]), _edge(DATA, A_ASC, last=True)),
            (ma.col("v").last_value().over("g", order_by=["-a", "b"]), _edge(DATA, A_DESC, last=True)),
        ):
            _check(backend_name, backend_factory, expr, expected)

    def test_tied_keys_keep_physical_order(self, backend_name, backend_factory):
        """Rows tied on a present key and rows tied on a null key each keep their physical order."""
        data = {"id": [1, 2, 3, 4, 5], "g": [1] * 5, "a": [7, None, 7, None, 7], "v": [10, 20, 30, 40, 50]}
        keys = [("a", False, True)]
        _check(backend_name, backend_factory, ma.col("v").cum_sum().over("g", order_by="a"), _cumulative(data, keys), data)
        _check(backend_name, backend_factory, ma.col("v").lag(1).over("g", order_by="a"), _shifted(data, keys, 1), data)


def _with_sort(expr, *fields):
    """The expression with its window ordered by explicit SortFields (``.over`` only builds the default)."""
    node = expr._node
    spec = node.window_spec.model_copy(update={"order_by": list(fields)})
    return type(expr)(node.model_copy(update={"window_spec": spec}))


# a and b both hold nulls so each key's placement matters
BOTH = {
    "id": [1, 2, 3, 4, 5],
    "g": [1, 1, 1, 1, 1],
    "a": [1, None, 1, None, 2],
    "b": [None, 2, 3, None, 4],
    "v": [10, 20, 30, 40, 50],
}


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", POLARS + IBIS)
class TestExplicitNullPlacement:
    """``SortField.nulls_last`` is honoured per key, with either direction (set on the window spec directly)."""

    @pytest.mark.parametrize(
        "fields",
        [
            [SortField(column="a", nulls_last=False)],
            [SortField(column="a", descending=True, nulls_last=False)],
            [SortField(column="a", nulls_last=False), SortField(column="b", nulls_last=True)],
            [SortField(column="a", descending=True, nulls_last=True), SortField(column="b", nulls_last=False)],
            [SortField(column="a", nulls_last=True), SortField(column="b", descending=True, nulls_last=False)],
            [SortField(column="a", nulls_last=False), SortField(column="b", nulls_last=False)],
        ],
        ids=lambda fields: "+".join(f"{f.column}{'-' if f.descending else ''}{'L' if f.nulls_last else 'F'}" for f in fields),
    )
    def test_cumulative_and_lag(self, backend_name, backend_factory, fields):
        keys = [(f.column, f.descending, f.nulls_last) for f in fields]
        cumulative = _with_sort(ma.col("v").cum_sum().over("g", order_by="a"), *fields)
        assert _run(backend_name, backend_factory, cumulative, BOTH) == _cumulative(BOTH, keys)
        lagged = _with_sort(ma.col("v").lag(1).over("g", order_by="a"), *fields)
        assert _run(backend_name, backend_factory, lagged, BOTH) == _shifted(BOTH, keys, 1)


# a and b both hold nulls; row 4 is null on every key, rows 2 and 6 only on ``a``, row 1 only on ``b``
PARTIAL = {
    "id": [1, 2, 3, 4, 5, 6],
    "g": [1, 1, 1, 1, 1, 1],
    "a": [1, None, 1, None, 2, None],
    "b": [None, 2, 3, None, 4, 5],
    "v": [10, 20, 30, 40, 50, 60],
}
RANK_COMPOSITE_ORDERS = {
    "a": ("a", [("a", False)]),
    "-a": ("-a", [("a", True)]),
    "a,b": (["a", "b"], [("a", False), ("b", False)]),
    "-a,b": (["-a", "b"], [("a", True), ("b", False)]),
    "a,-b": (["a", "-b"], [("a", False), ("b", True)]),
    "-a,-b": (["-a", "-b"], [("a", True), ("b", True)]),
}


def _shifted_in(rows, data, n):
    """``lag(n)`` for n > 0, ``lead(-n)`` for n < 0, over rows already in window order."""
    out = [None] * len(rows)
    for position, i in enumerate(rows):
        source = position - n
        out[i] = data["v"][rows[source]] if 0 <= source < len(rows) else None
    return out


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", POLARS + IBIS)
class TestRankCompositeOrder:
    """A window holding a rank-family function orders every call in it by the rank ordering (backlog 376): rows
    whose keys are all null last, partially-null rows with their null key first. Narwhals has no percent_rank."""

    @pytest.mark.parametrize("order", sorted(RANK_COMPOSITE_ORDERS))
    def test_lag_and_lead_beside_a_rank_follow_the_rank_ordering(self, backend_name, backend_factory, order):
        order_by, keys = RANK_COMPOSITE_ORDERS[order]
        rows = rank_composite_order(PARTIAL, keys)
        zero = ma.coalesce(ma.col("a").percent_rank() * 0, 0)  # a rank in the composite; its value is 0
        for build, n in ((lambda: ma.col("v").lag(1), 1), (lambda: ma.col("v").lead(1), -1)):
            expr = (zero + build()).over("g", order_by=order_by)
            assert _run(backend_name, backend_factory, expr, PARTIAL) == _shifted_in(rows, PARTIAL, n)

    def test_composite_without_a_rank_keeps_the_nulls_last_ordering(self, backend_name, backend_factory):
        keys = [("a", False, True), ("b", False, True)]
        expr = (ma.col("v").lag(1) + 0).over("g", order_by=["a", "b"])
        assert _run(backend_name, backend_factory, expr, PARTIAL) == _shifted(PARTIAL, keys, 1)
