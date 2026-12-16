"""Polars ScalarRoundingExpressionProtocol implementation.

Implements rounding operations for the Polars backend.
"""

from __future__ import annotations

from decimal import Decimal as D
from typing import Any, TYPE_CHECKING

import polars as pl

from ..base import PolarsBaseExpressionSystem
from mountainash.expressions.core.expression_protocols.expression_systems.substrait import SubstraitScalarRoundingExpressionSystemProtocol

if TYPE_CHECKING:
    from mountainash.expressions.types import PolarsExpr

class SubstraitPolarsScalarRoundingExpressionSystem(PolarsBaseExpressionSystem, SubstraitScalarRoundingExpressionSystemProtocol[pl.Expr]):
    """Polars implementation of ScalarRoundingExpressionProtocol.

    Implements 3 rounding methods:
    - ceil: Round up to nearest integer
    - floor: Round down to nearest integer
    - round: Round to specified decimal places
    """

    def ceil(self, x: PolarsExpr, /) -> PolarsExpr:
        """Round up to the nearest integer (ceiling).

        Args:
            x: Value to round.

        Returns:
            Ceiling of x.
        """
        return x.ceil()

    def floor(self, x: PolarsExpr, /) -> PolarsExpr:
        """Round down to the nearest integer (floor).

        Args:
            x: Value to round.

        Returns:
            Floor of x.
        """
        return x.floor()

    def round(
        self,
        x: PolarsExpr,
        /,
        s: int = 0,
        rounding: Any = None,
    ) -> PolarsExpr:
        """Round to ``s`` places; ``rounding`` None means half_to_even.

        ``Expr.round(mode=)`` covers half_to_even / half_away_from_zero (Polars' ``decimals`` is
        u32, so negative ``s`` and ``to_zero`` are native arithmetic).
        """
        mode = "half_to_even" if rounding is None else rounding
        if s < 0:
            return _round_negative(x, -s, mode)
        if mode != "to_zero":
            return x.round(s, mode=mode)
        return _to_zero_positive(x, s)


def _to_zero_positive(x, s: int):
    """Truncate to ``s`` places by operand dtype (schema-time dispatch, no data inspection).

    Integers are returned unchanged. Decimals: exact integer-part / fraction split
    (:func:`_decimal_truncate`). Floats: product form, guarded at |x*10**s| >= 2**52.
    Non-matching operands are replaced by zero before arithmetic and each branch is cast to the
    operand dtype, so no branch can overflow or change the result type.
    """
    dt = pl.dtype_of(x)
    is_int = dt.matches(pl.selectors.integer())
    is_dec = dt.matches(pl.selectors.decimal())
    p = 10**s
    xf = pl.when(is_int | is_dec).then(pl.lit(0.0)).otherwise(x)
    y = xf * p
    # Polars divides by a scalar divisor as a multiplication by its reciprocal (114 / 100 would
    # give 1.1400000000000001); a per-row divisor keeps the division correctly rounded.
    divisor = xf * 0.0 + p
    as_float = (
        pl.when(y.abs() >= 2**52).then(xf)
        .otherwise(pl.when(y >= 0).then(y.floor()).otherwise(y.ceil()) / divisor)
        .cast(dt)
    )
    as_decimal = _decimal_truncate(pl.when(is_dec).then(x).otherwise(pl.lit(D(0))), s, dt).cast(dt)
    return pl.when(is_int).then(x).when(is_dec).then(as_decimal).otherwise(as_float)


def _decimal_truncate(xd, s: int, dt):
    """Truncate a Decimal toward zero at ``s`` places without ever forming a value above ``|xd|``.

    Native ``round`` followed by a step back overflows when the carried value does not fit the
    operand's 38-digit type (9.5 at Decimal(38, 37) rounds to 10). Instead |x| is split exactly
    into its integer part and a fraction f < 1; f is clamped to ``1 - 10**-s`` (the largest value
    whose truncation is itself), cast to scale ``s`` (which rounds, ties to even) and stepped back
    one unit when the cast rounded up. What was dropped, ``f - kept``, is cast back to the operand
    dtype (it is below one unit and exact there) and subtracted, so no operand is ever rescaled
    and every intermediate is at most |x|.
    """
    if s >= 38:  # no Decimal digit lies beyond the 38th place: nothing to drop
        return xd
    a = xd.abs()
    f = a - a.cast(pl.Int128).cast(dt)
    unit = pl.lit(D(1).scaleb(-s))
    top = pl.lit(D("0." + "9" * s) if s else D(0))
    clamped = pl.when(f > top).then(top).otherwise(f)
    nearest = clamped.cast(pl.Decimal(38, s))
    kept = nearest - pl.when(nearest > clamped).then(unit).otherwise(pl.lit(D(0)))
    truncated = a - (f - kept).cast(dt)
    return pl.when(xd < 0).then(-truncated).otherwise(truncated)


def _round_negative_decimal(xd, k: int, mode: str):
    """Round a Decimal to a multiple of 10**k in exact Int128 arithmetic on its integer part.

    |x| = t + f (t the truncated integer part, f < 1). With q = 10**k, the remainder t % q decides
    every mode: the fraction f can only break a tie (t % q == q/2) and never moves a remainder
    across it, so no Decimal intermediate larger than |x| is formed. A result that does not fit
    the operand's type raises on the final cast (the Polars limit: scale is kept).
    """
    if k > 38:  # |x| < 10**38 <= q / 10: rounds to zero in every mode
        return xd.cast(pl.Int128) * 0
    a = xd.abs()
    t = a.cast(pl.Int128)
    q = pl.lit(10**k, dtype=pl.Int128)
    half = pl.lit(5 * 10 ** (k - 1), dtype=pl.Int128)
    n, rem = t // q, t % q
    one, zero = pl.lit(1, dtype=pl.Int128), pl.lit(0, dtype=pl.Int128)
    if mode == "to_zero":
        up = pl.lit(False)
    elif mode == "half_away_from_zero":
        up = rem >= half
    else:
        up = (rem > half) | ((rem == half) & (((a % 1) > 0) | ((n % 2) == 1)))
    m = (n + pl.when(up).then(one).otherwise(zero)) * q
    return pl.when(xd < 0).then(m * -1).otherwise(m)


def _round_negative(x, k: int, mode: str):
    """Round to a multiple of 10**k, dispatched on the operand dtype (schema-time, no data).

    Integers and Decimals are computed exactly in Int128 (no narrow-type wrap, no ``abs(MIN)`` wrap,
    unsigned dtypes have no unary minus) and cast back to the operand dtype; a result that does not
    fit it raises (the documented unrepresentable case). Floats use remainder arithmetic on |x|;
    every branch is cast to one result dtype, so no branch changes the result type.
    """
    dt = pl.dtype_of(x)
    # Result dtype: the operand's own arithmetic type. Identical for ints and floats; Decimal
    # arithmetic widens to precision 38, which is what a carry into a new digit needs.
    out_dt = pl.dtype_of(x - x)
    is_int = dt.matches(pl.selectors.integer())
    is_dec = dt.matches(pl.selectors.decimal())
    as_int = _round_negative_int(pl.when(is_int).then(x).otherwise(pl.lit(0)).cast(pl.Int128), k, mode)
    as_dec = _round_negative_decimal(pl.when(is_dec).then(x).otherwise(pl.lit(D(0))), k, mode)
    # Integer and Decimal operands are zeroed before the float arithmetic (and its literals) can
    # overflow or widen them; their results come from ``as_int`` / ``as_dec``.
    as_float = _round_negative_float(pl.when(is_int | is_dec).then(pl.lit(0.0)).otherwise(x), k, mode)
    return (
        pl.when(is_int).then(as_int.cast(out_dt))
        .when(is_dec).then(as_dec.cast(out_dt))
        .otherwise(as_float.cast(out_dt))
    )


def _round_negative_int(xi, k: int, mode: str):
    if k > 37:  # 10**k no longer fits Int128 (and exceeds every integer dtype): rounds to zero
        return xi * 0
    p = pl.lit(10**k, dtype=pl.Int128)
    a = xi.abs()
    r = a % p
    base = a - r
    twice = r * 2
    if mode == "half_to_even":
        up = (twice > p) | ((twice == p) & ((base % (p * 2)) != 0))
    elif mode == "half_away_from_zero":
        up = twice >= p
    else:
        up = twice < 0
    m = base + pl.when(up).then(p).otherwise(pl.lit(0, dtype=pl.Int128))
    return pl.when(xi < 0).then(m * -1).otherwise(m)


def _round_negative_float(x, k: int, mode: str):
    """Floats; ``k >= 19`` uses a float ``p``. Non-finite input is unchanged."""
    p = 10**k if k < 19 else float(10**k)
    a = x.abs()
    r = a % p
    base = a - r
    twice = r * 2
    tie = twice == p
    if mode == "half_to_even":
        up = (twice > p) | (tie & ((base % (2 * p)) != 0))
    elif mode == "half_away_from_zero":
        up = (twice > p) | tie
    else:
        up = twice < 0
    m = base + pl.when(up).then(pl.lit(p)).otherwise(pl.lit(0))
    out = pl.when(x < 0).then(m * -1).otherwise(m)
    return pl.when((x - x) == 0).then(out).otherwise(x)
