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

        assert result.to_dict()["t"] == [11, 20, 3, None]

    def test_three_operands_skip_nulls(self, backend_name, backend_factory):
        df = backend_factory.create(DATA, backend_name)
        result = _select(
            df,
            ma.sum_horizontal(ma.col("a"), ma.col("b"), ma.col("c")).alias("t"),
        )

        assert result.to_dict()["t"] == [111, 220, 303, None]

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
        assert result.to_dict()["total"] == [11, 20, 3, None]

    def test_unaliased_result_keeps_first_input_name(
        self, backend_name, backend_factory
    ):
        df = backend_factory.create(DATA, backend_name)
        result = _select(df, ma.sum_horizontal(ma.col("b"), ma.col("a")))

        assert result.to_dict() == {"b": [11, 20, 3, None]}

    def test_result_composes_with_further_operations(
        self, backend_name, backend_factory
    ):
        df = backend_factory.create(DATA, backend_name)
        expression = ma.sum_horizontal(ma.col("a"), ma.col("b")).gt(10).alias("big")
        result = _select(df, expression)

        big = result.to_dict()["big"]
        assert big[:3] == [True, True, False]
        assert big[3] in (None, False)  # the all-null row sums to null; pandas reads NaN > 10 as False


def _typed_native(backend_name: str, table):
    import ibis
    import narwhals as nw
    import polars as pl

    if backend_name == "polars":
        return pl.from_arrow(table)
    if backend_name == "narwhals-pyarrow":
        return nw.from_native(table, eager_only=True)
    if backend_name == "ibis-duckdb":
        return ibis.duckdb.connect().create_table("typed", table)
    raise AssertionError(backend_name)


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ["polars", "narwhals-pyarrow", "ibis-duckdb"])
class TestSumHorizontalKeepsOperandTypes:
    """Null skipping must not introduce a literal of another type (duration, UInt64)."""

    def test_unsigned_64_bit_operands_above_the_signed_range(self, backend_name):
        import pyarrow as pa

        table = pa.table(
            {
                "a": pa.array([2**63 + 1, None, None], pa.uint64()),
                "b": pa.array([1, 5, None], pa.uint64()),
            }
        )
        relation = ma.relation(_typed_native(backend_name, table))

        result = relation.select(ma.sum_horizontal(ma.col("a"), ma.col("b")).alias("t"))

        assert result.to_dict()["t"][:2] == [2**63 + 2, 5]

    @pytest.mark.parametrize("operands", [2, 3])
    def test_duration_operands(self, backend_name, operands):
        import datetime as dt

        import pyarrow as pa

        if backend_name == "ibis-duckdb":
            pytest.xfail("DuckDB INTERVAL exports as Arrow month_day_nano_interval, which Python egress cannot read")
        second = dt.timedelta(seconds=1)
        columns = {
            "a": pa.array([second, None], pa.duration("us")),
            "b": pa.array([2 * second, None], pa.duration("us")),
            "c": pa.array([4 * second, None], pa.duration("us")),
        }
        names = ["a", "b", "c"][:operands]
        relation = ma.relation(_typed_native(backend_name, pa.table({n: columns[n] for n in names})))

        result = relation.select(ma.sum_horizontal(*[ma.col(n) for n in names]).alias("t"))

        assert result.to_dict()["t"][0] == dt.timedelta(seconds=sum([1, 2, 4][:operands]))
