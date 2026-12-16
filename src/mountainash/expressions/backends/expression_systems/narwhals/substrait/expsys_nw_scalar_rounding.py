"""Narwhals ScalarRoundingExpressionProtocol implementation.

Implements rounding operations for the Narwhals backend.
"""

from __future__ import annotations

from typing import Any, TYPE_CHECKING

import narwhals as nw

from ..base import NarwhalsBaseExpressionSystem

from mountainash.expressions.core.expression_protocols.expression_systems.substrait import SubstraitScalarRoundingExpressionSystemProtocol

if TYPE_CHECKING:
    from mountainash.expressions.types import NarwhalsExpr


class SubstraitNarwhalsScalarRoundingExpressionSystem(NarwhalsBaseExpressionSystem, SubstraitScalarRoundingExpressionSystemProtocol[nw.Expr]):
    """Narwhals implementation of ScalarRoundingExpressionProtocol.

    Implements 3 rounding methods:
    - ceil: Round up to nearest integer
    - floor: Round down to nearest integer
    - round: Round to specified decimal places
    """

    def ceil(self, x: NarwhalsExpr, /) -> NarwhalsExpr:
        """Round up to the nearest integer (ceiling).

        Args:
            x: Value to round.

        Returns:
            Ceiling of x.
        """
        # Narwhals uses floor + conditional logic for ceiling
        # since it doesn't have a direct ceil method
        floored = x.floor()
        return nw.when(x == floored).then(x).otherwise(floored + nw.lit(1))

    def floor(self, x: NarwhalsExpr, /) -> NarwhalsExpr:
        """Round down to the nearest integer (floor).

        Args:
            x: Value to round.

        Returns:
            Floor of x.
        """
        return x.floor()

    def round(
        self,
        x: NarwhalsExpr,
        /,
        s: int = 0,
        rounding: Any = None,
    ) -> NarwhalsExpr:
        """Round to ``s`` places, ties to even.

        ``rounding`` is None or "half_to_even" here: the other modes are refused by the declared
        GATE policy before lowering (narwhals#3698). For ``s < 0`` only the Polars dialects use
        arithmetic (their native ``round`` raises OverflowError for any negative ``decimals``);
        pandas (numpy and ArrowDtype; ``%`` is unsupported on ArrowDtype) and PyArrow keep the
        native ``Expr.round`` they use today, so no working call regresses. Narwhals-on-PyArrow
        rounds ties half away from zero (``half_towards_infinity``) for floats and Decimals; no
        dtype-free Narwhals expression can correct that without breaking integer or Decimal
        operands, so it is the declared NW-MATH-11 divergence.
        """
        if s < 0 and self.dialect in ("narwhals-polars", "narwhals-lazy"):
            return _round_negative(x, -s)
        return x.round(s)


def _round_negative(x, k: int):
    """Half-even to a multiple of 10**k on |x| (wrapped-abs form; see the Polars lowering).

    Integer-minimum safe, dtype preserving for ints, floats and Decimals; non-finite input is
    returned unchanged; ``k >= 19`` uses a float ``p``. Narwhals cannot see the operand dtype,
    so no intermediate may overflow a narrow integer: the tie test compares the remainder with
    ``p / 2`` instead of doubling it, and negation is ``0 - v`` (unsigned dtypes have no unary
    minus).
    """
    p = 10**k if k < 19 else float(10**k)
    half = p // 2 if k < 19 else p / 2
    a = x.abs()
    wrapped = a < 0
    b = nw.when(wrapped).then(0 - (a + 1)).otherwise(a)
    e = nw.when(wrapped).then(nw.lit(1)).otherwise(nw.lit(0))
    r0 = b % p
    r = r0 + e
    base = b - r0
    up = (r > half) | ((r == half) & ((base % (2 * p)) != 0))
    m = base + nw.when(up).then(nw.lit(p)).otherwise(nw.lit(0))
    out = nw.when(x < 0).then(0 - m).otherwise(m)
    return nw.when((x - x) == 0).then(out).otherwise(x)
