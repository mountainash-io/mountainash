"""Relation predicates booleanize non-terminal ternary; projections keep raw integers (backlog 423)."""

from __future__ import annotations

import pytest

import mountainash as ma
from fixtures.backend_registry import ALL_BACKENDS

pytestmark = pytest.mark.cross_backend

DATA = {"id": [1, 2, 3], "age": [37, 22, None]}  # over 30: TRUE, FALSE, UNKNOWN


def over_30():
    return ma.t_col("age").t_gt(30)


def ids(relation) -> list[int]:
    return sorted(relation.to_dict()["id"])


@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
class TestFilterAndRemoveBooleanize:
    def test_filter_keeps_only_definite_true_and_equals_an_explicit_t_is_true(self, backend_name, backend_factory):
        df = backend_factory.create(DATA, backend_name)
        implicit = ids(ma.relation(df).filter(over_30()))
        explicit = ids(ma.relation(df).filter(over_30().t_is_true()))
        assert implicit == explicit == [1]

    def test_terminal_predicate_is_not_rewrapped(self, backend_name, backend_factory):
        df = backend_factory.create(DATA, backend_name)
        assert ids(ma.relation(df).filter(over_30().t_maybe_true())) == [1, 3]
        assert ids(ma.relation(df).filter(over_30().t_is_unknown())) == [3]
        assert ids(ma.relation(df).filter(over_30().t_is_false())) == [2]

    def test_remove_drops_only_definite_true(self, backend_name, backend_factory):
        df = backend_factory.create(DATA, backend_name)
        assert ids(ma.relation(df).remove(over_30())) == [2, 3]

    def test_ternary_predicate_combines_with_a_boolean_predicate(self, backend_name, backend_factory):
        df = backend_factory.create(DATA, backend_name)
        assert ids(ma.relation(df).filter(over_30(), ma.col("id") > 0)) == [1]
        assert ids(ma.relation(df).filter(ma.col("id") > 1, over_30())) == []

    def test_boolean_predicate_is_unchanged(self, backend_name, backend_factory):
        df = backend_factory.create(DATA, backend_name)
        assert ids(ma.relation(df).filter(ma.col("age") > 30)) == [1]


@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
class TestProjectionKeepsRawTernary:
    def test_select_and_with_columns_return_raw_integers(self, backend_name, backend_factory):
        df = backend_factory.create(DATA, backend_name)
        for rel in (
            ma.relation(df).select(ma.col("id"), over_30().alias("r")),
            ma.relation(df).with_columns(over_30().alias("r")),
        ):
            rows = rel.to_dict()
            by_id = dict(zip(rows["id"], rows["r"]))
            assert by_id == {1: 1, 2: -1, 3: 0}
            assert all(type(v) is int for v in rows["r"]), "raw integers, not booleans"

    def test_a_projected_ternary_column_filters_by_its_integer_value(self, backend_name, backend_factory):
        df = backend_factory.create(DATA, backend_name)
        projected = ma.relation(df).select(ma.col("id"), over_30().alias("r"))
        assert ids(projected.filter(ma.col("r") == 1)) == [1]
