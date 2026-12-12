"""Base class for expression namespaces."""

from __future__ import annotations

import functools
import inspect
from typing import TYPE_CHECKING, Any, Callable, Union

from mountainash.core.errors import BareStringArgumentError

if TYPE_CHECKING:
    from ..api_base import BaseExpressionAPI
    from ...expression_nodes import ExpressionNode


class BaseExpressionAPIBuilder:
    """
    Base class for all expression namespaces.

    Provides shared utilities for node access, value conversion, and building
    new API instances. Subclasses implement domain-specific operations.

    Attributes:
        _api: The parent ExpressionAPI instance this namespace is bound to.
    """

    __slots__ = ("_api",)

    def __init__(self, api: BaseExpressionAPI) -> None:
        """
        Initialise the namespace.

        Args:
            api: The parent ExpressionAPI instance.
        """
        self._api = api

    @property
    def _node(self) -> ExpressionNode:
        """Access the current expression node from the parent API."""
        return self._api._node

    def _to_node_or_value(
        self,
        other: Union[BaseExpressionAPI, ExpressionNode, Any],
    ) -> Union[ExpressionNode, Any]:
        """
        Convert input to an ExpressionNode or pass through raw values.

        Delegates to the parent API's conversion method, then applies
        any namespace-specific coercion.

        Args:
            other: Value, node, or API instance to convert.

        Returns:
            ExpressionNode or raw value representing the input.
        """
        node_or_value = self._api._to_node_or_value(other)
        return self._coerce_if_needed(node_or_value)

    def _to_substrait_node(
        self,
        other: Union[BaseExpressionAPI, ExpressionNode, Any],
    ) -> ExpressionNode:
        """
        Convert input to a ExpressionNode, wrapping raw values in LiteralNode.

        Used by namespaces when building new Substrait-aligned expressions.
        Applies namespace-specific coercion via _coerce_if_needed() hook.

        Args:
            other: Value, ExpressionNode, or API instance to convert.

        Returns:
            ExpressionNode representing the input, with any namespace coercion applied.
        """
        from ...expression_nodes import ExpressionNode, LiteralNode

        # Extract node from API instance
        if hasattr(other, '_node'):
            other = other._node

        # Already a ExpressionNode - apply namespace coercion hook
        if isinstance(other, ExpressionNode):
            return self._coerce_if_needed(other)

        # Raw value - wrap in LiteralNode (no coercion needed for literals)
        return LiteralNode(value=other)

    def _coerce_if_needed(
        self,
        node_or_value: Union[ExpressionNode, Any],
    ) -> Union[ExpressionNode, Any]:
        """
        Apply type coercion to a node if required by this namespace.

        Override in subclasses that require specific input types.
        Default implementation returns the input unchanged.

        Args:
            node_or_value: The node or value to potentially coerce.

        Returns:
            The original input or a wrapped coercion node.
        """
        return node_or_value

    def _build(self, node: ExpressionNode) -> BaseExpressionAPI:
        """
        Return a new API instance with the given node.

        Uses the parent API's create() factory to preserve the concrete type.

        Args:
            node: The new expression node.

        Returns:
            New ExpressionAPI instance of the same type as the parent.
        """
        return self._api.create(node)


def _reject_expression(param_name: str, value: Any, method_name: str) -> None:
    """Raise TypeError if an expression is passed where a literal option is required.

    Options must be raw Python values, not expressions (see principle:
    arguments-vs-options.md). Shared by all API builders that expose
    literal-only option parameters.
    """
    from ..api_base import BaseExpressionAPI
    from ...expression_nodes import ExpressionNode

    if isinstance(value, (ExpressionNode, BaseExpressionAPIBuilder, BaseExpressionAPI)):
        raise TypeError(
            f"{method_name}({param_name}=...) requires a literal value, not an expression. "
            f"Options must be raw Python values (see principle: arguments-vs-options.md)."
        )


def refuse_bare_str(*parameters: str) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Refuse a bare Python ``str`` for the named parameters of the decorated callable (backlog 402).

    Marks a *column position*: a parameter where Polars reads a bare string as a column name.
    ``ma.col("A")`` and ``ma.lit("A")`` pass; a ``str`` (or ``str`` subclass) raises
    ``BareStringArgumentError`` when the call is made, before any node is built and before a
    backend is chosen. Other values pass through to the parameter's existing handling. Positional,
    keyword and variadic (``*others``) arguments are all checked. Every alias of a canonical method
    needs its own decorator line: aliases build the AST directly and do not inherit the check.
    """

    def decorate(function: Callable[..., Any]) -> Callable[..., Any]:
        signature = inspect.signature(function)
        positional = [
            name
            for name, parameter in signature.parameters.items()
            if parameter.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
        ]
        slots: list[tuple[str, int | None, bool]] = []
        for name in parameters:
            parameter = signature.parameters.get(name)
            if parameter is None:
                raise TypeError(f"{function.__qualname__} has no parameter {name!r} to guard")
            if parameter.kind is inspect.Parameter.VAR_POSITIONAL:
                slots.append((name, len(positional), True))
            elif parameter.kind is inspect.Parameter.KEYWORD_ONLY:
                slots.append((name, None, False))
            else:
                slots.append((name, positional.index(name), False))
        function_name = function.__name__

        @functools.wraps(function)
        def guarded(*args: Any, **kwargs: Any) -> Any:
            for name, index, variadic in slots:
                if variadic:
                    values = args[index:]
                elif index is not None and index < len(args):
                    values = (args[index],)
                elif name in kwargs:
                    values = (kwargs[name],)
                else:
                    continue
                for value in values:
                    if isinstance(value, str):
                        raise BareStringArgumentError(function_name, name, value)
            return function(*args, **kwargs)

        return guarded

    return decorate
