"""A `t_col` sentinel set only adds to null: null is always UNKNOWN (backlog 396).

Plain Python-list data (`backend_factory`) is deliberate: on pandas a null becomes NaN,
which `!=` reports as TRUE, the case the old replace-the-default rule got wrong.
"""

from __future__ import annotations

import pytest

import mountainash as ma
from fixtures.backend_registry import ALL_BACKENDS

pytestmark = pytest.mark.cross_backend

AGES = {"age": [37, 22, None]}
CTX = {"ctx": ["AU", "<NA>", None]}


@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
class TestNullIsAlwaysUnknown:
    @pytest.mark.parametrize(
        "method,expected",
        [
            ("t_gt", [1, 0, 0]),
            ("t_ge", [1, 0, 0]),
            ("t_lt", [-1, 0, 0]),
            ("t_le", [-1, 0, 0]),
            ("t_eq", [-1, 0, 0]),
            ("t_ne", [1, 0, 0]),
        ],
    )
    def test_comparison_maps_null_to_unknown_when_the_set_omits_none(
        self, backend_name, backend_factory, collect_expr, method, expected
    ):
        df = backend_factory.create(AGES, backend_name)
        expr = getattr(ma.t_col("age", unknown={22}), method)(30)
        assert collect_expr(df, expr) == expected, f"[{backend_name}] {method}: 37 vs 30, sentinel 22, null"

    def test_one_declaration_gives_the_same_null_answer_for_every_operation(
        self, backend_name, backend_factory, collect_expr
    ):
        df = backend_factory.create(CTX, backend_name)
        ctx = ma.t_col("ctx", unknown={"<NA>"})
        assert collect_expr(df, ctx.t_eq("AU")) == [1, 0, 0]
        assert collect_expr(df, ctx.t_ne("AU")) == [-1, 0, 0]
        assert collect_expr(df, ctx.t_is_in("AU", "NZ")) == [1, 0, 0]
        assert collect_expr(df, ctx.t_is_not_in("AU", "NZ")) == [-1, 0, 0]

    def test_none_in_the_set_is_redundant_and_an_empty_set_equals_the_default(
        self, backend_name, backend_factory, collect_expr
    ):
        df = backend_factory.create(AGES, backend_name)
        default = collect_expr(df, ma.t_col("age").t_gt(30))
        assert default == [1, -1, 0]
        assert collect_expr(df, ma.t_col("age", unknown=set()).t_gt(30)) == default
        assert collect_expr(df, ma.t_col("age", unknown={None}).t_gt(30)) == default
        with_none = collect_expr(df, ma.t_col("age", unknown={22, None}).t_gt(30))
        without_none = collect_expr(df, ma.t_col("age", unknown={22}).t_gt(30))
        assert with_none == without_none == [1, 0, 0]

    def test_a_null_right_operand_is_unknown_too(self, backend_name, backend_factory, collect_expr):
        df = backend_factory.create({"age": [37, 22, 40], "limit": [30, -1, None]}, backend_name)
        expr = ma.col("age").t_gt(ma.t_col("limit", unknown={-1}))
        assert collect_expr(df, expr) == [1, 0, 0]
