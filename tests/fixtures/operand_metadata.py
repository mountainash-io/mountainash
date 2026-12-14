"""Resolve operand metadata for an expression on any route's native frame."""
from __future__ import annotations

from typing import Any

from mountainash.core.backend_detection import native_identity
from mountainash.core.capabilities.policy import _new_execution_context
from mountainash.expressions.core.expression_system.expsys_base import get_expression_system
from mountainash.expressions.core.unified_visitor import UnifiedExpressionVisitor


def visitor_for(frame: Any) -> UnifiedExpressionVisitor:
    identity = native_identity(frame)
    execution_context = _new_execution_context(frame)
    system = get_expression_system(identity.family)(
        dialect=identity.dialect, execution_context=execution_context,
    )
    return UnifiedExpressionVisitor(system, input_data=frame, execution_context=execution_context)


def resolve_descriptor(frame: Any, expression: Any) -> Any:
    """The metadata-only descriptor the compiler would see for ``expression`` over ``frame``."""
    visitor = visitor_for(frame)
    with visitor.input_scope(frame):
        return visitor.type_context.resolve_native(expression.node).descriptor
