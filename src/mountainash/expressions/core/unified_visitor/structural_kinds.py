"""Result kinds of functions over resolved operand kinds, for expressions whose empty evaluation is not faithful.

Used by backends that declare aggregate results (Narwhals pandas and PyArrow): an expression with an aggregate
beneath it is never evaluated, even over zero rows; its kind follows from its operands' kinds by the rules
below (Polars semantics, checked against the Arrow routes). ``None`` means no rule: the caller must treat the
node as unresolved, never guess a kind.
"""
from __future__ import annotations

from typing import Any

NUMERIC = frozenset({"integer", "float", "decimal"})

_PROMOTING = frozenset({
    "ADD", "SUBTRACT", "MULTIPLY", "MODULO", "NEGATE", "ABS", "SIGN", "FLOOR", "CEIL", "ROUND",
    "FLOOR_DIVIDE", "GREATEST", "LEAST", "GREATEST_SKIP_NULL", "LEAST_SKIP_NULL", "NULL_IF", "SUM_HORIZONTAL",
})
_INTEGER_ONLY = frozenset({
    "BITWISE_NOT", "BITWISE_AND", "BITWISE_OR", "BITWISE_XOR", "SHIFT_LEFT", "SHIFT_RIGHT", "SHIFT_RIGHT_UNSIGNED",
})
_FLOAT_MATH = frozenset({
    "SQRT", "EXP", "SIN", "COS", "TAN", "ASIN", "ACOS", "ATAN", "ATAN2", "SINH", "COSH", "TANH", "ASINH",
    "ACOSH", "ATANH", "RADIANS", "DEGREES", "LOG", "LOG10", "LOG2", "LOGB", "LOG1P",
})
_STRING_INTEGER = frozenset({
    "CHAR_LENGTH", "BIT_LENGTH", "OCTET_LENGTH", "STRPOS", "COUNT_SUBSTRING", "REGEXP_COUNT", "REGEXP_STRPOS",
    "TO_INTEGER",
})
_STRING_BOOLEAN = frozenset({
    "CONTAINS", "STARTS_WITH", "ENDS_WITH", "LIKE", "REGEXP_MATCH", "REGEXP_CONTAINS", "REGEX_CONTAINS",
})
_STRING_LIST = frozenset({"SPLIT", "REGEXP_MATCH_ALL", "REGEXP_SPLIT", "TO_TIME", "JSON_DECODE", "EXTRACT_GROUPS"})
_COMPARISON_PASSTHROUGH = _PROMOTING  # comparison-enum members that are not predicates

_PRESERVING_AGGREGATES = frozenset({"SUM", "SUM0", "MIN", "MAX", "MODE", "ANY_VALUE"})
_FLOAT_AGGREGATES = frozenset({"STD_DEV", "VARIANCE", "MEDIAN", "QUANTILE", "CORR"})


def _promote(kinds: list[str]) -> str | None:
    if not kinds or not set(kinds) <= (NUMERIC | {"boolean"}):
        return None
    if "float" in kinds:
        return "float"
    if "decimal" in kinds:
        return "decimal"
    return "integer"


def aggregate_kind(name: str, argument: str | None) -> str | None:
    """Result kind of an aggregate over an operand of kind ``argument``."""
    if name in {"COUNT", "COUNT_RECORDS"}:
        return "integer"
    if name in {"BOOL_AND", "BOOL_OR"}:
        return "boolean"
    if name == "STRING_AGG":
        return "text"
    if argument not in NUMERIC | {"boolean"}:
        return None
    if name in _FLOAT_AGGREGATES:
        return "float"
    if name == "AVG":
        return "decimal" if argument == "decimal" else "float"
    if name in _PRESERVING_AGGREGATES:
        return "integer" if argument == "boolean" and name in {"SUM", "SUM0"} else argument
    return None


def function_kind(function_key: Any, kinds: list[str]) -> str | None:
    """Result kind of a scalar function over operand kinds (nulls already dropped), or ``None``."""
    family = type(function_key).__name__
    name = function_key.name
    if "COMPARISON" in family or "BOOLEAN" in family:
        if name in _COMPARISON_PASSTHROUGH:
            return _promote(kinds)
        if name == "COALESCE":
            return None
        return "boolean" if not name.startswith("PARSE") else None
    if "STRING" in family:
        if name in _STRING_INTEGER:
            return "integer"
        if name in _STRING_BOOLEAN:
            return "boolean"
        if name in _STRING_LIST or any(kind != "text" for kind in kinds):
            return None
        return "text"
    if "ROUNDING" in family or name in _PROMOTING:
        return _promote(kinds)
    if name in _INTEGER_ONLY:
        return "integer" if set(kinds) <= {"integer", "boolean"} and kinds else None
    if name in _FLOAT_MATH:
        return "float" if kinds and set(kinds) <= NUMERIC | {"boolean"} else None
    if name == "DIVIDE":
        base = _promote(kinds)
        if base is None:
            return None
        return "float" if base == "integer" else base
    if name == "POWER":
        base = _promote(kinds)
        return None if base == "decimal" else base
    return None
