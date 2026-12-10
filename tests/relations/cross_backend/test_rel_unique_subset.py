"""unique(subset): whole rows, keep semantics, schema (item 406)."""
from __future__ import annotations

import pytest

import mountainash as ma
from mountainash.core.types import BackendCapabilityError
from mountainash.relations.core.relation_system.relation_keys.enums import RKEY_SUBSTRAIT_REL

from fixtures.backend_registry import ALL_BACKENDS

SRC = {"cust": [1, 1, 2, 2, 3], "id": [1, 2, 3, 4, 5], "v": [10, 20, None, 40, 50]}
SRC_ROWS = [dict(zip(SRC, vals)) for vals in zip(*SRC.values())]
NO_ROW_ORDER = ["ibis-duckdb", "ibis-sqlite", "narwhals-lazy"]
INPUT_ORDER = [b for b in ALL_BACKENDS if b not in NO_ROW_ORDER]


def _rows(rel):
    return sorted(rel.to_dicts(), key=lambda r: r["id"])


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
class TestUniqueSubsetWholeRows:
    def test_returns_all_columns_and_one_valid_whole_row_per_key(self, backend_name, backend_factory):
        df = backend_factory.create(SRC, backend_name)
        rel = ma.relation(df).unique("cust")
        assert rel.columns == ["cust", "id", "v"]
        rows = rel.to_dicts()
        assert sorted(r["cust"] for r in rows) == [1, 2, 3]
        for row in rows:  # a whole, unmixed source row (null v of (2,3,None) must not be filled from (2,4,40))
            assert row in SRC_ROWS

    def test_subset_keyword_is_equivalent(self, backend_name, backend_factory):
        df = backend_factory.create(SRC, backend_name)
        assert sorted(r["cust"] for r in ma.relation(df).unique(subset=["cust"]).to_dicts()) == [1, 2, 3]

    def test_keep_none_keeps_only_keys_that_occur_once(self, backend_name, backend_factory):
        df = backend_factory.create(SRC, backend_name)
        assert ma.relation(df).unique("cust", keep="none").to_dicts() == [{"cust": 3, "id": 5, "v": 50}]

    def test_null_keys_form_one_group(self, backend_name, backend_factory):
        df = backend_factory.create({"k": [1, None, None, 2], "id": [1, 2, 3, 4]}, backend_name)
        rel = ma.relation(df)
        any_rows = rel.unique("k").to_dicts()
        assert len(any_rows) == 3 and sorted(r["id"] for r in any_rows if r["k"] is not None) == [1, 4]
        assert sum(1 for r in any_rows if r["k"] is None) == 1
        assert _rows(rel.unique("k", keep="none")) == [{"k": 1, "id": 1}, {"k": 2, "id": 4}]

    def test_whole_row_unique_all_columns(self, backend_name, backend_factory):
        df = backend_factory.create({"a": [1, 1, 2, 3], "b": [None, None, 2, 3]}, backend_name)
        rel = ma.relation(df)
        assert sorted((r["a"], r["b"]) for r in rel.unique().to_dicts()) == [(1, None), (2, 2), (3, 3)]
        assert sorted((r["a"], r["b"]) for r in rel.unique(keep="none").to_dicts()) == [(2, 2), (3, 3)]

    @pytest.mark.parametrize("bad", ["bogus", "ANY", "", None, True])
    def test_invalid_keep_raises_at_build_time(self, backend_name, backend_factory, bad):
        df = backend_factory.create(SRC, backend_name)
        with pytest.raises(ValueError, match="keep"):
            ma.relation(df).unique("cust", keep=bad)

    def test_schema_is_the_full_input_schema_before_collect(self, backend_name, backend_factory):
        df = backend_factory.create(SRC, backend_name)
        rel = ma.relation(df).unique("cust")
        assert rel.columns == ["cust", "id", "v"]
        assert list(rel.schema) == ["cust", "id", "v"]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
@pytest.mark.parametrize("keep", ["first", "last"])
def test_whole_row_first_last_is_plain_distinct_on_every_backend(backend_name, backend_factory, keep):
    # Duplicate whole rows are identical, so no row order is needed: no refusal anywhere.
    df = backend_factory.create({"a": [1, 1, 2, 3], "b": [None, None, 2, 3]}, backend_name)
    rel = ma.relation(df).unique(keep=keep)
    assert rel._node.keep == "any"
    assert sorted((r["a"], r["b"]) for r in rel.to_dicts()) == [(1, None), (2, 2), (3, 3)]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", INPUT_ORDER)
def test_first_last_honour_input_row_order_where_it_exists(backend_name, backend_factory):
    df = backend_factory.create(SRC, backend_name)
    rel = ma.relation(df)
    assert _rows(rel.unique("cust", keep="first")) == [SRC_ROWS[0], SRC_ROWS[2], SRC_ROWS[4]]
    assert _rows(rel.unique("cust", keep="last")) == [SRC_ROWS[1], SRC_ROWS[3], SRC_ROWS[4]]


def test_ibis_polars_subset_unique_is_declared_unsupported():
    import ibis
    import polars as pl
    con = ibis.polars.connect()
    table = con.create_table("t", pl.DataFrame(SRC))
    with pytest.raises(BackendCapabilityError) as raised:
        ma.relation(table).unique("cust").to_dicts()
    assert raised.value.limitation is not None
    assert ma.relation(table).unique().to_dicts()  # whole-row DISTINCT keeps working (no window needed)
    for keep in ("first", "last"):  # whole-row first/last is ordinary DISTINCT here too
        assert len(ma.relation(table).unique(keep=keep).to_dicts()) == len(ma.relation(table).unique().to_dicts())
