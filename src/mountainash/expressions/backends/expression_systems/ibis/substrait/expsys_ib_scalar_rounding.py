"""Ibis ScalarRoundingExpressionProtocol implementation.

Implements rounding operations for the Ibis backend.
"""

from __future__ import annotations

from decimal import Decimal as D
from typing import Any, TYPE_CHECKING

import ibis
from ibis.common.deferred import Deferred, deferrable

from ..base import IbisBaseExpressionSystem

from mountainash.expressions.core.expression_protocols.expression_systems.substrait import SubstraitScalarRoundingExpressionSystemProtocol

if TYPE_CHECKING:
    from mountainash.core.types import IbisNumericExpr


class SubstraitIbisScalarRoundingExpressionSystem(IbisBaseExpressionSystem, SubstraitScalarRoundingExpressionSystemProtocol["IbisNumericExpr"]):
    """Ibis implementation of ScalarRoundingExpressionProtocol.

    Implements 3 rounding methods:
    - ceil: Round up to nearest integer
    - floor: Round down to nearest integer
    - round: Round to specified decimal places
    """

    def ceil(self, x: IbisNumericExpr, /) -> IbisNumericExpr:
        """Round up to the nearest integer (ceiling).

        Args:
            x: Value to round.

        Returns:
            Ceiling of x.
        """
        return x.ceil()

    def floor(self, x: IbisNumericExpr, /) -> IbisNumericExpr:
        """Round down to the nearest integer (floor).

        Args:
            x: Value to round.

        Returns:
            Floor of x.
        """
        return x.floor()

    def round(self, x, /, s: int = 0, rounding: Any = None):
        """Round to ``s`` places; ``rounding`` None means half_to_even (see protocol)."""
        if isinstance(x, Deferred):  # `col()` is `ibis._[name]`: dtype is known only once bound
            return deferrable(lambda bound: self.round(bound, s, rounding))(x)
        mode = "half_to_even" if rounding is None else rounding
        dtype = x.type()
        if dtype.is_integer():
            return x if s >= 0 else _round_int_negative(x, -s, mode)
        if dtype.is_decimal():
            return _round_decimal(x, s, mode)
        return _round_float_negative(x, -s, mode) if s < 0 else _round_float_positive(x, s, mode)


_EXACT = 2**52


def _round_float_positive(x, s, mode):
    """Ties judged on the IEEE product y = x*10**s, on its magnitude: ``|y| - floor(|y|)`` is
    exact, so a fraction can never be rounded up to a tie (``y - floor(y)`` for negative ``y``
    turns -0.49999999999999994 into exactly 0.5). The floor operand is guarded: Ibis-Polars
    lowers floor() to a cast to Int64 that fails on 1e307, inf and nan even when the outer
    result is guarded."""
    p = 10**s
    y = x * p
    ok = y.abs() < _EXACT                       # False for nan / inf / huge
    ya = ibis.ifelse(ok, y.abs(), 0.0)
    f = ya.floor()                              # int64
    diff = ya - f
    if mode == "to_zero":
        r = f
    else:
        tie = ibis.ifelse((f & 1) == 0, f, f + 1) if mode == "half_to_even" else f + 1
        r = ibis.cases((diff < 0.5, f), (diff > 0.5, f + 1), else_=tie)
    signed = ibis.ifelse(y < 0, -r, r)
    return ibis.ifelse(ok, signed / p, x).cast(x.type())


def _up(mode, twice, p, tie_odd, positive):
    if mode == "half_to_even":
        return (twice > p) | ((twice == p) & tie_odd)
    if mode == "half_away_from_zero":
        return (twice > p) | ((twice == p) & positive)
    raise AssertionError("to_zero is handled by the callers")


def _round_int_negative(x, k, mode):
    """Exact on the whole int64 domain, with no ``abs`` (abs(INT64_MIN) raises on DuckDB/SQLite).

    SQLite MOD() is a float fmod and Ibis ``//`` a float division, so a float estimate of the
    floor quotient is corrected in exact integer arithmetic. The margin ``m`` moves the estimate
    toward zero so ``q1*p`` stays within ``|x|`` (no intermediate overflow). A result that does
    not fit int64 is the documented unrepresentable case (engine overflow). ``k >= 19``: 0.
    """
    t = x.type()
    if k >= 19:
        return x - x
    x = x.cast("int64")                       # widen: narrow and unsigned ints must not wrap
    p = 10**k
    q0 = (x / p).floor().cast("int64")
    m = int(9.3e18 / p * 2.4e-16) + 2
    q1 = ibis.ifelse(x >= 0, q0 - m, q0 + m)
    r1 = x - q1 * p
    corr = (r1 / p).floor().cast("int64")
    r2 = r1 - corr * p
    q = q1 + corr - ibis.ifelse(r2 < 0, 1, 0) + ibis.ifelse(r2 >= p, 1, 0)
    r = r2 + ibis.ifelse(r2 < 0, p, 0) - ibis.ifelse(r2 >= p, p, 0)
    if mode == "to_zero":
        up = (x < 0) & (r > 0)
    else:
        up = _up(mode, r * 2, p, (q & 1) == 1, x > 0)
    return (x + ibis.ifelse(up, p - r, -r)).cast(t)


def _round_float_negative(x, k, mode):
    """Remainder arithmetic on |x| (floats: no abs overflow); non-finite returned unchanged."""
    p = 10**k if k < 19 else float(10**k)
    a = x.abs()
    r = a % p
    qa = (a - r) / p
    q = ibis.ifelse(qa.abs() < _EXACT, qa, 0.0).floor()
    base = a - r
    if mode == "to_zero":
        up = ibis.literal(False)
    else:
        up = _up(mode, r * 2, p, (q & 1) == 1, ibis.literal(True))
    m = base + ibis.ifelse(up, p, 0)
    out = ibis.ifelse(x < 0, -m, m)
    return ibis.ifelse((x - x) == 0, out, x).cast(x.type())


def _pin(expr, target):
    """Make the SQL result type ``target``: DuckDB widens decimal subtraction by one digit while
    Ibis types it unchanged, so a same-type cast (elided by Ibis) cannot pin it; a detour through a
    wider decimal is kept."""
    wider = target.copy(precision=min(38, target.precision + 1))
    return expr.cast(wider).cast(target)


def _round_decimal(x, s, mode):
    """Exact decimal arithmetic with no scaling and no float division.

    DuckDB ``round_even`` returns DOUBLE, ``x * 10**s`` overflows near the precision limit and
    ``r / 10**s`` is float64, so ties are decided from the native (exact, half-away) ``round``
    and the exact difference to the input; parity comes from the last digit of the decimal text
    because DuckDB decimal ``%`` goes through double. Ibis cannot type ``Decimal.round(-k)``,
    so ``s < 0`` splits |x| into its integer part and fraction.
    """
    if s >= 0:
        if x.type().scale is not None and s >= x.type().scale:
            return x                                       # no digit to drop: identity in every mode
        ra = x.round(s)                                    # decimal(p, s), half away
        if mode == "half_away_from_zero":
            return ra
        target = ra.type()
        u = D(1).scaleb(-s)
        step = ibis.ifelse(x > 0, ibis.literal(u, type=target), ibis.literal(-u, type=target))
        if mode == "to_zero":
            return _pin(ibis.ifelse(ra.abs() > x.abs(), ra - step, ra), target)
        # The half unit is exact decimal text (u / 2 would round in the context and an untyped Python Decimal
        # literal can compile as DOUBLE, which makes the tie test inexact).
        gap = ra.abs() - x.abs()
        half = ibis.literal(format(D(5).scaleb(-(s + 1)), "f"), type="string").cast(gap.type())
        tie = gap == half
        odd = ra.cast("string").substr(-1, 1).isin(["1", "3", "5", "7", "9"])
        return _pin(ibis.ifelse(tie & odd, ra - step, ra), target)
    k = -s
    p = 10**k
    a = x.abs()
    ra = a.round(0)
    t = ibis.ifelse(ra > a, ra - 1, ra)                    # trunc(|x|), scale 0
    ts = t.cast("string")
    r0 = ts.right(k).cast("int64").cast(t.type())          # the last k digits of the integer part
    r = r0 + (a - t)                                       # exact remainder incl. the fraction
    base = t - r0
    twice = r * 2
    if mode == "to_zero":
        up = ibis.literal(False)
    else:
        odd = ts.substr(-(k + 1), 1).isin(["1", "3", "5", "7", "9"]) & (ts.length() > k)
        up = _up(mode, twice, p, odd, ibis.literal(True))
    m = base + ibis.ifelse(up, p, 0)
    return ibis.ifelse(x < 0, -m, m).cast(x.type().copy(scale=0))
