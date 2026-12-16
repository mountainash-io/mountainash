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
        # Bounds are typed as the source: an untyped (int64) bound makes Arrow narrow a uint64 column to compare.
        if below:
            parts.append(expr.lt(ma.lit(int(lo)).cast(source_type)))
        if above:
            parts.append(expr.gt(ma.lit(int(hi) - 1).cast(source_type)))
        return parts[0] if len(parts) == 1 else parts[0] | parts[1]
    return expr.ge(ma.lit(hi)) | expr.lt(ma.lit(lo))


_WIDTH = 20  # digits of 2**64-1; the widest declared integer
_PAD = 100  # longest numeral (after the sign) the range test reads; anything beyond the last 20 must be zeros


def _padded_digits(unsigned: Any) -> Any:
    """``unsigned`` left-padded with zeros to ``_PAD`` characters (native concat + right; lpad is a UDF on SQLite)."""
    import mountainash as ma

    return ma.lit("0" * _PAD).str.concat(unsigned).str.right(_PAD)


def _unsigned(expr: Any) -> Any:
    """The numeral text without a leading sign."""
    import mountainash as ma

    return ma.when(expr.str.starts_with("+") | expr.str.starts_with("-")).then(expr.str.slice(1)).otherwise(expr)


def text_integer_checks(expr: Any, integer_type: MountainashDtype) -> tuple[Any, Any]:
    """``(lexical, in_range)`` boolean expressions over a text expression: ``[+-]?[0-9]+`` within the target range.

    Leading zeros do not count toward the range: the numeral is zero-padded to a fixed 100 characters and compared
    as text between ``"0...0"`` and the padded bound, which holds only when every character before the last 20 is
    a zero. A numeral longer than 100 characters after the sign is classified out of range, and so is one whose
    characters before the last 20 are not digits (the per-position digit test covers the last 20 only).

    Every sub-expression reads ``expr`` as few times as possible: the compiled tree is not shared on any route, so
    each reference is a full copy of ``expr`` in the query, and the digit test is the one part that repeats per
    position. It is built from ``right`` alone (one copy, no ``CASE``): the first character of ``right(expr, j)`` is
    the j-th character from the end. That character is a digit exactly when ``"0" <= right(expr, j) <= "9:"``: a
    first character below ``"0"`` or above ``"9"`` is outside the range, and a ``"9"`` followed by anything above a
    digit fails only for text that is invalid at the following position anyway. Positions past the end are skipped
    with one ``length`` comparison, and the first character (a sign or a digit) is tested on its own.
    """
    import mountainash as ma

    lo, hi = INTEGER_BOUNDS[integer_type]

    def digit_first(text: Any) -> Any:
        return text.is_between(ma.lit("0"), ma.lit("9:"))

    length = expr.str.length()
    lexical = (expr.str.starts_with("+") | expr.str.starts_with("-") | digit_first(expr)) & (
        (expr != ma.lit("+")) & (expr != ma.lit("-"))
    )
    for i in range(1, _WIDTH + 1):
        lexical = lexical & ((length <= ma.lit(i)) | digit_first(expr.str.right(i)))
    signed = expr.str.starts_with("+") | expr.str.starts_with("-")
    bound = ma.when(expr.str.starts_with("-")).then(ma.lit(str(-int(lo)).rjust(_PAD, "0"))).otherwise(
        ma.lit(str(int(hi) - 1).rjust(_PAD, "0"))
    )
    fits = length <= ma.when(signed).then(ma.lit(_PAD + 1)).otherwise(ma.lit(_PAD))
    return lexical, fits & _padded_digits(_unsigned(expr)).is_between(ma.lit("0" * _PAD), bound)


def text_integer_numeral(expr: Any, integer_type: MountainashDtype) -> Any:
    """The numeral text in the spelling every engine's integer parse accepts (valid numerals only).

    A leading ``+`` is dropped (PyArrow rejects it); for an unsigned target the sign of ``-0...0`` is dropped too.
    """
    import mountainash as ma

    unsigned = _unsigned(expr)
    drop = expr.str.starts_with("+")
    if INTEGER_BOUNDS[integer_type][0] == 0:
        drop = drop | (expr.str.starts_with("-") & (_padded_digits(unsigned) <= ma.lit("0" * _PAD)))
    # Branches are columns, never literals: a literal branch turns Arrow-backed pandas text into numpy-backed text.
    return ma.when(drop).then(unsigned).otherwise(expr)


_WHITESPACE = tuple(" \t\n\r\x0b\x0c")


def has_whitespace(expr: Any) -> Any:
    """True when the text starts or ends with an ASCII whitespace character (native ``slice``/``right`` + ``is_in``).

    Only *surrounding* padding is flagged: the engines that trim (SQLite, DuckDB, pandas) must not see it, and
    interior whitespace is left to the engine's own number parse. Callers use ``expr.is_not_null() & has_whitespace(expr)``.
    """
    return expr.str.slice(0, 1).is_in(*_WHITESPACE) | expr.str.right(1).is_in(*_WHITESPACE)


_MULTIPLES_OF_FOUR = tuple(f"{n:02d}" for n in range(0, 100, 4))


def iso_date_valid(expr: Any) -> Any:
    """The default-format lexical grammar ``YYYY-MM-DD`` plus calendar validity, guard-first and native.

    Digit text only, no casts and no arithmetic (not every route implements ``mod``). With the length pinned to 10,
    each character is read as the first character of ``right(expr, j)`` (see ``text_integer_checks``), and the
    fixed-width month, day and month-day strings compare in numeric order lexicographically.
    """
    import mountainash as ma

    def first_char_digit(position: int) -> Any:
        return expr.str.right(10 - position).is_between(ma.lit("0"), ma.lit("9:"))

    def first_char_dash(position: int) -> Any:
        return expr.str.right(10 - position).is_between(ma.lit("-"), ma.lit("-:"))

    shape = expr.str.length() == 10
    for position in (0, 1, 2, 3, 5, 6, 8, 9):
        shape = shape & first_char_digit(position)
    shape = shape & first_char_dash(4) & first_char_dash(7)
    month, day, month_day = expr.str.slice(5, 2), expr.str.slice(8, 2), expr.str.slice(5, 5)
    year_of_century, century = expr.str.slice(2, 2), expr.str.slice(0, 2)
    leap = year_of_century.is_in(*_MULTIPLES_OF_FOUR) & (
        (year_of_century != "00") | century.is_in(*_MULTIPLES_OF_FOUR)
    )
    return (
        shape
        & ~expr.str.starts_with("0000")
        & month.is_between(ma.lit("01"), ma.lit("12"))
        & day.is_between(ma.lit("01"), ma.lit("31"))
        & ~month_day.is_between(ma.lit("02-30"), ma.lit("02-31"))
        & ~month_day.is_in("04-31", "06-31", "09-31", "11-31")
        & ((month_day != "02-29") | leap)
    )
