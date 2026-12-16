"""Argument channel tests for arithmetic operations."""
from __future__ import annotations

import math

import pytest
import polars as pl
import pyarrow as pa
import duckdb as _duckdb

import mountainash as ma
from mountainash.core.constants import CONST_BACKEND
from mountainash.core.errors import InvalidOptionValueError
from mountainash.core.types import BackendCapabilityError

from mountainash.expressions.core.expression_system.function_keys.enums import (
    FKEY_SUBSTRAIT_SCALAR_ARITHMETIC as FK_ARITH,
    FKEY_MOUNTAINASH_SCALAR_ARITHMETIC as FK_MA_ARITH,
)
from expressions.argument_types.conftest import ALL_BACKENDS, make_df
from expressions.argument_types._option_helpers import OptionSpec, option_result
from expressions.argument_types.option_disposition import (
    INVALID_OPTION_VALUE,
    OPTION_DISPOSITIONS,
    InvalidOptionRejection,
    OptionCell,
    param_taxonomy,
)
from fixtures.call_expectations import expect_call_failure
from expressions.argument_types._test_template import (INPUT_TYPES,
OpSpec,
run_argument_matrix, )

TESTED_PARAMS: list[tuple] = [
    (FK_ARITH.ABS, "x"),
    (FK_ARITH.ACOS, "x"),
    (FK_ARITH.ACOSH, "x"),
    (FK_ARITH.ADD, "x"),
    (FK_ARITH.ADD, "y"),
    (FK_ARITH.ASIN, "x"),
    (FK_ARITH.ASINH, "x"),
    (FK_ARITH.ATAN, "x"),
    (FK_ARITH.ATAN2, "x"),
    (FK_ARITH.ATAN2, "y"),
    (FK_ARITH.ATANH, "x"),
    (FK_ARITH.BITWISE_AND, "x"),
    (FK_ARITH.BITWISE_AND, "y"),
    (FK_ARITH.BITWISE_NOT, "x"),
    (FK_ARITH.BITWISE_OR, "x"),
    (FK_ARITH.BITWISE_OR, "y"),
    (FK_ARITH.BITWISE_XOR, "x"),
    (FK_ARITH.BITWISE_XOR, "y"),
    (FK_ARITH.COS, "x"),
    (FK_ARITH.COSH, "x"),
    (FK_ARITH.DEGREES, "x"),
    (FK_ARITH.DIVIDE, "x"),
    (FK_ARITH.DIVIDE, "y"),
    (FK_ARITH.EXP, "x"),
    ("factorial", "n"),
    (FK_MA_ARITH.FLOOR_DIVIDE, "x"),
    (FK_MA_ARITH.FLOOR_DIVIDE, "y"),
    (FK_MA_ARITH.SUM_HORIZONTAL, "operands"),
    (FK_ARITH.MODULO, "x"),
    (FK_ARITH.MODULO, "y"),
    (FK_ARITH.MULTIPLY, "x"),
    (FK_ARITH.MULTIPLY, "y"),
    (FK_ARITH.NEGATE, "x"),
    (FK_ARITH.POWER, "x"),
    (FK_ARITH.POWER, "y"),
    (FK_ARITH.RADIANS, "x"),
    (FK_ARITH.SHIFT_LEFT, "base"),
    (FK_ARITH.SHIFT_LEFT, "shift"),
    (FK_ARITH.SHIFT_RIGHT, "base"),
    (FK_ARITH.SHIFT_RIGHT, "shift"),
    (FK_ARITH.SHIFT_RIGHT_UNSIGNED, "base"),
    (FK_ARITH.SHIFT_RIGHT_UNSIGNED, "shift"),
    (FK_ARITH.SIGN, "x"),
    (FK_ARITH.SIN, "x"),
    (FK_ARITH.SINH, "x"),
    (FK_ARITH.SQRT, "x"),
    (FK_ARITH.SUBTRACT, "x"),
    (FK_ARITH.SUBTRACT, "y"),
    (FK_ARITH.TAN, "x"),
    (FK_ARITH.TANH, "x"),
]




_ARITH_PROTOCOL = "SubstraitScalarArithmeticExpressionSystemProtocol"
_ABS_VALUES = ("ERROR", "SATURATE", "SILENT")
_ABS_PROBE_EXEMPT = {
    (backend, "SILENT")
    for backend in ("polars", "narwhals-polars", "narwhals-pandas", "narwhals-pyarrow")
}
_ABS_PROBE_EXEMPT.add(("ibis", "ERROR"))
_ABS_DECLARED = {
    (backend, value)
    for backend in ALL_BACKENDS
    for value in _ABS_VALUES
    if (backend, value) not in _ABS_PROBE_EXEMPT
}


OPTION_DISPOSITIONS.extend(
    OptionCell(
        FK_ARITH.ABS,
        _ARITH_PROTOCOL,
        "abs",
        "overflow",
        backend,
        value,
        "int8",
        "probe_exempt" if (backend, value) in _ABS_PROBE_EXEMPT else "declared_unsupported",
        (
            "intended-error-path"
            if backend == "ibis" and value == "ERROR"
            else "explicit SILENT selects the native wrapping behavior and is "
            "indistinguishable from omission"
            if (backend, value) in _ABS_PROBE_EXEMPT
            else "native behavior does not implement the requested overflow mode"
        ),
    )
    for backend in ALL_BACKENDS
    for value in _ABS_VALUES
)


def _abs_probe(value: str) -> OptionSpec:
    return OptionSpec(
        FK_ARITH.ABS,
        "overflow",
        value,
        "int8",
        lambda value=value: ma.col("v").abs(overflow=value),
        lambda: ma.col("v").abs(),
        {"v": [-128]},
        schema={"v": pl.Int8},
    )




_SEMANTIC_VALUES = {
    ("acos", "on_domain_error"): ("NAN", "ERROR"),
    ("acosh", "on_domain_error"): ("NAN", "ERROR"),
    ("asin", "on_domain_error"): ("NAN", "ERROR"),
    ("atan2", "on_domain_error"): ("NAN", "ERROR"),
    ("atanh", "on_domain_error"): ("NAN", "ERROR"),
    ("sqrt", "on_domain_error"): ("NAN", "ERROR"),
    ("divide", "on_domain_error"): ("NAN", "NULL", "ERROR"),
    ("divide", "on_division_by_zero"): ("IEEE", "LIMIT", "NULL", "ERROR"),
    ("modulus", "division_type"): ("TRUNCATE", "FLOOR"),
    ("modulus", "on_domain_error"): ("NULL", "ERROR"),
}
_SEMANTIC_FKEYS = {
    "acos": FK_ARITH.ACOS,
    "acosh": FK_ARITH.ACOSH,
    "asin": FK_ARITH.ASIN,
    "atan2": FK_ARITH.ATAN2,
    "atanh": FK_ARITH.ATANH,
    "sqrt": FK_ARITH.SQRT,
    "divide": FK_ARITH.DIVIDE,
    "modulus": FK_ARITH.MODULO,
}
_SEMANTIC_INPUTS = {
    ("acos", "on_domain_error"): ({"v": [2.0]}, {"v": pl.Float64}),
    ("acosh", "on_domain_error"): ({"v": [0.0]}, {"v": pl.Float64}),
    ("asin", "on_domain_error"): ({"v": [2.0]}, {"v": pl.Float64}),
    ("atan2", "on_domain_error"): (
        {"v": [math.nan], "w": [1.0]},
        {"v": pl.Float64, "w": pl.Float64},
    ),
    ("atanh", "on_domain_error"): ({"v": [2.0]}, {"v": pl.Float64}),
    ("sqrt", "on_domain_error"): ({"v": [-1.0]}, {"v": pl.Float64}),
    ("divide", "on_domain_error"): (
        {"v": [math.nan], "w": [1.0]},
        {"v": pl.Float64, "w": pl.Float64},
    ),
    ("divide", "on_division_by_zero"): (
        {"v": [0.0], "w": [0.0]},
        {"v": pl.Float64, "w": pl.Float64},
    ),
    ("modulus", "division_type"): (
        {"v": [-5], "w": [3]},
        {"v": pl.Int64, "w": pl.Int64},
    ),
    ("modulus", "on_domain_error"): (
        {"v": [5], "w": [0]},
        {"v": pl.Int64, "w": pl.Int64},
    ),
}
_SEMANTIC_HONORED = {
    ("acos", "on_domain_error", "polars", "NAN"),
    ("acosh", "on_domain_error", "polars", "NAN"),
    ("asin", "on_domain_error", "polars", "NAN"),
    ("atan2", "on_domain_error", "polars", "NAN"),
    ("atanh", "on_domain_error", "polars", "NAN"),
    ("sqrt", "on_domain_error", "polars", "NAN"),
    ("sqrt", "on_domain_error", "narwhals-polars", "NAN"),
    ("divide", "on_domain_error", "polars", "NAN"),
    ("divide", "on_domain_error", "narwhals-polars", "NAN"),
    ("divide", "on_domain_error", "narwhals-pandas", "NULL"),
    ("divide", "on_division_by_zero", "polars", "IEEE"),
    ("divide", "on_division_by_zero", "narwhals-polars", "IEEE"),
    ("modulus", "division_type", "polars", "FLOOR"),
    ("modulus", "division_type", "narwhals-polars", "FLOOR"),
    ("modulus", "division_type", "narwhals-pandas", "FLOOR"),
    ("modulus", "division_type", "narwhals-pyarrow", "FLOOR"),
    ("modulus", "on_domain_error", "polars", "NULL"),
    ("modulus", "on_domain_error", "narwhals-polars", "NULL"),
    ("modulus", "on_domain_error", "narwhals-pandas", "NULL"),
    ("modulus", "on_domain_error", "narwhals-pyarrow", "NULL"),
    ("acos", "on_domain_error", "ibis", "ERROR"),
    ("asin", "on_domain_error", "ibis", "ERROR"),
    ("sqrt", "on_domain_error", "ibis", "ERROR"),
    ("divide", "on_division_by_zero", "ibis", "IEEE"),
    ("modulus", "division_type", "ibis", "TRUNCATE"),
    ("modulus", "on_domain_error", "ibis", "NULL"),
    ("atan2", "on_domain_error", "ibis", "NAN"),
    ("divide", "on_domain_error", "ibis", "NAN"),
}
_SEMANTIC_UNIMPLEMENTED = {
    (op, "on_domain_error", backend, value)
    for op in {"acos", "acosh", "asin", "atan2", "atanh"}
    for backend in {"narwhals-polars", "narwhals-pandas", "narwhals-pyarrow"}
    for value in _SEMANTIC_VALUES[(op, "on_domain_error")]
} | {
    (op, "on_domain_error", "ibis", value)
    for op in {"acosh", "atanh"}
    for value in _SEMANTIC_VALUES[(op, "on_domain_error")]
}
_SEMANTIC_INTENDED_ERROR = {
    ("acos", "on_domain_error", "ibis", "ERROR"): _duckdb.InvalidInputException,
    ("asin", "on_domain_error", "ibis", "ERROR"): _duckdb.InvalidInputException,
    ("sqrt", "on_domain_error", "ibis", "ERROR"): _duckdb.OutOfRangeException,
}
_SEMANTIC_DECLARED = {
    (op, param, backend, value)
    for (op, param), values in _SEMANTIC_VALUES.items()
    for backend in ALL_BACKENDS
    for value in values
    if (op, param, backend, value)
    not in _SEMANTIC_HONORED | _SEMANTIC_UNIMPLEMENTED
}


def _semantic_expr(op: str, param: str, value: str | None = None):
    kwargs = {} if value is None else {param: value}
    method = getattr(ma.col("v"), op)
    if op in {"atan2", "divide", "modulus"}:
        return method(ma.col("w"), **kwargs)
    return method(**kwargs)


def _semantic_probe(op: str, param: str, value: str) -> OptionSpec:
    data, schema = _SEMANTIC_INPUTS[(op, param)]
    return OptionSpec(
        _SEMANTIC_FKEYS[op],
        param,
        value,
        "int64" if op == "modulus" else "float64",
        lambda: _semantic_expr(op, param, value),
        lambda: _semantic_expr(op, param),
        data,
        schema,
    )


OPTION_DISPOSITIONS.extend(
    OptionCell(
        _SEMANTIC_FKEYS[op],
        _ARITH_PROTOCOL,
        op,
        param,
        backend,
        value,
        "int64" if op == "modulus" else "float64",
        (
            "honored"
            if (op, param, backend, value) in _SEMANTIC_HONORED
            else "declared_unsupported"
        ),
        (
            "intended-error-path"
            if (op, param, backend, value) in _SEMANTIC_INTENDED_ERROR
            else "native backend honors the requested semantic mode"
            if (op, param, backend, value) in _SEMANTIC_HONORED
            else "native behavior does not implement the requested option semantics"
        ),
    )
    for (op, param), values in _SEMANTIC_VALUES.items()
    for backend in ALL_BACKENDS
    for value in values
    if (op, param, backend, value) not in _SEMANTIC_UNIMPLEMENTED
)





_OVERFLOW_SPECS = {
    "add": OptionSpec(
        FK_ARITH.ADD,
        "overflow",
        "",
        "int8",
        lambda: ma.col("v").add(ma.col("w"), overflow=""),
        lambda: ma.col("v").add(ma.col("w")),
        {"v": [127], "w": [1]},
        schema={"v": pl.Int8, "w": pl.Int8},
    ),
    "subtract": OptionSpec(
        FK_ARITH.SUBTRACT,
        "overflow",
        "",
        "int8",
        lambda: ma.col("v").subtract(ma.col("w"), overflow=""),
        lambda: ma.col("v").subtract(ma.col("w")),
        {"v": [-128], "w": [1]},
        schema={"v": pl.Int8, "w": pl.Int8},
    ),
    "multiply": OptionSpec(
        FK_ARITH.MULTIPLY,
        "overflow",
        "",
        "int8",
        lambda: ma.col("v").multiply(ma.col("w"), overflow=""),
        lambda: ma.col("v").multiply(ma.col("w")),
        {"v": [64], "w": [2]},
        schema={"v": pl.Int8, "w": pl.Int8},
    ),
    "divide": OptionSpec(
        FK_ARITH.DIVIDE,
        "overflow",
        "",
        "int8",
        lambda: ma.col("v").divide(ma.col("w"), overflow=""),
        lambda: ma.col("v").divide(ma.col("w")),
        {"v": [-128], "w": [-1]},
        schema={"v": pl.Int8, "w": pl.Int8},
    ),
    "modulus": OptionSpec(
        FK_ARITH.MODULO,
        "overflow",
        "",
        "int8",
        lambda: ma.col("v").modulus(ma.col("w"), overflow=""),
        lambda: ma.col("v").modulus(ma.col("w")),
        {"v": [-128], "w": [-1]},
        schema={"v": pl.Int8, "w": pl.Int8},
    ),
    "negate": OptionSpec(
        FK_ARITH.NEGATE,
        "overflow",
        "",
        "int8",
        lambda: ma.col("v").negate(overflow=""),
        lambda: ma.col("v").negate(),
        {"v": [-128]},
        schema={"v": pl.Int8},
    ),
    "power": OptionSpec(
        FK_ARITH.POWER,
        "overflow",
        "",
        "int64",
        lambda: ma.col("v").power(ma.col("w"), overflow=""),
        lambda: ma.col("v").power(ma.col("w")),
        # 2**63 is exactly one above signed Int64 max (2**63 - 1).
        {"v": [2], "w": [63]},
        schema={"v": pl.Int64, "w": pl.Int64},
    ),
}
_WRAPPING_OVERFLOW_OPS = frozenset(_OVERFLOW_SPECS) - {"divide"}
_OVERFLOW_PROBE_EXEMPT = {
    (op, backend, "SILENT")
    for op in _WRAPPING_OVERFLOW_OPS
    for backend in ("polars", "narwhals-polars", "narwhals-pandas", "narwhals-pyarrow")
}
_IBIS_INTENDED_ERROR_OVERFLOW_OPS = {
    "add",
    "subtract",
    "multiply",
    "modulus",
    "negate",
}
_OVERFLOW_PROBE_EXEMPT.update(
    (op, "ibis", "ERROR") for op in _IBIS_INTENDED_ERROR_OVERFLOW_OPS
)
_OVERFLOW_DECLARED = {
    (op, backend, value)
    for op in _OVERFLOW_SPECS
    for backend in ALL_BACKENDS
    for value in _ABS_VALUES
    if (op, backend, value) not in _OVERFLOW_PROBE_EXEMPT
}


def _overflow_probe(op: str, value: str) -> OptionSpec:
    template = _OVERFLOW_SPECS[op]
    builders = {
        "add": lambda: ma.col("v").add(ma.col("w"), overflow=value),
        "subtract": lambda: ma.col("v").subtract(ma.col("w"), overflow=value),
        "multiply": lambda: ma.col("v").multiply(ma.col("w"), overflow=value),
        "divide": lambda: ma.col("v").divide(ma.col("w"), overflow=value),
        "modulus": lambda: ma.col("v").modulus(ma.col("w"), overflow=value),
        "negate": lambda: ma.col("v").negate(overflow=value),
        "power": lambda: ma.col("v").power(ma.col("w"), overflow=value),
    }
    return OptionSpec(
        template.fkey,
        template.option_param,
        value,
        template.dtype,
        builders[op],
        template.reference_expr,
        template.data,
        template.schema,
    )


OPTION_DISPOSITIONS.extend(
    OptionCell(
        _OVERFLOW_SPECS[op].fkey,
        _ARITH_PROTOCOL,
        op,
        "overflow",
        backend,
        value,
        _OVERFLOW_SPECS[op].dtype,
        (
            "probe_exempt"
            if (op, backend, value) in _OVERFLOW_PROBE_EXEMPT
            else "declared_unsupported"
        ),
        (
            "intended-error-path"
            if op in _IBIS_INTENDED_ERROR_OVERFLOW_OPS
            and backend == "ibis"
            and value == "ERROR"
            else "explicit SILENT selects native i64 power wrapping and is "
            "indistinguishable from omission"
            if op == "power"
            and (op, backend, value) in _OVERFLOW_PROBE_EXEMPT
            else "explicit SILENT selects native integer wrapping and is "
            "indistinguishable from omission"
            if (op, backend, value) in _OVERFLOW_PROBE_EXEMPT
            else "native behavior does not implement the pinned i64 power "
            "overflow mode"
            if op == "power"
            else "native behavior does not implement the requested overflow mode"
        ),
    )
    for op in _OVERFLOW_SPECS
    for backend in ALL_BACKENDS
    for value in _ABS_VALUES
)


_IBIS_OVERFLOW_ERRORS = frozenset(
    {"add", "subtract", "multiply", "modulus", "negate"}
)


_ROUNDING_VALUES = (
    "CEILING",
    "FLOOR",
    "TIE_AWAY_FROM_ZERO",
    "TIE_TO_EVEN",
    "TRUNCATE",
)
_ROUNDING_FKEYS = {
    "acos": FK_ARITH.ACOS,
    "acosh": FK_ARITH.ACOSH,
    "add": FK_ARITH.ADD,
    "asin": FK_ARITH.ASIN,
    "asinh": FK_ARITH.ASINH,
    "atan": FK_ARITH.ATAN,
    "atan2": FK_ARITH.ATAN2,
    "atanh": FK_ARITH.ATANH,
    "cos": FK_ARITH.COS,
    "cosh": FK_ARITH.COSH,
    "degrees": FK_ARITH.DEGREES,
    "divide": FK_ARITH.DIVIDE,
    "exp": FK_ARITH.EXP,
    "multiply": FK_ARITH.MULTIPLY,
    "radians": FK_ARITH.RADIANS,
    "sin": FK_ARITH.SIN,
    "sinh": FK_ARITH.SINH,
    "sqrt": FK_ARITH.SQRT,
    "subtract": FK_ARITH.SUBTRACT,
    "tan": FK_ARITH.TAN,
    "tanh": FK_ARITH.TANH,
}
_ROUNDING_BINARY_OPS = {"add", "subtract", "multiply", "divide", "atan2"}
_ROUNDING_INPUTS = {
    "add": ({"v": [1.0], "w": [2.0**-53]}, {"v": pl.Float64, "w": pl.Float64}),
    "subtract": ({"v": [1.0], "w": [0.1]}, {"v": pl.Float64, "w": pl.Float64}),
    "multiply": ({"v": [0.1], "w": [0.2]}, {"v": pl.Float64, "w": pl.Float64}),
    "divide": ({"v": [1.0], "w": [10.0]}, {"v": pl.Float64, "w": pl.Float64}),
    "atan2": ({"v": [0.1], "w": [0.2]}, {"v": pl.Float64, "w": pl.Float64}),
    "acosh": ({"v": [2.0]}, {"v": pl.Float64}),
    "sqrt": ({"v": [2.0]}, {"v": pl.Float64}),
    **{
        op: ({"v": [0.1]}, {"v": pl.Float64})
        for op in _ROUNDING_FKEYS
        if op not in {"add", "subtract", "multiply", "divide", "atan2", "acosh", "sqrt"}
    },
}


def _rounding_expr(op: str, value: str | None = None):
    kwargs = {} if value is None else {"rounding": value}
    method = getattr(ma.col("v"), op)
    if op in _ROUNDING_BINARY_OPS:
        return method(ma.col("w"), **kwargs)
    return method(**kwargs)


def _rounding_probe(op: str, value: str) -> OptionSpec:
    data, schema = _ROUNDING_INPUTS[op]
    return OptionSpec(
        _ROUNDING_FKEYS[op],
        "rounding",
        value,
        "float64",
        lambda: _rounding_expr(op, value),
        lambda: _rounding_expr(op),
        data,
        schema,
    )


_IBIS_UNIMPLEMENTED_ROUNDING_OPS = {
    "acosh",
    "asinh",
    "atanh",
    "cosh",
    "sinh",
    "tanh",
}
_NARWHALS_IMPLEMENTED_ROUNDING_OPS = {
    "add",
    "divide",
    "exp",
    "multiply",
    "sqrt",
    "subtract",
}
_ROUNDING_UNIMPLEMENTED = {
    (op, backend, value)
    for op in _ROUNDING_FKEYS
    for backend in ALL_BACKENDS
    for value in _ROUNDING_VALUES
    if backend == "ibis" and op in _IBIS_UNIMPLEMENTED_ROUNDING_OPS
    or backend.startswith("narwhals")
    and op not in _NARWHALS_IMPLEMENTED_ROUNDING_OPS
}
_ROUNDING_DECLARED = {
    (op, backend, value)
    for op in _ROUNDING_FKEYS
    for backend in ALL_BACKENDS
    for value in _ROUNDING_VALUES
    if (op, backend, value) not in _ROUNDING_UNIMPLEMENTED
}


OPTION_DISPOSITIONS.extend(
    OptionCell(
        fkey,
        _ARITH_PROTOCOL,
        op,
        "rounding",
        backend,
        value,
        "float64",
        "declared_unsupported",
        "native behavior does not implement the requested IEEE rounding mode",
    )
    for op, fkey in _ROUNDING_FKEYS.items()
    for backend in ALL_BACKENDS
    for value in _ROUNDING_VALUES
    if (op, backend, value) not in _ROUNDING_UNIMPLEMENTED
)



# Invalid strings are unbounded, so the matrix uses one canonical sentinel per
# activated owner/dtype.  Rejection happens while building the AST, before a
# backend is selected, but OptionCell retains all fixture identities because
# fixture remains part of the matrix schema.
_INVALID_OPTION_REJECTIONS = [
    InvalidOptionRejection(
        FK_ARITH.ABS,
        _ARITH_PROTOCOL,
        "abs",
        "overflow",
        INVALID_OPTION_VALUE,
        "int8",
        lambda: ma.col("v").abs(overflow=INVALID_OPTION_VALUE),
    ),
    *(
        InvalidOptionRejection(
            _SEMANTIC_FKEYS[op],
            _ARITH_PROTOCOL,
            op,
            param,
            INVALID_OPTION_VALUE,
            "int64" if op == "modulus" else "float64",
            lambda op=op, param=param: _semantic_expr(
                op, param, INVALID_OPTION_VALUE
            ),
        )
        for op, param in _SEMANTIC_VALUES
    ),
    *(
        InvalidOptionRejection(
            spec.fkey,
            _ARITH_PROTOCOL,
            op,
            "overflow",
            INVALID_OPTION_VALUE,
            spec.dtype,
            lambda op=op: _overflow_probe(op, INVALID_OPTION_VALUE).build_expr(),
        )
        for op, spec in _OVERFLOW_SPECS.items()
    ),
    *(
        InvalidOptionRejection(
            fkey,
            _ARITH_PROTOCOL,
            op,
            "rounding",
            INVALID_OPTION_VALUE,
            "float64",
            lambda op=op: _rounding_expr(op, INVALID_OPTION_VALUE),
        )
        for op, fkey in _ROUNDING_FKEYS.items()
    ),
]

OPTION_DISPOSITIONS.extend(
    OptionCell(
        rejection.fkey,
        rejection.protocol,
        rejection.op,
        rejection.param,
        backend,
        rejection.value,
        rejection.dtype,
        "invalid",
        "canonical build-time rejection sentinel; invalid strings are unbounded",
    )
    for rejection in _INVALID_OPTION_REJECTIONS
    for backend in ALL_BACKENDS
)


@pytest.mark.parametrize(
    "rejection",
    _INVALID_OPTION_REJECTIONS,
    ids=lambda rejection: f"{rejection.op}-{rejection.param}-{rejection.dtype}",
)
def test_arithmetic_canonical_invalid_option_rejected_at_build_time(
    rejection: InvalidOptionRejection,
) -> None:
    with pytest.raises(InvalidOptionValueError):
        rejection.build_expr()




def test_power_overflow_probe_uses_pinned_int64_boundary() -> None:
    spec = _OVERFLOW_SPECS["power"]

    assert spec.dtype == "int64"
    assert spec.data == {"v": [2], "w": [63]}
    assert spec.schema == {"v": pl.Int64, "w": pl.Int64}


_MA_ARITH_PROTOCOL = "MountainAshScalarArithmeticExpressionSystemProtocol"
_SUM_HORIZONTAL_NULLS = OptionSpec(
    FK_MA_ARITH.SUM_HORIZONTAL,
    "ignore_nulls",
    "False",
    "int64",
    lambda: ma.sum_horizontal(ma.col("v"), ma.col("w"), ignore_nulls=False),
    lambda: ma.sum_horizontal(ma.col("v"), ma.col("w")),
    {"v": [1, None], "w": [2, 3]},
)
OPTION_DISPOSITIONS.extend(
    OptionCell(
        FK_MA_ARITH.SUM_HORIZONTAL,
        _MA_ARITH_PROTOCOL,
        "sum_horizontal",
        "ignore_nulls",
        backend,
        "False",
        "int64",
        "honored",
        "native backend honors ignore_nulls=False (null propagates)",
    )
    for backend in ALL_BACKENDS
)


@pytest.mark.parametrize("backend", ALL_BACKENDS)
def test_sum_horizontal_ignore_nulls_is_honored_and_discriminates(backend):
    spec = _SUM_HORIZONTAL_NULLS
    df = make_df(spec.data, backend)
    assert option_result(df, spec.build_expr(), backend) == [3, None]
    assert option_result(df, spec.reference_expr(), backend) == [3, 3]


TESTED_OPTION_PARAMS = [
    (
        _MA_ARITH_PROTOCOL,
        "sum_horizontal",
        "ignore_nulls",
        param_taxonomy(_MA_ARITH_PROTOCOL, "sum_horizontal", "ignore_nulls"),
    ),
    (
        _ARITH_PROTOCOL,
        "abs",
        "overflow",
        param_taxonomy(_ARITH_PROTOCOL, "abs", "overflow"),
    ),
    *(
        (
            _ARITH_PROTOCOL,
            op,
            "overflow",
            param_taxonomy(_ARITH_PROTOCOL, op, "overflow"),
        )
        for op in _OVERFLOW_SPECS
    ),
    *(
        (
            _ARITH_PROTOCOL,
            op,
            param,
            param_taxonomy(_ARITH_PROTOCOL, op, param),
        )
        for op, param in _SEMANTIC_VALUES
    ),
    *(
        (
            _ARITH_PROTOCOL,
            op,
            "rounding",
            param_taxonomy(_ARITH_PROTOCOL, op, "rounding"),
        )
        for op in _ROUNDING_FKEYS
    ),
]


def _assert_requested_semantics(value: str, got: list[object]) -> None:
    if value == "FLOOR":
        assert got == [1]
    elif value == "TRUNCATE":
        assert got == [-2]
    elif value in {"NAN", "IEEE"}:
        assert len(got) == 1
        assert isinstance(got[0], float) and math.isnan(got[0])
    elif value == "NULL":
        assert got == [None]
    elif value == "LIMIT":
        assert got == [math.inf]
    else:
        raise AssertionError(f"no result assertion for {value}")


@pytest.mark.parametrize(
    "op,param,backend,value",
    sorted(_SEMANTIC_DECLARED),
    ids=lambda value: str(value),
)
def test_arithmetic_semantic_option_declared_unsupported(
    op, param, backend, value,
):

    spec = _semantic_probe(op, param, value)
    df = make_df(spec.data, backend, schema=spec.schema)
    with pytest.raises(BackendCapabilityError) as caught:
        option_result(df, spec.build_expr(), backend)
    assert caught.value.function_key is _SEMANTIC_FKEYS[op]


@pytest.mark.parametrize(
    "op,param,backend,value",
    sorted(_SEMANTIC_HONORED),
    ids=lambda value: str(value),
)
def test_arithmetic_semantic_option_honors_requested_semantics(
    op, param, backend, value
):
    spec = _semantic_probe(op, param, value)
    if (op, param, backend, value) in _SEMANTIC_INTENDED_ERROR:
        with pytest.raises(_SEMANTIC_INTENDED_ERROR[(op, param, backend, value)]):
            option_result(
                make_df(spec.data, backend, schema=spec.schema),
                spec.build_expr(),
                backend,
            )
        return
    df = make_df(spec.data, backend, schema=spec.schema)
    got = option_result(df, spec.build_expr(), backend)
    _assert_requested_semantics(value, got)


@pytest.mark.parametrize(
    "op,param,backend,value",
    sorted(_SEMANTIC_UNIMPLEMENTED),
    ids=lambda value: str(value),
)
def test_arithmetic_semantic_option_preserves_native_operation_refusal(
    op, param, backend, value
):
    spec = _semantic_probe(op, param, value)
    with expect_call_failure(
        reason=f"{op}() is deliberately unimplemented by the {backend} backend.",
        errors=(NotImplementedError,),
    ):
        option_result(
            make_df(spec.data, backend, schema=spec.schema),
            spec.build_expr(),
            backend,
        )


@pytest.mark.parametrize("op,param", sorted(_SEMANTIC_VALUES))
@pytest.mark.parametrize("value", [INVALID_OPTION_VALUE, "nan", ""])
def test_arithmetic_semantic_option_rejects_invalid_value_at_build_time(
    op, param, value
):
    with pytest.raises(InvalidOptionValueError):
        _semantic_expr(op, param, value)


@pytest.mark.parametrize(
    "op,backend,value",
    sorted(_OVERFLOW_DECLARED),
    ids=lambda value: str(value),
)
def test_arithmetic_overflow_declared_unsupported(op, backend, value):
    spec = _overflow_probe(op, value)
    with pytest.raises(BackendCapabilityError):
        option_result(
            make_df(spec.data, backend, schema=spec.schema), spec.build_expr(), backend
        )


@pytest.mark.parametrize(
    "op,backend",
    sorted(
        {(op, backend) for op, backend, value in _OVERFLOW_PROBE_EXEMPT if value == "SILENT"}
    ),
)
def test_arithmetic_overflow_silent_matches_native_wrapping(op, backend):
    spec = _overflow_probe(op, "SILENT")
    df = make_df(spec.data, backend, schema=spec.schema)
    assert option_result(df, spec.build_expr(), backend) == option_result(
        df, spec.reference_expr(), backend
    )


@pytest.mark.parametrize("op", sorted(_OVERFLOW_SPECS))
@pytest.mark.parametrize("value", ["WRAP", "error", ""])
def test_arithmetic_overflow_rejects_invalid_value_at_build_time(op, value):
    with pytest.raises(InvalidOptionValueError):
        _overflow_probe(op, value).build_expr()


@pytest.mark.parametrize(
    "op,backend,value",
    sorted(_ROUNDING_DECLARED),
    ids=lambda value: str(value),
)
def test_arithmetic_rounding_declared_unsupported(op, backend, value):
    spec = _rounding_probe(op, value)
    with pytest.raises(BackendCapabilityError) as caught:
        option_result(
            make_df(spec.data, backend, schema=spec.schema), spec.build_expr(), backend
        )
    assert caught.value.function_key is _ROUNDING_FKEYS[op]


@pytest.mark.parametrize(
    "op,backend,value",
    sorted(_ROUNDING_UNIMPLEMENTED),
    ids=lambda value: str(value),
)
def test_arithmetic_rounding_preserves_native_operation_refusal(op, backend, value):
    spec = _rounding_probe(op, value)
    with expect_call_failure(
        reason=f"{op}() is deliberately unimplemented by the {backend} backend.",
        errors=(NotImplementedError,),
    ):
        option_result(
            make_df(spec.data, backend, schema=spec.schema), spec.build_expr(), backend
        )


@pytest.mark.parametrize("op", sorted(_ROUNDING_FKEYS))
@pytest.mark.parametrize("value", [INVALID_OPTION_VALUE, "ceiling", ""])
def test_arithmetic_rounding_rejects_invalid_value_at_build_time(op, value):
    with pytest.raises(InvalidOptionValueError):
        _rounding_expr(op, value)


@pytest.mark.parametrize(
    "backend,value",
    sorted(_ABS_DECLARED),
    ids=lambda value: str(value),
)
def test_abs_overflow_declared_unsupported(backend, value):
    with pytest.raises(BackendCapabilityError):
        option_result(
            make_df({"v": [-128]}, backend, schema={"v": pl.Int8}),
            ma.col("v").abs(overflow=value),
            backend,
        )


@pytest.mark.parametrize(
    "backend",
    sorted({backend for backend, value in _ABS_PROBE_EXEMPT if value == "SILENT"}),
)
def test_abs_overflow_silent_matches_native_wrapping(backend):
    df = make_df({"v": [-128]}, backend, schema={"v": pl.Int8})
    assert option_result(df, ma.col("v").abs(overflow="SILENT"), backend) == [-128]


@pytest.mark.parametrize(
    ("op", "expected_exception"),
    [
        ("abs", _duckdb.OutOfRangeException),
        ("add", _duckdb.OutOfRangeException),
        ("subtract", _duckdb.OutOfRangeException),
        ("multiply", _duckdb.OutOfRangeException),
        ("modulus", _duckdb.OutOfRangeException),
        ("negate", _duckdb.OutOfRangeException),
        ("acos", _duckdb.InvalidInputException),
        ("asin", _duckdb.InvalidInputException),
        ("sqrt", _duckdb.OutOfRangeException),
    ],
)
def test_ibis_duckdb_intended_error_option_reaches_native_exception(
    op: str, expected_exception: type[BaseException]
) -> None:
    if op == "abs":
        spec = _abs_probe("ERROR")
    elif op in _OVERFLOW_SPECS:
        spec = _overflow_probe(op, "ERROR")
    else:
        spec = _semantic_probe(op, "on_domain_error", "ERROR")

    df = make_df(spec.data, "ibis", schema=spec.schema)
    with pytest.raises(expected_exception) as caught:
        option_result(df, spec.build_expr(), "ibis")
    assert type(caught.value) is expected_exception


@pytest.mark.parametrize("value", ["WRAP", "error", ""])
def test_abs_overflow_rejects_invalid_value_at_build_time(value):
    with pytest.raises(InvalidOptionValueError):
        ma.col("v").abs(overflow=value)

OP_SPECS: list[OpSpec] = [
    OpSpec(
        function_key=FK_ARITH.ADD,
        op_name="add",
        build=lambda col, arg: col.add(arg),
        raw_arg=10,
        arg_col_name="b",
        param_name="y",
        input_col="a",
        data={"a": [1, 2, 3], "b": [10, 20, 30]},
        expected_by_input={
            "raw": [11, 12, 13],
            "lit": [11, 12, 13],
            "col": [11, 22, 33],
            "complex": [11, 22, 33],
        },
    ),
    OpSpec(
        function_key=FK_ARITH.SUBTRACT,
        op_name="subtract",
        build=lambda col, arg: col.sub(arg),
        raw_arg=1,
        arg_col_name="b",
        param_name="y",
        input_col="a",
        data={"a": [10, 20, 30], "b": [1, 2, 3]},
        expected_by_input={
            "raw": [9, 19, 29],
            "lit": [9, 19, 29],
            "col": [9, 18, 27],
            "complex": [9, 18, 27],
        },
    ),
    OpSpec(
        function_key=FK_ARITH.MULTIPLY,
        op_name="multiply",
        build=lambda col, arg: col.mul(arg),
        raw_arg=2,
        arg_col_name="b",
        param_name="y",
        input_col="a",
        data={"a": [1, 2, 3], "b": [2, 3, 4]},
        expected_by_input={
            "raw": [2, 4, 6],
            "lit": [2, 4, 6],
            "col": [2, 6, 12],
            "complex": [2, 6, 12],
        },
    ),
    OpSpec(
        function_key=FK_ARITH.DIVIDE,
        op_name="divide",
        build=lambda col, arg: col.truediv(arg),
        raw_arg=2,
        arg_col_name="b",
        param_name="y",
        input_col="a",
        data={"a": [10, 20, 30], "b": [2, 5, 10]},
        expected_by_input={
            "raw": [5.0, 10.0, 15.0],
            "lit": [5.0, 10.0, 15.0],
            "col": [5.0, 4.0, 3.0],
            "complex": [5.0, 4.0, 3.0],
        },
    ),
    OpSpec(
        function_key=FK_MA_ARITH.FLOOR_DIVIDE,
        op_name="floor_divide",
        build=lambda col, arg: col.floordiv(arg),
        raw_arg=3,
        arg_col_name="b",
        param_name="y",
        input_col="a",
        data={"a": [10, 20, 30], "b": [3, 7, 4]},
        expected_by_input={
            "raw": [3, 6, 10],
            "lit": [3, 6, 10],
            "col": [3, 2, 7],
            "complex": [3, 2, 7],
        },
    ),
    OpSpec(
        function_key=FK_MA_ARITH.SUM_HORIZONTAL,
        op_name="sum_horizontal",
        build=lambda col, arg: ma.sum_horizontal(col, arg),
        raw_arg=5,
        arg_col_name="b",
        param_name="operands",
        input_col="a",
        data={"a": [1, None, 3], "b": [10, 20, None]},
        expected_by_input={
            "raw": [6, 5, 8],
            "lit": [6, 5, 8],
            "col": [11, 20, 3],
            "complex": [11, 20, 3],
        },
    ),
    OpSpec(
        function_key=FK_MA_ARITH.SUM_HORIZONTAL,
        op_name="sum_horizontal_literal_first",
        build=lambda col, arg: ma.sum_horizontal(col, arg),
        raw_arg=5,
        arg_col_name="a",
        param_name="operands",
        input_col="a",
        matrix_arg_is_input=True,
        data={"a": [1, None, 3]},
        expected_by_input={
            "raw": [10],
            "lit": [10],
            "col": [2, 0, 6],
            "complex": [2, 0, 6],
        },
    ),
    OpSpec(
        function_key=FK_ARITH.POWER,
        op_name="power",
        build=lambda col, arg: col.pow(arg),
        raw_arg=2,
        arg_col_name="b",
        param_name="y",
        input_col="a",
        data={"a": [2, 3, 4], "b": [2, 3, 2]},
        expected_by_input={
            "raw": [4, 9, 16],
            "lit": [4, 9, 16],
            "col": [4, 27, 16],
            "complex": [4, 27, 16],
        },
    ),
    OpSpec(
        function_key=FK_ARITH.MODULO,
        op_name="modulus",
        build=lambda col, arg: col.mod(arg),
        raw_arg=3,
        arg_col_name="b",
        param_name="y",
        input_col="a",
        data={"a": [10, 21, 30], "b": [3, 4, 7]},
        expected_by_input={
            "raw": [1, 0, 0],
            "lit": [1, 0, 0],
            "col": [1, 1, 2],
            "complex": [1, 1, 2],
        },
    ),
    OpSpec(
        function_key=FK_ARITH.ATAN2,
        op_name="atan2",
        build=lambda col, arg: col.atan2(arg),
        raw_arg=1.0,
        arg_col_name="b",
        param_name="y",
        input_col="a",
        data={"a": [1.0, 2.0, 3.0], "b": [0.5, 1.0, 1.5]},
    ),
]

# atan2 has one concrete native limitation on both Narwhals fixtures.
_ATAN2_NW_XFAIL = pytest.mark.xfail(
    strict=True,
    raises=NotImplementedError,
    reason="atan2() is not supported by the Narwhals backend.",
)
_ATAN2_NW_BACKENDS = {"narwhals-polars", "narwhals-pandas", "narwhals-pyarrow"}


def _params():
    cases = []
    for op in OP_SPECS:
        for bk in ALL_BACKENDS:
            for it in INPUT_TYPES:
                mark = None
                marks = [mark] if mark else []
                if op.op_name == "atan2" and bk in _ATAN2_NW_BACKENDS:
                    marks = [_ATAN2_NW_XFAIL]
                cases.append(
                    pytest.param(op, bk, it, marks=marks, id=f"{op.op_name}-{bk}-{it}")
                )
    return cases


if OP_SPECS:

    @pytest.mark.parametrize("op,backend,input_type", _params())
    def test_argument_channel(op: OpSpec, backend: str, input_type: str):
        run_argument_matrix(op, backend, input_type)
