"""Public entry point functions for creating expressions.

This module contains all standalone factory functions that create expressions:
- col(name): Create a column reference
- lit(value): Create a literal value
- coalesce(*exprs): Return first non-null value
- greatest(*exprs): Return maximum value
- least(*exprs): Return minimum value
- when(condition): Start a conditional expression

These are the primary entry points for the expression API.
The api/ layer re-exports these for user convenience.
"""

from __future__ import annotations
from builtins import len as _builtin_len
from typing import Any, Optional, Union, TYPE_CHECKING

from ..expression_nodes import (
    FieldReferenceNode,
    LiteralNode,
    ScalarFunctionNode,
)
from ..expression_system.function_keys.enums import (
    FKEY_SUBSTRAIT_SCALAR_COMPARISON,
    FKEY_SUBSTRAIT_SCALAR_BOOLEAN,
    FKEY_MOUNTAINASH_SCALAR_ARITHMETIC,
    FKEY_MOUNTAINASH_SCALAR_LIST,
)
from .api_builders.api_builder_base import refuse_bare_str
from .api_builders.substrait.api_bldr_conditional import SubstraitWhenAPIBuilder

if TYPE_CHECKING:
    from .api_base import BaseExpressionAPI
    from ..expression_nodes import ExpressionNode


# ============================================================================
# Core Entry Points (Substrait-aligned)
# ============================================================================

def col(name: str) -> BaseExpressionAPI:
    """
    Create a column reference expression.

    This is the primary entry point for building expressions.
    Creates an ExpressionBuilder wrapping a FieldReferenceNode.

    Args:
        name: Column name

    Returns:
        BooleanExpressionAPI for chaining operations

    Example:
        >>> expr = col("age").gt(30)
        >>> expr = col("name").eq("Alice")
        >>> expr = col("price").add(col("tax"))
    """
    from ..expression_api import BooleanExpressionAPI

    node = FieldReferenceNode(field=name)
    return BooleanExpressionAPI(node)


def element() -> BaseExpressionAPI:
    """Create an expression referring to each item inside a native list body.

    Use inside ``ma.col("xs").list.agg(...)`` or
    ``ma.col("xs").list.filter(...)``; this is not a named-column reference.
    """
    from ..expression_api import BooleanExpressionAPI

    return BooleanExpressionAPI(ScalarFunctionNode(
        function_key=FKEY_MOUNTAINASH_SCALAR_LIST.ELEMENT,
        arguments=[],
    ))


def lit(value: Any, *, dtype: Any = None) -> BaseExpressionAPI:
    """
    Create a literal value expression.

    Wraps a constant value (int, float, str, bool, etc.) in an
    ExpressionBuilder for use in expressions.

    Args:
        value: Literal value (int, float, str, bool, None, etc.)
        dtype: Optional canonical dtype, portable parameterized descriptor, or
            UNKNOWN for ordinary inference. Aliases/Python types remain accepted.
            Native backend dtype objects are not accepted.

    Returns:
        BooleanExpressionAPI for chaining operations

    Example:
        >>> expr = lit(42)
        >>> expr = lit("hello")
        >>> expr = lit(Decimal("0.004"), dtype=DecimalDtype(precision=10, scale=3))
        >>> expr = col("age").gt(lit(30))
        >>> expr = col("name").eq(lit(None))  # NULL check
    """
    from mountainash.core.dtypes import DecimalDtype, SchemaTypeStatus, parse_dtype
    from mountainash.core.dtypes.canonical import PARAMETERIZED_DTYPES

    from ..expression_api import BooleanExpressionAPI

    resolved = (
        dtype if dtype is None or dtype is SchemaTypeStatus.UNKNOWN
        or isinstance(dtype, (*PARAMETERIZED_DTYPES, DecimalDtype))
        else parse_dtype(dtype)
    )
    node = LiteralNode(value=value, dtype=resolved)
    return BooleanExpressionAPI(node)


def duration(
    *,
    weeks: int = 0,
    days: int = 0,
    hours: int = 0,
    minutes: int = 0,
    seconds: int = 0,
    milliseconds: int = 0,
    microseconds: int = 0,
) -> BaseExpressionAPI:
    """Create a duration literal expression.

    All parameters are keyword-only and literal-only (int, not Expr).

    Args:
        weeks: Number of weeks.
        days: Number of days.
        hours: Number of hours.
        minutes: Number of minutes.
        seconds: Number of seconds.
        milliseconds: Number of milliseconds.
        microseconds: Number of microseconds.

    Returns:
        Expression wrapping a timedelta literal.
    """
    from datetime import timedelta

    td = timedelta(
        weeks=weeks,
        days=days,
        hours=hours,
        minutes=minutes,
        seconds=seconds,
        milliseconds=milliseconds,
        microseconds=microseconds,
    )
    return lit(td)


# ============================================================================
# Horizontal Entry Points (Substrait-aligned)
# ============================================================================

def _to_substrait_node(val: Any) -> ExpressionNode:
    """Helper to convert a value to a ExpressionNode."""
    from ..expression_nodes import ExpressionNode, LiteralNode

    if hasattr(val, '_node'):
        node = val._node
        if isinstance(node, ExpressionNode):
            return node
        # Legacy node - wrap the API result
        return val._node

    # Raw value - wrap in LiteralNode
    return LiteralNode(value=val)


@refuse_bare_str("exprs")
def coalesce(*exprs: Union[BaseExpressionAPI, ExpressionNode, Any]) -> BaseExpressionAPI:
    """
    Return the first non-null value from multiple expressions.

    A bare string is refused (BareStringArgumentError): use col("A") for a column or lit("A") for a string value.

    Args:
        *exprs: Two or more expressions or values

    Returns:
        BooleanExpressionAPI with coalesce expression

    Raises:
        ValueError: If fewer than 2 arguments provided

    Example:
        >>> expr = coalesce(col("phone_mobile"), col("phone_home"), col("phone_work"))
        >>> expr = coalesce(col("nickname"), col("name"), lit("Anonymous"))
    """
    if _builtin_len(exprs) < 2:
        raise ValueError("coalesce requires at least 2 arguments")

    from ..expression_api import BooleanExpressionAPI

    operands = [_to_substrait_node(e) for e in exprs]
    node = ScalarFunctionNode(
        function_key=FKEY_SUBSTRAIT_SCALAR_COMPARISON.COALESCE,
        arguments=operands,
    )
    return BooleanExpressionAPI(node)


@refuse_bare_str("exprs")
def greatest(*exprs: Union[BaseExpressionAPI, ExpressionNode, Any]) -> BaseExpressionAPI:
    """
    Return the maximum value across multiple expressions (element-wise).

    Args:
        *exprs: Two or more expressions or values

    Returns:
        BooleanExpressionAPI with greatest expression

    Raises:
        ValueError: If fewer than 2 arguments provided

    Example:
        >>> expr = greatest(col("a"), col("b"), col("c"))
        >>> expr = greatest(col("price"), lit(0))  # Ensure non-negative
    """
    if _builtin_len(exprs) < 2:
        raise ValueError("greatest requires at least 2 arguments")

    from ..expression_api import BooleanExpressionAPI

    operands = [_to_substrait_node(e) for e in exprs]
    node = ScalarFunctionNode(
        function_key=FKEY_SUBSTRAIT_SCALAR_COMPARISON.GREATEST,
        arguments=operands,
    )
    return BooleanExpressionAPI(node)


@refuse_bare_str("exprs")
def least(*exprs: Union[BaseExpressionAPI, ExpressionNode, Any]) -> BaseExpressionAPI:
    """
    Return the minimum value across multiple expressions (element-wise).

    Args:
        *exprs: Two or more expressions or values

    Returns:
        BooleanExpressionAPI with least expression

    Raises:
        ValueError: If fewer than 2 arguments provided

    Example:
        >>> expr = least(col("a"), col("b"), col("c"))
        >>> expr = least(col("price"), lit(100))  # Cap at 100
    """
    if _builtin_len(exprs) < 2:
        raise ValueError("least requires at least 2 arguments")

    from ..expression_api import BooleanExpressionAPI

    operands = [_to_substrait_node(e) for e in exprs]
    node = ScalarFunctionNode(
        function_key=FKEY_SUBSTRAIT_SCALAR_COMPARISON.LEAST,
        arguments=operands,
    )
    return BooleanExpressionAPI(node)


# ============================================================================
# Polars-compatible horizontal aliases
# ============================================================================

@refuse_bare_str("exprs")
def min_horizontal(*exprs: Union[BaseExpressionAPI, ExpressionNode, Any]) -> BaseExpressionAPI:
    """Return the minimum value across expressions (element-wise). Polars-compatible alias for least()."""
    return least(*exprs)


@refuse_bare_str("exprs")
def max_horizontal(*exprs: Union[BaseExpressionAPI, ExpressionNode, Any]) -> BaseExpressionAPI:
    """Return the maximum value across expressions (element-wise). Polars-compatible alias for greatest()."""
    return greatest(*exprs)


@refuse_bare_str("exprs")
def all_horizontal(*exprs: Union[BaseExpressionAPI, ExpressionNode, Any]) -> BaseExpressionAPI:
    """True where all expressions are true (element-wise). Polars-compatible horizontal AND."""
    if _builtin_len(exprs) < 2:
        raise ValueError("all_horizontal requires at least 2 arguments")
    from ..expression_api import BooleanExpressionAPI

    operands = [_to_substrait_node(e) for e in exprs]
    node = ScalarFunctionNode(
        function_key=FKEY_SUBSTRAIT_SCALAR_BOOLEAN.AND,
        arguments=operands,
    )
    return BooleanExpressionAPI(node)


@refuse_bare_str("exprs")
def any_horizontal(*exprs: Union[BaseExpressionAPI, ExpressionNode, Any]) -> BaseExpressionAPI:
    """True where any expression is true (element-wise). Polars-compatible horizontal OR."""
    if _builtin_len(exprs) < 2:
        raise ValueError("any_horizontal requires at least 2 arguments")
    from ..expression_api import BooleanExpressionAPI

    operands = [_to_substrait_node(e) for e in exprs]
    node = ScalarFunctionNode(
        function_key=FKEY_SUBSTRAIT_SCALAR_BOOLEAN.OR,
        arguments=operands,
    )
    return BooleanExpressionAPI(node)


def len() -> BaseExpressionAPI:
    """Count all rows including nulls. Polars-compatible alias for count_records()."""
    return count_records()


@refuse_bare_str("exprs")
def sum_horizontal(
    *exprs: Union[BaseExpressionAPI, ExpressionNode, Any],
    ignore_nulls: bool = True,
) -> BaseExpressionAPI:
    """Row-wise sum across expressions. Polars-compatible ``sum_horizontal``.

    Args:
        *exprs: Two or more expressions or values (arguments).
        ignore_nulls: Option (literal bool). ``True`` (default) skips nulls, so a row of
            only nulls sums to 0; ``False`` makes any null operand null the row.

    Returns:
        BooleanExpressionAPI (the full builder: supports ``.alias()`` and namespaces).

    Raises:
        ValueError: If fewer than 2 arguments are provided.
        TypeError: If ``ignore_nulls`` is not a ``bool``.
    """
    if _builtin_len(exprs) < 2:
        raise ValueError("sum_horizontal requires at least 2 arguments")
    if not isinstance(ignore_nulls, bool):
        raise TypeError(
            f"sum_horizontal(ignore_nulls=...) requires a literal bool, got {type(ignore_nulls).__name__}. "
            "Options must be raw Python values (see principle: arguments-vs-options.md)."
        )

    from ..expression_api import BooleanExpressionAPI

    operands = [_to_substrait_node(e) for e in exprs]
    node = ScalarFunctionNode(
        function_key=FKEY_MOUNTAINASH_SCALAR_ARITHMETIC.SUM_HORIZONTAL,
        arguments=operands,
        options={"ignore_nulls": ignore_nulls},
    )
    return BooleanExpressionAPI(node)


# ============================================================================
# Conditional Entry Points
# ============================================================================

@refuse_bare_str("condition")
def when(condition: Union[BaseExpressionAPI, ExpressionNode, Any]) -> SubstraitWhenAPIBuilder:
    """
    Start a conditional when-then-otherwise expression.

    A bare string is refused (BareStringArgumentError): use col("A") for a column or lit("A") for a string value.

    Args:
        condition: Boolean condition to evaluate

    Returns:
        WhenBuilder to continue chain with then()

    Example:
        >>> expr = when(col("age") > 65).then(lit("senior")).otherwise(lit("non-senior"))
        >>> expr = when(col("score") >= 90).then(lit("A")).otherwise(lit("B"))
    """
    from ..expression_api import BooleanExpressionAPI

    condition_node = _to_substrait_node(condition)
    return SubstraitWhenAPIBuilder(
        condition=condition_node,
        prior_conditions=[],
        expression_api_class=BooleanExpressionAPI,
    )


# ============================================================================
# Native Expression Entry Points
# ============================================================================

def native(expr: Any) -> BaseExpressionAPI:
    """
    Wrap a backend-native expression in the abstract expression API.

    This is an "escape hatch" that allows mixing backend-specific expressions
    with mountainash expressions. The native expression is passed through
    unchanged during compilation.

    IMPORTANT: The native expression must match the backend of the DataFrame
    it will be used with. A Polars expression cannot be used with an Ibis table.

    Args:
        expr: A backend-native expression (pl.Expr, nw.Expr, ibis.Expr, etc.)

    Returns:
        BooleanExpressionAPI wrapping the native expression

    Example:
        >>> import polars as pl
        >>> import mountainash.expressions as ma
        >>>
        >>> # Use a native Polars expression
        >>> native_filter = pl.col("status").is_in(["active", "pending"])
        >>> ma_expr = ma.native(native_filter)
        >>>
        >>> # Combine with mountainash expressions
        >>> combined = ma_expr.and_(ma.col("age").gt(18))
        >>>
        >>> # Use in filter
        >>> result = df.filter(combined.compile(df))
    """
    from ..expression_api import BooleanExpressionAPI

    # Native expressions are stored as LiteralNode with a special dtype hint
    # The unified visitor will recognize this and pass it through
    node = LiteralNode(value=expr, is_native=True)
    return BooleanExpressionAPI(node)


# ============================================================================
# Ternary Entry Points (Substrait-aligned)
# ============================================================================

def t_col(name: str, unknown: set[Any] | None = None) -> BaseExpressionAPI:
    """
    Create a ternary-aware column reference with optional sentinel values.

    A null is always UNKNOWN in a ternary operation on this column. ``unknown``
    names further values that also mean UNKNOWN; it only adds to null, so
    ``None`` in the set is accepted but redundant. To make a null a definite
    FALSE, ``fill_null`` the column first.

    Args:
        name: Column name
        unknown: Extra values to treat as UNKNOWN (null is always UNKNOWN)

    Returns:
        BooleanExpressionAPI for chaining ternary operations

    Example:
        >>> # Default: NULL is UNKNOWN
        >>> expr = t_col("score").t_gt(50)

        >>> # -99999 means "not evaluated"; null is still UNKNOWN
        >>> expr = t_col("legacy_score", unknown={-99999}).t_gt(50)

        >>> # Multiple sentinels
        >>> expr = t_col("status", unknown={"NA", "<MISSING>"}).t_eq("active")
    """
    from ..expression_api import BooleanExpressionAPI

    # Use FieldReferenceNode with unknown_values for ternary column references
    node = FieldReferenceNode(
        field=name,
        unknown_values=unknown,
    )
    return BooleanExpressionAPI(node)


def count_records() -> BaseExpressionAPI:
    """Substrait count_records() — counts all rows including nulls.

    Produces a backend-agnostic aggregate expression suitable for use inside
    ``relation.group_by(...).agg(...)`` or as a measure in an aggregate plan.

    Returns:
        A BaseExpressionAPI wrapping a ScalarFunctionNode with COUNT_RECORDS.
    """
    from ..expression_system.function_keys.enums import (
        FKEY_SUBSTRAIT_SCALAR_AGGREGATE,
    )
    from ..expression_api import BooleanExpressionAPI

    node = ScalarFunctionNode(
        function_key=FKEY_SUBSTRAIT_SCALAR_AGGREGATE.COUNT_RECORDS,
        arguments=[],
        options={},
    )
    return BooleanExpressionAPI(node)


@refuse_bare_str("x", "y")
def corr(
    x: Union["BaseExpressionAPI", "ExpressionNode", Any],
    y: Union["BaseExpressionAPI", "ExpressionNode", Any],
    *,
    rounding: Optional[str] = None,
) -> "BaseExpressionAPI":
    """Pearson correlation between two expressions. Substrait ``corr(x, y)``.

    Args:
        x: First column expression.
        y: Second column expression.
        rounding: Optional Substrait rounding mode.

    Returns:
        BooleanExpressionAPI wrapping a ScalarFunctionNode with CORR.
    """
    from ..expression_system.function_keys.enums import (
        FKEY_SUBSTRAIT_SCALAR_AGGREGATE,
    )
    from ..expression_api import BooleanExpressionAPI

    operands = [_to_substrait_node(x), _to_substrait_node(y)]
    opts: dict = {}
    if rounding is not None:
        opts["rounding"] = rounding
    node = ScalarFunctionNode(
        function_key=FKEY_SUBSTRAIT_SCALAR_AGGREGATE.CORR,
        arguments=operands,
        options=opts,
    )
    return BooleanExpressionAPI(node)


@refuse_bare_str("x")
def median(
    precision: Union["BaseExpressionAPI", "ExpressionNode", Any],
    x: Union["BaseExpressionAPI", "ExpressionNode", Any],
    *,
    rounding: Optional[str] = None,
) -> "BaseExpressionAPI":
    """Median value. Substrait ``median(precision, x)``.

    Args:
        precision: Precision parameter (per Substrait spec).
        x: Column expression to take the median of.
        rounding: Optional Substrait rounding mode.
    """
    from ..expression_system.function_keys.enums import (
        FKEY_SUBSTRAIT_SCALAR_AGGREGATE,
    )
    from ..expression_api import BooleanExpressionAPI

    operands = [_to_substrait_node(precision), _to_substrait_node(x)]
    opts: dict = {}
    if rounding is not None:
        opts["rounding"] = rounding
    node = ScalarFunctionNode(
        function_key=FKEY_SUBSTRAIT_SCALAR_AGGREGATE.MEDIAN,
        arguments=operands,
        options=opts,
    )
    return BooleanExpressionAPI(node)


def quantile(
    boundaries: Union["BaseExpressionAPI", "ExpressionNode", Any],
    precision: Union["BaseExpressionAPI", "ExpressionNode", Any],
    n: Union["BaseExpressionAPI", "ExpressionNode", Any],
    distribution: Union["BaseExpressionAPI", "ExpressionNode", Any],
    *,
    rounding: Optional[str] = None,
) -> "BaseExpressionAPI":
    """Quantile aggregate. Substrait ``quantile(boundaries, precision, n, distribution)``.

    Args:
        boundaries: Quantile boundaries (e.g. 0.5 for median).
        precision: Precision parameter.
        n: Sample-size hint.
        distribution: Distribution mode (e.g. "linear").
        rounding: Optional Substrait rounding mode.
    """
    from ..expression_system.function_keys.enums import (
        FKEY_SUBSTRAIT_SCALAR_AGGREGATE,
    )
    from ..expression_api import BooleanExpressionAPI

    operands = [
        _to_substrait_node(boundaries),
        _to_substrait_node(precision),
        _to_substrait_node(n),
        _to_substrait_node(distribution),
    ]
    opts: dict = {}
    if rounding is not None:
        opts["rounding"] = rounding
    node = ScalarFunctionNode(
        function_key=FKEY_SUBSTRAIT_SCALAR_AGGREGATE.QUANTILE,
        arguments=operands,
        options=opts,
    )
    return BooleanExpressionAPI(node)


def always_true() -> "BaseExpressionAPI":
    """
    Create a constant TRUE (1) ternary expression.

    Returns:
        BooleanExpressionAPI with constant TRUE node

    Example:
        >>> expr = always_true()  # Returns 1 for all rows
    """
    from ..expression_api import BooleanExpressionAPI
    from ..expression_system.function_keys.enums import FKEY_MOUNTAINASH_SCALAR_TERNARY

    # Use ScalarFunctionNode so it flows through auto-booleanization
    node = ScalarFunctionNode(
        function_key=FKEY_MOUNTAINASH_SCALAR_TERNARY.ALWAYS_TRUE,
        arguments=[],
    )
    return BooleanExpressionAPI(node)


def always_false() -> BaseExpressionAPI:
    """
    Create a constant FALSE (-1) ternary expression.

    Returns:
        BooleanExpressionAPI with constant FALSE node

    Example:
        >>> expr = always_false()  # Returns -1 for all rows
    """
    from ..expression_api import BooleanExpressionAPI
    from ..expression_system.function_keys.enums import FKEY_MOUNTAINASH_SCALAR_TERNARY

    # Use ScalarFunctionNode so it flows through auto-booleanization
    node = ScalarFunctionNode(
        function_key=FKEY_MOUNTAINASH_SCALAR_TERNARY.ALWAYS_FALSE,
        arguments=[],
    )
    return BooleanExpressionAPI(node)


def always_unknown() -> BaseExpressionAPI:
    """
    Create a constant UNKNOWN (0) ternary expression.

    Returns:
        BooleanExpressionAPI with constant UNKNOWN node

    Example:
        >>> expr = always_unknown()  # Returns 0 for all rows
        >>> expr = when(condition).then(value).otherwise(always_unknown())
    """
    from ..expression_api import BooleanExpressionAPI
    from ..expression_system.function_keys.enums import FKEY_MOUNTAINASH_SCALAR_TERNARY

    # Use ScalarFunctionNode so it flows through auto-booleanization
    node = ScalarFunctionNode(
        function_key=FKEY_MOUNTAINASH_SCALAR_TERNARY.ALWAYS_UNKNOWN,
        arguments=[],
    )
    return BooleanExpressionAPI(node)


def today() -> "BaseExpressionAPI":
    """Return today's date as a literal expression.

    Example:
        >>> expr = today()  # Current date for all rows
    """
    from ..expression_api import BooleanExpressionAPI
    from ..expression_system.function_keys.enums import FKEY_MOUNTAINASH_SCALAR_DATETIME

    node = ScalarFunctionNode(
        function_key=FKEY_MOUNTAINASH_SCALAR_DATETIME.TODAY,
        arguments=[],
    )
    return BooleanExpressionAPI(node)


def now() -> "BaseExpressionAPI":
    """Return the current datetime as a literal expression.

    Example:
        >>> expr = now()  # Current timestamp for all rows
    """
    from ..expression_api import BooleanExpressionAPI
    from ..expression_system.function_keys.enums import FKEY_MOUNTAINASH_SCALAR_DATETIME

    node = ScalarFunctionNode(
        function_key=FKEY_MOUNTAINASH_SCALAR_DATETIME.NOW,
        arguments=[],
    )
    return BooleanExpressionAPI(node)


# ============================================================================
# Exports
# ============================================================================

__all__ = [
    # Core
    "col",
    "lit",
    "duration",
    # Horizontal
    "coalesce",
    "greatest",
    "least",
    # Polars-compatible horizontal aliases
    "min_horizontal",
    "max_horizontal",
    "all_horizontal",
    "any_horizontal",
    "len",
    "sum_horizontal",
    # Aggregate
    "count_records",
    "corr",
    "median",
    "quantile",
    # Conditional
    "when",
    # Native
    "native",
    # Ternary
    "t_col",
    "always_true",
    "always_false",
    "always_unknown",
    # Datetime entry points
    "today",
    "now",
    "element",
]
