"""Arithmetic operations APIBuilder.

Substrait-aligned implementation using ScalarFunctionNode.
Implements ScalarArithmeticBuilderProtocol for arithmetic operations.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Union

from ..api_builder_base import BaseExpressionAPIBuilder, refuse_bare_str

from mountainash.expressions.core.expression_system.function_keys.enums import (
    FKEY_MOUNTAINASH_SCALAR_ARITHMETIC,
    FKEY_SUBSTRAIT_SCALAR_ARITHMETIC,
    FKEY_MOUNTAINASH_WINDOW,
    SUBSTRAIT_ARITHMETIC_WINDOW,
)
from mountainash.expressions.core.expression_nodes import ScalarFunctionNode, ExpressionNode, LiteralNode
from mountainash.expressions.core.expression_nodes.substrait.exn_window_function import WindowFunctionNode
from mountainash.expressions.core.expression_protocols.api_builders.extensions_mountainash import MountainAshScalarArithmeticAPIBuilderProtocol


if TYPE_CHECKING:
    from ...api_base import BaseExpressionAPI
    from ....expression_nodes import ExpressionNode


class MountainAshScalarArithmeticAPIBuilder(BaseExpressionAPIBuilder, MountainAshScalarArithmeticAPIBuilderProtocol):
    """
    Arithmetic operations APIBuilder (Substrait-aligned).

    Provides arithmetic operators as named methods.
    Python operators (__add__, __sub__, etc.) are on the main API class.

    Methods:
        add: Addition (+)
        subtract: Subtraction (-)
        multiply: Multiplication (*)
        divide: Division (/)
        modulo: Modulo (%)
        power: Exponentiation (**)
        floor_divide: Floor division (//)
    """

    @refuse_bare_str("other")
    def floor_divide(
        self,
        other: Union[BaseExpressionAPI, "ExpressionNode", Any],
    ) -> BaseExpressionAPI:
        """
        Floor division: self // other.

        Args:
            other: Value or expression to divide by.

        Returns:
            New ExpressionAPI with floor division node.
        """
        other_node = self._to_substrait_node(other)
        node = ScalarFunctionNode(
            function_key=FKEY_MOUNTAINASH_SCALAR_ARITHMETIC.FLOOR_DIVIDE,
            arguments=[self._node, other_node],
        )
        return self._build(node)

    @refuse_bare_str("other")
    def rfloor_divide(
        self,
        other: Union[BaseExpressionAPI, "ExpressionNode", Any],
    ) -> BaseExpressionAPI:
        """
        Reverse floor division: other // self.

        Used by __rfloordiv__ when self is on the right side of //.

        Args:
            other: Value or expression to be divided.

        Returns:
            New ExpressionAPI with floor division node (other // self).
        """
        other_node = self._to_substrait_node(other)
        node = ScalarFunctionNode(
            function_key=FKEY_MOUNTAINASH_SCALAR_ARITHMETIC.FLOOR_DIVIDE,
            arguments=[other_node, self._node],
        )
        return self._build(node)

    # Polars-compatible aliases (direct AST construction)

    @refuse_bare_str("other")
    def sub(self, other) -> BaseExpressionAPI:
        """Alias for subtract() — Polars compatibility."""
        other_node = self._to_substrait_node(other)
        node = ScalarFunctionNode(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.SUBTRACT,
            arguments=[self._node, other_node],
        )
        return self._build(node)

    @refuse_bare_str("other")
    def mul(self, other) -> BaseExpressionAPI:
        """Alias for multiply() — Polars compatibility."""
        other_node = self._to_substrait_node(other)
        node = ScalarFunctionNode(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.MULTIPLY,
            arguments=[self._node, other_node],
        )
        return self._build(node)

    @refuse_bare_str("other")
    def truediv(self, other) -> BaseExpressionAPI:
        """Alias for divide() — Polars compatibility."""
        other_node = self._to_substrait_node(other)
        node = ScalarFunctionNode(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.DIVIDE,
            arguments=[self._node, other_node],
        )
        return self._build(node)

    floordiv = floor_divide

    @refuse_bare_str("other")
    def mod(self, other) -> BaseExpressionAPI:
        """Alias for modulus() — Polars compatibility."""
        other_node = self._to_substrait_node(other)
        node = ScalarFunctionNode(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.MODULO,
            arguments=[self._node, other_node],
        )
        return self._build(node)

    @refuse_bare_str("other")
    def pow(self, other) -> BaseExpressionAPI:
        """Alias for power() — Polars compatibility."""
        other_node = self._to_substrait_node(other)
        node = ScalarFunctionNode(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.POWER,
            arguments=[self._node, other_node],
        )
        return self._build(node)

    def neg(self) -> BaseExpressionAPI:
        """Alias for negate() — Polars compatibility."""
        node = ScalarFunctionNode(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.NEGATE,
            arguments=[self._node],
        )
        return self._build(node)

    # Short aliases for Substrait arithmetic operations

    @refuse_bare_str("other")
    def modulo(self, other) -> BaseExpressionAPI:
        """Alias for modulus()."""
        other_node = self._to_substrait_node(other)
        node = ScalarFunctionNode(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.MODULO,
            arguments=[self._node, other_node],
        )
        return self._build(node)

    @refuse_bare_str("other")
    def rmodulo(self, other) -> BaseExpressionAPI:
        """Alias for rmodulus(). Reverse modulo for __rmod__."""
        other_node = self._to_substrait_node(other)
        node = ScalarFunctionNode(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.MODULO,
            arguments=[other_node, self._node],
        )
        return self._build(node)

    # Composable convenience methods (AST-level, no new backend work)

    def cot(self) -> BaseExpressionAPI:
        """Cotangent. Equivalent to 1 / tan(x)."""
        one_node = LiteralNode(value=1.0)
        tan_node = ScalarFunctionNode(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.TAN,
            arguments=[self._node],
        )
        node = ScalarFunctionNode(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.DIVIDE,
            arguments=[one_node, tan_node],
        )
        return self._build(node)

    def cbrt(self) -> BaseExpressionAPI:
        """Cube root. Equivalent to power(1/3)."""
        exponent = LiteralNode(value=1.0 / 3.0)
        node = ScalarFunctionNode(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.POWER,
            arguments=[self._node, exponent],
        )
        return self._build(node)

    @refuse_bare_str("n")
    def pct_change(self, n: int = 1) -> BaseExpressionAPI:
        """Percentage change. Equivalent to diff(n) / lag(n)."""
        diff_node = ScalarFunctionNode(
            function_key=FKEY_MOUNTAINASH_WINDOW.DIFF,
            arguments=[self._node],
            options={"n": n} if n != 1 else {},
        )
        lag_node = WindowFunctionNode(
            function_key=SUBSTRAIT_ARITHMETIC_WINDOW.LAG,
            arguments=[self._node, LiteralNode(value=n)],
        )
        node = ScalarFunctionNode(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.DIVIDE,
            arguments=[diff_node, lag_node],
        )
        return self._build(node)
