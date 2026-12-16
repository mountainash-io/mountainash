"""`_CallOperandResolver.resolved_type` is the one door a backend operation uses to read
operand metadata (item 67: scope-bound, metadata-only, explicit capability error)."""

from __future__ import annotations

import ibis
import pyarrow as pa
import pytest

import mountainash as ma
from fixtures.backend_registry import ALL_BACKENDS
from mountainash.core.backend_detection import native_identity
from mountainash.core.capabilities.policy import _new_execution_context
from mountainash.core.types import BackendCapabilityError
from mountainash.expressions.core.expression_system.expsys_base import get_expression_system
from mountainash.expressions.core.expression_system.function_keys.enums import (
    FKEY_SUBSTRAIT_SCALAR_ARITHMETIC,
)
from mountainash.expressions.core.unified_visitor import UnifiedExpressionVisitor
from mountainash.expressions.core.unified_visitor.visitor import _CallOperandResolver

pytestmark = pytest.mark.cross_backend

TABLE = pa.table({
    "a": pa.array([1, None, 3], pa.int64()),
    "b": pa.array([1.5, 2.5, None], pa.float64()),
})
# Computed operands have no metadata-only inference on these Narwhals dialects.
NESTED_UNRESOLVABLE = {"pandas", "narwhals-pandas", "narwhals-pyarrow"}


def _resolver(source, *arguments):
    identity = native_identity(source)
    context = _new_execution_context(source)
    system = get_expression_system(identity.family)(dialect=identity.dialect, execution_context=context)
    visitor = UnifiedExpressionVisitor(system, input_data=source, execution_context=context)
    nodes = [a.node if hasattr(a, "node") else a for a in arguments]
    return visitor, _CallOperandResolver(visitor, FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.ADD, nodes, None)


@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
class TestResolvedType:
    def test_field_operand_reports_integer_and_float_kinds(self, backend_name, typed_frame):
        frame = typed_frame(TABLE)
        visitor, resolver = _resolver(frame, ma.col("a"), ma.col("b"))
        with visitor.input_scope(frame):
            assert resolver.resolved_type(0).descriptor.logical_kind == "integer"
            assert resolver.resolved_type(1).descriptor.logical_kind == "float"
            assert resolver.resolved_type(0).native_dtype is not None

    def test_computed_operand_resolves_or_raises_capability_error(self, backend_name, typed_frame):
        frame = typed_frame(TABLE)
        visitor, resolver = _resolver(frame, ma.col("a") * 2)
        with visitor.input_scope(frame):
            if backend_name in NESTED_UNRESOLVABLE:
                with pytest.raises(BackendCapabilityError, match="unresolved"):
                    resolver.resolved_type(0)
            else:
                assert resolver.resolved_type(0).descriptor.logical_kind == "integer"

    def test_null_literal_has_null_kind_and_typed_literal_has_no_native_dtype(self, backend_name, typed_frame):
        frame = typed_frame(TABLE)
        visitor, resolver = _resolver(frame, ma.lit(None), ma.lit(2))
        with visitor.input_scope(frame):
            assert resolver.resolved_type(0).descriptor.logical_kind == "null"
            two = resolver.resolved_type(1)
            assert two.descriptor.logical_kind == "integer"
            assert two.native_dtype is None

    def test_native_and_raw_operands_are_unresolvable(self, backend_name, typed_frame):
        frame = typed_frame(TABLE)
        native = ma.native(ibis.literal(1)) if backend_name.startswith("ibis") else ma.native(frame)
        visitor, resolver = _resolver(frame, native, 5)  # 5: a raw non-AST argument
        with visitor.input_scope(frame):
            with pytest.raises(BackendCapabilityError):
                resolver.resolved_type(0)
            with pytest.raises(BackendCapabilityError, match="no AST metadata"):
                resolver.resolved_type(1)

    def test_without_input_scope_is_a_capability_error(self, backend_name, typed_frame):
        frame = typed_frame(TABLE)
        visitor, resolver = _resolver(frame, ma.col("a"))
        with pytest.raises(BackendCapabilityError, match="no native input scope"):
            resolver.resolved_type(0)
