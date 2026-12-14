"""Mountainash value classification extension protocol.

Mountainash Extension: Value
URI: file://extensions/functions_value.yaml
"""
from __future__ import annotations

from typing import Any, Literal, Protocol

from mountainash.core.types import ExpressionT


class MountainAshScalarValueExpressionSystemProtocol(Protocol[ExpressionT]):
    """Backend protocol for value-domain classification and projection."""

    def value_kind(self, x: ExpressionT, /) -> ExpressionT:
        """Return the admitted scalar-domain label for ``x``."""
        ...

    def boolean_value(
        self,
        x: ExpressionT,
        /,
        *,
        source: Literal["boolean", "binary_number", "finite_number"] = "boolean",
    ) -> ExpressionT:
        """Project one selected Boolean-producing domain from ``x``."""
        ...

    def text_value(self, x: ExpressionT, /) -> ExpressionT:
        """Return text values without stringifying another scalar domain."""
        ...

    def decimal_cast(
        self,
        x: ExpressionT,
        /,
        *,
        precision: int,
        scale: int,
        rounding: Literal["half_to_even", "half_away_from_zero", "to_zero"],
        failure_behavior: Literal["throw", "null"],
    ) -> ExpressionT:
        """Cast ``x`` to an exact ``DECIMAL(precision, scale)`` with an explicit rounding mode."""
        ...

    def decimal_rescale_round(
        self,
        x: ExpressionT,
        /,
        s: int = 0,
        rounding: Any = None,
    ) -> ExpressionT:
        """Round a Decimal ``x`` to ``s`` places for a conform rescale.

        Internal. The caller guarantees one integer digit of headroom (a widened source, or a
        value guarded away from the type's maximum) and ``0 <= s < scale``, so the rounding
        carry cannot overflow. It lowers to the same native round as ``round`` but carries no
        Decimal-kind gate (item 441); the rounding-mode refusals still apply.
        """
        ...
