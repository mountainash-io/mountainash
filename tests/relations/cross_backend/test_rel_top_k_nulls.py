"""top_k / bottom_k: nulls come after every non-null value (Polars semantics), item 405."""
from __future__ import annotations

import pytest

import mountainash as ma

from fixtures.backend_registry import ALL_BACKENDS

DATA = {"amount": [5, None, 7, 1], "id": [1, 2, 3, 4]}


def _amounts(rel):
    return [r["amount"] for r in rel.to_dicts()]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
@pytest.mark.parametrize("k,expected", [
    (1, [7]), (2, [7, 5]), (3, [7, 5, 1]),
    (4, [7, 5, 1, None]),   # null appears only when fewer than k non-null rows exist
    (10, [7, 5, 1, None]),  # k beyond the row count
])
def test_top_k_never_ranks_null_above_values(backend_name, backend_factory, k, expected):
    df = backend_factory.create(DATA, backend_name)
    assert _amounts(ma.relation(df).top_k(k, by="amount")) == expected


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
@pytest.mark.parametrize("k,expected", [
    (1, [1]), (3, [1, 5, 7]), (4, [1, 5, 7, None]), (10, [1, 5, 7, None]),
])
def test_bottom_k_never_ranks_null_below_values(backend_name, backend_factory, k, expected):
    df = backend_factory.create(DATA, backend_name)
    assert _amounts(ma.relation(df).bottom_k(k, by="amount")) == expected


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_top_k_with_two_nulls_and_sort_default_independent(backend_name, backend_factory):
    df = backend_factory.create({"amount": [None, 2, None, 9, 4]}, backend_name)
    rel = ma.relation(df)
    assert _amounts(rel.top_k(3, by="amount")) == [9, 4, 2]
    assert _amounts(rel.top_k(4, by="amount"))[:3] == [9, 4, 2]
    # sort puts nulls first by default, top_k must not inherit that
    assert _amounts(rel.sort("amount").head(1)) == [None]
    assert _amounts(rel.top_k(1, by="amount")) == [9]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_top_k_multi_key_ranks_secondary_nulls_last(backend_name, backend_factory):
    # primary key ties (g=1 three times) force the secondary key x to decide, including a null x
    df = backend_factory.create({"g": [1, 1, 1, 2], "x": [None, 4, 3, 9]}, backend_name)
    rel = ma.relation(df)
    pairs = lambda r: [(row["g"], row["x"]) for row in r.to_dicts()]  # noqa: E731
    assert pairs(rel.top_k(3, by=["g", "x"])) == [(2, 9), (1, 4), (1, 3)]
    assert pairs(rel.top_k(4, by=["g", "x"])) == [(2, 9), (1, 4), (1, 3), (1, None)]
    assert pairs(rel.bottom_k(4, by=["g", "x"])) == [(1, 3), (1, 4), (1, None), (2, 9)]
