"""Ibis `sum_horizontal` types its all-null zero ONLY from the item-67 metadata-only resolver.

Ibis-specific on purpose: this exercises the resolver contract (unbound table = no
backend, no rows), which has no cross-backend equivalent; value semantics are covered
cross-backend in cross_backend/test_sum_horizontal.py.
"""

from __future__ import annotations

import ibis
import pytest

import mountainash as ma
from mountainash.core.capabilities.policy import _new_execution_context
from mountainash.core.constants import CONST_BACKEND
from mountainash.core.types import BackendCapabilityError
from mountainash.expressions.core.expression_system.expsys_base import get_expression_system
from mountainash.expressions.core.unified_visitor import UnifiedExpressionVisitor

DIALECTS = ["ibis-duckdb", "ibis-sqlite"]


def _visitor(dialect, table=None):
    context = _new_execution_context(None, family_override=CONST_BACKEND.IBIS)
    system = get_expression_system(CONST_BACKEND.IBIS)(dialect=dialect, execution_context=context)
    return UnifiedExpressionVisitor(system, input_data=table, execution_context=context)


def _result_type(dialect, table, expr):
    compiled = _visitor(dialect, table).visit(expr._node)
    return table.select(compiled.name("r")).r.type()


@pytest.mark.parametrize("dialect", DIALECTS)
class TestIbisSumHorizontalMetadata:
    def test_zero_is_typed_from_resolved_operands_on_an_unbound_table(self, dialect):
        table = ibis.table({"a": "int64", "b": "float64"}, name="t")
        assert _result_type(dialect, table, ma.sum_horizontal(ma.col("a"), ma.col("b"))) == ibis.dtype("float64")

    def test_nested_computed_operands_are_typed_by_the_resolver(self, dialect):
        table = ibis.table({"a": "int64", "b": "float64"}, name="t")
        expr = ma.sum_horizontal(ma.col("a") * 2, ma.col("b") + 0.5)
        assert _result_type(dialect, table, expr) == ibis.dtype("float64")

    def test_literal_only_operands_take_the_literal_kinds(self, dialect):
        table = ibis.table({"a": "int64"}, name="t")
        assert _result_type(dialect, table, ma.sum_horizontal(ma.lit(1), ma.lit(2))) == ibis.dtype("int64")
        assert _result_type(dialect, table, ma.sum_horizontal(ma.lit(1), ma.lit(2.5))) == ibis.dtype("float64")

    def test_native_operand_is_a_capability_error(self, dialect):
        table = ibis.table({"a": "int64", "b": "int64"}, name="t")
        with pytest.raises(BackendCapabilityError, match="unresolved"):
            _visitor(dialect, table).visit(ma.sum_horizontal(ma.col("a"), ma.native(table.b))._node)

    def test_text_operands_are_refused_instead_of_concatenated(self, dialect):
        table = ibis.table({"a": "string", "b": "string"}, name="t")
        with pytest.raises(BackendCapabilityError, match="typed zero"):
            _visitor(dialect, table).visit(ma.sum_horizontal(ma.col("a"), ma.col("b"))._node)

    @pytest.mark.parametrize("ignore_nulls", [True, False])
    @pytest.mark.parametrize("column", ["float64", "decimal(10, 2)", "int64"])
    @pytest.mark.parametrize("literal", ["2", "text"], ids=["numeric-looking-text", "text"])
    def test_text_literals_beside_numeric_columns_are_refused_not_cast(self, dialect, column, literal, ignore_nulls):
        table = ibis.table({"a": column}, name="t")
        for operands in ((ma.col("a"), ma.lit(literal)), (ma.lit(literal), ma.col("a"))):
            expr = ma.sum_horizontal(*operands, ignore_nulls=ignore_nulls)
            with pytest.raises(BackendCapabilityError, match="typed zero"):
                _visitor(dialect, table).visit(expr._node)

    @pytest.mark.parametrize("ignore_nulls", [True, False])
    def test_both_modes_need_the_input_scope(self, dialect, ignore_nulls):
        expr = ma.sum_horizontal(ma.col("a"), ma.col("b"), ignore_nulls=ignore_nulls)
        with pytest.raises(BackendCapabilityError, match="no native input scope"):
            _visitor(dialect).visit(expr._node)

    @pytest.mark.parametrize("ignore_nulls", [True, False])
    def test_boolean_operands_are_cast_to_int64_in_both_modes(self, dialect, ignore_nulls):
        table = ibis.table({"a": "boolean", "b": "boolean"}, name="t")
        expr = ma.sum_horizontal(ma.col("a"), ma.col("b"), ignore_nulls=ignore_nulls)
        assert _result_type(dialect, table, expr) == ibis.dtype("int64")
