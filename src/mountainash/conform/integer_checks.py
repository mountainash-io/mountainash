"""Backend-uniform text guards: integer range and lexical, whitespace, ISO date (native expressions only)."""
from __future__ import annotations

from typing import Any

from mountainash.core.dtypes import INTEGER_BOUNDS, MountainashDtype


def integer_range_violation(
    expr: Any, integer_type: MountainashDtype, *, source_type: MountainashDtype | None = None,
) -> Any | None:
    """A boolean expression true when ``expr`` is outside the bounds of ``integer_type``.

    ``None`` when the source integer range is provably inside the target's. Float input compares against the
    float bounds (true for +-inf, false for NaN and null); integer input compares against integer literals and
    skips a side the source range cannot exceed.
    """
    import mountainash as ma

    lo, hi = INTEGER_BOUNDS[integer_type]
    if source_type is not None and source_type in INTEGER_BOUNDS:
        slo, shi = INTEGER_BOUNDS[source_type]
        below = slo < lo
        above = shi > hi
        if not below and not above:
            return None
        parts = []
        if below:
            parts.append(expr.lt(ma.lit(int(lo))))
        if above:
            parts.append(expr.gt(ma.lit(int(hi) - 1)))
        return parts[0] if len(parts) == 1 else parts[0] | parts[1]
    return expr.ge(ma.lit(hi)) | expr.lt(ma.lit(lo))


_DIGITS = tuple("0123456789")
_WIDTH = 20  # digits of 2**64-1; the widest declared integer


def all_digits(expr: Any, positions: int) -> Any:
    """True when every character at offsets 0..positions-1 is an ASCII digit (or absent). Native: SUBSTRING + IN."""
    ok = None
    for i in range(positions):
        char = expr.str.slice(i, 1)
        step = (char.str.length() == 0) | char.is_in(*_DIGITS)
        ok = step if ok is None else ok & step
    return ok


def _padded_digits(unsigned: Any) -> Any:
    """``unsigned`` left-padded with zeros to 20 characters (native concat + right; lpad is a UDF on SQLite)."""
    import mountainash as ma

    return ma.lit("0" * _WIDTH).str.concat(unsigned).str.right(_WIDTH)


def text_integer_checks(expr: Any, integer_type: MountainashDtype) -> tuple[Any, Any]:
    """``(lexical, in_range)`` boolean expressions over a text expression: ``[+-]?[0-9]+`` within the target range.

    A numeral longer than 20 characters after the sign is classified out of range (documented limit: Narwhals
    cannot slice with a non-literal length). The character test reads ``expr`` directly (position 0 may also be a
    sign) instead of a sign-stripped copy: the expression tree is evaluated without sharing on some routes, so
    its size matters.
    """
    import mountainash as ma

    lo, hi = INTEGER_BOUNDS[integer_type]
    positive_bound, negative_bound = str(int(hi) - 1), str(-int(lo))
    negative = expr.str.starts_with("-")
    unsigned = ma.when(expr.str.starts_with("+") | negative).then(expr.str.slice(1)).otherwise(expr)
    count = unsigned.str.length()
    digits = ("",) + _DIGITS
    lexical = expr.str.slice(0, 1).is_in(*digits, "+", "-")
    for i in range(1, _WIDTH + 1):
        lexical = lexical & expr.str.slice(i, 1).is_in(*digits)
    lexical = (count > 0) & lexical
    padded = _padded_digits(unsigned)

    def within(bound: str) -> Any:
        return padded <= ma.lit(bound.rjust(_WIDTH, "0"))

    in_range = (count <= _WIDTH) & ma.when(negative).then(within(negative_bound)).otherwise(within(positive_bound))
    return lexical, in_range


def text_integer_numeral(expr: Any) -> Any:
    """The numeral text in the spelling every engine's integer parse accepts (valid numerals only).

    A leading ``+`` is dropped (PyArrow rejects it) and ``-0...0`` becomes ``0`` (unsigned targets reject it).
    """
    import mountainash as ma

    negative = expr.str.starts_with("-")
    unsigned = ma.when(expr.str.starts_with("+") | negative).then(expr.str.slice(1)).otherwise(expr)
    negative_zero = negative & (_padded_digits(unsigned) <= ma.lit("0" * _WIDTH))
    return ma.when(negative_zero).then(ma.lit("0")).otherwise(
        ma.when(expr.str.starts_with("+")).then(unsigned).otherwise(expr)
    )


_WHITESPACE = tuple(" \t\n\r\x0b\x0c")


def has_whitespace(expr: Any) -> Any:
    """True when the text contains an ASCII whitespace character (native ``contains`` chain; null stays null).

    No valid number contains one, and the engines that trim (SQLite, DuckDB, pandas) must not see it. Callers use
    ``expr.is_not_null() & has_whitespace(expr)``.
    """
    found = expr.str.contains(_WHITESPACE[0])
    for char in _WHITESPACE[1:]:
        found = found | expr.str.contains(char)
    return found


_MULTIPLES_OF_FOUR = tuple(f"{n:02d}" for n in range(0, 100, 4))
_MONTHS = tuple(f"{n:02d}" for n in range(1, 13))


def iso_date_valid(expr: Any) -> Any:
    """The default-format lexical grammar ``YYYY-MM-DD`` plus calendar validity, guard-first and native.

    Digit text only, no casts and no arithmetic (not every route implements ``mod``): month and day are fixed-width
    digit strings, so their lexicographic order is their numeric order, and the leap rule reads the century and
    year-of-century digits.
    """
    import mountainash as ma

    shape = (expr.str.length() == 10) & (expr.str.slice(4, 1) == "-") & (expr.str.slice(7, 1) == "-")
    digits = (
        all_digits(expr.str.slice(0, 4), 4) & (expr.str.slice(0, 4).str.length() == 4)
        & all_digits(expr.str.slice(5, 2), 2) & (expr.str.slice(5, 2).str.length() == 2)
        & all_digits(expr.str.slice(8, 2), 2) & (expr.str.slice(8, 2).str.length() == 2)
    )
    ok = shape & digits
    year = expr.str.slice(0, 4)
    century, year_of_century = expr.str.slice(0, 2), expr.str.slice(2, 2)
    month, day = expr.str.slice(5, 2), expr.str.slice(8, 2)
    leap = year_of_century.is_in(*_MULTIPLES_OF_FOUR) & (
        (year_of_century != "00") | century.is_in(*_MULTIPLES_OF_FOUR)
    )
    last = ma.when(month.is_in("04", "06", "09", "11")).then(ma.lit("30")).otherwise(
        ma.when(month == "02").then(ma.when(leap).then(ma.lit("29")).otherwise(ma.lit("28"))).otherwise(ma.lit("31"))
    )
    return ok & (year != "0000") & month.is_in(*_MONTHS) & (day >= "01") & (day <= last)
