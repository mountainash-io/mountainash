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

    Integers are returned unchanged. Decimals: native ``round`` (exact, no scaling) then step
    back by one unit when it rounded away. Floats: product form, guarded at |x*10**s| >= 2**52.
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
    xd = pl.when(is_dec).then(x).otherwise(pl.lit(D(0)))
    u = pl.lit(D(1).scaleb(-s))
    ra = xd.round(s)
    as_decimal = (
        pl.when(ra.abs() > xd.abs())
        .then(pl.when(xd > 0).then(ra - u).otherwise(ra + u))
        .otherwise(ra)
        .cast(dt)
    )
    return pl.when(is_int).then(x).when(is_dec).then(as_decimal).otherwise(as_float)


def _round_negative(x, k: int, mode: str):
    """Round to a multiple of 10**k, dispatched on the operand dtype (schema-time, no data).

    Integers are computed exactly in Int128 (no narrow-type wrap, no ``abs(MIN)`` wrap, unsigned
    dtypes have no unary minus) and cast back to the input dtype; a result that does not fit it
    raises (the documented unrepresentable case). Floats and Decimals use remainder arithmetic on
    |x|; every branch is cast to one result dtype, so no branch changes the result type.
    """
    dt = pl.dtype_of(x)
    # Result dtype: the operand's own arithmetic type. Identical for ints and floats; Decimal
    # arithmetic widens to precision 38, which is what a carry into a new digit needs.
    out_dt = pl.dtype_of(x - x)
    is_int = dt.matches(pl.selectors.integer())
    as_int = _round_negative_int(pl.when(is_int).then(x).otherwise(pl.lit(0)).cast(pl.Int128), k, mode)
    # Integer operands are zeroed before the float/Decimal arithmetic (and its literals) can
    # overflow or widen them; their result comes from ``as_int``.
    as_other = _round_negative_float(pl.when(is_int).then(x * 0).otherwise(x), k, mode)
    return pl.when(is_int).then(as_int.cast(out_dt)).otherwise(as_other.cast(out_dt))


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
    """Floats and Decimals; ``k >= 19`` uses a float ``p``. Non-finite input is unchanged."""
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
