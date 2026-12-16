"""Result protection for relation verbs that materialise expression outputs (backlog 408)."""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from mountainash.expressions.core.expression_api.api_base import BaseExpressionAPI
from mountainash.expressions.core.expression_nodes import (
    ExpressionNode, FieldReferenceNode, LiteralNode, OverNode, ScalarFunctionNode, WindowFunctionNode,
)
from mountainash.expressions.core.expression_system.function_keys.enums import (
    FKEY_MOUNTAINASH_NAME,
    FKEY_MOUNTAINASH_SCALAR_AGGREGATE,
    FKEY_SUBSTRAIT_SCALAR_AGGREGATE,
    FKEY_SUBSTRAIT_SCALAR_BOOLEAN,
    FKEY_SUBSTRAIT_SCALAR_COMPARISON,
)
from mountainash.expressions.core.output_names import resolve_output_names
from mountainash.relations.core.relation_system.relation_keys.enums import RKEY_SUBSTRAIT_REL

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

PROJECTION_VERBS = frozenset({RKEY_SUBSTRAIT_REL.PROJECT_SELECT, RKEY_SUBSTRAIT_REL.PROJECT_WITH_COLUMNS})
# Marker column names carry this per-process token: no user column, alias, expansion or native
# expression (whose output names the AST cannot see) can collide with one by accident.
MARKER_TOKEN = uuid.uuid4().hex[:8]


_AGGREGATES = (FKEY_SUBSTRAIT_SCALAR_AGGREGATE, FKEY_MOUNTAINASH_SCALAR_AGGREGATE)
_UNKNOWN = object()


def _as_node(value: Any) -> Any:
    return value._node if isinstance(value, BaseExpressionAPI) else value


def _is_throw(node: ScalarFunctionNode) -> bool:
    behaviour = node.options.get("failure_behavior")
    return getattr(behaviour, "value", behaviour) == "throw"


@dataclass(frozen=True)
class ProtectedCall:
    """A protected throw-mode call and the ``.over(...)`` nodes enclosing it (outermost first)."""

    node: ScalarFunctionNode
    windows: tuple[OverNode, ...] = ()


def find_protected_calls(expressions: Iterable[Any], is_protected: Callable[[Any], bool]) -> list[ProtectedCall]:
    from mountainash.relations.core.unified_visitor.relation_visitor import _expression_children

    found: list[ProtectedCall] = []
    # A node shared by two windows is a distinct check in each: its marker depends on the window.
    seen: set[tuple[int, ...]] = set()

    def walk(value: Any, windows: tuple[OverNode, ...]) -> None:
        node = _as_node(value)
        if not isinstance(node, ExpressionNode):
            return
        key = (id(node), *map(id, windows))
        if key in seen:
            return
        seen.add(key)
        if isinstance(node, ScalarFunctionNode) and _is_throw(node) and is_protected(node.function_key):
            found.append(ProtectedCall(node, windows))
        inner = (*windows, node) if isinstance(node, OverNode) else windows
        for child in _expression_children(node):
            walk(child, inner)

    for expression in expressions:
        walk(expression, ())
    return found


def declared_output_names(expressions: Iterable[Any]) -> set[str]:
    """Output names the AST declares: scalar names and root aliases, also over native expressions."""
    names: set[str] = set()
    for expression in expressions:
        node = _as_node(expression)
        if isinstance(node, ScalarFunctionNode) and node.function_key == FKEY_MOUNTAINASH_NAME.ALIAS:
            names.add(node.options["name"])
        scalar_name = resolve_output_names(expression).scalar_name
        if scalar_name is not None:
            names.add(scalar_name)
    return names


def _reduction(value: Any, native_shape: Callable[[Any], bool | None] | None = None) -> Any:
    """True: one value per input relation (aggregate); False: one per row; None: constant; _UNKNOWN: native.

    ``native_shape(native_expression)`` classifies a native literal node (None = unknown).
    """
    from mountainash.relations.core.unified_visitor.relation_visitor import _expression_children

    node = _as_node(value)
    if isinstance(node, str):
        return False
    if not isinstance(node, ExpressionNode):
        return _UNKNOWN
    if isinstance(node, LiteralNode):
        if not node.is_native:
            return None
        scalar = native_shape(node.value) if native_shape is not None else None
        return _UNKNOWN if scalar is None else scalar
    if isinstance(node, (WindowFunctionNode, OverNode, FieldReferenceNode)):
        return False
    if isinstance(node.function_key, _AGGREGATES):
        return True
    shapes = [_reduction(child, native_shape) for child in _expression_children(node)]
    if any(shape is False for shape in shapes):
        return False
    if any(shape is _UNKNOWN for shape in shapes):
        return _UNKNOWN
    return True if any(shape is True for shape in shapes) else None


def projection_is_reduced(
    expressions: Iterable[Any], native_is_scalar: Callable[[int], bool | None] | None = None,
) -> bool:
    """True when every output is one value per relation (an aggregate-shaped projection).

    A native expression's shape is not in the AST: ``native_is_scalar(index)`` asks the compiled
    native (None = unknown, treated as per-row).
    """
    shapes = []
    for index, expression in enumerate(expressions):
        shape = _reduction(expression)
        if shape is _UNKNOWN:
            shape = bool(native_is_scalar(index)) if native_is_scalar is not None else False
        shapes.append(shape)
    return bool(shapes) and all(shape is not False for shape in shapes) and any(shape is True for shape in shapes)


def marker_for(
    call: ProtectedCall, alias: str, *, reduced: bool,
    native_shape: Callable[[Any], bool | None] | None = None,
) -> ScalarFunctionNode:
    """The marker column ``input.is_not_null() & call.is_null()`` for one protected call.

    A condition built on an aggregate (``parse(v.max())``) is scalar unless its call sat inside a
    window: the marker then keeps that ``.over(...)`` so the aggregate stays per partition.
    ``native_shape`` classifies native expressions inside the condition (see ``_reduction``).
    """
    node = call.node
    condition = ScalarFunctionNode(
        function_key=FKEY_SUBSTRAIT_SCALAR_BOOLEAN.AND,
        arguments=[
            ScalarFunctionNode(function_key=FKEY_SUBSTRAIT_SCALAR_COMPARISON.IS_NOT_NULL, arguments=[node.arguments[0]]),
            ScalarFunctionNode(function_key=FKEY_SUBSTRAIT_SCALAR_COMPARISON.IS_NULL, arguments=[node]),
        ],
    )
    if call.windows and _reduction(condition, native_shape) is True:
        # Every enclosing window, innermost first, as the user's expression nests them.
        for window in reversed(call.windows):
            condition = OverNode(expression=condition, window_spec=window.window_spec)
    # Reduce only a per-row condition: one already built on an aggregate (or constant) is scalar.
    if reduced and _reduction(condition, native_shape) not in (True, None):
        condition = ScalarFunctionNode(function_key=FKEY_SUBSTRAIT_SCALAR_AGGREGATE.BOOL_OR, arguments=[condition])
    return ScalarFunctionNode(function_key=FKEY_MOUNTAINASH_NAME.ALIAS, arguments=[condition], options={"name": alias})
