"""Cross-backend semantics of ``ma.sum_horizontal`` (backlog 397).

``ma.sum_horizontal`` follows Polars ``sum_horizontal``: nulls are skipped by
default (``ignore_nulls=True``), a row of only nulls sums to 0, and
``ignore_nulls=False`` propagates a null. The result is a full expression
builder, so it takes ``.alias()``; an unaliased result keeps the first
input's name.
"""

from __future__ import annotations

import pytest

import mountainash as ma
from fixtures.backend_registry import ALL_BACKENDS

DATA = {"a": [1, None, 3, None], "b": [10, 20, None, None], "c": [100, 200, 300, None]}


def _select(df, *exprs):
    return ma.relation(df).select(*exprs)


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
class TestSumHorizontalNulls:
    def test_nulls_are_skipped_by_default(self, backend_name, backend_factory):
        df = backend_factory.create(DATA, backend_name)
        result = _select(df, ma.sum_horizontal(ma.col("a"), ma.col("b")).alias("t"))

        assert result.to_dict()["t"] == [11, 20, 3, 0]

    def test_three_operands_skip_nulls(self, backend_name, backend_factory):
        df = backend_factory.create(DATA, backend_name)
        result = _select(
            df,
            ma.sum_horizontal(ma.col("a"), ma.col("b"), ma.col("c")).alias("t"),
        )

        assert result.to_dict()["t"] == [111, 220, 303, 0]

    def test_ignore_nulls_true_is_the_default(self, backend_name, backend_factory):
        df = backend_factory.create(DATA, backend_name)
        default = _select(
            df, ma.sum_horizontal(ma.col("a"), ma.col("b")).alias("t")
        ).to_dict()["t"]
        explicit = _select(
            df,
            ma.sum_horizontal(ma.col("a"), ma.col("b"), ignore_nulls=True).alias("t"),
        ).to_dict()["t"]

        assert default == explicit

    def test_ignore_nulls_false_propagates_null(self, backend_name, backend_factory):
        df = backend_factory.create(DATA, backend_name)
        result = _select(
            df,
            ma.sum_horizontal(ma.col("a"), ma.col("b"), ignore_nulls=False).alias("t"),
        )

        assert result.to_dict()["t"] == [11, None, None, None]

    def test_literal_operand(self, backend_name, backend_factory):
        df = backend_factory.create(DATA, backend_name)
        result = _select(df, ma.sum_horizontal(ma.col("a"), 5).alias("t"))

        assert result.to_dict()["t"] == [6, 5, 8, 5]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
class TestSumHorizontalNaming:
    def test_result_supports_alias(self, backend_name, backend_factory):
        df = backend_factory.create(DATA, backend_name)
        expression = ma.sum_horizontal(ma.col("a"), ma.col("b"))

        assert hasattr(expression, "alias")
        result = _select(df, expression.alias("total"))
        assert result.columns == ["total"]
        assert result.to_dict()["total"] == [11, 20, 3, 0]

    def test_unaliased_result_keeps_first_input_name(
        self, backend_name, backend_factory
    ):
        df = backend_factory.create(DATA, backend_name)
        result = _select(df, ma.sum_horizontal(ma.col("b"), ma.col("a")))

        assert result.to_dict() == {"b": [11, 20, 3, 0]}

    def test_result_composes_with_further_operations(
        self, backend_name, backend_factory
    ):
        df = backend_factory.create(DATA, backend_name)
        expression = ma.sum_horizontal(ma.col("a"), ma.col("b")).gt(10).alias("big")
        result = _select(df, expression)

        assert result.to_dict()["big"] == [True, True, False, False]
