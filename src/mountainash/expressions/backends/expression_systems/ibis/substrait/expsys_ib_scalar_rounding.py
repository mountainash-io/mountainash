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


def _declared_decimal(node):
    """``(precision, scale)`` when the type of the Decimal expression ``node`` is the engine's own, else None.

    A column of a source table (also through filters, sorts and limits, or a projection of such a
    column or of a cast), a typed literal and an explicit cast carry the type the engine holds.
    Arithmetic, ``when``, ``fill_null``, ``coalesce`` and a projection of any of them carry what
    Ibis inferred, which can understate the engine's type.
    """
    dtype = node.dtype
    if dtype.precision is None or dtype.scale is None:
        return None
    if isinstance(node, (ops.Cast, ops.Literal)):
        return dtype.precision, dtype.scale
    if isinstance(node, ops.Alias):
        return _declared_decimal(node.arg)
    if isinstance(node, ops.Field):
        relation = node.rel
        while isinstance(relation, (ops.Filter, ops.Sort, ops.Limit)):
            relation = relation.parent
        if isinstance(relation, ops.PhysicalTable):
            return dtype.precision, dtype.scale
        if isinstance(relation, ops.Project):
            return _declared_decimal(relation.values[node.name])
    return None


def _round_decimal_operand(dialect, x, s, mode):
    declared = _declared_decimal(x.op())
    if dialect == "ibis-sqlite":
        # SQLite has no fixed-precision DECIMAL: a decimal column is REAL, rounded with the float
        # arithmetic (no text rendering: SQLite prints 5 as "5.0"), judged on the value itself and
        # not on the declared type, which may not be the REAL's: the result is the one Decimal.round
        # gives elsewhere, scale s (or 0 and a digit more); an untrusted operand gets 38 digits.
        if declared is None:
            result = dt.Decimal(38, min(s, 38) if s >= 0 else 0)
        else:
            precision, scale = declared
            if s >= scale:
                return x                                   # no digit to drop: identity in every mode
            result = dt.Decimal(precision, s) if s >= 0 else dt.Decimal(min(38, precision + 1), 0)
        return _round_float(x.cast("float64"), s, mode, snap=True).cast(result)
    scale = x.type().scale if declared is None else declared[1]
    if scale is not None and s >= scale:
        return x                                           # no digit to drop: identity in every mode
    if s >= 0 and mode == "half_away_from_zero":
        return x.round(s)                                  # native and exact; needs no metadata
    if declared is None:
        return _round_decimal_inferred(x, s, mode)
    return _round_decimal(x, s, mode)


def _round_float(x, s, mode, snap=False):
    return _round_float_negative(x, -s, mode) if s < 0 else _round_float_positive(x, s, mode, snap)


def _round_float_positive(x, s, mode, snap=False):
    """Ties judged on the IEEE product y = x*10**s, on its magnitude: ``|y| - floor(|y|)`` is
    exact, so a fraction can never be rounded up to a tie (``y - floor(y)`` for negative ``y``
    turns -0.49999999999999994 into exactly 0.5). The floor operand is guarded: Ibis-Polars
    lowers floor() to a cast to Int64 that fails on 1e307, inf and nan even when the outer
    result is guarded.

    ``snap`` is for a decimal held as REAL: ``0.29 * 100`` is 28.999999999999996, which truncates a
    unit, and ``0.285 * 100`` is 28.499999999999996, which is no tie. A REAL keeps 15 significant
    digits of a decimal, so its product with a power of ten also has 15: rounding the product to
    15 significant digits recovers the decimal product exactly (``round(p, 14 - floor(log10 p))``,
    the exponent taken by comparison with the powers of ten, which are all native). A float is not
    a decimal: its product is judged as it is."""
    p = 10**s if s < 19 else float(10**s)      # a Python int beyond int64 is not a SQL literal
    y = x * p
    ok = y.abs() < _EXACT                       # False for nan / inf / huge
    ya = ibis.ifelse(ok, y.abs(), 0.0)
    if snap:
        ya = _round_to_15_significant(ya)
    f = ya.floor()                              # int64
    diff = ya - f
    if mode == "to_zero":
        r = f
    else:
        tie = ibis.ifelse((f & 1) == 0, f, f + 1) if mode == "half_to_even" else f + 1
        r = ibis.cases((diff < 0.5, f), (diff > 0.5, f + 1), else_=tie)
    signed = ibis.ifelse(y < 0, -r, r)
    return ibis.ifelse(ok, signed / p, x).cast(x.type())


def _round_to_15_significant(a):
    """``a >= 0`` (below 2**52) rounded to 15 significant digits; ROUND takes literal digit counts, 0 for 10**14 and up."""
    branches = [(a >= 10.0**k, a.round(14 - k).cast("float64")) for k in range(14, -1, -1)]
    return ibis.cases(*branches, else_=a.round(15).cast("float64"))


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


def _round_decimal_inferred(x, s, mode):
    """The Decimal algorithm for an operand whose declared type is only Ibis's inference.

    Ibis types ``a * b`` and ``a + b`` of decimals as the wider operand type while the engine widens
    (DuckDB makes ``Decimal(5, 2) * Decimal(5, 2)`` a ``DECIMAL(10, 4)``), and a projection, alias,
    ``when``, ``fill_null`` or ``coalesce`` keeps that inference. Nothing may be narrowed to such a
    type, so this is the algorithm that works at ordinary precision; it keeps its limit near the
    precision of the type (a quantum or a carry that does not fit the inferred type raises).
    :func:`_round_decimal` is used when the declared type is the source's own.

    Exact decimal arithmetic with no scaling and no float division.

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
