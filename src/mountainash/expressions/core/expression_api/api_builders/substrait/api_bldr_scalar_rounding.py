"""Rounding operations APIBuilder.

Substrait-aligned implementation using ScalarFunctionNode.
Implements ScalarRoundingBuilderProtocol for rounding operations.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from mountainash.core.constants import DECIMAL_ROUNDING_MODES

from ..api_builder_base import BaseExpressionAPIBuilder
from ..extensions_mountainash._operation_options import invalid

from mountainash.expressions.core.expression_system.function_keys.enums import FKEY_SUBSTRAIT_SCALAR_ROUNDING
from mountainash.expressions.core.expression_nodes import ScalarFunctionNode
from mountainash.expressions.core.expression_protocols.api_builders.substrait import SubstraitScalarRoundingAPIBuilderProtocol


if TYPE_CHECKING:
    from ...api_base import BaseExpressionAPI


class SubstraitScalarRoundingAPIBuilder(BaseExpressionAPIBuilder, SubstraitScalarRoundingAPIBuilderProtocol):
    """
    Rounding operations APIBuilder (Substrait-aligned).

    Provides numeric rounding operations.

    Methods:
        ceil: Round up to nearest integer
        floor: Round down to nearest integer
        round: Round to specified decimal places
    """

    def ceil(self) -> BaseExpressionAPI:
        """
        Round up to the nearest integer.

        Substrait: ceil

        Returns:
            New ExpressionAPI with ceil node.
        """
        node = ScalarFunctionNode(
            function_key=FKEY_SUBSTRAIT_SCALAR_ROUNDING.CEIL,
            arguments=[self._node],
        )
        return self._build(node)

    def floor(self) -> BaseExpressionAPI:
        """
        Round down to the nearest integer.

        Substrait: floor

        Returns:
            New ExpressionAPI with floor node.
        """
        node = ScalarFunctionNode(
            function_key=FKEY_SUBSTRAIT_SCALAR_ROUNDING.FLOOR,
            arguments=[self._node],
        )
        return self._build(node)

    def round(self, decimals: Optional[int] = None, mode: Optional[str] = None) -> BaseExpressionAPI:
        """Round to ``decimals`` places (default 0); ties to even unless ``mode`` says otherwise.

        Substrait: round

        Args:
            decimals: Literal int; negative rounds to tens, hundreds, ...
            mode: ``"half_to_even"`` (default), ``"half_away_from_zero"`` or ``"to_zero"``;
                raw literal. Narwhals routes refuse the last two (narwhals#3698).
        """
        if decimals is not None and (not isinstance(decimals, int) or isinstance(decimals, bool)):
            raise TypeError(
                f"round(decimals=...) requires a literal int, got {type(decimals).__name__}. "
                f"Options must be raw Python values (see principle: arguments-vs-options.md)."
            )
        if mode is not None:
            if not isinstance(mode, str):
                raise TypeError(
                    f"round(mode=...) requires a literal str, got {type(mode).__name__}. "
                    f"Options must be raw Python values (see principle: arguments-vs-options.md)."
                )
            if mode not in DECIMAL_ROUNDING_MODES:
                invalid("round", "mode", f"{mode!r} is not one of {', '.join(DECIMAL_ROUNDING_MODES)}")
        options: dict = {}
        if decimals is not None or mode is not None:
            options["s"] = 0 if decimals is None else decimals
        if mode is not None:
            options["rounding"] = mode
        node = ScalarFunctionNode(
            function_key=FKEY_SUBSTRAIT_SCALAR_ROUNDING.ROUND,
            arguments=[self._node],
            **({"options": options} if options else {}),
        )
        return self._build(node)
