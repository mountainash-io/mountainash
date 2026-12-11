"""Ibis ScalarRoundingExpressionProtocol implementation.

Implements rounding operations for the Ibis backend.
"""

from __future__ import annotations

from decimal import Decimal as D
from typing import Any, TYPE_CHECKING

import ibis
import ibis.expr.datatypes as dt
import ibis.expr.operations as ops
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
            return _round_decimal_operand(self.dialect, x, s, mode)
        return _round_float(x, s, mode)


_EXACT = 2**52


def _int_digits(dtype):
    return {1: 3, 2: 5, 4: 10, 8: 19}[dtype.nbytes] + (dtype.is_unsigned() and dtype.nbytes == 8)


def _decimal_bounds(node):
    """``(precision, scale)`` that every value of the Decimal expression ``node`` fits, or None without metadata.

    Ibis types ``a * b`` and ``a + b`` of decimals as the wider operand type, while the engines widen:
    DuckDB gives ``Decimal(5, 2) * Decimal(5, 2)`` the type ``Decimal(10, 4)`` (``15239.9025``). The
    declared type of a computed operand is therefore not a bound; this rebuilds the engine's rule
    through the arithmetic nodes and trusts the declared type of every other node (a column, a
    literal or a cast states its own type).
    """
    if isinstance(node, (ops.Negate, ops.Abs)):
        return _decimal_bounds(node.arg)
    if isinstance(node, (ops.Add, ops.Subtract, ops.Multiply)):
        left, right = (_operand_bounds(child) for child in (node.left, node.right))
        if left is not None and right is not None:
            (p1, s1), (p2, s2) = left, right
            if isinstance(node, ops.Multiply):
                return min(38, p1 + p2), min(38, s1 + s2)
            scale = max(s1, s2)
            return min(38, max(p1 - s1, p2 - s2) + 1 + scale), scale
    dtype = node.dtype
    if dtype.is_decimal() and dtype.precision is not None and dtype.scale is not None:
        return dtype.precision, dtype.scale
    return None


def _operand_bounds(node):
    dtype = node.dtype
    if dtype.is_integer():
        return _int_digits(dtype), 0
    return _decimal_bounds(node) if dtype.is_decimal() else None


def _round_decimal_operand(dialect, x, s, mode):
    """Round a Decimal expression after making its type a true bound of its values."""
    bounds = _decimal_bounds(x.op())
    if bounds is None:  # no metadata: only the native positive-digit half-away round is expressible
        if s >= 0 and mode == "half_away_from_zero":
            return x.round(s)
        raise TypeError("round() of a Decimal needs a declared precision and scale")
    precision, scale = bounds
    x = x.cast(dt.Decimal(precision, scale))               # the type now states what the values need
    if s >= scale:
        return x                                           # no digit to drop: identity in every mode
    if dialect == "ibis-sqlite":
        # SQLite has no fixed-precision DECIMAL: a decimal column is REAL, rounded with integer
        # arithmetic on the value at its scale (no text rendering: SQLite prints 5 as "5.0"). The
        # result type is the one Decimal.round gives elsewhere: scale s, or scale 0 and a digit more.
        result = dt.Decimal(precision, s) if s >= 0 else dt.Decimal(min(38, precision + 1), 0)
        return _round_real_decimal(x.cast("float64"), scale, s, mode).cast(result)
    return _round_decimal(x, s, mode)


def _round_real_decimal(x, scale, s, mode):
    """A decimal held as REAL: snap to its scale, then round the integer exactly.

    ``x * 10**scale`` is an integer up to binary noise (0.29 * 100 is 28.999999999999996), so
    truncating the float product loses a unit. A value within noise of its scale grid is
    rounded to that grid point, and the digits beyond ``s`` are dropped in exact int64 arithmetic;
    any other value (more digits than the scale, or beyond 2**52 units) keeps the float rounding.
    """
    p = 10**scale if scale < 19 else float(10**scale)
    y = x * p
    in_range = y.abs() < _EXACT                       # False for nan / inf / huge
    yy = ibis.ifelse(in_range, y, 0.0)
    grid = yy.round(0)                                # int64
    noise = ibis.greatest(yy.abs() * 2.0**-49, 1e-9)
    snapped = in_range & ((yy - grid).abs() <= noise)
    units = _round_int_negative(ibis.ifelse(snapped, grid, 0), scale - s, mode)
    return ibis.ifelse(snapped, units / p, _round_float(x, s, mode))


def _round_float(x, s, mode):
    return _round_float_negative(x, -s, mode) if s < 0 else _round_float_positive(x, s, mode)


def _round_float_positive(x, s, mode):
    """Ties judged on the IEEE product y = x*10**s, on its magnitude: ``|y| - floor(|y|)`` is
    exact, so a fraction can never be rounded up to a tie (``y - floor(y)`` for negative ``y``
    turns -0.49999999999999994 into exactly 0.5). The floor operand is guarded: Ibis-Polars
    lowers floor() to a cast to Int64 that fails on 1e307, inf and nan even when the outer
    result is guarded."""
    p = 10**s if s < 19 else float(10**s)      # a Python int beyond int64 is not a SQL literal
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
    """Exact Decimal rounding that never forms a value outside the operand's integer capacity.
    ``s`` is below the scale when positive (``round`` returns the operand otherwise).

    DuckDB ``round_even`` returns DOUBLE, ``x * 10**s`` overflows near the precision limit and
    ``r / 10**s`` is float64, so ties are decided from exact decimal differences. Every comparison
    and subtraction keeps both sides within ``|x|``: a rounded-up value (a carry into a new digit)
    cannot be cast into the operand's own, possibly saturated, type (Decimal(38, 38) has no integer
    digit at all), so it is only ever produced in the result type.
    """
    return _round_decimal_positive(x, s, mode) if s >= 0 else _round_decimal_negative(x, -s, mode)


def _round_decimal_positive(x, s, mode):
    """``s`` digits kept, fewer than the scale.

    Native ``round`` is exact and half away from zero, and its result type (scale ``s``, same
    precision) holds the carry. Truncation is ``round(|x| - half_unit)`` (clamped at zero): the
    value ``n*u + r`` (0 <= r < u) becomes ``n*u + (r - u/2)`` and rounds to ``n*u`` in every case,
    with no carry. The remainder ``r = |x| - truncated`` (cast to the operand type: truncated <= |x|)
    then decides the tie, and half-to-even takes the carried value only when ``r > u/2`` or at a
    tie on an odd last digit.
    """
    if mode == "half_away_from_zero":
        return x.round(s)
    dtype = x.type()
    ra = x.round(s)
    target = ra.type()
    a = x.abs()
    # The half unit is exact decimal text typed as the operand (u / 2 would round in the context and an untyped
    # Python Decimal literal can compile as DOUBLE, which makes the comparisons inexact).
    half = ibis.literal(format(D(5).scaleb(-(s + 1)), "f"), type="string").cast(dtype)
    zero = (a - a).round(s)  # a typed zero that stays null for a null row (a null condition takes the else branch)
    truncated = ibis.ifelse(a >= half, (a - half).round(s), zero)
    if mode == "to_zero":
        magnitude = truncated
    else:
        remainder = a - truncated.cast(dtype)
        odd = truncated.cast("string").substr(-1, 1).isin(["1", "3", "5", "7", "9"])
        up = (remainder > half) | ((remainder == half) & odd)
        magnitude = ibis.ifelse(up, ra.abs(), truncated)
    return _pin(ibis.ifelse(x < 0, -magnitude, magnitude), target)


def _round_decimal_negative(x, k, mode):
    """A multiple of ``10**k``. Ibis cannot type ``Decimal.round(-k)``, so |x| is split into its
    integer part ``t`` and its fraction; the last ``k`` digits of ``t`` (an exact integer-valued
    Decimal(38, 0)) decide every mode, and the fraction only breaks the tie in half-to-even. The
    result keeps one more digit than the operand when the type has room (a carry into a new digit).
    """
    dtype = x.type()
    integer_digits = dtype.precision - dtype.scale
    result = dtype.copy(precision=min(38, dtype.precision + 1), scale=0)
    if k > integer_digits:  # |x| < 10**integer_digits <= 10**(k-1) < q/2: every mode rounds to zero
        return (x - x).cast(result)
    whole = dt.Decimal(38, 0)
    a = x.abs()
    t = a.floor().cast(whole)
    digits = t.cast("string")
    remainder = digits.right(k).cast(whole)           # t mod 10**k
    half = ibis.literal(str(5 * 10 ** (k - 1)), type="string").cast(whole)
    if mode == "to_zero":
        up = ibis.literal(False)
    elif mode == "half_away_from_zero":
        up = remainder >= half
    else:
        has_fraction = a > t.cast(dtype) if dtype.scale else ibis.literal(False)
        odd = digits.substr(-(k + 1), 1).isin(["1", "3", "5", "7", "9"]) & (digits.length() > k)
        up = (remainder > half) | ((remainder == half) & (has_fraction | odd))
    unit = ibis.literal(str(10**k), type="string").cast(whole)
    m = (t - remainder) + ibis.ifelse(up, unit, ibis.literal(0, type=whole))
    return ibis.ifelse(x < 0, -m, m).cast(result)
