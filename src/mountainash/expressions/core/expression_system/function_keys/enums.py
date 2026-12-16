"""Substrait-aligned function ENUMs.

This module defines all function identifiers as ENUMs organized by Substrait extension category.
ENUM values correspond to Substrait function names where applicable.

Usage:
    from ..substrait_nodes.enums import SUBSTRAIT_COMPARISON, SUBSTRAIT_BOOLEAN

    node = ScalarFunctionNode(
        function=SUBSTRAIT_COMPARISON.EQ,  # ENUM instead of string!
        arguments=[left_node, right_node],
    )
"""

from __future__ import annotations

from enum import Enum, auto
from typing import Union



# =============================================================================
# Substrait Extension URIs
# =============================================================================

class SubstraitExtension:
    """Substrait extension URIs for serialization."""

    SCALAR_AGGREGATE = "https://github.com/substrait-io/substrait/blob/main/extensions/functions_aggregate.yaml"
    SCALAR_ARITHMETIC = "https://github.com/substrait-io/substrait/blob/main/extensions/functions_arithmetic.yaml"
    SCALAR_BOOLEAN = "https://github.com/substrait-io/substrait/blob/main/extensions/functions_boolean.yaml"
    SCALAR_COMPARISON = "https://github.com/substrait-io/substrait/blob/main/extensions/functions_comparison.yaml"
    SCALAR_DATETIME = "https://github.com/substrait-io/substrait/blob/main/extensions/functions_datetime.yaml"
    SCALAR_GEOMETRY = "https://github.com/substrait-io/substrait/blob/main/extensions/functions_geometry.yaml"
    SCALAR_LOGARITHMIC = "https://github.com/substrait-io/substrait/blob/main/extensions/functions_logarithmic.yaml"
    SCALAR_ROUNDING = "https://github.com/substrait-io/substrait/blob/main/extensions/functions_rounding.yaml"
    SCALAR_SET = "https://github.com/substrait-io/substrait/blob/main/extensions/functions_set.yaml"
    SCALAR_STRING = "https://github.com/substrait-io/substrait/blob/main/extensions/functions_string.yaml"


class MountainashExtension:
    """Mountainash custom extension URIs - stored in /extensions/ directory."""

    TERNARY = "file://extensions/functions_ternary.yaml"
    DATETIME = "file://extensions/functions_datetime.yaml"
    NULL = "file://extensions/functions_null.yaml"
    NAME = "file://extensions/functions_name.yaml"
    ARITHMETIC = "file://extensions/functions_arithmetic.yaml"
    COMPARISON = "file://extensions/functions_comparison.yaml"
    STRING = "file://extensions/functions_string.yaml"
    WINDOW = "file://extensions/functions_window.yaml"
    STRUCT = "file://extensions/functions_struct.yaml"
    LIST = "file://extensions/functions_list.yaml"
    AGGREGATE = "file://extensions/functions_aggregate.yaml"
    CATEGORICAL = "file://extensions/functions_categorical.yaml"
    BOOLEAN = "file://extensions/functions_boolean.yaml"
    VALUE = "file://extensions/functions_value.yaml"


    GEOSPATIAL = "file://extensions/functions_geospatial.yaml"



class FKEY_SUBSTRAIT_CONDITIONAL(Enum):
    """Substrait comparison functions.

    See: https://substrait.io/extensions/functions_comparison/

    Note: Values match internal function names (registry keys), not Substrait names.
    The FunctionDef stores the Substrait name separately for serialization.
    """

    # Binary comparisons (values match registry names)
    IF_THEN_ELSE = auto()


class FKEY_SUBSTRAIT_FIELD_REFERENCE(Enum):
    """Substrait comparison functions.

    See: https://substrait.io/extensions/functions_comparison/

    Note: Values match internal function names (registry keys), not Substrait names.
    The FunctionDef stores the Substrait name separately for serialization.
    """

    # Binary comparisons (values match registry names)
    COL = auto()


class FKEY_SUBSTRAIT_CAST(Enum):
    """Substrait comparison functions.

    See: https://substrait.io/extensions/functions_comparison/

    Note: Values match internal function names (registry keys), not Substrait names.
    The FunctionDef stores the Substrait name separately for serialization.
    """

    # Binary comparisons (values match registry names)
    CAST = auto()


class FKEY_SUBSTRAIT_LITERAL(Enum):
    """Substrait comparison functions.

    See: https://substrait.io/extensions/functions_comparison/

    Note: Values match internal function names (registry keys), not Substrait names.
    The FunctionDef stores the Substrait name separately for serialization.
    """

    # Binary comparisons (values match registry names)
    CAST = auto()


# =============================================================================
# Comparison Functions (Substrait-aligned)
# =============================================================================

class FKEY_SUBSTRAIT_SCALAR_AGGREGATE(Enum):
    """Substrait aggregate functions.

    See: https://substrait.io/extensions/functions_aggregate/

    Note: Values match internal function names (registry keys), not Substrait names.
    The FunctionDef stores the Substrait name separately for serialization.
    """

    # Generic aggregate functions
    COUNT = auto()           # Substrait count(x) — 1-arg overload, counts non-null values
    COUNT_RECORDS = auto()   # Substrait count() — 0-arg overload, counts all records
                             # (both serialize to substrait_name="count" on the wire)
    ANY_VALUE = auto()

    # Arithmetic aggregate functions
    SUM = auto()
    AVG = auto()
    MIN = auto()
    MAX = auto()
    STD_DEV = auto()
    VARIANCE = auto()
    CORR = auto()
    MODE = auto()
    MEDIAN = auto()
    QUANTILE = auto()
    PRODUCT = auto()
    SUM0 = auto()

    # Boolean aggregate functions
    BOOL_AND = auto()
    BOOL_OR = auto()

    # String aggregate functions
    STRING_AGG = auto()




# =============================================================================
# Arithmetic Functions (Substrait-aligned)
# =============================================================================

class FKEY_SUBSTRAIT_SCALAR_ARITHMETIC(Enum):
    """Substrait arithmetic functions.

    See: https://substrait.io/extensions/functions_arithmetic/

    Note: Values match internal function names (registry keys).
    """

    ADD = auto()
    SUBTRACT = auto()
    MULTIPLY = auto()
    DIVIDE = auto()
    MODULO = auto()
    POWER = auto()
    NEGATE = auto()

    ABS = auto()
    SIGN = auto()
    SQRT = auto()
    EXP = auto()
    # LN = auto()

    # Trigonometric
    SIN = auto()
    COS = auto()
    TAN = auto()
    ASIN = auto()
    ACOS = auto()
    ATAN = auto()
    ATAN2 = auto()

    # Hyperbolic
    SINH = auto()
    COSH = auto()
    TANH = auto()
    ASINH = auto()
    ACOSH = auto()
    ATANH = auto()

    # Angular conversion
    RADIANS = auto()
    DEGREES = auto()

    # Bitwise
    BITWISE_NOT = auto()
    BITWISE_AND = auto()
    BITWISE_OR = auto()
    BITWISE_XOR = auto()
    SHIFT_LEFT = auto()
    SHIFT_RIGHT = auto()
    SHIFT_RIGHT_UNSIGNED = auto()

# =============================================================================
# Comparison Functions (Substrait-aligned)
# =============================================================================

class FKEY_SUBSTRAIT_SCALAR_COMPARISON(Enum):
    """Substrait comparison functions.

    See: https://substrait.io/extensions/functions_comparison/

    Note: Values match internal function names (registry keys), not Substrait names.
    The FunctionDef stores the Substrait name separately for serialization.
    """

    # Binary comparisons (values match registry names)
    EQUAL = auto()
    NOT_EQUAL = auto()
    GT = auto()
    LT = auto()
    GTE = auto()
    LTE = auto()
    BETWEEN = auto()

    # Null checks
    IS_NULL = auto()
    IS_NOT_NULL = auto()

    IS_FALSE = auto()
    IS_NOT_FALSE = auto()

    IS_TRUE = auto()
    IS_NOT_TRUE = auto()

    IS_NAN = auto()
    IS_FINITE = auto()
    IS_INFINITE = auto()

    # Coalesce
    NULL_IF = auto()
    COALESCE = auto()
    GREATEST = auto()
    GREATEST_SKIP_NULL = auto()
    LEAST = auto()
    LEAST_SKIP_NULL = auto()


# =============================================================================
# Boolean Functions (Substrait-aligned)
# =============================================================================

class FKEY_SUBSTRAIT_SCALAR_BOOLEAN(Enum):
    """Substrait boolean functions.

    See: https://substrait.io/extensions/functions_boolean/

    Note: Values match internal function names (registry keys).
    """

    AND = auto()
    OR = auto()
    NOT = auto()
    XOR = auto()
    AND_NOT = auto()
    IS_TRUE = auto()
    IS_FALSE = auto()




# =============================================================================
# String Functions (Substrait-aligned)
# =============================================================================

class FKEY_SUBSTRAIT_SCALAR_STRING(Enum):
    """Substrait string functions.

    See: https://substrait.io/extensions/functions_string/

    Note: Values match internal function names (registry keys).
    """

    # Case conversion
    UPPER = auto()
    LOWER = auto()
    SWAPCASE = auto()
    CAPITALIZE = auto()
    TITLE = auto()
    INITCAP = auto()

    # Trimming
    TRIM = auto()
    LTRIM = auto()
    RTRIM = auto()

    # Padding
    LPAD = auto()
    RPAD = auto()
    CENTER = auto()

    # Substring operations
    SUBSTRING = auto()
    LEFT = auto()
    RIGHT = auto()
    REPLACE = auto()
    REPLACE_SLICE = auto()
    CONCAT = auto()
    CONCAT_WS = auto()
    SPLIT = auto()
    REPEAT = auto()
    REVERSE = auto()

    # String info
    CHAR_LENGTH = auto()
    BIT_LENGTH = auto()
    OCTET_LENGTH = auto()

    # Search
    STRPOS = auto()
    COUNT_SUBSTRING = auto()

    # Pattern matching
    CONTAINS = auto()
    STARTS_WITH = auto()
    ENDS_WITH = auto()
    LIKE = auto()

    # Regex
    REGEXP_MATCH = auto()
    REGEXP_MATCH_ALL = auto()
    REGEXP_CONTAINS = auto()
    REGEXP_REPLACE = auto()
    REGEXP_SPLIT = auto()
    REGEXP_COUNT = auto()
    REGEXP_STRPOS = auto()



# =============================================================================
# Datetime Functions (Substrait-aligned)
# =============================================================================

class FKEY_SUBSTRAIT_SCALAR_LOGARITHMIC(Enum):
    """Substrait datetime functions.

    See: https://substrait.io/extensions/functions_datetime/

    Note: Values match internal function names (registry keys).
    """

    # Extraction
    LOG = auto()
    LOG10 = auto()
    LOG2 = auto()
    LOGB = auto()
    LOG1P = auto()

# =============================================================================
# Datetime Functions (Substrait-aligned)
# =============================================================================

class FKEY_SUBSTRAIT_SCALAR_SET(Enum):
    """Substrait datetime functions.

    See: https://substrait.io/extensions/functions_datetime/

    Note: Values match internal function names (registry keys).
    """

    # Extraction
    INDEX_IN = auto()


# =============================================================================
# Datetime Functions (Substrait-aligned)
# =============================================================================

class FKEY_SUBSTRAIT_SCALAR_ROUNDING(Enum):
    """Substrait datetime functions.

    See: https://substrait.io/extensions/functions_datetime/

    Note: Values match internal function names (registry keys).
    """

    # Extraction
    CEIL = auto()
    FLOOR = auto()
    ROUND = auto()

# =============================================================================
# Datetime Functions (Substrait-aligned)
# =============================================================================

class SUBSTRAIT_ARITHMETIC_WINDOW(Enum):
    """Substrait window functions from functions_arithmetic.yaml.

    See: https://substrait.io/extensions/functions_arithmetic/

    These are window-specific functions (rank, row_number, lag, etc.)
    as distinct from scalar or aggregate functions.
    """

    ROW_NUMBER = auto()
    RANK = auto()
    DENSE_RANK = auto()
    PERCENT_RANK = auto()
    CUME_DIST = auto()
    NTILE = auto()
    FIRST_VALUE = auto()
    LAST_VALUE = auto()
    NTH_VALUE = auto()
    LEAD = auto()
    LAG = auto()


class FKEY_MOUNTAINASH_WINDOW(Enum):
    """mountainash extension window functions.

    Not part of the Substrait spec — mountainash-specific operations.
    """

    RANK_AVERAGE = auto()
    RANK_MAX = auto()
    CUM_SUM = auto()
    CUM_MAX = auto()
    CUM_MIN = auto()
    CUM_COUNT = auto()
    CUM_PROD = auto()
    DIFF = auto()
    FORWARD_FILL = auto()
    BACKWARD_FILL = auto()


class FKEY_SUBSTRAIT_SCALAR_DATETIME(Enum):
    """Substrait datetime functions.

    See: https://substrait.io/extensions/functions_datetime/

    Note: Values match internal function names (registry keys).
    """

    # Extraction
    EXTRACT = auto()
    EXTRACT_BOOLEAN = auto()

    # Timezone
    LOCAL_TIMESTAMP = auto()

    # Arithmetic
    ADD_INTERVALS = auto()

    # Rounding
    ROUND_TEMPORAL = auto()
    ROUND_CALENDAR = auto()

    # Migrated from mountainash namespace — catalog functions_datetime.yaml ops
    ASSUME_TIMEZONE = auto()
    STRFTIME = auto()
    STRPTIME_DATE = auto()
    STRPTIME_TIMESTAMP = auto()


class FKEY_MOUNTAINASH_SCALAR_DATETIME(Enum):
    """Mountainash datetime functions.

    Note: Values match internal function names (registry keys).
    """

    # Extraction - Basic
    EXTRACT_YEAR = auto()
    EXTRACT_MONTH = auto()
    EXTRACT_DAY = auto()
    EXTRACT_HOUR = auto()
    EXTRACT_MINUTE = auto()
    EXTRACT_SECOND = auto()
    EXTRACT_MILLISECOND = auto()
    EXTRACT_MICROSECOND = auto()
    EXTRACT_NANOSECOND = auto()

    # Extraction - Calendar
    EXTRACT_QUARTER = auto()
    EXTRACT_DAY_OF_YEAR = auto()
    EXTRACT_WEEKDAY = auto()
    EXTRACT_WEEK = auto()
    EXTRACT_ISO_YEAR = auto()

    # Extraction - Special
    EXTRACT_UNIX_TIME = auto()
    EXTRACT_TIMEZONE_OFFSET = auto()

    # Boolean Extraction
    IS_LEAP_YEAR = auto()
    IS_DST = auto()

    # Addition
    ADD_YEARS = auto()
    ADD_MONTHS = auto()
    ADD_DAYS = auto()
    ADD_HOURS = auto()
    ADD_MINUTES = auto()
    ADD_SECONDS = auto()
    ADD_MILLISECONDS = auto()
    ADD_MICROSECONDS = auto()

    # Difference
    DIFF_YEARS = auto()
    DIFF_MONTHS = auto()
    DIFF_DAYS = auto()
    DIFF_HOURS = auto()
    DIFF_MINUTES = auto()
    DIFF_SECONDS = auto()
    DIFF_MILLISECONDS = auto()

    # Truncation / Rounding
    TRUNCATE = auto()
    ROUND = auto()
    CEIL = auto()
    FLOOR = auto()

    # Timezone
    TO_TIMEZONE = auto()

    # Snapshot
    TODAY = auto()
    NOW = auto()

    # Component extraction
    DATE = auto()
    TIME = auto()

    # Calendar helpers
    MONTH_START = auto()
    MONTH_END = auto()
    DAYS_IN_MONTH = auto()

    # Legacy
    OFFSET_BY = auto()

    # Duration extraction (total elapsed)
    TOTAL_SECONDS = auto()
    TOTAL_MINUTES = auto()
    TOTAL_MILLISECONDS = auto()
    TOTAL_MICROSECONDS = auto()
    TOTAL_DAYS = auto()
    TOTAL_HOURS = auto()
    TOTAL_NANOSECONDS = auto()
    # Frictionless temporal parsing
    PARSE_DEFAULT = auto()
    PARSE_XSD_DURATION = auto()
    PARSE_XSD_PARTIAL_DATE = auto()
    PARSE_TEMPORAL_ANY = auto()


# =============================================================================
# Mountainash Custom Extensions
# =============================================================================

class FKEY_MOUNTAINASH_SCALAR_ARITHMETIC(Enum):
    """Mountainash arithmetic extensions not in Substrait."""

    FLOOR_DIVIDE = "floor_divide"
    SUM_HORIZONTAL = "sum_horizontal"


class FKEY_MOUNTAINASH_SCALAR_COMPARISON(Enum):
    """Mountainash comparison extensions not in Substrait."""

    IS_CLOSE = "is_close"
    EQ_MISSING = "eq_missing"
    NE_MISSING = "ne_missing"
    IS_DUPLICATED = "is_duplicated"


class FKEY_MOUNTAINASH_SCALAR_BOOLEAN(Enum):
    """Mountainash boolean extensions not in Substrait."""

    XOR_PARITY = "xor_parity"
    PARSE_TOKENS = "parse_tokens"

class FKEY_MOUNTAINASH_SCALAR_VALUE(Enum):
    """Mountainash scalar-domain classification and projection functions."""

    VALUE_KIND = "value_kind"
    BOOLEAN_VALUE = "boolean_value"
    TEXT_VALUE = "text_value"
    DECIMAL_CAST = "decimal_cast"
    DECIMAL_RESCALE_ROUND = "decimal_rescale_round"


class FKEY_MOUNTAINASH_SCALAR_AGGREGATE(Enum):
    """Mountainash aggregate extensions not in Substrait."""

    COUNT_DISTINCT = auto()


class FKEY_MOUNTAINASH_SCALAR_STRING(Enum):
    """Mountainash string extensions not in Substrait.

    Substrait has no regexp_contains primitive — its CONTAINS is literal-only
    per spec. REGEX_CONTAINS is a mountainash extension implemented natively
    by each backend (polars str.contains literal=False, ibis re_search,
    narwhals str.contains).
    """

    REGEX_CONTAINS = "regex_contains"
    STRIP_SUFFIX = "strip_suffix"
    TO_TIME = "to_time"
    TO_INTEGER = "to_integer"
    JSON_DECODE = "json_decode"
    JSON_PATH_MATCH = "json_path_match"
    ENCODE = "encode"
    DECODE = "decode"
    EXTRACT_GROUPS = "extract_groups"


class FKEY_MOUNTAINASH_NULL(Enum):
    """Mountainash null handling functions.

    Note: IS_NULL and IS_NOT_NULL are in SUBSTRAIT_COMPARISON.
    These are additional null-related functions.
    """

    FILL_NULL = "fill_null"
    NULL_IF = "null_if"
    ALWAYS_NULL = "always_null"
    FILL_NAN = "fill_nan"


class FKEY_MOUNTAINASH_NAME(Enum):
    """Mountainash column naming operations."""

    ALIAS = "alias"
    PREFIX = "prefix"
    SUFFIX = "suffix"
    NAME_TO_UPPER = "name_to_upper"
    NAME_TO_LOWER = "name_to_lower"


class FKEY_MOUNTAINASH_SCALAR_SET(Enum):
    """Mountainash set operations extending Substrait index_in."""

    IS_IN = "is_in"
    IS_NOT_IN = "is_not_in"


class FKEY_MOUNTAINASH_SCALAR_STRUCT(Enum):
    """Mountainash struct operations."""

    FIELD = auto()
    CAST = auto()

class FKEY_MOUNTAINASH_SCALAR_CATEGORICAL(Enum):
    """Mountainash categorical operations."""

    CAST = auto()

class FKEY_MOUNTAINASH_SCALAR_GEOSPATIAL(Enum):
    """Mountainash geospatial operations."""

    PARSE_GEOPOINT = auto()
    PARSE_GEOJSON = auto()
    SERIALIZE_GEOJSON = auto()

class FKEY_MOUNTAINASH_SCALAR_LIST(Enum):
    """Mountainash list operations."""

    PARSE = auto()
    CAST_ITEMS = auto()
    SUM = auto()
    MIN = auto()
    MAX = auto()
    MEAN = auto()
    LEN = auto()
    CONTAINS = auto()
    T_CONTAINS = auto()
    SORT = auto()
    UNIQUE = auto()
    EXPLODE = auto()
    JOIN = auto()
    GET = auto()
    ALL = auto()
    ANY = auto()
    DROP_NULLS = auto()
    MEDIAN = auto()
    STD = auto()
    VAR = auto()
    N_UNIQUE = auto()
    COUNT_MATCHES = auto()
    ITEM = auto()
    REVERSE = auto()
    HEAD = auto()
    TAIL = auto()
    SLICE = auto()
    GATHER = auto()
    GATHER_EVERY = auto()
    SHIFT = auto()
    DIFF = auto()
    SET_UNION = auto()
    SET_INTERSECTION = auto()
    SET_DIFFERENCE = auto()
    SET_SYMMETRIC_DIFFERENCE = auto()
    CONCAT = auto()
    FILTER = auto()
    TO_STRUCT = auto()
    TO_ARRAY = auto()
    ARG_MIN = auto()
    ARG_MAX = auto()
    SAMPLE = auto()
    AGG = auto()
    ELEMENT = auto()


class FKEY_MOUNTAINASH_SCALAR_TERNARY(Enum):
    """Mountainash ternary logic operations.

    Ternary logic uses three values:
    - TRUE (1): Definitely true
    - UNKNOWN (0): Cannot determine
    - FALSE (-1): Definitely false
    """

    # Comparison
    T_EQ = "t_eq"
    T_NE = "t_ne"
    T_GT = "t_gt"
    T_LT = "t_lt"
    T_GE = "t_ge"
    T_LE = "t_le"
    T_IS_IN = "t_is_in"
    T_IS_NOT_IN = "t_is_not_in"

    # Logical
    T_AND = "t_and"
    T_OR = "t_or"
    T_NOT = "t_not"
    T_XOR = "t_xor"
    T_XOR_PARITY = "t_xor_parity"

    # Booleanizers
    IS_TRUE = "ternary_is_true"
    IS_FALSE = "ternary_is_false"
    IS_UNKNOWN = "ternary_is_unknown"
    IS_KNOWN = "ternary_is_known"
    MAYBE_TRUE = "ternary_maybe_true"
    MAYBE_FALSE = "ternary_maybe_false"

    # Conversion
    TO_TERNARY = "to_ternary"
    TERNARY_OPERAND = "ternary_operand"

    # Constants
    ALWAYS_TRUE = "always_true"
    ALWAYS_FALSE = "always_false"
    ALWAYS_UNKNOWN = "always_unknown"

    # Helper
    COLLECT_VALUES = "collect_values"


# =============================================================================
# Ternary Function Categories (Single Source of Truth)
# =============================================================================

# Terminal ternary functions (return boolean, safe to use directly in filters)
MOUNTAINASH_TERNARY_TERMINAL = frozenset({
    FKEY_MOUNTAINASH_SCALAR_TERNARY.IS_TRUE,
    FKEY_MOUNTAINASH_SCALAR_TERNARY.IS_FALSE,
    FKEY_MOUNTAINASH_SCALAR_TERNARY.IS_UNKNOWN,
    FKEY_MOUNTAINASH_SCALAR_TERNARY.IS_KNOWN,
    FKEY_MOUNTAINASH_SCALAR_TERNARY.MAYBE_TRUE,
    FKEY_MOUNTAINASH_SCALAR_TERNARY.MAYBE_FALSE,
})

# Non-terminal ternary functions (return -1/0/1, need booleanization for filters)
MOUNTAINASH_TERNARY_NON_TERMINAL = frozenset({
    FKEY_MOUNTAINASH_SCALAR_TERNARY.T_EQ,
    FKEY_MOUNTAINASH_SCALAR_TERNARY.T_NE,
    FKEY_MOUNTAINASH_SCALAR_TERNARY.T_GT,
    FKEY_MOUNTAINASH_SCALAR_TERNARY.T_LT,
    FKEY_MOUNTAINASH_SCALAR_TERNARY.T_GE,
    FKEY_MOUNTAINASH_SCALAR_TERNARY.T_LE,
    FKEY_MOUNTAINASH_SCALAR_TERNARY.T_IS_IN,
    FKEY_MOUNTAINASH_SCALAR_TERNARY.T_IS_NOT_IN,
    FKEY_MOUNTAINASH_SCALAR_TERNARY.T_AND,
    FKEY_MOUNTAINASH_SCALAR_TERNARY.T_OR,
    FKEY_MOUNTAINASH_SCALAR_TERNARY.T_NOT,
    FKEY_MOUNTAINASH_SCALAR_TERNARY.T_XOR,
    FKEY_MOUNTAINASH_SCALAR_TERNARY.T_XOR_PARITY,
    FKEY_MOUNTAINASH_SCALAR_TERNARY.TO_TERNARY,
    FKEY_MOUNTAINASH_SCALAR_TERNARY.TERNARY_OPERAND,
    FKEY_MOUNTAINASH_SCALAR_LIST.T_CONTAINS,
    FKEY_MOUNTAINASH_SCALAR_TERNARY.ALWAYS_TRUE,
    FKEY_MOUNTAINASH_SCALAR_TERNARY.ALWAYS_FALSE,
    FKEY_MOUNTAINASH_SCALAR_TERNARY.ALWAYS_UNKNOWN,
})

# All ternary functions (terminal + non-terminal)
MOUNTAINASH_TERNARY_ALL = MOUNTAINASH_TERNARY_TERMINAL | MOUNTAINASH_TERNARY_NON_TERMINAL


# =============================================================================
# Union Types for Type Hints
# =============================================================================

SubstraitFunction = Union[
    FKEY_SUBSTRAIT_SCALAR_COMPARISON,
    FKEY_SUBSTRAIT_SCALAR_BOOLEAN,
    FKEY_SUBSTRAIT_SCALAR_ARITHMETIC,
    FKEY_SUBSTRAIT_SCALAR_STRING,
    FKEY_SUBSTRAIT_SCALAR_DATETIME,
]

MountainashFunction = Union[
    FKEY_MOUNTAINASH_NULL,
    FKEY_MOUNTAINASH_NAME,
    FKEY_MOUNTAINASH_SCALAR_AGGREGATE,
    FKEY_MOUNTAINASH_SCALAR_ARITHMETIC,
    FKEY_MOUNTAINASH_SCALAR_BOOLEAN,
    FKEY_MOUNTAINASH_SCALAR_VALUE,
    FKEY_MOUNTAINASH_SCALAR_STRING,
    FKEY_MOUNTAINASH_SCALAR_COMPARISON,
    FKEY_MOUNTAINASH_SCALAR_TERNARY,
    FKEY_MOUNTAINASH_SCALAR_DATETIME,
    FKEY_MOUNTAINASH_SCALAR_LIST,
    FKEY_MOUNTAINASH_SCALAR_STRUCT,
    FKEY_MOUNTAINASH_SCALAR_SET,
    FKEY_MOUNTAINASH_SCALAR_CATEGORICAL,
    FKEY_MOUNTAINASH_SCALAR_GEOSPATIAL,
    FKEY_MOUNTAINASH_WINDOW,
]

# All function enums
FunctionEnum = Union[SubstraitFunction, MountainashFunction]


# =============================================================================
# Exports
# =============================================================================

__all__ = [
    # Extension URIs
    "SubstraitExtension",
    "MountainashExtension",
    # Core function keys
    "FKEY_SUBSTRAIT_CONDITIONAL",
    "FKEY_SUBSTRAIT_FIELD_REFERENCE",
    "FKEY_SUBSTRAIT_CAST",
    "FKEY_SUBSTRAIT_LITERAL",
    # Substrait scalar function keys
    "FKEY_SUBSTRAIT_SCALAR_AGGREGATE",
    "FKEY_SUBSTRAIT_SCALAR_ARITHMETIC",
    "FKEY_SUBSTRAIT_SCALAR_BOOLEAN",
    "FKEY_SUBSTRAIT_SCALAR_COMPARISON",
    "FKEY_SUBSTRAIT_SCALAR_DATETIME",
    "FKEY_SUBSTRAIT_SCALAR_LOGARITHMIC",
    "FKEY_SUBSTRAIT_SCALAR_ROUNDING",
    "FKEY_SUBSTRAIT_SCALAR_SET",
    "FKEY_SUBSTRAIT_SCALAR_STRING",
    "SUBSTRAIT_ARITHMETIC_WINDOW",
    # Mountainash extensions
    "FKEY_MOUNTAINASH_SCALAR_AGGREGATE",
    "FKEY_MOUNTAINASH_SCALAR_ARITHMETIC",
    "FKEY_MOUNTAINASH_SCALAR_BOOLEAN",
    "FKEY_MOUNTAINASH_SCALAR_VALUE",
    "FKEY_MOUNTAINASH_SCALAR_STRING",
    "FKEY_MOUNTAINASH_SCALAR_COMPARISON",
    "FKEY_MOUNTAINASH_SCALAR_DATETIME",
    "FKEY_MOUNTAINASH_SCALAR_LIST",
    "FKEY_MOUNTAINASH_SCALAR_STRUCT",
    "FKEY_MOUNTAINASH_SCALAR_CATEGORICAL",
    "FKEY_MOUNTAINASH_SCALAR_GEOSPATIAL",
    "FKEY_MOUNTAINASH_SCALAR_SET",
    "FKEY_MOUNTAINASH_NAME",
    "FKEY_MOUNTAINASH_SCALAR_TERNARY",
    "FKEY_MOUNTAINASH_NULL",
    # Ternary function categories (single source of truth)
    "MOUNTAINASH_TERNARY_TERMINAL",
    "MOUNTAINASH_TERNARY_NON_TERMINAL",
    "MOUNTAINASH_TERNARY_ALL",
    # Type unions
    "SubstraitFunction",
    "MountainashFunction",
    "FunctionEnum",
]
