"""Arithmetic operations APIBuilder.

Substrait-aligned implementation using ScalarFunctionNode.
Implements ScalarArithmeticBuilderProtocol for arithmetic operations.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Union

from ..api_builder_base import BaseExpressionAPIBuilder, refuse_bare_str

from mountainash.expressions.core.expression_system.function_keys.enums import FKEY_SUBSTRAIT_SCALAR_ARITHMETIC
from mountainash.expressions.core.expression_nodes import ScalarFunctionNode
from mountainash.expressions.core.expression_api.api_builders.substrait._option_domains import validate_option
from mountainash.expressions.core.expression_protocols.api_builders.substrait import SubstraitScalarArithmeticAPIBuilderProtocol


if TYPE_CHECKING:
    from ...api_base import BaseExpressionAPI
    from ....expression_nodes import ExpressionNode


def _validated_options(op_name: str, **values: Any) -> dict[str, str]:
    """Validate and retain only explicitly supplied Substrait options."""
    return {
        name: validate_option(op_name, name, value)
        for name, value in values.items()
        if value is not None
    }


class SubstraitScalarArithmeticAPIBuilder(BaseExpressionAPIBuilder, SubstraitScalarArithmeticAPIBuilderProtocol):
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

    Substrait option keywords are validated before node construction:
    ``overflow`` selects overflow handling; ``rounding`` selects the IEEE
    rounding direction; ``on_domain_error`` and ``on_division_by_zero`` select
    exceptional-result behavior; and ``division_type`` selects signed remainder
    semantics. Explicit options are preserved on the node for capability gating.
    """

    # ========================================
    # Binary Arithmetic Operations
    # ========================================

    def add(
        self,
        other: Union[BaseExpressionAPI, "ExpressionNode", Any],
        *,
        overflow: Any = None,
        rounding: Any = None,
    ) -> BaseExpressionAPI:
        """
        Addition: self + other.

        Args:
            other: Value or expression to add.
            overflow: Substrait overflow mode.
            rounding: Substrait IEEE rounding mode.

        Returns:
            New ExpressionAPI with addition node.
        """
        other_node = self._to_substrait_node(other)
        node = ScalarFunctionNode(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.ADD,
            arguments=[self._node, other_node],
            options=_validated_options("add", overflow=overflow, rounding=rounding),
        )
        return self._build(node)

    @refuse_bare_str("other")
    def subtract(
        self,
        other: Union[BaseExpressionAPI, "ExpressionNode", Any],
        *,
        overflow: Any = None,
        rounding: Any = None,
    ) -> BaseExpressionAPI:
        """
        Subtraction: self - other.

        A bare string is refused (Polars reads it as a column name); use ma.col("x") or ma.lit("x").

        Args:
            other: Value or expression to subtract.
            overflow: Substrait overflow mode.
            rounding: Substrait IEEE rounding mode.

        Returns:
            New ExpressionAPI with subtraction node.
        """
        other_node = self._to_substrait_node(other)
        node = ScalarFunctionNode(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.SUBTRACT,
            arguments=[self._node, other_node],
            options=_validated_options(
                "subtract", overflow=overflow, rounding=rounding
            ),
        )
        return self._build(node)

    @refuse_bare_str("other")
    def rsubtract(
        self,
        other: Union[BaseExpressionAPI, "ExpressionNode", Any],
    ) -> BaseExpressionAPI:
        """
        Reverse subtraction: other - self.

        Used by __rsub__ when self is on the right side of -.

        Args:
            other: Value or expression to subtract from.

        Returns:
            New ExpressionAPI with subtraction node (other - self).
        """
        other_node = self._to_substrait_node(other)
        node = ScalarFunctionNode(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.SUBTRACT,
            arguments=[other_node, self._node],
        )
        return self._build(node)

    @refuse_bare_str("other")
    def multiply(
        self,
        other: Union[BaseExpressionAPI, "ExpressionNode", Any],
        *,
        overflow: Any = None,
        rounding: Any = None,
    ) -> BaseExpressionAPI:
        """
        Multiplication: self * other.

        Args:
            other: Value or expression to multiply by.
            overflow: Substrait overflow mode.
            rounding: Substrait IEEE rounding mode.

        Returns:
            New ExpressionAPI with multiplication node.
        """
        other_node = self._to_substrait_node(other)
        node = ScalarFunctionNode(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.MULTIPLY,
            arguments=[self._node, other_node],
            options=_validated_options(
                "multiply", overflow=overflow, rounding=rounding
            ),
        )
        return self._build(node)

    @refuse_bare_str("other")
    def divide(
        self,
        other: Union[BaseExpressionAPI, "ExpressionNode", Any],
        *,
        overflow: Any = None,
        rounding: Any = None,
        on_domain_error: Any = None,
        on_division_by_zero: Any = None,
    ) -> BaseExpressionAPI:
        """
        Division: self / other.

        Args:
            other: Value or expression to divide by.
            overflow: Substrait overflow mode.
            rounding: Substrait IEEE rounding mode.
            on_domain_error: Result policy for invalid-domain inputs.
            on_division_by_zero: Result policy for a zero divisor.

        Returns:
            New ExpressionAPI with division node.
        """
        other_node = self._to_substrait_node(other)
        node = ScalarFunctionNode(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.DIVIDE,
            arguments=[self._node, other_node],
            options=_validated_options(
                "divide",
                overflow=overflow,
                rounding=rounding,
                on_domain_error=on_domain_error,
                on_division_by_zero=on_division_by_zero,
            ),
        )
        return self._build(node)

    @refuse_bare_str("other")
    def rdivide(
        self,
        other: Union[BaseExpressionAPI, "ExpressionNode", Any],
    ) -> BaseExpressionAPI:
        """
        Reverse division: other / self.

        Used by __rtruediv__ when self is on the right side of /.

        Args:
            other: Value or expression to be divided.

        Returns:
            New ExpressionAPI with division node (other / self).
        """
        other_node = self._to_substrait_node(other)
        node = ScalarFunctionNode(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.DIVIDE,
            arguments=[other_node, self._node],
        )
        return self._build(node)

    # ========================================
    # Aliases for Protocol Compatibility
    # ========================================

    @refuse_bare_str("other")
    def modulus(
        self,
        other: Union[BaseExpressionAPI, "ExpressionNode", Any],
        *,
        division_type: Any = None,
        overflow: Any = None,
        on_domain_error: Any = None,
    ) -> BaseExpressionAPI:
        """
        Modulo: self % other.

        Args:
            other: Value or expression for modulo operation.
            division_type: Signed remainder policy (TRUNCATE or FLOOR).
            overflow: Substrait overflow mode.
            on_domain_error: Result policy for invalid-domain inputs.

        Returns:
            New ExpressionAPI with modulo node.
        """
        other_node = self._to_substrait_node(other)
        node = ScalarFunctionNode(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.MODULO,
            arguments=[self._node, other_node],
            options=_validated_options(
                "modulus",
                division_type=division_type,
                overflow=overflow,
                on_domain_error=on_domain_error,
            ),
        )
        return self._build(node)

    @refuse_bare_str("other")
    def rmodulus(
        self,
        other: Union[BaseExpressionAPI, "ExpressionNode", Any],
    ) -> BaseExpressionAPI:
        """
        Reverse modulo: other % self.

        Used by __rmod__ when self is on the right side of %.

        Args:
            other: Value or expression to take modulo of.

        Returns:
            New ExpressionAPI with modulo node (other % self).
        """
        other_node = self._to_substrait_node(other)
        node = ScalarFunctionNode(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.MODULO,
            arguments=[other_node, self._node],
        )
        return self._build(node)

    @refuse_bare_str("other")
    def power(
        self,
        other: Union[BaseExpressionAPI, "ExpressionNode", Any],
        *,
        overflow: Any = None,
    ) -> BaseExpressionAPI:
        """
        Exponentiation: self ** other.

        Args:
            other: Exponent value or expression.
            overflow: Substrait overflow mode.

        Returns:
            New ExpressionAPI with power node.
        """
        other_node = self._to_substrait_node(other)
        node = ScalarFunctionNode(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.POWER,
            arguments=[self._node, other_node],
            options=_validated_options("power", overflow=overflow),
        )
        return self._build(node)

    @refuse_bare_str("other")
    def rpower(
        self,
        other: Union[BaseExpressionAPI, "ExpressionNode", Any],
    ) -> BaseExpressionAPI:
        """
        Reverse exponentiation: other ** self.

        Used by __rpow__ when self is on the right side of **.

        Args:
            other: Base value or expression.

        Returns:
            New ExpressionAPI with power node (other ** self).
        """
        other_node = self._to_substrait_node(other)
        node = ScalarFunctionNode(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.POWER,
            arguments=[other_node, self._node],
        )
        return self._build(node)

    # ========================================
    # Unary Arithmetic Operations
    # ========================================

    def negate(self, overflow: Any = None) -> BaseExpressionAPI:
        """
        Negation: -self.

        Substrait: negate

        Args:
            overflow: Substrait overflow mode.

        Returns:
            New ExpressionAPI with negation node.
        """
        node = ScalarFunctionNode(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.NEGATE,
            arguments=[self._node],
            options=_validated_options("negate", overflow=overflow),
        )
        return self._build(node)




    def sqrt(self, rounding: Any = None, on_domain_error: Any = None) -> BaseExpressionAPI:
        """Square root of the value

        Substrait: sqrt
        URI: https://raw.githubusercontent.com/substrait-io/substrait/main/extensions/functions_arithmetic.yaml

        Args:
            rounding: Substrait IEEE rounding mode.
            on_domain_error: Result policy for invalid-domain inputs.
        """
        node = ScalarFunctionNode(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.SQRT,
            arguments=[self._node],
            options=_validated_options(
                "sqrt", rounding=rounding, on_domain_error=on_domain_error
            ),
        )
        return self._build(node)

    def exp(self, rounding: Any = None) -> BaseExpressionAPI:
        """The mathematical constant e, raised to the power of the value.

        Substrait: exp
        URI: https://raw.githubusercontent.com/substrait-io/substrait/main/extensions/functions_arithmetic.yaml

        Args:
            rounding: Substrait IEEE rounding mode.
        """
        node = ScalarFunctionNode(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.EXP,
            arguments=[self._node],
            options=_validated_options("exp", rounding=rounding),
        )
        return self._build(node)

    def abs(self, overflow: Any = None) -> BaseExpressionAPI:
        """Calculate the absolute value of the argument.
Integer values allow the specification of overflow behavior to handle the unevenness of the twos complement, e.g. Int8 range [-128 : 127].


        Substrait: abs
        URI: https://raw.githubusercontent.com/substrait-io/substrait/main/extensions/functions_arithmetic.yaml

        Args:
            overflow: Substrait overflow mode.
        """
        node = ScalarFunctionNode(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.ABS,
            arguments=[self._node],
            options=_validated_options("abs", overflow=overflow),
        )
        return self._build(node)

    def sign(self) -> BaseExpressionAPI:
        """Return the signedness of the argument.
Integer values return signedness with the same type as the input. Possible return values are [-1, 0, 1]
Floating point values return signedness with the same type as the input. Possible return values are [-1.0, -0.0, 0.0, 1.0, NaN]


        Substrait: sign
        URI: https://raw.githubusercontent.com/substrait-io/substrait/main/extensions/functions_arithmetic.yaml
        """
        node = ScalarFunctionNode(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.SIGN,
            arguments=[self._node],
        )
        return self._build(node)

    def factorial(self, overflow: Any = None) -> BaseExpressionAPI:
        """Return the factorial of a given integer input.
The factorial of 0! is 1 by convention.
Negative inputs will raise an error.


        Substrait: factorial
        URI: https://raw.githubusercontent.com/substrait-io/substrait/main/extensions/functions_arithmetic.yaml

        Args:
            overflow: Substrait overflow mode.
        """
        raise NotImplementedError("factorial() is not supported by any backend.")

    def sin(self, rounding: Any = None) -> BaseExpressionAPI:
        """Get the sine of a value in radians.

        Args:
            rounding: Substrait IEEE rounding mode.
        """
        node = ScalarFunctionNode(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.SIN,
            arguments=[self._node],
            options=_validated_options("sin", rounding=rounding),
        )
        return self._build(node)

    def cos(self, rounding: Any = None) -> BaseExpressionAPI:
        """Get the cosine of a value in radians.

        Args:
            rounding: Substrait IEEE rounding mode.
        """
        node = ScalarFunctionNode(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.COS,
            arguments=[self._node],
            options=_validated_options("cos", rounding=rounding),
        )
        return self._build(node)

    def tan(self, rounding: Any = None) -> BaseExpressionAPI:
        """Get the tangent of a value in radians.

        Args:
            rounding: Substrait IEEE rounding mode.
        """
        node = ScalarFunctionNode(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.TAN,
            arguments=[self._node],
            options=_validated_options("tan", rounding=rounding),
        )
        return self._build(node)

    def sinh(self, rounding: Any = None) -> BaseExpressionAPI:
        """Get the hyperbolic sine of a value.

        Args:
            rounding: Substrait IEEE rounding mode.
        """
        node = ScalarFunctionNode(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.SINH,
            arguments=[self._node],
            options=_validated_options("sinh", rounding=rounding),
        )
        return self._build(node)

    def cosh(self, rounding: Any = None) -> BaseExpressionAPI:
        """Get the hyperbolic cosine of a value.

        Args:
            rounding: Substrait IEEE rounding mode.
        """
        node = ScalarFunctionNode(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.COSH,
            arguments=[self._node],
            options=_validated_options("cosh", rounding=rounding),
        )
        return self._build(node)

    def tanh(self, rounding: Any = None) -> BaseExpressionAPI:
        """Get the hyperbolic tangent of a value.

        Args:
            rounding: Substrait IEEE rounding mode.
        """
        node = ScalarFunctionNode(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.TANH,
            arguments=[self._node],
            options=_validated_options("tanh", rounding=rounding),
        )
        return self._build(node)

    def asin(self, rounding: Any = None, on_domain_error: Any = None) -> BaseExpressionAPI:
        """Get the arcsine of a value in radians.

        Args:
            rounding: Substrait IEEE rounding mode.
            on_domain_error: Result policy for invalid-domain inputs.
        """
        node = ScalarFunctionNode(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.ASIN,
            arguments=[self._node],
            options=_validated_options(
                "asin", rounding=rounding, on_domain_error=on_domain_error
            ),
        )
        return self._build(node)

    def acos(self, rounding: Any = None, on_domain_error: Any = None) -> BaseExpressionAPI:
        """Get the arccosine of a value in radians.

        Args:
            rounding: Substrait IEEE rounding mode.
            on_domain_error: Result policy for invalid-domain inputs.
        """
        node = ScalarFunctionNode(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.ACOS,
            arguments=[self._node],
            options=_validated_options(
                "acos", rounding=rounding, on_domain_error=on_domain_error
            ),
        )
        return self._build(node)

    def atan(self, rounding: Any = None) -> BaseExpressionAPI:
        """Get the arctangent of a value in radians.

        Args:
            rounding: Substrait IEEE rounding mode.
        """
        node = ScalarFunctionNode(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.ATAN,
            arguments=[self._node],
            options=_validated_options("atan", rounding=rounding),
        )
        return self._build(node)

    def asinh(self, rounding: Any = None) -> BaseExpressionAPI:
        """Get the hyperbolic arcsine of a value.

        Args:
            rounding: Substrait IEEE rounding mode.
        """
        node = ScalarFunctionNode(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.ASINH,
            arguments=[self._node],
            options=_validated_options("asinh", rounding=rounding),
        )
        return self._build(node)

    def acosh(self, rounding: Any = None, on_domain_error: Any = None) -> BaseExpressionAPI:
        """Get the hyperbolic arccosine of a value.

        Args:
            rounding: Substrait IEEE rounding mode.
            on_domain_error: Result policy for invalid-domain inputs.
        """
        node = ScalarFunctionNode(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.ACOSH,
            arguments=[self._node],
            options=_validated_options(
                "acosh", rounding=rounding, on_domain_error=on_domain_error
            ),
        )
        return self._build(node)

    def atanh(self, rounding: Any = None, on_domain_error: Any = None) -> BaseExpressionAPI:
        """Get the hyperbolic arctangent of a value.

        Args:
            rounding: Substrait IEEE rounding mode.
            on_domain_error: Result policy for invalid-domain inputs.
        """
        node = ScalarFunctionNode(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.ATANH,
            arguments=[self._node],
            options=_validated_options(
                "atanh", rounding=rounding, on_domain_error=on_domain_error
            ),
        )
        return self._build(node)

    @refuse_bare_str("other")
    def atan2(
        self,
        other: Union[BaseExpressionAPI, ExpressionNode, Any],
        *,
        rounding: Any = None,
        on_domain_error: Any = None,
    ) -> BaseExpressionAPI:
        """Get the arctangent of y/x (self/other) in radians.

        Args:
            other: Second coordinate expression.
            rounding: Substrait IEEE rounding mode.
            on_domain_error: Result policy for invalid-domain inputs.
        """
        other_node = self._to_substrait_node(other)
        node = ScalarFunctionNode(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.ATAN2,
            arguments=[self._node, other_node],
            options=_validated_options(
                "atan2", rounding=rounding, on_domain_error=on_domain_error
            ),
        )
        return self._build(node)

    def radians(self, rounding: Any = None) -> BaseExpressionAPI:
        """Convert angle from degrees to radians.

        Args:
            rounding: Substrait IEEE rounding mode.
        """
        node = ScalarFunctionNode(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.RADIANS,
            arguments=[self._node],
            options=_validated_options("radians", rounding=rounding),
        )
        return self._build(node)

    def degrees(self, rounding: Any = None) -> BaseExpressionAPI:
        """Convert angle from radians to degrees.

        Args:
            rounding: Substrait IEEE rounding mode.
        """
        node = ScalarFunctionNode(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.DEGREES,
            arguments=[self._node],
            options=_validated_options("degrees", rounding=rounding),
        )
        return self._build(node)






    def bitwise_not(self) -> BaseExpressionAPI:
        """Return the bitwise NOT result for one integer input.

        Substrait: bitwise_not
        URI: https://raw.githubusercontent.com/substrait-io/substrait/main/extensions/functions_arithmetic.yaml
        """
        node = ScalarFunctionNode(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.BITWISE_NOT,
            arguments=[self._node],
        )
        return self._build(node)

    @refuse_bare_str("other")
    def bitwise_and(self, other: Union[BaseExpressionAPI, "ExpressionNode", Any], /) -> BaseExpressionAPI:
        """Return the bitwise AND result for two integer inputs.

        Substrait: bitwise_and
        URI: https://raw.githubusercontent.com/substrait-io/substrait/main/extensions/functions_arithmetic.yaml
        """
        other_node = self._to_substrait_node(other)
        node = ScalarFunctionNode(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.BITWISE_AND,
            arguments=[self._node, other_node],
        )
        return self._build(node)

    @refuse_bare_str("other")
    def bitwise_or(self, other: Union[BaseExpressionAPI, "ExpressionNode", Any], /) -> BaseExpressionAPI:
        """Return the bitwise OR result for two given integer inputs.

        Substrait: bitwise_or
        URI: https://raw.githubusercontent.com/substrait-io/substrait/main/extensions/functions_arithmetic.yaml
        """
        other_node = self._to_substrait_node(other)
        node = ScalarFunctionNode(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.BITWISE_OR,
            arguments=[self._node, other_node],
        )
        return self._build(node)

    @refuse_bare_str("other")
    def bitwise_xor(self, other: Union[BaseExpressionAPI, "ExpressionNode", Any], /) -> BaseExpressionAPI:
        """Return the bitwise XOR result for two integer inputs.

        Substrait: bitwise_xor
        URI: https://raw.githubusercontent.com/substrait-io/substrait/main/extensions/functions_arithmetic.yaml
        """
        other_node = self._to_substrait_node(other)
        node = ScalarFunctionNode(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.BITWISE_XOR,
            arguments=[self._node, other_node],
        )
        return self._build(node)

    def shift_left(self, shift: Union[BaseExpressionAPI, "ExpressionNode", int], /) -> BaseExpressionAPI:
        """Bitwise shift left. The vacant (least-significant) bits are filled with zeros.

        Substrait: shift_left
        URI: https://raw.githubusercontent.com/substrait-io/substrait/main/extensions/functions_arithmetic.yaml
        """
        shift_node = self._to_substrait_node(shift)
        node = ScalarFunctionNode(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.SHIFT_LEFT,
            arguments=[self._node, shift_node],
        )
        return self._build(node)

    def shift_right(self, shift: Union[BaseExpressionAPI, "ExpressionNode", int], /) -> BaseExpressionAPI:
        """Bitwise (signed) shift right. Vacant bits are filled with the sign bit.

        Substrait: shift_right
        URI: https://raw.githubusercontent.com/substrait-io/substrait/main/extensions/functions_arithmetic.yaml
        """
        shift_node = self._to_substrait_node(shift)
        node = ScalarFunctionNode(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.SHIFT_RIGHT,
            arguments=[self._node, shift_node],
        )
        return self._build(node)

    def shift_right_unsigned(self, shift: Union[BaseExpressionAPI, "ExpressionNode", int], /) -> BaseExpressionAPI:
        """Bitwise unsigned shift right. The vacant (most-significant) bits are filled with zeros.

        Substrait: shift_right_unsigned
        URI: https://raw.githubusercontent.com/substrait-io/substrait/main/extensions/functions_arithmetic.yaml
        """
        shift_node = self._to_substrait_node(shift)
        node = ScalarFunctionNode(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.SHIFT_RIGHT_UNSIGNED,
            arguments=[self._node, shift_node],
        )
        return self._build(node)
