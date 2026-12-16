"""Function definitions for all supported operations.

This module registers all function definitions with the FunctionRegistry.
Each function maps:
- Internal name (used in ScalarFunctionNode)
- Substrait extension URI and function name (for serialization)
- Backend method name (for compilation)
- Protocol class and method name (for type introspection)

Functions are organized by category for clarity.
"""
from __future__ import annotations
from functools import lru_cache

from .registry import ExpressionFunctionRegistry as FunctionRegistry, ExpressionFunctionDef
from .output_rules import LITERAL_SINGLE, PROPAGATE_FIRST, ProjectionRule

from mountainash.core.dtypes.metadata import FixedResultType, PreserveResultType

from ..function_keys.enums import (

    SubstraitExtension,
    MountainashExtension,

    FKEY_SUBSTRAIT_CONDITIONAL,
    FKEY_SUBSTRAIT_CAST,
    FKEY_SUBSTRAIT_SCALAR_ARITHMETIC,
    FKEY_SUBSTRAIT_SCALAR_COMPARISON,
    FKEY_SUBSTRAIT_SCALAR_BOOLEAN,
    FKEY_SUBSTRAIT_SCALAR_DATETIME,
    FKEY_SUBSTRAIT_SCALAR_AGGREGATE,
    FKEY_SUBSTRAIT_SCALAR_LOGARITHMIC,
    FKEY_SUBSTRAIT_SCALAR_ROUNDING,
    FKEY_SUBSTRAIT_SCALAR_SET,
    FKEY_SUBSTRAIT_SCALAR_STRING,
    SUBSTRAIT_ARITHMETIC_WINDOW,
    FKEY_MOUNTAINASH_WINDOW,

    # Mountainash extension enums
    FKEY_MOUNTAINASH_SCALAR_AGGREGATE,
    FKEY_MOUNTAINASH_NAME,
    FKEY_MOUNTAINASH_NULL,
    FKEY_MOUNTAINASH_SCALAR_ARITHMETIC,
    FKEY_MOUNTAINASH_SCALAR_BOOLEAN,
    FKEY_MOUNTAINASH_SCALAR_VALUE,
    FKEY_MOUNTAINASH_SCALAR_COMPARISON,
    FKEY_MOUNTAINASH_SCALAR_STRING,
    FKEY_MOUNTAINASH_SCALAR_DATETIME,
    FKEY_MOUNTAINASH_SCALAR_SET,
    FKEY_MOUNTAINASH_SCALAR_STRUCT,
    FKEY_MOUNTAINASH_SCALAR_LIST,
    FKEY_MOUNTAINASH_SCALAR_CATEGORICAL,
    FKEY_MOUNTAINASH_SCALAR_GEOSPATIAL,
    FKEY_MOUNTAINASH_SCALAR_TERNARY,
)

# Import protocols for type introspection
from mountainash.expressions.core.expression_protocols.expression_systems.substrait import (

    SubstraitCastExpressionSystemProtocol,
    SubstraitConditionalExpressionSystemProtocol,
    SubstraitAggregateGenericExpressionSystemProtocol,
    SubstraitAggregateArithmeticExpressionSystemProtocol,   # NEW
    SubstraitAggregateBooleanExpressionSystemProtocol,
    SubstraitScalarArithmeticExpressionSystemProtocol,
    SubstraitScalarBooleanExpressionSystemProtocol,
    SubstraitScalarComparisonExpressionSystemProtocol,
    SubstraitScalarDatetimeExpressionSystemProtocol,
    SubstraitScalarLogarithmicExpressionSystemProtocol,
    SubstraitScalarRoundingExpressionSystemProtocol,
    SubstraitScalarSetExpressionSystemProtocol,
    SubstraitScalarStringExpressionSystemProtocol,
    SubstraitWindowArithmeticExpressionSystemProtocol,
)


# Import Mountainash extension protocols
from mountainash.expressions.core.expression_protocols.expression_systems.extensions_mountainash import (

    MountainashExtensionAggregateExpressionSystemProtocol,
    MountainAshNameExpressionSystemProtocol,
    MountainAshNullExpressionSystemProtocol,
    MountainAshScalarArithmeticExpressionSystemProtocol,
    MountainAshScalarBooleanExpressionSystemProtocol,
    MountainAshScalarComparisonExpressionSystemProtocol,
    MountainAshScalarStringExpressionSystemProtocol,
    MountainAshScalarDatetimeExpressionSystemProtocol,
    MountainAshScalarSetExpressionSystemProtocol,
    MountainAshScalarStructExpressionSystemProtocol,
    MountainAshScalarListExpressionSystemProtocol,
    MountainAshScalarCategoricalExpressionSystemProtocol,
    MountainAshScalarGeospatialExpressionSystemProtocol,
    MountainashWindowExpressionSystemProtocol,
    MountainAshScalarTernaryExpressionSystemProtocol,
    MountainAshScalarValueExpressionSystemProtocol,
)


@lru_cache(maxsize=1)
def _builtin_function_definitions() -> tuple[ExpressionFunctionDef, ...]:
    """Build the explicit audited builtin definition groups once."""

    # ========================================
    # Core Functions
    # ========================================
    # Note: col and lit are handled specially by FieldReferenceNode and LiteralNode,
    # not ScalarFunctionNode. They don't need registry entries.

    # ========================================
    # Comparison Functions (Substrait standard)
    # ========================================

    SCALAR_COMPARISON_FUNCTIONS = [
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_COMPARISON.EQUAL, # Needs to become an auto() enum
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_COMPARISON,
            substrait_name="equal",
            protocol_method=SubstraitScalarComparisonExpressionSystemProtocol.equal, #can be ued to derive the backend method
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_COMPARISON.NOT_EQUAL,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_COMPARISON,
            substrait_name="not_equal",
            protocol_method=SubstraitScalarComparisonExpressionSystemProtocol.not_equal,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_COMPARISON.GT,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_COMPARISON,
            substrait_name="gt",
            protocol_method=SubstraitScalarComparisonExpressionSystemProtocol.gt,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_COMPARISON.LT,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_COMPARISON,
            substrait_name="lt",
            protocol_method=SubstraitScalarComparisonExpressionSystemProtocol.lt,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_COMPARISON.GTE,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_COMPARISON,
            substrait_name="gte",
            protocol_method=SubstraitScalarComparisonExpressionSystemProtocol.gte,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_COMPARISON.LTE,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_COMPARISON,
            substrait_name="lte",
            protocol_method=SubstraitScalarComparisonExpressionSystemProtocol.lte,
        ),

        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_COMPARISON.COALESCE,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_COMPARISON,
            substrait_name="coalesce",
            protocol_method=SubstraitScalarComparisonExpressionSystemProtocol.coalesce,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_COMPARISON.GREATEST,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_COMPARISON,
            substrait_name="greatest",
            protocol_method=SubstraitScalarComparisonExpressionSystemProtocol.greatest,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_COMPARISON.LEAST,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_COMPARISON,
            substrait_name="least",
            protocol_method=SubstraitScalarComparisonExpressionSystemProtocol.least,
            # protocol_method_function_key="least",
        ),

        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_COMPARISON.IS_NULL,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_COMPARISON,
            substrait_name="is_null",
            protocol_method=SubstraitScalarComparisonExpressionSystemProtocol.is_null,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_COMPARISON.IS_NOT_NULL,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_COMPARISON,
            substrait_name="is_not_null",
            protocol_method=SubstraitScalarComparisonExpressionSystemProtocol.is_not_null,
        ),

        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_COMPARISON.IS_TRUE,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_COMPARISON,
            substrait_name="is_true",
            protocol_method=SubstraitScalarComparisonExpressionSystemProtocol.is_true,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_COMPARISON.IS_NOT_TRUE,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_COMPARISON,
            substrait_name="is_not_true",
            protocol_method=SubstraitScalarComparisonExpressionSystemProtocol.is_not_true,
        ),

        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_COMPARISON.IS_FALSE,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_COMPARISON,
            substrait_name="is_false",
            protocol_method=SubstraitScalarComparisonExpressionSystemProtocol.is_false,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_COMPARISON.IS_NOT_FALSE,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_COMPARISON,
            substrait_name="is_not_false",
            protocol_method=SubstraitScalarComparisonExpressionSystemProtocol.is_not_false,
        ),

        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_COMPARISON.IS_FINITE,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_COMPARISON,
            substrait_name="is_finite",
            protocol_method=SubstraitScalarComparisonExpressionSystemProtocol.is_finite,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_COMPARISON.IS_INFINITE,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_COMPARISON,
            substrait_name="is_infinite",
            protocol_method=SubstraitScalarComparisonExpressionSystemProtocol.is_infinite,
        ),

        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_COMPARISON.IS_NAN,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_COMPARISON,
            substrait_name="is_nan",
            protocol_method=SubstraitScalarComparisonExpressionSystemProtocol.is_nan,
        ),


        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_COMPARISON.BETWEEN,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_COMPARISON,
            substrait_name="between",
            options=("closed",),
            protocol_method=SubstraitScalarComparisonExpressionSystemProtocol.between,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_COMPARISON.NULL_IF,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_COMPARISON,
            substrait_name="nullif",
            protocol_method=SubstraitScalarComparisonExpressionSystemProtocol.nullif,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_COMPARISON.LEAST_SKIP_NULL,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_COMPARISON,
            substrait_name="least_skip_null",
            protocol_method=SubstraitScalarComparisonExpressionSystemProtocol.least_skip_null,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_COMPARISON.GREATEST_SKIP_NULL,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_COMPARISON,
            substrait_name="greatest_skip_null",
            protocol_method=SubstraitScalarComparisonExpressionSystemProtocol.greatest_skip_null,
        ),
        # Mountainash extension
        # ExpressionFunctionDef(
        #     function_key="is_close",
        #     substrait_uri=SubstraitExtension.MOUNTAINASH,
        #     substrait_name="is_close",
        #     is_extension=True,
        #     options=("precision",),
        #     protocol_method=SubstraitScalarComparisonExpressionSystemProtocol.is_close,
        #     # protocol_method_function_key="is_close",
        # ),
    ]

    # ========================================
    # Boolean Functions (Substrait standard)
    # ========================================

    SCALAR_BOOLEAN_FUNCTIONS = [
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_BOOLEAN.AND,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_BOOLEAN,
            substrait_name="and",
            protocol_method=SubstraitScalarBooleanExpressionSystemProtocol.and_,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_BOOLEAN.OR,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_BOOLEAN,
            substrait_name="or",
            protocol_method=SubstraitScalarBooleanExpressionSystemProtocol.or_,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_BOOLEAN.NOT,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_BOOLEAN,
            substrait_name="not",
            protocol_method=SubstraitScalarBooleanExpressionSystemProtocol.not_,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_BOOLEAN.XOR,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_BOOLEAN,
            substrait_name="xor",
            protocol_method=SubstraitScalarBooleanExpressionSystemProtocol.xor,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_BOOLEAN.AND_NOT,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_BOOLEAN,
            substrait_name="and_not",
            protocol_method=SubstraitScalarBooleanExpressionSystemProtocol.and_not,
        ),
        # Boolean checks
        # Mountainash extensions
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_BOOLEAN.XOR_PARITY,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.COMPARISON,
            substrait_name="xor_parity",
            is_extension=True,
            protocol_method=MountainAshScalarBooleanExpressionSystemProtocol.xor_parity,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_BOOLEAN.PARSE_TOKENS,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.BOOLEAN,
            substrait_name="parse_boolean",
            is_extension=True,
            options=("true_values", "false_values", "failure_behavior"),
            protocol_method=MountainAshScalarBooleanExpressionSystemProtocol.parse_boolean,
            result_type=FixedResultType("boolean", True),
        ),
    ]

    # ========================================
    # Arithmetic Functions (Substrait standard)
    # ========================================

    SCALAR_ARITHMETIC_FUNCTIONS = [
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.ADD,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_ARITHMETIC,
            substrait_name="add",
            protocol_method=SubstraitScalarArithmeticExpressionSystemProtocol.add,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.SUBTRACT,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_ARITHMETIC,
            substrait_name="subtract",
            protocol_method=SubstraitScalarArithmeticExpressionSystemProtocol.subtract,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.MULTIPLY,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_ARITHMETIC,
            substrait_name="multiply",
            protocol_method=SubstraitScalarArithmeticExpressionSystemProtocol.multiply,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.DIVIDE,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_ARITHMETIC,
            substrait_name="divide",
            protocol_method=SubstraitScalarArithmeticExpressionSystemProtocol.divide,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.MODULO,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_ARITHMETIC,
            substrait_name="modulus",
            protocol_method=SubstraitScalarArithmeticExpressionSystemProtocol.modulus,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.POWER,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_ARITHMETIC,
            substrait_name="power",
            protocol_method=SubstraitScalarArithmeticExpressionSystemProtocol.power,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.NEGATE,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_ARITHMETIC,
            substrait_name="negate",
            protocol_method=SubstraitScalarArithmeticExpressionSystemProtocol.negate,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.ABS,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_ARITHMETIC,
            substrait_name="abs",
            protocol_method=SubstraitScalarArithmeticExpressionSystemProtocol.abs,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.SIGN,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_ARITHMETIC,
            substrait_name="sign",
            protocol_method=SubstraitScalarArithmeticExpressionSystemProtocol.sign,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.SQRT,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_ARITHMETIC,
            substrait_name="sqrt",
            protocol_method=SubstraitScalarArithmeticExpressionSystemProtocol.sqrt,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.EXP,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_ARITHMETIC,
            substrait_name="exp",
            protocol_method=SubstraitScalarArithmeticExpressionSystemProtocol.exp,
        ),
        # Trigonometric
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.SIN,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_ARITHMETIC,
            substrait_name="sin",
            protocol_method=SubstraitScalarArithmeticExpressionSystemProtocol.sin,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.COS,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_ARITHMETIC,
            substrait_name="cos",
            protocol_method=SubstraitScalarArithmeticExpressionSystemProtocol.cos,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.TAN,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_ARITHMETIC,
            substrait_name="tan",
            protocol_method=SubstraitScalarArithmeticExpressionSystemProtocol.tan,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.ASIN,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_ARITHMETIC,
            substrait_name="asin",
            protocol_method=SubstraitScalarArithmeticExpressionSystemProtocol.asin,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.ACOS,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_ARITHMETIC,
            substrait_name="acos",
            protocol_method=SubstraitScalarArithmeticExpressionSystemProtocol.acos,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.ATAN,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_ARITHMETIC,
            substrait_name="atan",
            protocol_method=SubstraitScalarArithmeticExpressionSystemProtocol.atan,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.ATAN2,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_ARITHMETIC,
            substrait_name="atan2",
            protocol_method=SubstraitScalarArithmeticExpressionSystemProtocol.atan2,
        ),
        # Hyperbolic
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.SINH,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_ARITHMETIC,
            substrait_name="sinh",
            protocol_method=SubstraitScalarArithmeticExpressionSystemProtocol.sinh,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.COSH,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_ARITHMETIC,
            substrait_name="cosh",
            protocol_method=SubstraitScalarArithmeticExpressionSystemProtocol.cosh,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.TANH,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_ARITHMETIC,
            substrait_name="tanh",
            protocol_method=SubstraitScalarArithmeticExpressionSystemProtocol.tanh,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.ASINH,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_ARITHMETIC,
            substrait_name="asinh",
            protocol_method=SubstraitScalarArithmeticExpressionSystemProtocol.asinh,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.ACOSH,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_ARITHMETIC,
            substrait_name="acosh",
            protocol_method=SubstraitScalarArithmeticExpressionSystemProtocol.acosh,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.ATANH,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_ARITHMETIC,
            substrait_name="atanh",
            protocol_method=SubstraitScalarArithmeticExpressionSystemProtocol.atanh,
        ),
        # Angular conversion
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.RADIANS,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_ARITHMETIC,
            substrait_name="radians",
            protocol_method=SubstraitScalarArithmeticExpressionSystemProtocol.radians,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.DEGREES,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_ARITHMETIC,
            substrait_name="degrees",
            protocol_method=SubstraitScalarArithmeticExpressionSystemProtocol.degrees,
        ),
        # Bitwise
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.BITWISE_NOT,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_ARITHMETIC,
            substrait_name="bitwise_not",
            protocol_method=SubstraitScalarArithmeticExpressionSystemProtocol.bitwise_not,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.BITWISE_AND,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_ARITHMETIC,
            substrait_name="bitwise_and",
            protocol_method=SubstraitScalarArithmeticExpressionSystemProtocol.bitwise_and,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.BITWISE_OR,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_ARITHMETIC,
            substrait_name="bitwise_or",
            protocol_method=SubstraitScalarArithmeticExpressionSystemProtocol.bitwise_or,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.BITWISE_XOR,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_ARITHMETIC,
            substrait_name="bitwise_xor",
            protocol_method=SubstraitScalarArithmeticExpressionSystemProtocol.bitwise_xor,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.SHIFT_LEFT,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_ARITHMETIC,
            substrait_name="shift_left",
            protocol_method=SubstraitScalarArithmeticExpressionSystemProtocol.shift_left,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.SHIFT_RIGHT,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_ARITHMETIC,
            substrait_name="shift_right",
            protocol_method=SubstraitScalarArithmeticExpressionSystemProtocol.shift_right,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_ARITHMETIC.SHIFT_RIGHT_UNSIGNED,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_ARITHMETIC,
            substrait_name="shift_right_unsigned",
            protocol_method=SubstraitScalarArithmeticExpressionSystemProtocol.shift_right_unsigned,
        ),
    ]

    # ========================================
    # String Functions (Substrait standard)
    # ========================================

    SCALAR_STRING_FUNCTIONS = [
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_STRING.UPPER,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_STRING,
            substrait_name="upper",
            protocol_method=SubstraitScalarStringExpressionSystemProtocol.upper,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_STRING.LOWER,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_STRING,
            substrait_name="lower",
            protocol_method=SubstraitScalarStringExpressionSystemProtocol.lower,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_STRING.CONCAT,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_STRING,
            substrait_name="concat",
            options=("null_handling",),
            protocol_method=SubstraitScalarStringExpressionSystemProtocol.concat,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_STRING.SUBSTRING,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_STRING,
            substrait_name="substring",
            options=("start", "length"),
            protocol_method=SubstraitScalarStringExpressionSystemProtocol.substring,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_STRING.TRIM,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_STRING,
            substrait_name="trim",
            protocol_method=SubstraitScalarStringExpressionSystemProtocol.trim,
            result_type=PreserveResultType("input", require_kind="text"),
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_STRING.LTRIM,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_STRING,
            substrait_name="ltrim",
            protocol_method=SubstraitScalarStringExpressionSystemProtocol.ltrim,
            result_type=PreserveResultType("input", require_kind="text"),
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_STRING.RTRIM,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_STRING,
            substrait_name="rtrim",
            protocol_method=SubstraitScalarStringExpressionSystemProtocol.rtrim,
            result_type=PreserveResultType("input", require_kind="text"),
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_STRING.CHAR_LENGTH,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_STRING,
            substrait_name="char_length",
            protocol_method=SubstraitScalarStringExpressionSystemProtocol.char_length,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_STRING.REPLACE,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_STRING,
            substrait_name="replace",
            protocol_method=SubstraitScalarStringExpressionSystemProtocol.replace,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_STRING.SPLIT,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_STRING,
            substrait_name="string_split",
            protocol_method=SubstraitScalarStringExpressionSystemProtocol.string_split,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_STRING.CONTAINS,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_STRING,
            substrait_name="contains",
            protocol_method=SubstraitScalarStringExpressionSystemProtocol.contains,
            options=("case_sensitivity",),
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_STRING.STARTS_WITH,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_STRING,
            substrait_name="starts_with",
            protocol_method=SubstraitScalarStringExpressionSystemProtocol.starts_with,
            options=("case_sensitivity",),
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_STRING.ENDS_WITH,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_STRING,
            substrait_name="ends_with",
            protocol_method=SubstraitScalarStringExpressionSystemProtocol.ends_with,
            options=("case_sensitivity",),
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_STRING.LIKE,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_STRING,
            substrait_name="like",
            protocol_method=SubstraitScalarStringExpressionSystemProtocol.like,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_STRING.REGEXP_MATCH,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_STRING,
            substrait_name="regexp_match_substring",
            protocol_method=SubstraitScalarStringExpressionSystemProtocol.regexp_match_substring,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_STRING.REGEXP_SPLIT,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_STRING,
            substrait_name="regexp_string_split",
            protocol_method=SubstraitScalarStringExpressionSystemProtocol.regexp_string_split,
            options=("case_sensitivity", "multiline", "dotall"),
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_STRING.REGEXP_REPLACE,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_STRING,
            substrait_name="regexp_replace",
            protocol_method=SubstraitScalarStringExpressionSystemProtocol.regexp_replace,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_STRING.REGEXP_MATCH_ALL,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_STRING,
            substrait_name="regexp_match_substring_all",
            protocol_method=SubstraitScalarStringExpressionSystemProtocol.regexp_match_substring_all,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_STRING.REGEXP_COUNT,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_STRING,
            substrait_name="regexp_count_substring",
            protocol_method=SubstraitScalarStringExpressionSystemProtocol.regexp_count_substring,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_STRING.REGEXP_STRPOS,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_STRING,
            substrait_name="regexp_strpos",
            protocol_method=SubstraitScalarStringExpressionSystemProtocol.regexp_strpos,
        ),
        # Case conversion (aspirational)
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_STRING.SWAPCASE,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_STRING,
            substrait_name="swapcase",
            protocol_method=SubstraitScalarStringExpressionSystemProtocol.swapcase,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_STRING.CAPITALIZE,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_STRING,
            substrait_name="capitalize",
            protocol_method=SubstraitScalarStringExpressionSystemProtocol.capitalize,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_STRING.TITLE,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_STRING,
            substrait_name="title",
            protocol_method=SubstraitScalarStringExpressionSystemProtocol.title,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_STRING.INITCAP,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_STRING,
            substrait_name="initcap",
            protocol_method=SubstraitScalarStringExpressionSystemProtocol.initcap,
        ),
        # Padding
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_STRING.LPAD,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_STRING,
            substrait_name="lpad",
            protocol_method=SubstraitScalarStringExpressionSystemProtocol.lpad,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_STRING.RPAD,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_STRING,
            substrait_name="rpad",
            protocol_method=SubstraitScalarStringExpressionSystemProtocol.rpad,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_STRING.CENTER,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_STRING,
            substrait_name="center",
            protocol_method=SubstraitScalarStringExpressionSystemProtocol.center,
        ),
        # Extraction
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_STRING.LEFT,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_STRING,
            substrait_name="left",
            protocol_method=SubstraitScalarStringExpressionSystemProtocol.left,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_STRING.RIGHT,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_STRING,
            substrait_name="right",
            protocol_method=SubstraitScalarStringExpressionSystemProtocol.right,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_STRING.REPLACE_SLICE,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_STRING,
            substrait_name="replace_slice",
            protocol_method=SubstraitScalarStringExpressionSystemProtocol.replace_slice,
        ),
        # Search
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_STRING.STRPOS,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_STRING,
            substrait_name="strpos",
            protocol_method=SubstraitScalarStringExpressionSystemProtocol.strpos,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_STRING.COUNT_SUBSTRING,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_STRING,
            substrait_name="count_substring",
            protocol_method=SubstraitScalarStringExpressionSystemProtocol.count_substring,
        ),
        # Length variants
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_STRING.BIT_LENGTH,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_STRING,
            substrait_name="bit_length",
            protocol_method=SubstraitScalarStringExpressionSystemProtocol.bit_length,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_STRING.OCTET_LENGTH,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_STRING,
            substrait_name="octet_length",
            protocol_method=SubstraitScalarStringExpressionSystemProtocol.octet_length,
        ),
        # Manipulation
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_STRING.CONCAT_WS,
            # Separator is argument zero; it still affects cardinality.
            projection_rule=ProjectionRule("operand", "propagate", operand=1),
            substrait_uri=SubstraitExtension.SCALAR_STRING,
            substrait_name="concat_ws",
            protocol_method=SubstraitScalarStringExpressionSystemProtocol.concat_ws,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_STRING.REPEAT,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_STRING,
            substrait_name="repeat",
            protocol_method=SubstraitScalarStringExpressionSystemProtocol.repeat,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_STRING.REVERSE,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_STRING,
            substrait_name="reverse",
            protocol_method=SubstraitScalarStringExpressionSystemProtocol.reverse,
        ),
        # Mountainash string extensions
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_STRING.REGEX_CONTAINS,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.STRING,
            substrait_name="regex_contains",
            is_extension=True,
            protocol_method=MountainAshScalarStringExpressionSystemProtocol.regex_contains,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_STRING.STRIP_SUFFIX,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.STRING,
            substrait_name="strip_suffix",
            is_extension=True,
            protocol_method=MountainAshScalarStringExpressionSystemProtocol.strip_suffix,
            options=("suffix",),
            result_type=PreserveResultType("x", require_kind="text"),
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_DATETIME.STRPTIME_DATE,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_DATETIME,
            substrait_name="strptime_date",
            protocol_method=SubstraitScalarDatetimeExpressionSystemProtocol.strptime_date,
            options=("format", "failure_behavior"),
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_DATETIME.STRPTIME_TIMESTAMP,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_DATETIME,
            substrait_name="strptime_timestamp",
            protocol_method=SubstraitScalarDatetimeExpressionSystemProtocol.strptime_timestamp,
            options=("format", "timezone", "failure_behavior"),
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_STRING.TO_TIME,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.STRING,
            substrait_name="to_time",
            is_extension=True,
            protocol_method=MountainAshScalarStringExpressionSystemProtocol.to_time,
            options=("format", "failure_behavior"),
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_DATETIME.PARSE_DEFAULT,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.DATETIME,
            substrait_name="parse_datetime_default",
            is_extension=True,
            protocol_method=SubstraitScalarDatetimeExpressionSystemProtocol.parse_datetime_default,
            options=("failure_behavior", "time_unit"),
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_DATETIME.PARSE_XSD_DURATION,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.DATETIME,
            substrait_name="parse_xsd_duration",
            is_extension=True,
            protocol_method=SubstraitScalarDatetimeExpressionSystemProtocol.parse_xsd_duration,
            options=("failure_behavior",),
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_DATETIME.PARSE_XSD_PARTIAL_DATE,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.DATETIME,
            substrait_name="parse_xsd_partial_date",
            is_extension=True,
            protocol_method=SubstraitScalarDatetimeExpressionSystemProtocol.parse_xsd_partial_date,
            options=("kind", "failure_behavior"),
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_DATETIME.PARSE_TEMPORAL_ANY,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.DATETIME,
            substrait_name="parse_temporal_any",
            is_extension=True,
            protocol_method=SubstraitScalarDatetimeExpressionSystemProtocol.parse_temporal_any,
            options=("kind", "failure_behavior"),
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_STRING.TO_INTEGER,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.STRING,
            substrait_name="to_integer",
            is_extension=True,
            protocol_method=MountainAshScalarStringExpressionSystemProtocol.to_integer,
            options=("base",),
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_STRING.JSON_DECODE,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.STRING,
            substrait_name="json_decode",
            is_extension=True,
            protocol_method=MountainAshScalarStringExpressionSystemProtocol.json_decode,
            options=("dtype",),
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_STRING.JSON_PATH_MATCH,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.STRING,
            substrait_name="json_path_match",
            is_extension=True,
            protocol_method=MountainAshScalarStringExpressionSystemProtocol.json_path_match,
            options=("json_path",),
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_STRING.ENCODE,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.STRING,
            substrait_name="encode",
            is_extension=True,
            protocol_method=MountainAshScalarStringExpressionSystemProtocol.encode,
            options=("encoding",),
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_STRING.DECODE,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.STRING,
            substrait_name="decode",
            is_extension=True,
            protocol_method=MountainAshScalarStringExpressionSystemProtocol.decode,
            options=("encoding", "strict"),
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_STRING.EXTRACT_GROUPS,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.STRING,
            substrait_name="extract_groups",
            is_extension=True,
            protocol_method=MountainAshScalarStringExpressionSystemProtocol.extract_groups,
            options=("pattern",),
        ),
    ]

    # ========================================
    # Set Functions (Substrait standard)
    # ========================================

    SCALAR_SET_FUNCTIONS = [
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_SET.INDEX_IN,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_SET,
            substrait_name="index_in",
            protocol_method=SubstraitScalarSetExpressionSystemProtocol.index_in,
        ),
        # Mountainash set extensions
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_SET.IS_IN,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.COMPARISON,
            substrait_name="is_in",
            is_extension=True,
            protocol_method=MountainAshScalarSetExpressionSystemProtocol.is_in,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_SET.IS_NOT_IN,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.COMPARISON,
            substrait_name="is_not_in",
            is_extension=True,
            protocol_method=MountainAshScalarSetExpressionSystemProtocol.is_not_in,
        ),
    ]


    # ========================================
    # Temporal Functions (Substrait standard)
    # ========================================

    SCALAR_DATETIME_FUNCTIONS = [
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_DATETIME.EXTRACT,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_DATETIME,
            substrait_name="extract",
            options=("component", "indexing", "timezone"),
            protocol_method=SubstraitScalarDatetimeExpressionSystemProtocol.extract,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_DATETIME.EXTRACT_BOOLEAN,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_DATETIME,
            substrait_name="extract_boolean",
            options=("component", "timezone"),
            protocol_method=SubstraitScalarDatetimeExpressionSystemProtocol.extract_boolean,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_DATETIME.ADD_INTERVALS,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_DATETIME,
            substrait_name="add_intervals",
            protocol_method=SubstraitScalarDatetimeExpressionSystemProtocol.add_intervals,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_DATETIME.ROUND_TEMPORAL,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_DATETIME,
            substrait_name="round_temporal",
            options=("rounding", "unit", "multiple"),
            protocol_method=SubstraitScalarDatetimeExpressionSystemProtocol.round_temporal,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_DATETIME.ROUND_CALENDAR,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_DATETIME,
            substrait_name="round_calendar",
            options=("rounding", "unit", "multiple"),
            protocol_method=SubstraitScalarDatetimeExpressionSystemProtocol.round_calendar,
        ),
    ]

    # ========================================
    # Rounding Functions (Substrait standard)
    # ========================================

    SCALAR_ROUNDING_FUNCTIONS = [
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_ROUNDING.CEIL,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_ROUNDING,
            substrait_name="ceil",
            protocol_method=SubstraitScalarRoundingExpressionSystemProtocol.ceil,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_ROUNDING.FLOOR,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_ROUNDING,
            substrait_name="floor",
            protocol_method=SubstraitScalarRoundingExpressionSystemProtocol.floor,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_ROUNDING.ROUND,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_ROUNDING,
            substrait_name="round",
            options=("s", "rounding"),
            protocol_method=SubstraitScalarRoundingExpressionSystemProtocol.round,
        ),
    ]

    # ========================================
    # Logarithmic Functions (Substrait standard)
    # ========================================

    SCALAR_LOGARITHMIC_FUNCTIONS = [
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_LOGARITHMIC.LOG,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_LOGARITHMIC,
            substrait_name="ln",
            protocol_method=SubstraitScalarLogarithmicExpressionSystemProtocol.ln,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_LOGARITHMIC.LOG10,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_LOGARITHMIC,
            substrait_name="log10",
            protocol_method=SubstraitScalarLogarithmicExpressionSystemProtocol.log10,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_LOGARITHMIC.LOG2,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_LOGARITHMIC,
            substrait_name="log2",
            protocol_method=SubstraitScalarLogarithmicExpressionSystemProtocol.log2,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_LOGARITHMIC.LOGB,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_LOGARITHMIC,
            substrait_name="logb",
            protocol_method=SubstraitScalarLogarithmicExpressionSystemProtocol.logb,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_LOGARITHMIC.LOG1P,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_LOGARITHMIC,
            substrait_name="log1p",
            protocol_method=SubstraitScalarLogarithmicExpressionSystemProtocol.log1p,
        ),
    ]

    # ========================================
    # Aggregate Functions (Substrait standard)
    # ========================================

    SCALAR_AGGREGATE_FUNCTIONS = [
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_AGGREGATE.COUNT,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_AGGREGATE,
            substrait_name="count",
            options=("overflow",),
            protocol_method=SubstraitAggregateGenericExpressionSystemProtocol.count,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_AGGREGATE.COUNT_RECORDS,
            projection_rule=ProjectionRule("fixed", "single", value="len"),
            substrait_uri=SubstraitExtension.SCALAR_AGGREGATE,
            substrait_name="count",   # ← SAME Substrait function as COUNT above;
                                      #   distinguished by arity (this is the 0-arg impl)
            options=("overflow",),
            protocol_method=SubstraitAggregateGenericExpressionSystemProtocol.count_records,
        ),
        # --- generic ---
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_AGGREGATE.ANY_VALUE,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_AGGREGATE,
            substrait_name="any_value",
            options=("ignore_nulls",),
            protocol_method=SubstraitAggregateGenericExpressionSystemProtocol.any_value,
        ),
        # --- arithmetic, single-arg ---
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_AGGREGATE.SUM,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_AGGREGATE,
            substrait_name="sum",
            options=("overflow",),
            protocol_method=SubstraitAggregateArithmeticExpressionSystemProtocol.sum,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_AGGREGATE.AVG,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_AGGREGATE,
            substrait_name="avg",
            options=("overflow",),
            protocol_method=SubstraitAggregateArithmeticExpressionSystemProtocol.avg,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_AGGREGATE.MIN,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_AGGREGATE,
            substrait_name="min",
            protocol_method=SubstraitAggregateArithmeticExpressionSystemProtocol.min,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_AGGREGATE.MAX,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_AGGREGATE,
            substrait_name="max",
            protocol_method=SubstraitAggregateArithmeticExpressionSystemProtocol.max,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_AGGREGATE.PRODUCT,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_AGGREGATE,
            substrait_name="product",
            options=("overflow",),
            protocol_method=SubstraitAggregateArithmeticExpressionSystemProtocol.product,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_AGGREGATE.STD_DEV,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_AGGREGATE,
            substrait_name="std_dev",
            options=("rounding", "distribution"),
            protocol_method=SubstraitAggregateArithmeticExpressionSystemProtocol.std_dev,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_AGGREGATE.VARIANCE,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_AGGREGATE,
            substrait_name="variance",
            options=("rounding", "distribution"),
            protocol_method=SubstraitAggregateArithmeticExpressionSystemProtocol.variance,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_AGGREGATE.MODE,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_AGGREGATE,
            substrait_name="mode",
            protocol_method=SubstraitAggregateArithmeticExpressionSystemProtocol.mode,
        ),
        # --- arithmetic, multi-arg (free functions only) ---
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_AGGREGATE.CORR,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_AGGREGATE,
            substrait_name="corr",
            options=("rounding",),
            protocol_method=SubstraitAggregateArithmeticExpressionSystemProtocol.corr,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_AGGREGATE.MEDIAN,
            # The public AST is median(precision, x), not the backend signature.
            projection_rule=ProjectionRule("operand", "propagate", operand=1),
            substrait_uri=SubstraitExtension.SCALAR_AGGREGATE,
            substrait_name="median",
            options=("rounding",),
            protocol_method=SubstraitAggregateArithmeticExpressionSystemProtocol.median,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_AGGREGATE.QUANTILE,
            projection_rule=ProjectionRule(
                "requires_alias", "propagate",
                reason="QUANTILE's boundaries/precision/n/distribution AST has no "
                "established portable output name for the backend x/q interface",
            ),
            substrait_uri=SubstraitExtension.SCALAR_AGGREGATE,
            substrait_name="quantile",
            options=("rounding",),
            protocol_method=SubstraitAggregateArithmeticExpressionSystemProtocol.quantile,
        ),
        # --- boolean ---
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_AGGREGATE.BOOL_AND,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri="https://github.com/substrait-io/substrait/blob/main/extensions/functions_boolean.yaml",
            substrait_name="bool_and",
            protocol_method=SubstraitAggregateBooleanExpressionSystemProtocol.bool_and,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_AGGREGATE.BOOL_OR,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri="https://github.com/substrait-io/substrait/blob/main/extensions/functions_boolean.yaml",
            substrait_name="bool_or",
            protocol_method=SubstraitAggregateBooleanExpressionSystemProtocol.bool_or,
        ),
    ]

    # ========================================
    # Cast Functions (Substrait standard)
    # ========================================

    CAST_FUNCTIONS = [
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_CAST.CAST,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_COMPARISON,  # Cast uses comparison extension
            substrait_name="cast",
            options=("dtype", "failure_behavior"),
            protocol_method=SubstraitCastExpressionSystemProtocol.cast,
        ),
    ]

    # ========================================
    # Conditional Functions (Substrait standard)
    # ========================================

    CONDITIONAL_FUNCTIONS = [
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_CONDITIONAL.IF_THEN_ELSE,
            projection_rule=ProjectionRule("operand", "propagate", operand=1),
            substrait_uri=SubstraitExtension.SCALAR_BOOLEAN,  # Conditional uses boolean extension
            substrait_name="if_then",
            protocol_method=SubstraitConditionalExpressionSystemProtocol.if_then_else,
        ),
    ]

        # # Extraction functions
        # ExpressionFunctionDef(
        #     function_key="extract_year",
        #     substrait_uri=SubstraitExtension.DATETIME,
        #     substrait_name="extract",
        #     options=("component",),  # component="YEAR"
        #     protocol_method=TemporalExpressionProtocol.dt_year,
        # ),
        # ExpressionFunctionDef(
        #     function_key="extract_month",
        #     substrait_uri=SubstraitExtension.DATETIME,
        #     substrait_name="extract",
        #     protocol_method=TemporalExpressionProtocol.dt_month,
        # ),
        # ExpressionFunctionDef(
        #     function_key="extract_day",
        #     substrait_uri=SubstraitExtension.DATETIME,
        #     substrait_name="extract",
        #     protocol_method=TemporalExpressionProtocol.dt_day,
        # ),
        # ExpressionFunctionDef(
        #     function_key="extract_hour",
        #     substrait_uri=SubstraitExtension.DATETIME,
        #     substrait_name="extract",
        #     protocol_method=TemporalExpressionProtocol.dt_hour,
        # ),
        # ExpressionFunctionDef(
        #     function_key="extract_minute",
        #     substrait_uri=SubstraitExtension.DATETIME,
        #     substrait_name="extract",
        #     protocol_method=TemporalExpressionProtocol.dt_minute,
        # ),
        # ExpressionFunctionDef(
        #     function_key="extract_second",
        #     substrait_uri=SubstraitExtension.DATETIME,
        #     substrait_name="extract",
        #     protocol_method=TemporalExpressionProtocol.dt_second,
        # ),
        # ExpressionFunctionDef(
        #     function_key="extract_weekday",
        #     substrait_uri=SubstraitExtension.DATETIME,
        #     substrait_name="extract",
        #     protocol_method=TemporalExpressionProtocol.dt_weekday,
        # ),
        # ExpressionFunctionDef(
        #     function_key="extract_week",
        #     substrait_uri=SubstraitExtension.DATETIME,
        #     substrait_name="extract",
        #     protocol_method=TemporalExpressionProtocol.dt_week,
        # ),
        # ExpressionFunctionDef(
        #     function_key="extract_quarter",
        #     substrait_uri=SubstraitExtension.DATETIME,
        #     substrait_name="extract",
        #     protocol_method=TemporalExpressionProtocol.dt_quarter,
        # ),
        # # Addition functions
        # ExpressionFunctionDef(
        #     function_key="add_days",
        #     substrait_uri=SubstraitExtension.DATETIME,
        #     substrait_name="add",
        #     protocol_method=TemporalExpressionProtocol.dt_add_days,
        # ),
        # ExpressionFunctionDef(
        #     function_key="add_months",
        #     substrait_uri=SubstraitExtension.DATETIME,
        #     substrait_name="add",
        #     protocol_method=TemporalExpressionProtocol.dt_add_months,
        # ),
        # ExpressionFunctionDef(
        #     function_key="add_years",
        #     substrait_uri=SubstraitExtension.DATETIME,
        #     substrait_name="add",
        #     protocol_method=TemporalExpressionProtocol.dt_add_years,
        # ),
        # ExpressionFunctionDef(
        #     function_key="add_hours",
        #     substrait_uri=SubstraitExtension.DATETIME,
        #     substrait_name="add",
        #     protocol_method=TemporalExpressionProtocol.dt_add_hours,
        # ),
        # ExpressionFunctionDef(
        #     function_key="add_minutes",
        #     substrait_uri=SubstraitExtension.DATETIME,
        #     substrait_name="add",
        #     protocol_method=TemporalExpressionProtocol.dt_add_minutes,
        # ),
        # ExpressionFunctionDef(
        #     function_key="add_seconds",
        #     substrait_uri=SubstraitExtension.DATETIME,
        #     substrait_name="add",
        #     protocol_method=TemporalExpressionProtocol.dt_add_seconds,
        # ),
        # # Difference functions
        # ExpressionFunctionDef(
        #     function_key="diff_years",
        #     substrait_uri=SubstraitExtension.DATETIME,
        #     substrait_name="subtract",
        #     protocol_method=TemporalExpressionProtocol.dt_diff_years,
        # ),
        # ExpressionFunctionDef(
        #     function_key="diff_months",
        #     substrait_uri=SubstraitExtension.DATETIME,
        #     substrait_name="subtract",
        #     protocol_method=TemporalExpressionProtocol.dt_diff_months,
        # ),
        # ExpressionFunctionDef(
        #     function_key="diff_days",
        #     substrait_uri=SubstraitExtension.DATETIME,
        #     substrait_name="subtract",
        #     protocol_method=TemporalExpressionProtocol.dt_diff_days,
        # ),
        # ExpressionFunctionDef(
        #     function_key="diff_hours",
        #     substrait_uri=SubstraitExtension.DATETIME,
        #     substrait_name="subtract",
        #     protocol_method=TemporalExpressionProtocol.dt_diff_hours,
        # ),
        # ExpressionFunctionDef(
        #     function_key="diff_minutes",
        #     substrait_uri=SubstraitExtension.DATETIME,
        #     substrait_name="subtract",
        #     protocol_method=TemporalExpressionProtocol.dt_diff_minutes,
        # ),
        # ExpressionFunctionDef(
        #     function_key="diff_seconds",
        #     substrait_uri=SubstraitExtension.DATETIME,
        #     substrait_name="subtract",
        #     protocol_method=TemporalExpressionProtocol.dt_diff_seconds,
        # ),
        # ExpressionFunctionDef(
        #     function_key="diff_milliseconds",
        #     substrait_uri=SubstraitExtension.DATETIME,
        #     substrait_name="subtract",
        #     protocol_method=TemporalExpressionProtocol.dt_diff_milliseconds,
        # ),
        # # Manipulation functions
        # ExpressionFunctionDef(
        #     function_key="truncate",
        #     substrait_uri=SubstraitExtension.DATETIME,
        #     substrait_name="round_temporal",  # Substrait uses round
        #     options=("unit",),
        #     protocol_method=TemporalExpressionProtocol.dt_truncate,
        # ),
        # ExpressionFunctionDef(
        #     function_key="offset_by",
        #     substrait_uri=SubstraitExtension.DATETIME,
        #     substrait_name="add",
        #     options=("offset",),
        #     protocol_method=TemporalExpressionProtocol.dt_offset_by,
        # ),
        # # Snapshot functions
        # ExpressionFunctionDef(
        #     function_key="today",
        #     substrait_uri=SubstraitExtension.DATETIME,
        #     substrait_name="local_timestamp",  # Approximate
        #     protocol_method=TemporalExpressionProtocol.dt_today,
        # ),
        # ExpressionFunctionDef(
        #     function_key="now",
        #     substrait_uri=SubstraitExtension.DATETIME,
        #     substrait_name="local_timestamp",
        #     protocol_method=TemporalExpressionProtocol.dt_now,
        # ),
    # ]

    # ========================================
    # Null Functions (Substrait comparison)
    # ========================================

    # NULL_FUNCTIONS = [
    #     ExpressionFunctionDef(
    #         function_key="fill_null",
    #         substrait_uri=SubstraitExtension.COMPARISON,
    #         substrait_name="coalesce",  # fill_null(a, b) = coalesce(a, b)
    #         protocol_method=NullExpressionProtocol.fill_null,
    #     ),
    #     ExpressionFunctionDef(
    #         function_key="null_if",
    #         substrait_uri=SubstraitExtension.COMPARISON,
    #         substrait_name="nullif",
    #         protocol_method=NullExpressionProtocol.null_if,
    #     ),
    #     ExpressionFunctionDef(
    #         function_key="always_null",
    #         substrait_uri=SubstraitExtension.COMPARISON,
    #         substrait_name="null",  # Literal null
    #         protocol_method=NullExpressionProtocol.always_null,
    #     ),
    # ]

    # ========================================
    # Name Functions (Mountainash extension)
    # ========================================

    # NAME_FUNCTIONS = [
    #     ExpressionFunctionDef(
    #         function_key="alias",
    #         substrait_uri=SubstraitExtension.MOUNTAINASH,
    #         substrait_name="alias",
    #         is_extension=True,
    #         options=("name",),
    #         protocol_method=NameExpressionProtocol.alias,
    #     ),
        # ExpressionFunctionDef(
        #     function_key="prefix",
        #     substrait_uri=SubstraitExtension.MOUNTAINASH,
        #     substrait_name="prefix",
        #     is_extension=True,
        #     options=("prefix",),
        #     protocol_method=NameExpressionProtocol.prefix,
        # ),
        # ExpressionFunctionDef(
        #     function_key="suffix",
        #     substrait_uri=SubstraitExtension.MOUNTAINASH,
        #     substrait_name="suffix",
        #     is_extension=True,
        #     options=("suffix",),
        #     protocol_method=NameExpressionProtocol.suffix,
        # ),
        # ExpressionFunctionDef(
        #     function_key="name_to_upper",
        #     substrait_uri=SubstraitExtension.MOUNTAINASH,
        #     substrait_name="name_to_upper",
        #     is_extension=True,
        #     protocol_method=NameExpressionProtocol.to_upper,
        # ),
        # ExpressionFunctionDef(
        #     function_key="name_to_lower",
        #     substrait_uri=SubstraitExtension.MOUNTAINASH,
        #     substrait_name="name_to_lower",
        #     is_extension=True,
        #     protocol_method=NameExpressionProtocol.to_lower,
        # ),
    # ]

    # ========================================
    # Type Functions (Substrait comparison)
    # ========================================

    # TYPE_FUNCTIONS = [
    #     # Cast is handled specially by CastNode, but we register for completeness
    #     ExpressionFunctionDef(
    #         function_key="cast",
    #         substrait_uri=SubstraitExtension.COMPARISON,
    #         substrait_name="cast",
    #         options=("dtype",),
    #         protocol_method=TypeExpressionProtocol.cast,
    #     ),
    # ]

    # # ========================================
    # # Boolean Constants (Substrait boolean)
    # # ========================================

    # CONSTANT_FUNCTIONS = [
    #     ExpressionFunctionDef(
    #         function_key="always_true",
    #         substrait_uri=SubstraitExtension.BOOLEAN,
    #         substrait_name="true",  # Literal true
    #         protocol_method=SubstraitScalarComparisonExpressionSystemProtocol.always_true,
    #     ),
    #     ExpressionFunctionDef(
    #         function_key="always_false",
    #         substrait_uri=SubstraitExtension.BOOLEAN,
    #         substrait_name="false",  # Literal false
    #         protocol_method=SubstraitScalarComparisonExpressionSystemProtocol.always_false,
    #     ),
    # ]

    # ========================================
    # Ternary Functions (Mountainash extension)
    # ========================================

    TERNARY_FUNCTIONS = [
        # Ternary comparisons (return -1/0/1)
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_TERNARY.T_EQ,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.TERNARY,
            substrait_name="ternary_equal",
            is_extension=True,
            protocol_method=MountainAshScalarTernaryExpressionSystemProtocol.t_eq,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_TERNARY.T_NE,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.TERNARY,
            substrait_name="ternary_not_equal",
            is_extension=True,
            protocol_method=MountainAshScalarTernaryExpressionSystemProtocol.t_ne,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_TERNARY.T_GT,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.TERNARY,
            substrait_name="ternary_gt",
            is_extension=True,
            protocol_method=MountainAshScalarTernaryExpressionSystemProtocol.t_gt,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_TERNARY.T_LT,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.TERNARY,
            substrait_name="ternary_lt",
            is_extension=True,
            protocol_method=MountainAshScalarTernaryExpressionSystemProtocol.t_lt,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_TERNARY.T_GE,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.TERNARY,
            substrait_name="ternary_gte",
            is_extension=True,
            protocol_method=MountainAshScalarTernaryExpressionSystemProtocol.t_ge,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_TERNARY.T_LE,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.TERNARY,
            substrait_name="ternary_lte",
            is_extension=True,
            protocol_method=MountainAshScalarTernaryExpressionSystemProtocol.t_le,
        ),
        # Ternary collection
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_TERNARY.T_IS_IN,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.TERNARY,
            substrait_name="ternary_is_in",
            is_extension=True,
            protocol_method=MountainAshScalarTernaryExpressionSystemProtocol.t_is_in,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_TERNARY.T_IS_NOT_IN,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.TERNARY,
            substrait_name="ternary_is_not_in",
            is_extension=True,
            protocol_method=MountainAshScalarTernaryExpressionSystemProtocol.t_is_not_in,
        ),
        # Ternary logical
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_TERNARY.T_AND,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.TERNARY,
            substrait_name="ternary_and",
            is_extension=True,
            protocol_method=MountainAshScalarTernaryExpressionSystemProtocol.t_and,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_TERNARY.T_OR,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.TERNARY,
            substrait_name="ternary_or",
            is_extension=True,
            protocol_method=MountainAshScalarTernaryExpressionSystemProtocol.t_or,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_TERNARY.T_NOT,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.TERNARY,
            substrait_name="ternary_not",
            is_extension=True,
            protocol_method=MountainAshScalarTernaryExpressionSystemProtocol.t_not,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_TERNARY.T_XOR,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.TERNARY,
            substrait_name="ternary_xor",
            is_extension=True,
            protocol_method=MountainAshScalarTernaryExpressionSystemProtocol.t_xor,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_TERNARY.T_XOR_PARITY,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.TERNARY,
            substrait_name="ternary_xor_parity",
            is_extension=True,
            protocol_method=MountainAshScalarTernaryExpressionSystemProtocol.t_xor_parity,
        ),
        # Ternary to boolean conversions
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_TERNARY.IS_TRUE,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.TERNARY,
            substrait_name="ternary_is_true",
            is_extension=True,
            protocol_method=MountainAshScalarTernaryExpressionSystemProtocol.is_true_ternary,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_TERNARY.IS_FALSE,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.TERNARY,
            substrait_name="ternary_is_false",
            is_extension=True,
            protocol_method=MountainAshScalarTernaryExpressionSystemProtocol.is_false_ternary,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_TERNARY.IS_UNKNOWN,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.TERNARY,
            substrait_name="ternary_is_unknown",
            is_extension=True,
            protocol_method=MountainAshScalarTernaryExpressionSystemProtocol.is_unknown,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_TERNARY.IS_KNOWN,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.TERNARY,
            substrait_name="ternary_is_known",
            is_extension=True,
            protocol_method=MountainAshScalarTernaryExpressionSystemProtocol.is_known,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_TERNARY.MAYBE_TRUE,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.TERNARY,
            substrait_name="ternary_maybe_true",
            is_extension=True,
            protocol_method=MountainAshScalarTernaryExpressionSystemProtocol.maybe_true,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_TERNARY.MAYBE_FALSE,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.TERNARY,
            substrait_name="ternary_maybe_false",
            is_extension=True,
            protocol_method=MountainAshScalarTernaryExpressionSystemProtocol.maybe_false,
        ),
        # Boolean to ternary conversion
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_TERNARY.TO_TERNARY,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.TERNARY,
            substrait_name="to_ternary",
            is_extension=True,
            protocol_method=MountainAshScalarTernaryExpressionSystemProtocol.to_ternary,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_TERNARY.TERNARY_OPERAND,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.TERNARY,
            substrait_name="ternary_operand",
            is_extension=True,
            protocol_method=MountainAshScalarTernaryExpressionSystemProtocol.ternary_operand,
            type_arguments=("x",),
        ),
        # Ternary constants
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_TERNARY.ALWAYS_TRUE,
            projection_rule=LITERAL_SINGLE,
            substrait_uri=MountainashExtension.TERNARY,
            substrait_name="always_true",
            is_extension=True,
            protocol_method=MountainAshScalarTernaryExpressionSystemProtocol.always_true_ternary,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_TERNARY.ALWAYS_FALSE,
            projection_rule=LITERAL_SINGLE,
            substrait_uri=MountainashExtension.TERNARY,
            substrait_name="always_false",
            is_extension=True,
            protocol_method=MountainAshScalarTernaryExpressionSystemProtocol.always_false_ternary,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_TERNARY.ALWAYS_UNKNOWN,
            projection_rule=LITERAL_SINGLE,
            substrait_uri=MountainashExtension.TERNARY,
            substrait_name="always_unknown",
            is_extension=True,
            protocol_method=MountainAshScalarTernaryExpressionSystemProtocol.always_unknown,
        ),
        # Utility function for collecting values in t_is_in/t_is_not_in
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_TERNARY.COLLECT_VALUES,
            projection_rule=ProjectionRule(
                "internal", "internal_collection",
                reason="COLLECT_VALUES is a membership value collection, "
                "not a projectable column",
            ),
            substrait_uri=MountainashExtension.TERNARY,
            substrait_name="list",
            is_extension=True,
            protocol_method=MountainAshScalarTernaryExpressionSystemProtocol.collect_values,
        ),
    ]

    # ========================================
    # Mountainash Arithmetic Extensions
    # ========================================

    MOUNTAINASH_ARITHMETIC_FUNCTIONS = [
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_ARITHMETIC.FLOOR_DIVIDE,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.ARITHMETIC,
            substrait_name="floor_divide",
            is_extension=True,
            protocol_method=MountainAshScalarArithmeticExpressionSystemProtocol.floor_divide,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_ARITHMETIC.SUM_HORIZONTAL,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.ARITHMETIC,
            substrait_name="sum_horizontal",
            is_extension=True,
            options=("ignore_nulls",),
            protocol_method=MountainAshScalarArithmeticExpressionSystemProtocol.sum_horizontal,
        ),
    ]

    # ========================================
    # Mountainash Value Extensions
    # ========================================
    MOUNTAINASH_VALUE_FUNCTIONS = [
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_VALUE.VALUE_KIND,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.VALUE,
            substrait_name="value_kind",
            is_extension=True,
            protocol_method=MountainAshScalarValueExpressionSystemProtocol.value_kind,
            result_type=FixedResultType("text", False),
            type_arguments=("x",),
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_VALUE.BOOLEAN_VALUE,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.VALUE,
            substrait_name="boolean_value",
            is_extension=True,
            options=("source",),
            protocol_method=MountainAshScalarValueExpressionSystemProtocol.boolean_value,
            result_type=FixedResultType("boolean", True),
            type_arguments=("x",),
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_VALUE.DECIMAL_CAST,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.VALUE,
            substrait_name="decimal_cast",
            is_extension=True,
            options=("precision", "scale", "rounding", "failure_behavior"),
            protocol_method=MountainAshScalarValueExpressionSystemProtocol.decimal_cast,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_VALUE.DECIMAL_RESCALE_ROUND,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.VALUE,
            substrait_name="decimal_rescale_round",
            is_extension=True,
            options=("s", "rounding"),
            protocol_method=MountainAshScalarValueExpressionSystemProtocol.decimal_rescale_round,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_VALUE.TEXT_VALUE,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.VALUE,
            substrait_name="text_value",
            is_extension=True,
            protocol_method=MountainAshScalarValueExpressionSystemProtocol.text_value,
            result_type=FixedResultType("text", True),
            type_arguments=("x",),
        ),
    ]

    # ========================================
    # Mountainash Null Extensions
    # ========================================

    MOUNTAINASH_NULL_FUNCTIONS = [
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_NULL.FILL_NULL,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.NULL,
            substrait_name="fill_null",
            is_extension=True,
            protocol_method=MountainAshNullExpressionSystemProtocol.fill_null,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_NULL.NULL_IF,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.NULL,
            substrait_name="null_if",
            is_extension=True,
            protocol_method=MountainAshNullExpressionSystemProtocol.null_if,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_NULL.FILL_NAN,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.NULL,
            substrait_name="fill_nan",
            is_extension=True,
            protocol_method=MountainAshNullExpressionSystemProtocol.fill_nan,
        ),
    ]

    # ========================================
    # Mountainash Name Extensions
    # ========================================

    MOUNTAINASH_NAME_FUNCTIONS = [
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_NAME.ALIAS,
            projection_rule=ProjectionRule("alias", "propagate", value="name"),
            substrait_uri=MountainashExtension.NAME,
            substrait_name="alias",
            is_extension=True,
            protocol_method=MountainAshNameExpressionSystemProtocol.alias,
            result_type=PreserveResultType("input"),
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_NAME.PREFIX,
            projection_rule=ProjectionRule("prefix", "propagate", value="prefix"),
            substrait_uri=MountainashExtension.NAME,
            substrait_name="prefix",
            is_extension=True,
            protocol_method=MountainAshNameExpressionSystemProtocol.prefix,
            result_type=PreserveResultType("input"),
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_NAME.SUFFIX,
            projection_rule=ProjectionRule("suffix", "propagate", value="suffix"),
            substrait_uri=MountainashExtension.NAME,
            substrait_name="suffix",
            is_extension=True,
            protocol_method=MountainAshNameExpressionSystemProtocol.suffix,
            result_type=PreserveResultType("input"),
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_NAME.NAME_TO_UPPER,
            projection_rule=ProjectionRule("upper", "propagate"),
            substrait_uri=MountainashExtension.NAME,
            substrait_name="name_to_upper",
            is_extension=True,
            protocol_method=MountainAshNameExpressionSystemProtocol.name_to_upper,
            result_type=PreserveResultType("input"),
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_NAME.NAME_TO_LOWER,
            projection_rule=ProjectionRule("lower", "propagate"),
            substrait_uri=MountainashExtension.NAME,
            substrait_name="name_to_lower",
            is_extension=True,
            protocol_method=MountainAshNameExpressionSystemProtocol.name_to_lower,
            result_type=PreserveResultType("input"),
        ),
    ]

    # ========================================
    # Mountainash Datetime Extensions
    # ========================================

    MOUNTAINASH_DATETIME_FUNCTIONS = [
        # Extraction - Basic
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_DATETIME.EXTRACT_YEAR,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.DATETIME,
            substrait_name="extract_year",
            is_extension=True,
            protocol_method=MountainAshScalarDatetimeExpressionSystemProtocol.year,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_DATETIME.EXTRACT_MONTH,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.DATETIME,
            substrait_name="extract_month",
            is_extension=True,
            protocol_method=MountainAshScalarDatetimeExpressionSystemProtocol.month,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_DATETIME.EXTRACT_DAY,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.DATETIME,
            substrait_name="extract_day",
            is_extension=True,
            protocol_method=MountainAshScalarDatetimeExpressionSystemProtocol.day,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_DATETIME.EXTRACT_HOUR,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.DATETIME,
            substrait_name="extract_hour",
            is_extension=True,
            protocol_method=MountainAshScalarDatetimeExpressionSystemProtocol.hour,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_DATETIME.EXTRACT_MINUTE,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.DATETIME,
            substrait_name="extract_minute",
            is_extension=True,
            protocol_method=MountainAshScalarDatetimeExpressionSystemProtocol.minute,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_DATETIME.EXTRACT_SECOND,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.DATETIME,
            substrait_name="extract_second",
            is_extension=True,
            protocol_method=MountainAshScalarDatetimeExpressionSystemProtocol.second,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_DATETIME.EXTRACT_MILLISECOND,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.DATETIME,
            substrait_name="extract_millisecond",
            is_extension=True,
            protocol_method=MountainAshScalarDatetimeExpressionSystemProtocol.millisecond,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_DATETIME.EXTRACT_MICROSECOND,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.DATETIME,
            substrait_name="extract_microsecond",
            is_extension=True,
            protocol_method=MountainAshScalarDatetimeExpressionSystemProtocol.microsecond,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_DATETIME.EXTRACT_NANOSECOND,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.DATETIME,
            substrait_name="extract_nanosecond",
            is_extension=True,
            protocol_method=MountainAshScalarDatetimeExpressionSystemProtocol.nanosecond,
        ),
        # Extraction - Calendar
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_DATETIME.EXTRACT_QUARTER,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.DATETIME,
            substrait_name="extract_quarter",
            is_extension=True,
            protocol_method=MountainAshScalarDatetimeExpressionSystemProtocol.quarter,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_DATETIME.EXTRACT_DAY_OF_YEAR,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.DATETIME,
            substrait_name="extract_day_of_year",
            is_extension=True,
            protocol_method=MountainAshScalarDatetimeExpressionSystemProtocol.day_of_year,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_DATETIME.EXTRACT_WEEKDAY,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.DATETIME,
            substrait_name="extract_weekday",
            is_extension=True,
            protocol_method=MountainAshScalarDatetimeExpressionSystemProtocol.day_of_week,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_DATETIME.EXTRACT_WEEK,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.DATETIME,
            substrait_name="extract_week",
            is_extension=True,
            protocol_method=MountainAshScalarDatetimeExpressionSystemProtocol.week_of_year,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_DATETIME.EXTRACT_ISO_YEAR,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.DATETIME,
            substrait_name="extract_iso_year",
            is_extension=True,
            protocol_method=MountainAshScalarDatetimeExpressionSystemProtocol.iso_year,
        ),
        # Extraction - Special
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_DATETIME.EXTRACT_UNIX_TIME,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.DATETIME,
            substrait_name="extract_unix_time",
            is_extension=True,
            protocol_method=MountainAshScalarDatetimeExpressionSystemProtocol.unix_timestamp,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_DATETIME.EXTRACT_TIMEZONE_OFFSET,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.DATETIME,
            substrait_name="extract_timezone_offset",
            is_extension=True,
            protocol_method=MountainAshScalarDatetimeExpressionSystemProtocol.timezone_offset,
        ),
        # Boolean Extraction
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_DATETIME.IS_LEAP_YEAR,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.DATETIME,
            substrait_name="is_leap_year",
            is_extension=True,
            protocol_method=MountainAshScalarDatetimeExpressionSystemProtocol.is_leap_year,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_DATETIME.IS_DST,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.DATETIME,
            substrait_name="is_dst",
            options=("timezone",),
            is_extension=True,
            protocol_method=MountainAshScalarDatetimeExpressionSystemProtocol.is_dst,
        ),
        # Addition
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_DATETIME.ADD_YEARS,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.DATETIME,
            substrait_name="add_years",
            is_extension=True,
            protocol_method=MountainAshScalarDatetimeExpressionSystemProtocol.add_years,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_DATETIME.ADD_MONTHS,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.DATETIME,
            substrait_name="add_months",
            is_extension=True,
            protocol_method=MountainAshScalarDatetimeExpressionSystemProtocol.add_months,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_DATETIME.ADD_DAYS,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.DATETIME,
            substrait_name="add_days",
            is_extension=True,
            protocol_method=MountainAshScalarDatetimeExpressionSystemProtocol.add_days,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_DATETIME.ADD_HOURS,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.DATETIME,
            substrait_name="add_hours",
            is_extension=True,
            protocol_method=MountainAshScalarDatetimeExpressionSystemProtocol.add_hours,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_DATETIME.ADD_MINUTES,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.DATETIME,
            substrait_name="add_minutes",
            is_extension=True,
            protocol_method=MountainAshScalarDatetimeExpressionSystemProtocol.add_minutes,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_DATETIME.ADD_SECONDS,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.DATETIME,
            substrait_name="add_seconds",
            is_extension=True,
            protocol_method=MountainAshScalarDatetimeExpressionSystemProtocol.add_seconds,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_DATETIME.ADD_MILLISECONDS,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.DATETIME,
            substrait_name="add_milliseconds",
            is_extension=True,
            protocol_method=MountainAshScalarDatetimeExpressionSystemProtocol.add_milliseconds,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_DATETIME.ADD_MICROSECONDS,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.DATETIME,
            substrait_name="add_microseconds",
            is_extension=True,
            protocol_method=MountainAshScalarDatetimeExpressionSystemProtocol.add_microseconds,
        ),
        # Difference
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_DATETIME.DIFF_YEARS,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.DATETIME,
            substrait_name="diff_years",
            is_extension=True,
            protocol_method=MountainAshScalarDatetimeExpressionSystemProtocol.diff_years,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_DATETIME.DIFF_MONTHS,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.DATETIME,
            substrait_name="diff_months",
            is_extension=True,
            protocol_method=MountainAshScalarDatetimeExpressionSystemProtocol.diff_months,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_DATETIME.DIFF_DAYS,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.DATETIME,
            substrait_name="diff_days",
            is_extension=True,
            protocol_method=MountainAshScalarDatetimeExpressionSystemProtocol.diff_days,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_DATETIME.DIFF_HOURS,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.DATETIME,
            substrait_name="diff_hours",
            is_extension=True,
            protocol_method=MountainAshScalarDatetimeExpressionSystemProtocol.diff_hours,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_DATETIME.DIFF_MINUTES,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.DATETIME,
            substrait_name="diff_minutes",
            is_extension=True,
            protocol_method=MountainAshScalarDatetimeExpressionSystemProtocol.diff_minutes,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_DATETIME.DIFF_SECONDS,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.DATETIME,
            substrait_name="diff_seconds",
            is_extension=True,
            protocol_method=MountainAshScalarDatetimeExpressionSystemProtocol.diff_seconds,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_DATETIME.DIFF_MILLISECONDS,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.DATETIME,
            substrait_name="diff_milliseconds",
            is_extension=True,
            protocol_method=MountainAshScalarDatetimeExpressionSystemProtocol.diff_milliseconds,
        ),
        # Truncation / Rounding
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_DATETIME.TRUNCATE,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.DATETIME,
            substrait_name="truncate",
            options=("unit",),
            is_extension=True,
            protocol_method=MountainAshScalarDatetimeExpressionSystemProtocol.truncate,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_DATETIME.ROUND,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.DATETIME,
            substrait_name="round",
            options=("unit",),
            is_extension=True,
            protocol_method=MountainAshScalarDatetimeExpressionSystemProtocol.round_dt,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_DATETIME.CEIL,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.DATETIME,
            substrait_name="ceil",
            options=("unit",),
            is_extension=True,
            protocol_method=MountainAshScalarDatetimeExpressionSystemProtocol.ceil_dt,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_DATETIME.FLOOR,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.DATETIME,
            substrait_name="floor",
            options=("unit",),
            is_extension=True,
            protocol_method=MountainAshScalarDatetimeExpressionSystemProtocol.floor_dt,
        ),
        # Timezone
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_DATETIME.TO_TIMEZONE,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.DATETIME,
            substrait_name="to_timezone",
            options=("timezone",),
            is_extension=True,
            protocol_method=MountainAshScalarDatetimeExpressionSystemProtocol.to_timezone,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_DATETIME.ASSUME_TIMEZONE,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_DATETIME,
            substrait_name="assume_timezone",
            options=("timezone",),
            protocol_method=SubstraitScalarDatetimeExpressionSystemProtocol.assume_timezone,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_DATETIME.LOCAL_TIMESTAMP,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_DATETIME,
            substrait_name="local_timestamp",
            options=("timezone",),
            protocol_method=SubstraitScalarDatetimeExpressionSystemProtocol.local_timestamp,
        ),
        # Formatting
        ExpressionFunctionDef(
            function_key=FKEY_SUBSTRAIT_SCALAR_DATETIME.STRFTIME,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_DATETIME,
            substrait_name="strftime",
            options=("format",),
            protocol_method=SubstraitScalarDatetimeExpressionSystemProtocol.strftime,
        ),
        # Flexible Duration Offset
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_DATETIME.OFFSET_BY,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.DATETIME,
            substrait_name="offset_by",
            options=("offset",),
            is_extension=True,
            protocol_method=MountainAshScalarDatetimeExpressionSystemProtocol.offset_by,
        ),
        # Snapshot
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_DATETIME.TODAY,
            projection_rule=LITERAL_SINGLE,
            substrait_uri=MountainashExtension.DATETIME,
            substrait_name="today",
            is_extension=True,
            protocol_method=MountainAshScalarDatetimeExpressionSystemProtocol.today,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_DATETIME.NOW,
            projection_rule=LITERAL_SINGLE,
            substrait_uri=MountainashExtension.DATETIME,
            substrait_name="now",
            is_extension=True,
            protocol_method=MountainAshScalarDatetimeExpressionSystemProtocol.now,
        ),
        # Component extraction
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_DATETIME.DATE,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.DATETIME,
            substrait_name="date",
            is_extension=True,
            protocol_method=MountainAshScalarDatetimeExpressionSystemProtocol.date,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_DATETIME.TIME,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.DATETIME,
            substrait_name="time",
            is_extension=True,
            protocol_method=MountainAshScalarDatetimeExpressionSystemProtocol.time,
        ),
        # Calendar helpers
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_DATETIME.MONTH_START,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.DATETIME,
            substrait_name="month_start",
            is_extension=True,
            protocol_method=MountainAshScalarDatetimeExpressionSystemProtocol.month_start,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_DATETIME.MONTH_END,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.DATETIME,
            substrait_name="month_end",
            is_extension=True,
            protocol_method=MountainAshScalarDatetimeExpressionSystemProtocol.month_end,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_DATETIME.DAYS_IN_MONTH,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.DATETIME,
            substrait_name="days_in_month",
            is_extension=True,
            protocol_method=MountainAshScalarDatetimeExpressionSystemProtocol.days_in_month,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_DATETIME.TOTAL_SECONDS,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.DATETIME,
            substrait_name="total_seconds",
            is_extension=True,
            protocol_method=MountainAshScalarDatetimeExpressionSystemProtocol.total_seconds,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_DATETIME.TOTAL_MINUTES,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.DATETIME,
            substrait_name="total_minutes",
            is_extension=True,
            protocol_method=MountainAshScalarDatetimeExpressionSystemProtocol.total_minutes,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_DATETIME.TOTAL_MILLISECONDS,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.DATETIME,
            substrait_name="total_milliseconds",
            is_extension=True,
            protocol_method=MountainAshScalarDatetimeExpressionSystemProtocol.total_milliseconds,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_DATETIME.TOTAL_MICROSECONDS,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.DATETIME,
            substrait_name="total_microseconds",
            is_extension=True,
            protocol_method=MountainAshScalarDatetimeExpressionSystemProtocol.total_microseconds,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_DATETIME.TOTAL_DAYS,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.DATETIME,
            substrait_name="total_days",
            is_extension=True,
            protocol_method=MountainAshScalarDatetimeExpressionSystemProtocol.total_days,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_DATETIME.TOTAL_HOURS,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.DATETIME,
            substrait_name="total_hours",
            is_extension=True,
            protocol_method=MountainAshScalarDatetimeExpressionSystemProtocol.total_hours,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_DATETIME.TOTAL_NANOSECONDS,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.DATETIME,
            substrait_name="total_nanoseconds",
            is_extension=True,
            protocol_method=MountainAshScalarDatetimeExpressionSystemProtocol.total_nanoseconds,
        ),
    ]

    # ========================================
    # Window Functions (Substrait standard)
    # ========================================

    WINDOW_ARITHMETIC_FUNCTIONS = [
        ExpressionFunctionDef(
            function_key=SUBSTRAIT_ARITHMETIC_WINDOW.ROW_NUMBER,
            projection_rule=ProjectionRule("first_order", "contextual"),
            substrait_uri=SubstraitExtension.SCALAR_ARITHMETIC,
            substrait_name="row_number",
            protocol_method=SubstraitWindowArithmeticExpressionSystemProtocol.row_number,
        ),
        ExpressionFunctionDef(
            function_key=SUBSTRAIT_ARITHMETIC_WINDOW.RANK,
            projection_rule=ProjectionRule("first_order", "contextual"),
            substrait_uri=SubstraitExtension.SCALAR_ARITHMETIC,
            substrait_name="rank",
            protocol_method=SubstraitWindowArithmeticExpressionSystemProtocol.rank,
        ),
        ExpressionFunctionDef(
            function_key=SUBSTRAIT_ARITHMETIC_WINDOW.DENSE_RANK,
            projection_rule=ProjectionRule("first_order", "contextual"),
            substrait_uri=SubstraitExtension.SCALAR_ARITHMETIC,
            substrait_name="dense_rank",
            protocol_method=SubstraitWindowArithmeticExpressionSystemProtocol.dense_rank,
        ),
        ExpressionFunctionDef(
            function_key=SUBSTRAIT_ARITHMETIC_WINDOW.PERCENT_RANK,
            projection_rule=ProjectionRule(
                "requires_alias", "single",
                reason="PERCENT_RANK does not retain its receiver in the AST; "
                "ordering context is not a portable implicit name",
            ),
            substrait_uri=SubstraitExtension.SCALAR_ARITHMETIC,
            substrait_name="percent_rank",
            protocol_method=SubstraitWindowArithmeticExpressionSystemProtocol.percent_rank,
        ),
        ExpressionFunctionDef(
            function_key=SUBSTRAIT_ARITHMETIC_WINDOW.CUME_DIST,
            projection_rule=ProjectionRule(
                "requires_alias", "single",
                reason="CUME_DIST has no value operand or retained receiver name",
            ),
            substrait_uri=SubstraitExtension.SCALAR_ARITHMETIC,
            substrait_name="cume_dist",
            protocol_method=SubstraitWindowArithmeticExpressionSystemProtocol.cume_dist,
        ),
        ExpressionFunctionDef(
            function_key=SUBSTRAIT_ARITHMETIC_WINDOW.NTILE,
            projection_rule=ProjectionRule(
                "requires_alias", "propagate",
                reason="NTILE retains the bucket count, not the receiver name",
            ),
            substrait_uri=SubstraitExtension.SCALAR_ARITHMETIC,
            substrait_name="ntile",
            protocol_method=SubstraitWindowArithmeticExpressionSystemProtocol.ntile,
        ),
        ExpressionFunctionDef(
            function_key=SUBSTRAIT_ARITHMETIC_WINDOW.FIRST_VALUE,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_ARITHMETIC,
            substrait_name="first_value",
            protocol_method=SubstraitWindowArithmeticExpressionSystemProtocol.first_value,
        ),
        ExpressionFunctionDef(
            function_key=SUBSTRAIT_ARITHMETIC_WINDOW.LAST_VALUE,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_ARITHMETIC,
            substrait_name="last_value",
            protocol_method=SubstraitWindowArithmeticExpressionSystemProtocol.last_value,
        ),
        ExpressionFunctionDef(
            function_key=SUBSTRAIT_ARITHMETIC_WINDOW.NTH_VALUE,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_ARITHMETIC,
            substrait_name="nth_value",
            protocol_method=SubstraitWindowArithmeticExpressionSystemProtocol.nth_value,
        ),
        ExpressionFunctionDef(
            function_key=SUBSTRAIT_ARITHMETIC_WINDOW.LEAD,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_ARITHMETIC,
            substrait_name="lead",
            protocol_method=SubstraitWindowArithmeticExpressionSystemProtocol.lead,
        ),
        ExpressionFunctionDef(
            function_key=SUBSTRAIT_ARITHMETIC_WINDOW.LAG,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=SubstraitExtension.SCALAR_ARITHMETIC,
            substrait_name="lag",
            protocol_method=SubstraitWindowArithmeticExpressionSystemProtocol.lag,
        ),
    ]

    # ========================================
    # Window Functions (Mountainash extension)
    # ========================================

    MOUNTAINASH_WINDOW_FUNCTIONS = [
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_WINDOW.RANK_AVERAGE,
            projection_rule=ProjectionRule("first_order", "contextual"),
            substrait_uri=MountainashExtension.WINDOW,
            substrait_name="rank_average",
            is_extension=True,
            protocol_method=SubstraitWindowArithmeticExpressionSystemProtocol.rank,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_WINDOW.RANK_MAX,
            projection_rule=ProjectionRule("first_order", "contextual"),
            substrait_uri=MountainashExtension.WINDOW,
            substrait_name="rank_max",
            is_extension=True,
            protocol_method=SubstraitWindowArithmeticExpressionSystemProtocol.rank,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_WINDOW.DIFF,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.WINDOW,
            substrait_name="diff",
            is_extension=True,
            protocol_method=MountainashWindowExpressionSystemProtocol.diff,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_WINDOW.CUM_SUM,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.WINDOW,
            substrait_name="cum_sum",
            is_extension=True,
            protocol_method=MountainashWindowExpressionSystemProtocol.cum_sum,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_WINDOW.CUM_MAX,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.WINDOW,
            substrait_name="cum_max",
            is_extension=True,
            protocol_method=MountainashWindowExpressionSystemProtocol.cum_max,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_WINDOW.CUM_MIN,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.WINDOW,
            substrait_name="cum_min",
            is_extension=True,
            protocol_method=MountainashWindowExpressionSystemProtocol.cum_min,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_WINDOW.CUM_COUNT,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.WINDOW,
            substrait_name="cum_count",
            is_extension=True,
            protocol_method=MountainashWindowExpressionSystemProtocol.cum_count,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_WINDOW.CUM_PROD,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.WINDOW,
            substrait_name="cum_prod",
            is_extension=True,
            protocol_method=MountainashWindowExpressionSystemProtocol.cum_prod,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_WINDOW.FORWARD_FILL,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.WINDOW,
            substrait_name="forward_fill",
            is_extension=True,
            protocol_method=MountainashWindowExpressionSystemProtocol.forward_fill,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_WINDOW.BACKWARD_FILL,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.WINDOW,
            substrait_name="backward_fill",
            is_extension=True,
            protocol_method=MountainashWindowExpressionSystemProtocol.backward_fill,
        ),
    ]

    # ========================================
    # Mountainash Struct Extensions
    # ========================================

    # ========================================
    # Mountainash Categorical Extensions
    # ========================================

    MOUNTAINASH_CATEGORICAL_FUNCTIONS = [
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_CATEGORICAL.CAST,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.CATEGORICAL,
            substrait_name="cast_categorical",
            is_extension=True,
            options=("value_type", "categories", "ordered", "failure_behavior"),
            protocol_method=MountainAshScalarCategoricalExpressionSystemProtocol.cast_categorical,
        ),
    ]
    MOUNTAINASH_GEOSPATIAL_FUNCTIONS = [
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_GEOSPATIAL.PARSE_GEOPOINT,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.GEOSPATIAL,
            substrait_name="parse_geopoint",
            is_extension=True,
            options=("format", "source_representation", "failure_behavior"),
            protocol_method=MountainAshScalarGeospatialExpressionSystemProtocol.parse_geopoint,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_GEOSPATIAL.PARSE_GEOJSON,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.GEOSPATIAL,
            substrait_name="parse_geojson",
            is_extension=True,
            options=("format", "failure_behavior"),
            protocol_method=MountainAshScalarGeospatialExpressionSystemProtocol.parse_geojson,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_GEOSPATIAL.SERIALIZE_GEOJSON,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.GEOSPATIAL,
            substrait_name="serialize_geojson",
            is_extension=True,
            options=("format", "failure_behavior"),
            protocol_method=MountainAshScalarGeospatialExpressionSystemProtocol.serialize_geojson,
        ),
    ]


    MOUNTAINASH_STRUCT_FUNCTIONS = [
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_STRUCT.FIELD,
            # Field selectors need nested schema evidence, not a scalar alias.
            projection_rule=ProjectionRule("option", "contextual", value="field_name"),
            substrait_uri=MountainashExtension.STRUCT,
            substrait_name="struct_field",
            is_extension=True,
            options=("field_name",),
            protocol_method=MountainAshScalarStructExpressionSystemProtocol.struct_field,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_STRUCT.CAST,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.STRUCT,
            substrait_name="cast_struct",
            is_extension=True,
            options=("dtype", "field_names", "failure_behavior"),
            protocol_method=MountainAshScalarStructExpressionSystemProtocol.cast_struct,
        ),
    ]

    # ========================================
    # Mountainash List Extensions
    # ========================================

    MOUNTAINASH_LIST_FUNCTIONS = [
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_LIST.ELEMENT,
            projection_rule=ProjectionRule(
                "requires_alias", "single",
                reason="A list element has no source-column name outside its enclosing list",
            ),
            substrait_uri=MountainashExtension.LIST,
            substrait_name="list_element",
            is_extension=True,
            protocol_method=MountainAshScalarListExpressionSystemProtocol.list_element,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_LIST.PARSE,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.LIST,
            substrait_name="parse_list",
            is_extension=True,
            options=("item_type", "delimiter", "failure_behavior"),
            protocol_method=MountainAshScalarListExpressionSystemProtocol.parse_list,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_LIST.CAST_ITEMS,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.LIST,
            substrait_name="cast_list_items",
            is_extension=True,
            options=("dtype", "failure_behavior"),
            protocol_method=MountainAshScalarListExpressionSystemProtocol.cast_list_items,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_LIST.SUM,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.LIST, substrait_name="list_sum", is_extension=True,
            protocol_method=MountainAshScalarListExpressionSystemProtocol.list_sum,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_LIST.MIN,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.LIST, substrait_name="list_min", is_extension=True,
            protocol_method=MountainAshScalarListExpressionSystemProtocol.list_min,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_LIST.MAX,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.LIST, substrait_name="list_max", is_extension=True,
            protocol_method=MountainAshScalarListExpressionSystemProtocol.list_max,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_LIST.MEAN,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.LIST, substrait_name="list_mean", is_extension=True,
            protocol_method=MountainAshScalarListExpressionSystemProtocol.list_mean,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_LIST.LEN,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.LIST, substrait_name="list_len", is_extension=True,
            protocol_method=MountainAshScalarListExpressionSystemProtocol.list_len,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_LIST.CONTAINS,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.LIST, substrait_name="list_contains", is_extension=True,
            protocol_method=MountainAshScalarListExpressionSystemProtocol.list_contains,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_LIST.T_CONTAINS,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.LIST, substrait_name="list_t_contains", is_extension=True,
            protocol_method=MountainAshScalarListExpressionSystemProtocol.list_t_contains,
            options=("item_unknown_values",),
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_LIST.SORT,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.LIST, substrait_name="list_sort", is_extension=True,
            options=("descending",),
            protocol_method=MountainAshScalarListExpressionSystemProtocol.list_sort,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_LIST.UNIQUE,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.LIST, substrait_name="list_unique", is_extension=True,
            protocol_method=MountainAshScalarListExpressionSystemProtocol.list_unique,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_LIST.EXPLODE,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.LIST, substrait_name="list_explode", is_extension=True,
            protocol_method=MountainAshScalarListExpressionSystemProtocol.list_explode,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_LIST.JOIN,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.LIST, substrait_name="list_join", is_extension=True,
            options=("separator",),
            protocol_method=MountainAshScalarListExpressionSystemProtocol.list_join,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_LIST.GET,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.LIST, substrait_name="list_get", is_extension=True,
            options=("index",),
            protocol_method=MountainAshScalarListExpressionSystemProtocol.list_get,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_LIST.ALL,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.LIST, substrait_name="list_all", is_extension=True,
            protocol_method=MountainAshScalarListExpressionSystemProtocol.list_all,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_LIST.ANY,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.LIST, substrait_name="list_any", is_extension=True,
            protocol_method=MountainAshScalarListExpressionSystemProtocol.list_any,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_LIST.DROP_NULLS,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.LIST, substrait_name="list_drop_nulls", is_extension=True,
            protocol_method=MountainAshScalarListExpressionSystemProtocol.list_drop_nulls,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_LIST.MEDIAN,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.LIST, substrait_name="list_median", is_extension=True,
            protocol_method=MountainAshScalarListExpressionSystemProtocol.list_median,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_LIST.STD,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.LIST, substrait_name="list_std", is_extension=True,
            options=("ddof",),
            protocol_method=MountainAshScalarListExpressionSystemProtocol.list_std,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_LIST.VAR,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.LIST, substrait_name="list_var", is_extension=True,
            options=("ddof",),
            protocol_method=MountainAshScalarListExpressionSystemProtocol.list_var,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_LIST.N_UNIQUE,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.LIST, substrait_name="list_n_unique", is_extension=True,
            protocol_method=MountainAshScalarListExpressionSystemProtocol.list_n_unique,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_LIST.COUNT_MATCHES,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.LIST, substrait_name="list_count_matches", is_extension=True,
            protocol_method=MountainAshScalarListExpressionSystemProtocol.list_count_matches,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_LIST.ITEM,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.LIST, substrait_name="list_item", is_extension=True,
            options=("index",),
            protocol_method=MountainAshScalarListExpressionSystemProtocol.list_item,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_LIST.REVERSE,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.LIST, substrait_name="list_reverse", is_extension=True,
            protocol_method=MountainAshScalarListExpressionSystemProtocol.list_reverse,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_LIST.HEAD,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.LIST, substrait_name="list_head", is_extension=True,
            protocol_method=MountainAshScalarListExpressionSystemProtocol.list_head,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_LIST.TAIL,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.LIST, substrait_name="list_tail", is_extension=True,
            protocol_method=MountainAshScalarListExpressionSystemProtocol.list_tail,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_LIST.SLICE,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.LIST, substrait_name="list_slice", is_extension=True,
            options=("length",),
            protocol_method=MountainAshScalarListExpressionSystemProtocol.list_slice,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_LIST.GATHER,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.LIST, substrait_name="list_gather", is_extension=True,
            options=("null_on_oob",),
            protocol_method=MountainAshScalarListExpressionSystemProtocol.list_gather,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_LIST.GATHER_EVERY,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.LIST, substrait_name="list_gather_every", is_extension=True,
            options=("offset",),
            protocol_method=MountainAshScalarListExpressionSystemProtocol.list_gather_every,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_LIST.SHIFT,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.LIST, substrait_name="list_shift", is_extension=True,
            protocol_method=MountainAshScalarListExpressionSystemProtocol.list_shift,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_LIST.DIFF,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.LIST, substrait_name="list_diff", is_extension=True,
            options=("n", "null_behavior"),
            protocol_method=MountainAshScalarListExpressionSystemProtocol.list_diff,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_LIST.SET_UNION,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.LIST, substrait_name="list_set_union", is_extension=True,
            protocol_method=MountainAshScalarListExpressionSystemProtocol.list_set_union,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_LIST.SET_INTERSECTION,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.LIST, substrait_name="list_set_intersection", is_extension=True,
            protocol_method=MountainAshScalarListExpressionSystemProtocol.list_set_intersection,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_LIST.SET_DIFFERENCE,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.LIST, substrait_name="list_set_difference", is_extension=True,
            protocol_method=MountainAshScalarListExpressionSystemProtocol.list_set_difference,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_LIST.SET_SYMMETRIC_DIFFERENCE,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.LIST, substrait_name="list_set_symmetric_difference", is_extension=True,
            protocol_method=MountainAshScalarListExpressionSystemProtocol.list_set_symmetric_difference,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_LIST.CONCAT,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.LIST, substrait_name="list_concat", is_extension=True,
            protocol_method=MountainAshScalarListExpressionSystemProtocol.list_concat,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_LIST.FILTER,
            # The predicate is evaluated on elements, not top-level columns.
            projection_rule=ProjectionRule("operand", "contextual", operand=0),
            substrait_uri=MountainashExtension.LIST, substrait_name="list_filter", is_extension=True,
            protocol_method=MountainAshScalarListExpressionSystemProtocol.list_filter,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_LIST.TO_STRUCT,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.LIST, substrait_name="list_to_struct", is_extension=True,
            options=("n_field_strategy", "fields", "upper_bound"),
            protocol_method=MountainAshScalarListExpressionSystemProtocol.list_to_struct,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_LIST.TO_ARRAY,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.LIST, substrait_name="list_to_array", is_extension=True,
            options=("width",),
            protocol_method=MountainAshScalarListExpressionSystemProtocol.list_to_array,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_LIST.ARG_MIN,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.LIST, substrait_name="list_arg_min", is_extension=True,
            protocol_method=MountainAshScalarListExpressionSystemProtocol.list_arg_min,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_LIST.ARG_MAX,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.LIST, substrait_name="list_arg_max", is_extension=True,
            protocol_method=MountainAshScalarListExpressionSystemProtocol.list_arg_max,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_LIST.SAMPLE,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.LIST, substrait_name="list_sample", is_extension=True,
            options=("fraction", "with_replacement", "shuffle", "seed"),
            protocol_method=MountainAshScalarListExpressionSystemProtocol.list_sample,
        ),
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_LIST.AGG,
            # The aggregate body has its own element-evaluation context.
            projection_rule=ProjectionRule("operand", "contextual", operand=0),
            substrait_uri=MountainashExtension.LIST, substrait_name="list_agg", is_extension=True,
            protocol_method=MountainAshScalarListExpressionSystemProtocol.list_agg,
        ),
    ]

    # ========================================
    # Mountainash Aggregate Extensions
    # ========================================

    MOUNTAINASH_AGGREGATE_FUNCTIONS = [
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_AGGREGATE.COUNT_DISTINCT,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.AGGREGATE,
            substrait_name="n_unique",
            is_extension=True,
            protocol_method=MountainashExtensionAggregateExpressionSystemProtocol.n_unique,
        ),
    ]

    # ========================================
    # Mountainash Comparison Extensions
    # ========================================

    MOUNTAINASH_COMPARISON_FUNCTIONS = [
        ExpressionFunctionDef(
            function_key=FKEY_MOUNTAINASH_SCALAR_COMPARISON.IS_DUPLICATED,
            projection_rule=PROPAGATE_FIRST,
            substrait_uri=MountainashExtension.COMPARISON,
            substrait_name="is_duplicated",
            is_extension=True,
            protocol_method=MountainAshScalarComparisonExpressionSystemProtocol.is_duplicated,
        ),
    ]

    # ========================================
    # Register All Functions
    # ========================================

    # These named builtin groups have been audited as expression builders.
    # Future or custom registry entries are not included by this declaration.
    audited_groups = (
        SCALAR_COMPARISON_FUNCTIONS,
        SCALAR_BOOLEAN_FUNCTIONS,
        SCALAR_ARITHMETIC_FUNCTIONS,
        SCALAR_STRING_FUNCTIONS,
        SCALAR_DATETIME_FUNCTIONS,
        SCALAR_SET_FUNCTIONS,
        SCALAR_ROUNDING_FUNCTIONS,
        SCALAR_LOGARITHMIC_FUNCTIONS,
        SCALAR_AGGREGATE_FUNCTIONS,
        WINDOW_ARITHMETIC_FUNCTIONS,
        MOUNTAINASH_WINDOW_FUNCTIONS,
        CAST_FUNCTIONS,
        CONDITIONAL_FUNCTIONS,
        TERNARY_FUNCTIONS,
        MOUNTAINASH_ARITHMETIC_FUNCTIONS,
        MOUNTAINASH_VALUE_FUNCTIONS,
        MOUNTAINASH_DATETIME_FUNCTIONS,
        MOUNTAINASH_NULL_FUNCTIONS,
        MOUNTAINASH_NAME_FUNCTIONS,
        MOUNTAINASH_CATEGORICAL_FUNCTIONS,
        MOUNTAINASH_GEOSPATIAL_FUNCTIONS,
        MOUNTAINASH_STRUCT_FUNCTIONS,
        MOUNTAINASH_LIST_FUNCTIONS,
        MOUNTAINASH_AGGREGATE_FUNCTIONS,
        MOUNTAINASH_COMPARISON_FUNCTIONS,
    )
    from dataclasses import replace
    from mountainash.core.lowering_reuse import REPEATABLE

    return tuple(
        replace(function, lowering=REPEATABLE)
        for group in audited_groups
        for function in group
    )


def register_all_functions() -> None:
    """Register the existing audited builtin definition groups."""
    for function in _builtin_function_definitions():
        FunctionRegistry.register(function)
