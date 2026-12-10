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


# Input order deliberately disagrees with order_by order.
ORD = {
    "cust": [1, 1, 2, 2, 3],
    "id": [10, 20, 30, 40, 50],
    "o": [5, 3, 2, 9, 1],
    "v": [None, 11, None, 44, 55],
}
ORD_ROWS = [dict(zip(ORD, vals)) for vals in zip(*ORD.values())]


def _by_id(rows):
    return sorted(rows, key=lambda r: r["id"])


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
class TestUniqueOrderBy:
    def test_first_by_order_by_is_portable(self, backend_name, backend_factory):
        df = backend_factory.create(ORD, backend_name)
        rows = ma.relation(df).unique("cust", keep="first", order_by="o").to_dicts()
        assert _by_id(rows) == [ORD_ROWS[1], ORD_ROWS[2], ORD_ROWS[4]]  # min o per cust, v preserved (incl. null)

    def test_last_by_order_by_is_portable(self, backend_name, backend_factory):
        df = backend_factory.create(ORD, backend_name)
        rows = ma.relation(df).unique("cust", keep="last", order_by=["o"]).to_dicts()
        assert _by_id(rows) == [ORD_ROWS[0], ORD_ROWS[3], ORD_ROWS[4]]

    def test_maintain_order_with_order_by_returns_order_by_order(self, backend_name, backend_factory):
        df = backend_factory.create(ORD, backend_name)
        rel = ma.relation(df)
        assert [r["id"] for r in rel.unique("cust", keep="first", order_by="o", maintain_order=True).to_dicts()] == [50, 30, 20]
        assert [r["id"] for r in rel.unique("cust", keep="last", order_by="o", maintain_order=True).to_dicts()] == [50, 10, 40]

    def test_order_by_has_no_effect_for_any_and_none(self, backend_name, backend_factory):
        df = backend_factory.create(ORD, backend_name)
        rel = ma.relation(df)
        assert rel.unique("cust", keep="none", order_by="o").to_dicts() == [ORD_ROWS[4]]
        assert sorted(r["cust"] for r in rel.unique("cust", keep="any", order_by="o").to_dicts()) == [1, 2, 3]

    def test_null_in_order_by_sorts_first(self, backend_name, backend_factory):
        df = backend_factory.create({"k": [1, 1, 1], "o": [None, 2, 1], "id": [1, 2, 3]}, backend_name)
        rel = ma.relation(df)
        assert rel.unique("k", keep="first", order_by="o").to_dicts()[0]["id"] == 1   # null first
        assert rel.unique("k", keep="last", order_by="o").to_dicts()[0]["id"] == 2    # max non-null last

    def test_preceding_sort_does_not_define_first(self, backend_name, backend_factory):
        df = backend_factory.create(ORD, backend_name)
        rel = ma.relation(df).sort("o")
        if backend_name in NO_ROW_ORDER:
            with pytest.raises(BackendCapabilityError):
                rel.unique("cust", keep="first").to_dicts()
        else:
            assert len(rel.unique("cust", keep="first").to_dicts()) == 3

    def test_schema_unchanged_by_options(self, backend_name, backend_factory):
        df = backend_factory.create(ORD, backend_name)
        rel = ma.relation(df).unique("cust", keep="first", order_by="o", maintain_order=True)
        assert rel.columns == ["cust", "id", "o", "v"]

    @pytest.mark.parametrize("bad", [[], "", [1], ["o", 2]])
    def test_invalid_order_by_raises_at_build_time(self, backend_name, backend_factory, bad):
        df = backend_factory.create(ORD, backend_name)
        with pytest.raises(ValueError, match="order_by"):
            ma.relation(df).unique("cust", keep="first", order_by=bad)


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", INPUT_ORDER)
class TestUniqueInputRowOrder:
    def test_first_last_follow_input_order_and_keep_null_values(self, backend_name, backend_factory):
        df = backend_factory.create(ORD, backend_name)
        rel = ma.relation(df)
        assert _by_id(rel.unique("cust", keep="first").to_dicts()) == [ORD_ROWS[0], ORD_ROWS[2], ORD_ROWS[4]]
        assert _by_id(rel.unique("cust", keep="last").to_dicts()) == [ORD_ROWS[1], ORD_ROWS[3], ORD_ROWS[4]]

    def test_maintain_order_keeps_kept_rows_input_positions(self, backend_name, backend_factory):
        df = backend_factory.create(ORD, backend_name)
        rel = ma.relation(df)
        assert [r["id"] for r in rel.unique("cust", keep="first", maintain_order=True).to_dicts()] == [10, 30, 50]
        assert [r["id"] for r in rel.unique("cust", keep="last", maintain_order=True).to_dicts()] == [20, 40, 50]

    def test_maintain_order_with_interleaved_keys(self, backend_name, backend_factory):
        # group order differs from kept-row order for keep="last": cust 1's last row (id 3) precedes cust 2's (id 5)
        df = backend_factory.create({"cust": [1, 2, 1, 3, 2, 3], "id": [1, 2, 3, 4, 5, 6]}, backend_name)
        rel = ma.relation(df)
        assert [r["id"] for r in rel.unique("cust", keep="first", maintain_order=True).to_dicts()] == [1, 2, 4]
        assert [r["id"] for r in rel.unique("cust", keep="last", maintain_order=True).to_dicts()] == [3, 5, 6]
        any_ids = [r["id"] for r in rel.unique("cust", maintain_order=True).to_dicts()]
        assert any_ids == sorted(any_ids) and len(any_ids) == 3  # whichever row is kept, positions stay in input order

    def test_whole_row_maintain_order_first_vs_last(self, backend_name, backend_factory):
        df = backend_factory.create({"a": [1, 2, 2, 1]}, backend_name)
        rel = ma.relation(df)
        assert [r["a"] for r in rel.unique(keep="first", maintain_order=True).to_dicts()] == [1, 2]
        assert [r["a"] for r in rel.unique(keep="last", maintain_order=True).to_dicts()] == [2, 1]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", NO_ROW_ORDER)
@pytest.mark.parametrize("columns,kwargs", [
    (("cust",), {"keep": "first"}), (("cust",), {"keep": "last"}), (("cust",), {"maintain_order": True}),
    (("cust",), {"keep": "none", "maintain_order": True}),
    ((), {"maintain_order": True}), ((), {"keep": "last", "maintain_order": True}),  # whole-row, order requested
])
def test_no_row_order_backends_refuse_order_dependent_options_without_order_by(backend_name, backend_factory, columns, kwargs):
    df = backend_factory.create(ORD, backend_name)
    with pytest.raises(BackendCapabilityError) as raised:
        ma.relation(df).unique(*columns, **kwargs).to_dicts()
    assert raised.value.function_key is RKEY_SUBSTRAIT_REL.DISTINCT
    assert raised.value.limitation is not None
    assert "order_by" in str(raised.value)  # tells the caller the portable path
