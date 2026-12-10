"""Null placement in Relation.sort is identical on every backend (item 405)."""
from __future__ import annotations

import pytest

import mountainash as ma
from mountainash.core.constants import SortField
from mountainash.core.types import BackendCapabilityError
from mountainash.relations.core.relation_system.relation_keys.enums import RKEY_SUBSTRAIT_REL

from fixtures.backend_registry import ALL_BACKENDS

NARWHALS_FAMILY = [b for b in ALL_BACKENDS if b == "pandas" or b.startswith("narwhals")]
NON_NARWHALS = [b for b in ALL_BACKENDS if b not in NARWHALS_FAMILY]

ONE_NULL = {"a": [5, None, 7, 1], "id": [1, 2, 3, 4]}

PLACEMENTS = [
    pytest.param({}, [None, 1, 5, 7], id="default-asc-nulls-first"),
    pytest.param({"descending": True}, [None, 7, 5, 1], id="default-desc-nulls-first"),
    pytest.param({"nulls_last": False}, [None, 1, 5, 7], id="explicit-first-asc"),
    pytest.param({"nulls_last": True}, [1, 5, 7, None], id="last-asc"),
    pytest.param({"descending": True, "nulls_last": True}, [7, 5, 1, None], id="last-desc"),
    pytest.param({"descending": True, "nulls_last": False}, [None, 7, 5, 1], id="first-desc-absolute"),
]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
@pytest.mark.parametrize("kwargs,expected", PLACEMENTS)
def test_sort_null_placement(backend_name, backend_factory, kwargs, expected):
    df = backend_factory.create(ONE_NULL, backend_name)
    rows = ma.relation(df).sort("a", **kwargs).to_dicts()
    assert [r["a"] for r in rows] == expected


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_sort_two_nulls_default_first_and_last(backend_name, backend_factory):
    df = backend_factory.create({"a": [None, 3, None, 1]}, backend_name)
    assert [r["a"] for r in ma.relation(df).sort("a").to_dicts()] == [None, None, 1, 3]
    assert [r["a"] for r in ma.relation(df).sort("a", nulls_last=True).to_dicts()] == [1, 3, None, None]


MULTI = {"a": [1, None, 1, None], "b": [2, None, None, 1], "id": [1, 2, 3, 4]}


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_sort_equal_valued_per_column_list_is_accepted_everywhere(backend_name, backend_factory):
    # [True, True] is one placement for every key: Narwhals' single bool can express it.
    df = backend_factory.create(MULTI, backend_name)
    rows = ma.relation(df).sort("a", "b", nulls_last=[True, True]).to_dicts()
    assert [r["id"] for r in rows] == [1, 3, 4, 2]  # a=1:(b=2,b=None), a=None:(b=1,b=None)


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", NON_NARWHALS)
def test_sort_mixed_per_column_nulls_last(backend_name, backend_factory):
    df = backend_factory.create(MULTI, backend_name)
    rows = ma.relation(df).sort("a", "b", nulls_last=[False, True]).to_dicts()
    # a nulls first; within equal a, b nulls last
    assert [r["id"] for r in rows] == [4, 2, 1, 3]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", NARWHALS_FAMILY)
def test_sort_mixed_per_column_nulls_last_is_a_declared_narwhals_limit(backend_name, backend_factory):
    df = backend_factory.create(MULTI, backend_name)
    with pytest.raises(BackendCapabilityError) as raised:
        ma.relation(df).sort("a", "b", nulls_last=[False, True]).to_dicts()
    assert raised.value.function_key is RKEY_SUBSTRAIT_REL.SORT
    assert raised.value.limitation is not None  # raised by the declared fact, not an ad-hoc error


@pytest.mark.parametrize("bad", [[True], [True, False, True]])
def test_sort_nulls_last_length_mismatch_raises(bad):
    with pytest.raises(ValueError, match="nulls_last"):
        ma.relation({"a": [1], "b": [2]}).sort("a", "b", nulls_last=bad)


def test_sort_node_carries_normalized_flags_and_window_default_is_untouched():
    node = ma.relation({"a": [1], "b": [2]}).sort("a", "b", nulls_last=[True, False])._node
    assert [sf.nulls_last for sf in node.sort_fields] == [True, False]
    assert ma.relation({"a": [1]}).sort("a")._node.sort_fields[0].nulls_last is False
    assert SortField(column="a").nulls_last is True  # windows share this default; do not change it
