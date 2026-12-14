"""Meta-tests for argument/option parameter classification.

- test_every_argument_param_is_tested: every argument-kind protocol param has a TESTED_PARAMS entry
- test_no_unclassified_params: no ambiguously-typed params in protocols
- test_option_params_not_widened_by_backends: option-typed protocol params are not widened to
  accept expressions in any backend implementation (mixed-capability drift detection)
"""
from __future__ import annotations

import ast
import importlib
import inspect
import sys
import types
import typing
from pathlib import Path
from typing import TYPE_CHECKING, get_type_hints

import pytest

from expressions.argument_types._coverage_guard_helpers import (
    GapKind,
    KnownGap,
    TestedParamRef,
    canonicalize_tested_param,
    collect_tested_params,
    protocol_params_by_category,
    registry_protocol_ref,
)
from expressions.argument_types._introspection import (
    introspect_protocols,
    _iter_protocol_classes,
    _CATEGORY_MAP,
)
from mountainash.expressions.core.expression_system.function_mapping.registry import (
    ExpressionFunctionRegistry,
)

if TYPE_CHECKING:
    from mountainash.core.capabilities.retired import AssertionChange

_CATEGORY_MODULES = [
    "test_arg_types_string",
    "test_arg_types_arithmetic",
    "test_arg_types_comparison",
    "test_arg_types_boolean",
    "test_arg_types_null",
    "test_arg_types_rounding",
    "test_arg_types_logarithmic",
    "test_arg_types_datetime",
    "test_arg_types_name",
    "test_arg_types_window",
    "test_arg_types_aggregate",
    "test_arg_types_misc",
    "test_arg_types_list",
    "test_arg_types_struct",
    "test_arg_types_value",
]


def _collect_tested_param_refs() -> set[TestedParamRef]:
    return collect_tested_params(_CATEGORY_MODULES)


def _api_builder_method_names() -> set[str]:
    """Every method name defined anywhere in the fluent API-builder source tree.
    Oracle for the 'operation not implemented in API builder' park reason: an op
    whose name appears here IS exposed to users and the reason has gone stale."""
    import mountainash.expressions.core.expression_api.api_builders as _ab_pkg

    root = Path(_ab_pkg.__file__).resolve().parent
    names: set[str] = set()
    for py in root.rglob("*.py"):
        tree = ast.parse(py.read_text(), filename=str(py))
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                names.add(node.name)
    return names


def _is_dst_returns_constant_false() -> bool:
    """is_dst is documented as a placeholder returning constant False on all
    backends. Build a column spanning a DST boundary and confirm every result is
    False on Polars (the reference backend). Returns False once the op is made
    real (a DST-observing timestamp yields True)."""
    from datetime import datetime

    import polars as pl

    import mountainash as ma

    df = pl.DataFrame({"ts": [datetime(2024, 1, 15, 12), datetime(2024, 7, 15, 12)]})
    out = (
        ma.relation(df)
        .with_columns(ma.col("ts").dt.is_dst("America/New_York").name.alias("d"))
        .to_polars()
    )
    return all(v is False for v in out["d"].to_list())


def _round_temporal_calendar_still_works() -> bool:
    """round_temporal/round_calendar are real, cross-backend-tested
    implementations (item 74) covered by a dedicated plain pytest file
    rather than this module's disposition matrix. Build a column and
    confirm the call still succeeds on Polars (the reference backend).
    Returns False if this op ever regresses back to broken -- the parked
    reason claiming coverage exists elsewhere would then need re-examining."""
    from datetime import datetime

    import polars as pl

    import mountainash as ma

    df = pl.DataFrame({"ts": [datetime(2026, 7, 21, 13, 37, 45)]})
    try:
        ma.relation(df).with_columns(
            ma.col("ts").dt.round_temporal(rounding="FLOOR", unit="DAY").name.alias("d")
        ).to_polars()
        return True
    except Exception:
        return False


def _round_origin_always_rejected() -> bool:
    """origin is permanently excluded from round_temporal/round_calendar in v1
    -- any non-None value must always raise InvalidOptionValueError at build
    time, on every backend, forever. Returns False if this is ever no longer
    true (origin becomes wired to a real value channel)."""
    import mountainash as ma
    from mountainash.core.errors import InvalidOptionValueError

    for build in (
        lambda: ma.col("ts").dt.round_temporal(rounding="FLOOR", unit="DAY", origin="2026-01-01"),
        lambda: ma.col("ts").dt.round_calendar(rounding="FLOOR", unit="MONTH", origin="2026-01-01"),
    ):
        try:
            build()
            return False
        except InvalidOptionValueError:
            continue
    return True


def _collect_tested_params() -> set[tuple[str, str]]:
    return {(ref.op_name, ref.param_name) for ref in _collect_tested_param_refs()}


def _param_identity(ref: TestedParamRef) -> tuple[str, str | None, str, str]:
    return (ref.module_name, ref.protocol_name, ref.op_name, ref.param_name)


def _collect_matrix_executed_param_refs() -> set[TestedParamRef]:
    """Return TESTED_PARAMS entries whose operation has at least one OP_SPEC."""
    tested_refs = _collect_tested_param_refs()
    executed_params: set[tuple[str, str | None, str, str]] = set()
    params_by_category = protocol_params_by_category()
    for module_name in _CATEGORY_MODULES:
        mod = importlib.import_module(f"expressions.argument_types.{module_name}")
        for op_spec in getattr(mod, "OP_SPECS", []):
            executed_params.add(
                _param_identity(
                    canonicalize_tested_param(
                        module_name,
                        op_spec.function_key,
                        op_spec.param_name,
                        params_by_category,
                    )
                )
            )
    return {ref for ref in tested_refs if _param_identity(ref) in executed_params}


_TAXONOMY_CLASSES = {
    "value-sensitive",
    "error-sensitive",
    "validation-only",
    "no-op",
    "capability-declared",
    "probe-exempt-honor",
}


def _collect_option_param_taxonomy() -> dict[tuple[str, str, str], str]:
    taxonomy_by_param: dict[tuple[str, str, str], str] = {}
    for module_name in _CATEGORY_MODULES:
        mod = importlib.import_module(f"expressions.argument_types.{module_name}")
        for entry in getattr(mod, "TESTED_OPTION_PARAMS", []):
            assert type(entry) is tuple and len(entry) == 4, (
                "TESTED_OPTION_PARAMS entry must be a tuple of length 4; "
                f"got {entry!r}"
            )
            protocol, op, param, taxonomy = entry
            assert taxonomy in _TAXONOMY_CLASSES, (
                f"Unknown option-parameter taxonomy {taxonomy!r} for "
                f"{(protocol, op, param)!r}"
            )
            key = (protocol, op, param)
            previous = taxonomy_by_param.get(key)
            assert previous is None or previous == taxonomy, (
                f"Conflicting option-parameter taxonomy for {key!r}: "
                f"{previous!r} and {taxonomy!r}"
            )
            taxonomy_by_param[key] = taxonomy
    return taxonomy_by_param


def _collect_tested_option_params() -> set[tuple[str, str, str]]:
    return set(_collect_option_param_taxonomy())


def _install_fake_option_module(monkeypatch, entries: list[object]) -> None:
    module_name = "expressions.argument_types._fake_opt"
    fake = types.ModuleType(module_name)
    fake.TESTED_OPTION_PARAMS = entries
    monkeypatch.setitem(sys.modules, module_name, fake)
    monkeypatch.setattr(
        "expressions.argument_types.test_coverage_guard._CATEGORY_MODULES",
        ["_fake_opt"],
    )


def test_collect_tested_option_params_accepts_4tuples(monkeypatch):
    _install_fake_option_module(
        monkeypatch,
        [
            (
                "SubstraitScalarArithmeticExpressionSystemProtocol",
                "abs",
                "overflow",
                "capability-declared",
            )
        ],
    )

    assert _collect_tested_option_params() == {
        ("SubstraitScalarArithmeticExpressionSystemProtocol", "abs", "overflow")
    }


def test_collect_tested_option_params_rejects_invalid_taxonomy(monkeypatch):
    _install_fake_option_module(
        monkeypatch,
        [("Protocol", "operation", "option", "not-a-taxonomy")],
    )

    with pytest.raises(AssertionError, match="Unknown option-parameter taxonomy"):
        _collect_tested_option_params()


def test_collect_tested_option_params_rejects_four_element_list(monkeypatch):
    _install_fake_option_module(
        monkeypatch,
        [["Protocol", "operation", "option", "value-sensitive"]],
    )

    with pytest.raises(
        AssertionError,
        match="TESTED_OPTION_PARAMS entry must be a tuple of length 4",
    ):
        _collect_tested_option_params()


def test_collect_tested_option_params_rejects_wrong_length_tuple(monkeypatch):
    _install_fake_option_module(
        monkeypatch,
        [("Protocol", "operation", "option")],
    )

    with pytest.raises(
        AssertionError,
        match="TESTED_OPTION_PARAMS entry must be a tuple of length 4",
    ):
        _collect_tested_option_params()


def test_collect_option_param_taxonomy_returns_full_map(monkeypatch):
    _install_fake_option_module(
        monkeypatch,
        [
            ("Protocol", "first", "option", "value-sensitive"),
            ("Protocol", "second", "option", "probe-exempt-honor"),
        ],
    )

    assert _collect_option_param_taxonomy() == {
        ("Protocol", "first", "option"): "value-sensitive",
        ("Protocol", "second", "option"): "probe-exempt-honor",
    }


def test_collect_option_param_taxonomy_rejects_conflicting_duplicates(monkeypatch):
    _install_fake_option_module(
        monkeypatch,
        [
            ("Protocol", "operation", "option", "value-sensitive"),
            ("Protocol", "operation", "option", "no-op"),
        ],
    )

    with pytest.raises(AssertionError, match="Conflicting option-parameter taxonomy"):
        _collect_option_param_taxonomy()


GAP_CHANGES: tuple[AssertionChange, ...] = ()


_KNOWN_UNTESTED_ARGUMENT_PARAMS: dict[tuple[str, str, str], KnownGap] = {
    # List ops - mostly Polars-only, argument expression support is backend-specific
    **{
        key: KnownGap(
            gap_kind=GapKind.UNTESTED_ARGUMENT,
            reason="List argument expression support is backend-specific",
            since="2026-05-12",
        )
        for key in {
            ("MountainAshScalarListExpressionSystemProtocol", "list_all", "x"),
            ("MountainAshScalarListExpressionSystemProtocol", "list_any", "x"),
            ("MountainAshScalarListExpressionSystemProtocol", "list_arg_max", "x"),
            ("MountainAshScalarListExpressionSystemProtocol", "list_arg_min", "x"),
            ("MountainAshScalarListExpressionSystemProtocol", "list_agg", "x"),
            ("MountainAshScalarListExpressionSystemProtocol", "list_agg", "expr"),
            ("MountainAshScalarListExpressionSystemProtocol", "list_concat", "x"),
            ("MountainAshScalarListExpressionSystemProtocol", "list_concat", "other"),
            ("MountainAshScalarListExpressionSystemProtocol", "list_count_matches", "x"),
            ("MountainAshScalarListExpressionSystemProtocol", "list_count_matches", "item"),
            ("MountainAshScalarListExpressionSystemProtocol", "list_diff", "x"),
            ("MountainAshScalarListExpressionSystemProtocol", "list_drop_nulls", "x"),
            ("MountainAshScalarListExpressionSystemProtocol", "list_filter", "x"),
            ("MountainAshScalarListExpressionSystemProtocol", "list_filter", "mask"),
            ("MountainAshScalarListExpressionSystemProtocol", "list_gather", "x"),
            ("MountainAshScalarListExpressionSystemProtocol", "list_gather", "indices"),
            ("MountainAshScalarListExpressionSystemProtocol", "list_gather_every", "x"),
            ("MountainAshScalarListExpressionSystemProtocol", "list_gather_every", "n"),
            ("MountainAshScalarListExpressionSystemProtocol", "list_head", "x"),
            ("MountainAshScalarListExpressionSystemProtocol", "list_head", "n"),
            ("MountainAshScalarListExpressionSystemProtocol", "list_item", "x"),
            ("MountainAshScalarListExpressionSystemProtocol", "list_median", "x"),
            ("MountainAshScalarListExpressionSystemProtocol", "list_n_unique", "x"),
            ("MountainAshScalarListExpressionSystemProtocol", "list_reverse", "x"),
            ("MountainAshScalarListExpressionSystemProtocol", "list_sample", "x"),
            ("MountainAshScalarListExpressionSystemProtocol", "list_sample", "n"),
            ("MountainAshScalarListExpressionSystemProtocol", "list_set_difference", "x"),
            ("MountainAshScalarListExpressionSystemProtocol", "list_set_difference", "other"),
            ("MountainAshScalarListExpressionSystemProtocol", "list_set_intersection", "x"),
            ("MountainAshScalarListExpressionSystemProtocol", "list_set_intersection", "other"),
            (
                "MountainAshScalarListExpressionSystemProtocol",
                "list_set_symmetric_difference",
                "x",
            ),
            (
                "MountainAshScalarListExpressionSystemProtocol",
                "list_set_symmetric_difference",
                "other",
            ),
            ("MountainAshScalarListExpressionSystemProtocol", "list_set_union", "x"),
            ("MountainAshScalarListExpressionSystemProtocol", "list_set_union", "other"),
            ("MountainAshScalarListExpressionSystemProtocol", "list_shift", "x"),
            ("MountainAshScalarListExpressionSystemProtocol", "list_t_contains", "x"),
            ("MountainAshScalarListExpressionSystemProtocol", "list_shift", "n"),
            ("MountainAshScalarListExpressionSystemProtocol", "list_slice", "x"),
            ("MountainAshScalarListExpressionSystemProtocol", "list_slice", "offset"),
            ("MountainAshScalarListExpressionSystemProtocol", "list_std", "x"),
            ("MountainAshScalarListExpressionSystemProtocol", "list_tail", "x"),
            ("MountainAshScalarListExpressionSystemProtocol", "list_tail", "n"),
            ("MountainAshScalarListExpressionSystemProtocol", "list_to_array", "x"),
            ("MountainAshScalarListExpressionSystemProtocol", "list_to_struct", "x"),
            ("MountainAshScalarListExpressionSystemProtocol", "list_var", "x"),
        }
    },
    # Duration extraction - Ibis has no total_* methods
    **{
        key: KnownGap(
            gap_kind=GapKind.UNTESTED_ARGUMENT,
            reason="Ibis has no total_* duration extraction methods",
            since="2026-05-12",
        )
        for key in {
            ("MountainAshScalarDatetimeExpressionSystemProtocol", "total_days", "x"),
            ("MountainAshScalarDatetimeExpressionSystemProtocol", "total_hours", "x"),
            (
                "MountainAshScalarDatetimeExpressionSystemProtocol",
                "total_nanoseconds",
                "x",
            ),
        }
    },
}

# Unit C source-dispatch operations have dedicated conform/operation tests; the
# argument matrix does not yet provide backend-neutral dynamic-column fixtures
# for their diagnostic parser carriers.
_KNOWN_UNTESTED_ARGUMENT_PARAMS.update(
    {
        (protocol, operation, "x"): KnownGap(
            gap_kind=GapKind.UNTESTED_ARGUMENT,
            reason="Unit C diagnostic parser is covered by conform contract tests",
            since="2026-08-25",
        )
        for protocol, operation in {
            ("MountainAshScalarBooleanExpressionSystemProtocol", "parse_boolean"),
            ("MountainAshScalarCategoricalExpressionSystemProtocol", "cast_categorical"),
            ("MountainAshScalarGeospatialExpressionSystemProtocol", "parse_geojson"),
            ("MountainAshScalarGeospatialExpressionSystemProtocol", "parse_geopoint"),
            ("MountainAshScalarGeospatialExpressionSystemProtocol", "serialize_geojson"),
            ("MountainAshScalarListExpressionSystemProtocol", "cast_list_items"),
            ("MountainAshScalarListExpressionSystemProtocol", "parse_list"),
            ("MountainAshScalarStructExpressionSystemProtocol", "cast_struct"),
            ("SubstraitScalarDatetimeExpressionSystemProtocol", "parse_datetime_default"),
            ("SubstraitScalarDatetimeExpressionSystemProtocol", "parse_default"),
            ("SubstraitScalarDatetimeExpressionSystemProtocol", "parse_temporal_any"),
            ("SubstraitScalarDatetimeExpressionSystemProtocol", "parse_xsd_duration"),
            ("SubstraitScalarDatetimeExpressionSystemProtocol", "parse_xsd_partial_date"),
        }
    }
)


_KNOWN_UNTESTED_ARGUMENT_PARAMS.update(
    {
        ("SubstraitWindowArithmeticExpressionSystemProtocol", operation, parameter): KnownGap(
            gap_kind=GapKind.UNTESTED_ARGUMENT,
            reason=(
                "Visitor-supplied sort-key and partition keywords, not user arguments; "
                "behaviour is covered by tests/expressions/cross_backend/test_window_null_keys.py"
            ),
            since="2026-12-10",
        )
        for operation in ("percent_rank", "cume_dist", "ntile")
        for parameter in ("order_by", "partition_by")
    }
)

_KNOWN_UNTESTED_ARGUMENT_PARAMS[
    ("MountainAshScalarValueExpressionSystemProtocol", "decimal_rescale_round", "x")
] = KnownGap(
    gap_kind=GapKind.UNTESTED_ARGUMENT,
    reason=(
        "internal conform key with no public builder; tested cross-backend in "
        "tests/expressions/cross_backend/test_decimal_rescale_round.py"
    ),
    since="2026-12-14",
)


_KNOWN_METADATA_ONLY_TESTED_PARAMS: dict[tuple[str, str | None, str, str], KnownGap] = {
    key: KnownGap(
        gap_kind=GapKind.UNTESTED_ARGUMENT,
        reason=(
            "TESTED_PARAMS is protocol accounting metadata here; operation matrix "
            "coverage is blocked by current backend/test infrastructure limitations"
        ),
        since="2026-05-12",
    )
    for key in {
        ('test_arg_types_aggregate', 'MountainashExtensionAggregateExpressionSystemProtocol', 'n_unique', 'x'),
        ('test_arg_types_aggregate', 'SubstraitAggregateArithmeticExpressionSystemProtocol', 'avg', 'x'),
        ('test_arg_types_aggregate', 'SubstraitAggregateArithmeticExpressionSystemProtocol', 'corr', 'x'),
        ('test_arg_types_aggregate', 'SubstraitAggregateArithmeticExpressionSystemProtocol', 'corr', 'y'),
        ('test_arg_types_aggregate', 'SubstraitAggregateArithmeticExpressionSystemProtocol', 'max', 'x'),
        ('test_arg_types_aggregate', 'SubstraitAggregateArithmeticExpressionSystemProtocol', 'median', 'precision'),
        ('test_arg_types_aggregate', 'SubstraitAggregateArithmeticExpressionSystemProtocol', 'median', 'x'),
        ('test_arg_types_aggregate', 'SubstraitAggregateArithmeticExpressionSystemProtocol', 'min', 'x'),
        ('test_arg_types_aggregate', 'SubstraitAggregateArithmeticExpressionSystemProtocol', 'mode', 'x'),
        ('test_arg_types_aggregate', 'SubstraitAggregateArithmeticExpressionSystemProtocol', 'product', 'x'),
        ('test_arg_types_aggregate', 'SubstraitAggregateArithmeticExpressionSystemProtocol', 'quantile', 'boundaries'),
        ('test_arg_types_aggregate', 'SubstraitAggregateArithmeticExpressionSystemProtocol', 'quantile', 'distribution'),
        ('test_arg_types_aggregate', 'SubstraitAggregateArithmeticExpressionSystemProtocol', 'quantile', 'n'),
        ('test_arg_types_aggregate', 'SubstraitAggregateArithmeticExpressionSystemProtocol', 'quantile', 'precision'),
        ('test_arg_types_aggregate', 'SubstraitAggregateArithmeticExpressionSystemProtocol', 'std_dev', 'x'),
        ('test_arg_types_aggregate', 'SubstraitAggregateArithmeticExpressionSystemProtocol', 'sum', 'x'),
        ('test_arg_types_aggregate', 'SubstraitAggregateArithmeticExpressionSystemProtocol', 'sum0', 'x'),
        ('test_arg_types_aggregate', 'SubstraitAggregateArithmeticExpressionSystemProtocol', 'variance', 'x'),
        ('test_arg_types_aggregate', 'SubstraitAggregateBooleanExpressionSystemProtocol', 'bool_and', 'a'),
        ('test_arg_types_aggregate', 'SubstraitAggregateBooleanExpressionSystemProtocol', 'bool_or', 'a'),
        ('test_arg_types_aggregate', 'SubstraitAggregateGenericExpressionSystemProtocol', 'any_value', 'x'),
        ('test_arg_types_aggregate', 'SubstraitAggregateGenericExpressionSystemProtocol', 'count', 'x'),
        ('test_arg_types_arithmetic', 'MountainAshScalarArithmeticExpressionSystemProtocol', 'floor_divide', 'x'),
        ('test_arg_types_arithmetic', 'SubstraitScalarArithmeticExpressionSystemProtocol', 'abs', 'x'),
        ('test_arg_types_arithmetic', 'SubstraitScalarArithmeticExpressionSystemProtocol', 'acos', 'x'),
        ('test_arg_types_arithmetic', 'SubstraitScalarArithmeticExpressionSystemProtocol', 'acosh', 'x'),
        ('test_arg_types_arithmetic', 'SubstraitScalarArithmeticExpressionSystemProtocol', 'add', 'x'),
        ('test_arg_types_arithmetic', 'SubstraitScalarArithmeticExpressionSystemProtocol', 'asin', 'x'),
        ('test_arg_types_arithmetic', 'SubstraitScalarArithmeticExpressionSystemProtocol', 'asinh', 'x'),
        ('test_arg_types_arithmetic', 'SubstraitScalarArithmeticExpressionSystemProtocol', 'atan', 'x'),
        ('test_arg_types_arithmetic', 'SubstraitScalarArithmeticExpressionSystemProtocol', 'atan2', 'x'),
        ('test_arg_types_arithmetic', 'SubstraitScalarArithmeticExpressionSystemProtocol', 'atanh', 'x'),
        ('test_arg_types_arithmetic', 'SubstraitScalarArithmeticExpressionSystemProtocol', 'bitwise_and', 'x'),
        ('test_arg_types_arithmetic', 'SubstraitScalarArithmeticExpressionSystemProtocol', 'bitwise_and', 'y'),
        ('test_arg_types_arithmetic', 'SubstraitScalarArithmeticExpressionSystemProtocol', 'bitwise_not', 'x'),
        ('test_arg_types_arithmetic', 'SubstraitScalarArithmeticExpressionSystemProtocol', 'bitwise_or', 'x'),
        ('test_arg_types_arithmetic', 'SubstraitScalarArithmeticExpressionSystemProtocol', 'bitwise_or', 'y'),
        ('test_arg_types_arithmetic', 'SubstraitScalarArithmeticExpressionSystemProtocol', 'bitwise_xor', 'x'),
        ('test_arg_types_arithmetic', 'SubstraitScalarArithmeticExpressionSystemProtocol', 'bitwise_xor', 'y'),
        ('test_arg_types_arithmetic', 'SubstraitScalarArithmeticExpressionSystemProtocol', 'cos', 'x'),
        ('test_arg_types_arithmetic', 'SubstraitScalarArithmeticExpressionSystemProtocol', 'cosh', 'x'),
        ('test_arg_types_arithmetic', 'SubstraitScalarArithmeticExpressionSystemProtocol', 'degrees', 'x'),
        ('test_arg_types_arithmetic', 'SubstraitScalarArithmeticExpressionSystemProtocol', 'divide', 'x'),
        ('test_arg_types_arithmetic', 'SubstraitScalarArithmeticExpressionSystemProtocol', 'exp', 'x'),
        ('test_arg_types_arithmetic', 'SubstraitScalarArithmeticExpressionSystemProtocol', 'factorial', 'n'),
        ('test_arg_types_arithmetic', 'SubstraitScalarArithmeticExpressionSystemProtocol', 'modulus', 'x'),
        ('test_arg_types_arithmetic', 'SubstraitScalarArithmeticExpressionSystemProtocol', 'multiply', 'x'),
        ('test_arg_types_arithmetic', 'SubstraitScalarArithmeticExpressionSystemProtocol', 'negate', 'x'),
        ('test_arg_types_arithmetic', 'SubstraitScalarArithmeticExpressionSystemProtocol', 'power', 'x'),
        ('test_arg_types_arithmetic', 'SubstraitScalarArithmeticExpressionSystemProtocol', 'radians', 'x'),
        ('test_arg_types_arithmetic', 'SubstraitScalarArithmeticExpressionSystemProtocol', 'shift_left', 'base'),
        ('test_arg_types_arithmetic', 'SubstraitScalarArithmeticExpressionSystemProtocol', 'shift_left', 'shift'),
        ('test_arg_types_arithmetic', 'SubstraitScalarArithmeticExpressionSystemProtocol', 'shift_right', 'base'),
        ('test_arg_types_arithmetic', 'SubstraitScalarArithmeticExpressionSystemProtocol', 'shift_right', 'shift'),
        ('test_arg_types_arithmetic', 'SubstraitScalarArithmeticExpressionSystemProtocol', 'shift_right_unsigned', 'base'),
        ('test_arg_types_arithmetic', 'SubstraitScalarArithmeticExpressionSystemProtocol', 'shift_right_unsigned', 'shift'),
        ('test_arg_types_arithmetic', 'SubstraitScalarArithmeticExpressionSystemProtocol', 'sign', 'x'),
        ('test_arg_types_arithmetic', 'SubstraitScalarArithmeticExpressionSystemProtocol', 'sin', 'x'),
        ('test_arg_types_arithmetic', 'SubstraitScalarArithmeticExpressionSystemProtocol', 'sinh', 'x'),
        ('test_arg_types_arithmetic', 'SubstraitScalarArithmeticExpressionSystemProtocol', 'sqrt', 'x'),
        ('test_arg_types_arithmetic', 'SubstraitScalarArithmeticExpressionSystemProtocol', 'subtract', 'x'),
        ('test_arg_types_arithmetic', 'SubstraitScalarArithmeticExpressionSystemProtocol', 'tan', 'x'),
        ('test_arg_types_arithmetic', 'SubstraitScalarArithmeticExpressionSystemProtocol', 'tanh', 'x'),
        ('test_arg_types_boolean', 'MountainAshScalarBooleanExpressionSystemProtocol', 'xor_parity', 'a'),
        ('test_arg_types_boolean', 'MountainAshScalarBooleanExpressionSystemProtocol', 'xor_parity', 'b'),
        ('test_arg_types_boolean', 'MountainAshScalarTernaryExpressionSystemProtocol', 'is_false_ternary', 'operand'),
        ('test_arg_types_boolean', 'MountainAshScalarTernaryExpressionSystemProtocol', 'is_known', 'operand'),
        ('test_arg_types_boolean', 'MountainAshScalarTernaryExpressionSystemProtocol', 'is_true_ternary', 'operand'),
        ('test_arg_types_boolean', 'MountainAshScalarTernaryExpressionSystemProtocol', 'is_unknown', 'operand'),
        ('test_arg_types_boolean', 'MountainAshScalarTernaryExpressionSystemProtocol', 'maybe_false', 'operand'),
        ('test_arg_types_boolean', 'MountainAshScalarTernaryExpressionSystemProtocol', 'maybe_true', 'operand'),
        ('test_arg_types_boolean', 'MountainAshScalarTernaryExpressionSystemProtocol', 't_and', 'left'),
        ('test_arg_types_boolean', 'MountainAshScalarTernaryExpressionSystemProtocol', 't_and', 'right'),
        ('test_arg_types_boolean', 'MountainAshScalarTernaryExpressionSystemProtocol', 't_eq', 'left'),
        ('test_arg_types_boolean', 'MountainAshScalarTernaryExpressionSystemProtocol', 't_eq', 'right'),
        ('test_arg_types_boolean', 'MountainAshScalarTernaryExpressionSystemProtocol', 't_ge', 'left'),
        ('test_arg_types_boolean', 'MountainAshScalarTernaryExpressionSystemProtocol', 't_ge', 'right'),
        ('test_arg_types_boolean', 'MountainAshScalarTernaryExpressionSystemProtocol', 't_gt', 'left'),
        ('test_arg_types_boolean', 'MountainAshScalarTernaryExpressionSystemProtocol', 't_gt', 'right'),
        ('test_arg_types_boolean', 'MountainAshScalarTernaryExpressionSystemProtocol', 't_is_in', 'members'),
        ('test_arg_types_boolean', 'MountainAshScalarTernaryExpressionSystemProtocol', 't_is_in', 'element'),
        ('test_arg_types_boolean', 'MountainAshScalarTernaryExpressionSystemProtocol', 't_is_not_in', 'members'),
        ('test_arg_types_boolean', 'MountainAshScalarTernaryExpressionSystemProtocol', 't_is_not_in', 'element'),
        ('test_arg_types_boolean', 'MountainAshScalarTernaryExpressionSystemProtocol', 't_le', 'left'),
        ('test_arg_types_boolean', 'MountainAshScalarTernaryExpressionSystemProtocol', 't_le', 'right'),
        ('test_arg_types_boolean', 'MountainAshScalarTernaryExpressionSystemProtocol', 't_lt', 'left'),
        ('test_arg_types_boolean', 'MountainAshScalarTernaryExpressionSystemProtocol', 't_lt', 'right'),
        ('test_arg_types_boolean', 'MountainAshScalarTernaryExpressionSystemProtocol', 't_ne', 'left'),
        ('test_arg_types_boolean', 'MountainAshScalarTernaryExpressionSystemProtocol', 't_ne', 'right'),
        ('test_arg_types_boolean', 'MountainAshScalarTernaryExpressionSystemProtocol', 't_not', 'operand'),
        ('test_arg_types_boolean', 'MountainAshScalarTernaryExpressionSystemProtocol', 't_or', 'left'),
        ('test_arg_types_boolean', 'MountainAshScalarTernaryExpressionSystemProtocol', 't_or', 'right'),
        ('test_arg_types_boolean', 'MountainAshScalarTernaryExpressionSystemProtocol', 't_xor', 'left'),
        ('test_arg_types_boolean', 'MountainAshScalarTernaryExpressionSystemProtocol', 't_xor', 'right'),
        ('test_arg_types_boolean', 'MountainAshScalarTernaryExpressionSystemProtocol', 't_xor_parity', 'left'),
        ('test_arg_types_boolean', 'MountainAshScalarTernaryExpressionSystemProtocol', 't_xor_parity', 'right'),
        ('test_arg_types_boolean', 'MountainAshScalarTernaryExpressionSystemProtocol', 'ternary_operand', 'x'),
        ('test_arg_types_boolean', 'MountainAshScalarTernaryExpressionSystemProtocol', 'to_ternary', 'operand'),
        ('test_arg_types_boolean', 'SubstraitScalarBooleanExpressionSystemProtocol', 'and_', 'args'),
        ('test_arg_types_boolean', 'SubstraitScalarBooleanExpressionSystemProtocol', 'and_not', 'a'),
        ('test_arg_types_boolean', 'SubstraitScalarBooleanExpressionSystemProtocol', 'and_not', 'b'),
        ('test_arg_types_boolean', 'SubstraitScalarBooleanExpressionSystemProtocol', 'not_', 'a'),
        ('test_arg_types_boolean', 'SubstraitScalarBooleanExpressionSystemProtocol', 'or_', 'args'),
        ('test_arg_types_boolean', 'SubstraitScalarBooleanExpressionSystemProtocol', 'xor', 'a'),
        ('test_arg_types_boolean', 'SubstraitScalarBooleanExpressionSystemProtocol', 'xor', 'b'),
        ('test_arg_types_comparison', 'SubstraitScalarComparisonExpressionSystemProtocol', 'between', 'high'),
        ('test_arg_types_comparison', 'SubstraitScalarComparisonExpressionSystemProtocol', 'between', 'low'),
        ('test_arg_types_comparison', 'SubstraitScalarComparisonExpressionSystemProtocol', 'between', 'x'),
        ('test_arg_types_comparison', 'SubstraitScalarComparisonExpressionSystemProtocol', 'coalesce', 'args'),
        ('test_arg_types_comparison', 'SubstraitScalarComparisonExpressionSystemProtocol', 'equal', 'x'),
        ('test_arg_types_comparison', 'SubstraitScalarComparisonExpressionSystemProtocol', 'equal', 'y'),
        ('test_arg_types_comparison', 'SubstraitScalarComparisonExpressionSystemProtocol', 'greatest', 'args'),
        ('test_arg_types_comparison', 'SubstraitScalarComparisonExpressionSystemProtocol', 'greatest_skip_null', 'args'),
        ('test_arg_types_comparison', 'SubstraitScalarComparisonExpressionSystemProtocol', 'gt', 'x'),
        ('test_arg_types_comparison', 'SubstraitScalarComparisonExpressionSystemProtocol', 'gt', 'y'),
        ('test_arg_types_comparison', 'SubstraitScalarComparisonExpressionSystemProtocol', 'gte', 'x'),
        ('test_arg_types_comparison', 'SubstraitScalarComparisonExpressionSystemProtocol', 'gte', 'y'),
        ('test_arg_types_comparison', 'SubstraitScalarComparisonExpressionSystemProtocol', 'is_distinct_from', 'x'),
        ('test_arg_types_comparison', 'SubstraitScalarComparisonExpressionSystemProtocol', 'is_distinct_from', 'y'),
        ('test_arg_types_comparison', 'MountainAshScalarComparisonExpressionSystemProtocol', 'is_duplicated', 'x'),
        ('test_arg_types_comparison', 'SubstraitScalarComparisonExpressionSystemProtocol', 'is_false', 'x'),
        ('test_arg_types_comparison', 'SubstraitScalarComparisonExpressionSystemProtocol', 'is_finite', 'x'),
        ('test_arg_types_comparison', 'SubstraitScalarComparisonExpressionSystemProtocol', 'is_infinite', 'x'),
        ('test_arg_types_comparison', 'SubstraitScalarComparisonExpressionSystemProtocol', 'is_nan', 'x'),
        ('test_arg_types_comparison', 'SubstraitScalarComparisonExpressionSystemProtocol', 'is_not_distinct_from', 'x'),
        ('test_arg_types_comparison', 'SubstraitScalarComparisonExpressionSystemProtocol', 'is_not_distinct_from', 'y'),
        ('test_arg_types_comparison', 'SubstraitScalarComparisonExpressionSystemProtocol', 'is_not_false', 'x'),
        ('test_arg_types_comparison', 'SubstraitScalarComparisonExpressionSystemProtocol', 'is_not_null', 'x'),
        ('test_arg_types_comparison', 'SubstraitScalarComparisonExpressionSystemProtocol', 'is_not_true', 'x'),
        ('test_arg_types_comparison', 'SubstraitScalarComparisonExpressionSystemProtocol', 'is_null', 'x'),
        ('test_arg_types_comparison', 'SubstraitScalarComparisonExpressionSystemProtocol', 'is_true', 'x'),
        ('test_arg_types_comparison', 'SubstraitScalarComparisonExpressionSystemProtocol', 'least', 'args'),
        ('test_arg_types_comparison', 'SubstraitScalarComparisonExpressionSystemProtocol', 'least_skip_null', 'args'),
        ('test_arg_types_comparison', 'SubstraitScalarComparisonExpressionSystemProtocol', 'lt', 'x'),
        ('test_arg_types_comparison', 'SubstraitScalarComparisonExpressionSystemProtocol', 'lt', 'y'),
        ('test_arg_types_comparison', 'SubstraitScalarComparisonExpressionSystemProtocol', 'lte', 'x'),
        ('test_arg_types_comparison', 'SubstraitScalarComparisonExpressionSystemProtocol', 'lte', 'y'),
        ('test_arg_types_comparison', 'SubstraitScalarComparisonExpressionSystemProtocol', 'not_equal', 'x'),
        ('test_arg_types_comparison', 'SubstraitScalarComparisonExpressionSystemProtocol', 'not_equal', 'y'),
        ('test_arg_types_comparison', 'SubstraitScalarComparisonExpressionSystemProtocol', 'nullif', 'x'),
        ('test_arg_types_comparison', 'SubstraitScalarComparisonExpressionSystemProtocol', 'nullif', 'y'),
        ('test_arg_types_datetime', 'MountainAshScalarDatetimeExpressionSystemProtocol', 'add_days', 'x'),
        ('test_arg_types_datetime', 'MountainAshScalarDatetimeExpressionSystemProtocol', 'add_hours', 'x'),
        ('test_arg_types_datetime', 'MountainAshScalarDatetimeExpressionSystemProtocol', 'add_microseconds', 'x'),
        ('test_arg_types_datetime', 'MountainAshScalarDatetimeExpressionSystemProtocol', 'add_milliseconds', 'x'),
        ('test_arg_types_datetime', 'MountainAshScalarDatetimeExpressionSystemProtocol', 'add_minutes', 'x'),
        ('test_arg_types_datetime', 'MountainAshScalarDatetimeExpressionSystemProtocol', 'add_months', 'x'),
        ('test_arg_types_datetime', 'MountainAshScalarDatetimeExpressionSystemProtocol', 'add_seconds', 'x'),
        ('test_arg_types_datetime', 'MountainAshScalarDatetimeExpressionSystemProtocol', 'add_years', 'x'),
        ('test_arg_types_datetime', 'MountainAshScalarDatetimeExpressionSystemProtocol', 'ceil_dt', 'x'),
        ('test_arg_types_datetime', 'MountainAshScalarDatetimeExpressionSystemProtocol', 'day', 'x'),
        ('test_arg_types_datetime', 'MountainAshScalarDatetimeExpressionSystemProtocol', 'day_of_week', 'x'),
        ('test_arg_types_datetime', 'MountainAshScalarDatetimeExpressionSystemProtocol', 'day_of_year', 'x'),
        ('test_arg_types_datetime', 'MountainAshScalarDatetimeExpressionSystemProtocol', 'diff_days', 'x'),
        ('test_arg_types_datetime', 'MountainAshScalarDatetimeExpressionSystemProtocol', 'diff_hours', 'x'),
        ('test_arg_types_datetime', 'MountainAshScalarDatetimeExpressionSystemProtocol', 'diff_milliseconds', 'x'),
        ('test_arg_types_datetime', 'MountainAshScalarDatetimeExpressionSystemProtocol', 'diff_minutes', 'x'),
        ('test_arg_types_datetime', 'MountainAshScalarDatetimeExpressionSystemProtocol', 'diff_months', 'x'),
        ('test_arg_types_datetime', 'MountainAshScalarDatetimeExpressionSystemProtocol', 'diff_seconds', 'x'),
        ('test_arg_types_datetime', 'MountainAshScalarDatetimeExpressionSystemProtocol', 'diff_years', 'x'),
        ('test_arg_types_datetime', 'MountainAshScalarDatetimeExpressionSystemProtocol', 'floor_dt', 'x'),
        ('test_arg_types_datetime', 'MountainAshScalarDatetimeExpressionSystemProtocol', 'hour', 'x'),
        ('test_arg_types_datetime', 'MountainAshScalarDatetimeExpressionSystemProtocol', 'is_dst', 'x'),
        ('test_arg_types_datetime', 'MountainAshScalarDatetimeExpressionSystemProtocol', 'is_leap_year', 'x'),
        ('test_arg_types_datetime', 'MountainAshScalarDatetimeExpressionSystemProtocol', 'iso_year', 'x'),
        ('test_arg_types_datetime', 'MountainAshScalarDatetimeExpressionSystemProtocol', 'microsecond', 'x'),
        ('test_arg_types_datetime', 'MountainAshScalarDatetimeExpressionSystemProtocol', 'millisecond', 'x'),
        ('test_arg_types_datetime', 'MountainAshScalarDatetimeExpressionSystemProtocol', 'minute', 'x'),
        ('test_arg_types_datetime', 'MountainAshScalarDatetimeExpressionSystemProtocol', 'month', 'x'),
        ('test_arg_types_datetime', 'MountainAshScalarDatetimeExpressionSystemProtocol', 'nanosecond', 'x'),
        ('test_arg_types_datetime', 'MountainAshScalarDatetimeExpressionSystemProtocol', 'offset_by', 'x'),
        ('test_arg_types_datetime', 'MountainAshScalarDatetimeExpressionSystemProtocol', 'quarter', 'x'),
        ('test_arg_types_datetime', 'MountainAshScalarDatetimeExpressionSystemProtocol', 'round_dt', 'x'),
        ('test_arg_types_datetime', 'MountainAshScalarDatetimeExpressionSystemProtocol', 'second', 'x'),
        ('test_arg_types_datetime', 'MountainAshScalarDatetimeExpressionSystemProtocol', 'timezone_offset', 'x'),
        ('test_arg_types_datetime', 'MountainAshScalarDatetimeExpressionSystemProtocol', 'total_microseconds', 'x'),
        ('test_arg_types_datetime', 'MountainAshScalarDatetimeExpressionSystemProtocol', 'total_milliseconds', 'x'),
        ('test_arg_types_datetime', 'MountainAshScalarDatetimeExpressionSystemProtocol', 'total_minutes', 'x'),
        ('test_arg_types_datetime', 'MountainAshScalarDatetimeExpressionSystemProtocol', 'total_seconds', 'x'),
        ('test_arg_types_datetime', 'MountainAshScalarDatetimeExpressionSystemProtocol', 'truncate', 'x'),
        ('test_arg_types_datetime', 'MountainAshScalarDatetimeExpressionSystemProtocol', 'unix_timestamp', 'x'),
        ('test_arg_types_datetime', 'MountainAshScalarDatetimeExpressionSystemProtocol', 'week_of_year', 'x'),
        ('test_arg_types_datetime', 'MountainAshScalarDatetimeExpressionSystemProtocol', 'year', 'x'),
        ('test_arg_types_datetime', 'SubstraitScalarDatetimeExpressionSystemProtocol', 'add', 'x'),
        ('test_arg_types_datetime', 'SubstraitScalarDatetimeExpressionSystemProtocol', 'add', 'y'),
        ('test_arg_types_datetime', 'SubstraitScalarDatetimeExpressionSystemProtocol', 'add_intervals', 'x'),
        ('test_arg_types_datetime', 'SubstraitScalarDatetimeExpressionSystemProtocol', 'assume_timezone', 'x'),
        ('test_arg_types_datetime', 'SubstraitScalarDatetimeExpressionSystemProtocol', 'extract', 'x'),
        ('test_arg_types_datetime', 'SubstraitScalarDatetimeExpressionSystemProtocol', 'extract_boolean', 'x'),
        ('test_arg_types_datetime', 'SubstraitScalarDatetimeExpressionSystemProtocol', 'gt', 'x'),
        ('test_arg_types_datetime', 'SubstraitScalarDatetimeExpressionSystemProtocol', 'gt', 'y'),
        ('test_arg_types_datetime', 'SubstraitScalarDatetimeExpressionSystemProtocol', 'gte', 'x'),
        ('test_arg_types_datetime', 'SubstraitScalarDatetimeExpressionSystemProtocol', 'gte', 'y'),
        ('test_arg_types_datetime', 'SubstraitScalarDatetimeExpressionSystemProtocol', 'lt', 'x'),
        ('test_arg_types_datetime', 'SubstraitScalarDatetimeExpressionSystemProtocol', 'lt', 'y'),
        ('test_arg_types_datetime', 'SubstraitScalarDatetimeExpressionSystemProtocol', 'lte', 'x'),
        ('test_arg_types_datetime', 'SubstraitScalarDatetimeExpressionSystemProtocol', 'lte', 'y'),
        ('test_arg_types_datetime', 'SubstraitScalarDatetimeExpressionSystemProtocol', 'multiply', 'x'),
        ('test_arg_types_datetime', 'SubstraitScalarDatetimeExpressionSystemProtocol', 'multiply', 'y'),
        ('test_arg_types_datetime', 'SubstraitScalarDatetimeExpressionSystemProtocol', 'strftime', 'x'),
        ('test_arg_types_datetime', 'SubstraitScalarDatetimeExpressionSystemProtocol', 'strptime_date', 'x'),
        ('test_arg_types_datetime', 'SubstraitScalarDatetimeExpressionSystemProtocol', 'strptime_time', 'x'),
        ('test_arg_types_datetime', 'SubstraitScalarDatetimeExpressionSystemProtocol', 'strptime_timestamp', 'x'),
        ('test_arg_types_datetime', 'SubstraitScalarDatetimeExpressionSystemProtocol', 'subtract', 'x'),
        ('test_arg_types_datetime', 'SubstraitScalarDatetimeExpressionSystemProtocol', 'subtract', 'y'),
        ('test_arg_types_list', 'MountainAshScalarListExpressionSystemProtocol', 'list_contains', 'x'),
        ('test_arg_types_list', 'MountainAshScalarListExpressionSystemProtocol', 'list_explode', 'x'),
        ('test_arg_types_list', 'MountainAshScalarListExpressionSystemProtocol', 'list_get', 'x'),
        ('test_arg_types_list', 'MountainAshScalarListExpressionSystemProtocol', 'list_join', 'x'),
        ('test_arg_types_list', 'MountainAshScalarListExpressionSystemProtocol', 'list_len', 'x'),
        ('test_arg_types_list', 'MountainAshScalarListExpressionSystemProtocol', 'list_max', 'x'),
        ('test_arg_types_list', 'MountainAshScalarListExpressionSystemProtocol', 'list_mean', 'x'),
        ('test_arg_types_list', 'MountainAshScalarListExpressionSystemProtocol', 'list_min', 'x'),
        ('test_arg_types_list', 'MountainAshScalarListExpressionSystemProtocol', 'list_sort', 'x'),
        ('test_arg_types_list', 'MountainAshScalarListExpressionSystemProtocol', 'list_sum', 'x'),
        ('test_arg_types_list', 'MountainAshScalarListExpressionSystemProtocol', 'list_unique', 'x'),
        ('test_arg_types_logarithmic', 'SubstraitScalarLogarithmicExpressionSystemProtocol', 'ln', 'x'),
        ('test_arg_types_logarithmic', 'SubstraitScalarLogarithmicExpressionSystemProtocol', 'log10', 'x'),
        ('test_arg_types_logarithmic', 'SubstraitScalarLogarithmicExpressionSystemProtocol', 'log1p', 'x'),
        ('test_arg_types_logarithmic', 'SubstraitScalarLogarithmicExpressionSystemProtocol', 'log2', 'x'),
        ('test_arg_types_logarithmic', 'SubstraitScalarLogarithmicExpressionSystemProtocol', 'logb', 'base'),
        ('test_arg_types_logarithmic', 'SubstraitScalarLogarithmicExpressionSystemProtocol', 'logb', 'x'),
        ('test_arg_types_misc', None, 'buffer', 'buffer_radius'),
        ('test_arg_types_misc', None, 'buffer', 'geom'),
        ('test_arg_types_misc', None, 'centroid', 'geom'),
        ('test_arg_types_misc', None, 'col', 'x'),
        ('test_arg_types_misc', None, 'collection_extract', 'geom_collection'),
        ('test_arg_types_misc', None, 'dimension', 'geom'),
        ('test_arg_types_misc', None, 'envelope', 'geom'),
        ('test_arg_types_misc', None, 'flip_coordinates', 'geom_collection'),
        ('test_arg_types_misc', None, 'geometry_type', 'geom'),
        ('test_arg_types_misc', None, 'is_closed', 'geom'),
        ('test_arg_types_misc', None, 'is_empty', 'geom'),
        ('test_arg_types_misc', None, 'is_ring', 'geom'),
        ('test_arg_types_misc', None, 'is_simple', 'geom'),
        ('test_arg_types_misc', None, 'is_valid', 'geom'),
        ('test_arg_types_misc', None, 'make_line', 'geom1'),
        ('test_arg_types_misc', None, 'make_line', 'geom2'),
        ('test_arg_types_misc', None, 'minimum_bounding_circle', 'geom'),
        ('test_arg_types_misc', None, 'num_points', 'geom'),
        ('test_arg_types_misc', None, 'point', 'x'),
        ('test_arg_types_misc', None, 'point', 'y'),
        ('test_arg_types_misc', None, 'remove_repeated_points', 'geom'),
        ('test_arg_types_misc', None, 'x_coordinate', 'point'),
        ('test_arg_types_misc', None, 'y_coordinate', 'point'),
        ('test_arg_types_misc', 'SubstraitCastExpressionSystemProtocol', 'cast', 'x'),
        ('test_arg_types_misc', 'SubstraitConditionalExpressionSystemProtocol', 'if_then_else', 'condition'),
        ('test_arg_types_misc', 'SubstraitConditionalExpressionSystemProtocol', 'if_then_else', 'if_false'),
        ('test_arg_types_misc', 'SubstraitConditionalExpressionSystemProtocol', 'if_then_else', 'if_true'),
        ('test_arg_types_misc', 'SubstraitScalarSetExpressionSystemProtocol', 'index_in', 'haystack'),
        ('test_arg_types_misc', 'SubstraitScalarSetExpressionSystemProtocol', 'index_in', 'needle'),
        ('test_arg_types_misc', 'SubstraitScalarSetExpressionSystemProtocol', 'is_in', 'haystack'),
        ('test_arg_types_misc', 'SubstraitScalarSetExpressionSystemProtocol', 'is_in', 'needle'),
        ('test_arg_types_misc', 'SubstraitScalarSetExpressionSystemProtocol', 'is_not_in', 'haystack'),
        ('test_arg_types_misc', 'SubstraitScalarSetExpressionSystemProtocol', 'is_not_in', 'needle'),
        ('test_arg_types_rounding', 'SubstraitScalarRoundingExpressionSystemProtocol', 'ceil', 'x'),
        ('test_arg_types_rounding', 'SubstraitScalarRoundingExpressionSystemProtocol', 'floor', 'x'),
        ('test_arg_types_rounding', 'SubstraitScalarRoundingExpressionSystemProtocol', 'round', 'x'),
        ('test_arg_types_string', 'MountainAshScalarStringExpressionSystemProtocol', 'json_decode', 'x'),
        ('test_arg_types_struct', 'MountainAshScalarStructExpressionSystemProtocol', 'struct_field', 'x'),
        ('test_arg_types_window', 'MountainashWindowExpressionSystemProtocol', 'backward_fill', 'x'),
        ('test_arg_types_window', 'MountainashWindowExpressionSystemProtocol', 'cum_count', 'x'),
        ('test_arg_types_window', 'MountainashWindowExpressionSystemProtocol', 'cum_max', 'x'),
        ('test_arg_types_window', 'MountainashWindowExpressionSystemProtocol', 'cum_min', 'x'),
        ('test_arg_types_window', 'MountainashWindowExpressionSystemProtocol', 'cum_prod', 'x'),
        ('test_arg_types_window', 'MountainashWindowExpressionSystemProtocol', 'diff', 'x'),
        ('test_arg_types_window', 'MountainashWindowExpressionSystemProtocol', 'forward_fill', 'x'),
        ('test_arg_types_window', 'SubstraitWindowArithmeticExpressionSystemProtocol', 'dense_rank', 'order_by'),
        ('test_arg_types_window', 'SubstraitWindowArithmeticExpressionSystemProtocol', 'first_value', 'x'),
        ('test_arg_types_window', 'SubstraitWindowArithmeticExpressionSystemProtocol', 'lag', 'x'),
        ('test_arg_types_window', 'SubstraitWindowArithmeticExpressionSystemProtocol', 'last_value', 'x'),
        ('test_arg_types_window', 'SubstraitWindowArithmeticExpressionSystemProtocol', 'lead', 'x'),
        ('test_arg_types_window', 'SubstraitWindowArithmeticExpressionSystemProtocol', 'nth_value', 'window_offset'),
        ('test_arg_types_window', 'SubstraitWindowArithmeticExpressionSystemProtocol', 'nth_value', 'x'),
        ('test_arg_types_window', 'SubstraitWindowArithmeticExpressionSystemProtocol', 'ntile', 'x'),
        ('test_arg_types_window', 'SubstraitWindowArithmeticExpressionSystemProtocol', 'rank', 'order_by'),
        ('test_arg_types_window', 'SubstraitWindowArithmeticExpressionSystemProtocol', 'row_number', 'order_by'),
    }
}

_KNOWN_UNTESTED_OPTION_PARAMS: dict[tuple[str, str, str], KnownGap] = {
    key: KnownGap(
        gap_kind=GapKind.UNTESTED_OPTION,
        reason=(
            "Option behavior coverage is not implemented yet; tracked explicitly "
            "by option-param guard"
        ),
        since="2026-05-12",
    )
    for key in {
        # time_unit behavior is covered by the conform matrix and test_parse_default_precision.py,
        # not by an option-disposition cell.
        ("SubstraitScalarDatetimeExpressionSystemProtocol", "parse_default", "time_unit"),
        ("SubstraitScalarDatetimeExpressionSystemProtocol", "parse_datetime_default", "time_unit"),
        ("MountainAshNameExpressionSystemProtocol", "alias", "name"),
        ("MountainAshNameExpressionSystemProtocol", "prefix", "prefix"),
        ("MountainAshNameExpressionSystemProtocol", "suffix", "suffix"),
        # NOTE: datetime option params are retagged below with precise, backlog-linked
        # reasons (see _KNOWN_UNTESTED_OPTION_PARAMS.update(...) after this comprehension).
        ("MountainAshScalarListExpressionSystemProtocol", "list_diff", "n"),
        ("MountainAshScalarListExpressionSystemProtocol", "list_diff", "null_behavior"),
        ("MountainAshScalarListExpressionSystemProtocol", "list_gather", "null_on_oob"),
        ("MountainAshScalarListExpressionSystemProtocol", "list_gather_every", "offset"),
        ("MountainAshScalarListExpressionSystemProtocol", "list_get", "index"),
        ("MountainAshScalarListExpressionSystemProtocol", "list_item", "index"),
        ("MountainAshScalarListExpressionSystemProtocol", "list_join", "separator"),
        ("MountainAshScalarListExpressionSystemProtocol", "list_sample", "fraction"),
        ("MountainAshScalarListExpressionSystemProtocol", "list_sample", "seed"),
        ("MountainAshScalarListExpressionSystemProtocol", "list_sample", "shuffle"),
        ("MountainAshScalarListExpressionSystemProtocol", "list_sample", "with_replacement"),
        ("MountainAshScalarListExpressionSystemProtocol", "list_slice", "length"),
        ("MountainAshScalarListExpressionSystemProtocol", "list_sort", "descending"),
        ("MountainAshScalarListExpressionSystemProtocol", "list_std", "ddof"),
        ("MountainAshScalarListExpressionSystemProtocol", "list_to_array", "width"),
        ("MountainAshScalarListExpressionSystemProtocol", "list_t_contains", "item_unknown_values"),
        ("MountainAshScalarListExpressionSystemProtocol", "list_to_struct", "fields"),
        ("MountainAshScalarListExpressionSystemProtocol", "list_to_struct", "n_field_strategy"),
        ("MountainAshScalarListExpressionSystemProtocol", "list_to_struct", "upper_bound"),
        ("MountainAshScalarListExpressionSystemProtocol", "list_var", "ddof"),
        ("MountainAshScalarStringExpressionSystemProtocol", "decode", "encoding"),
        ("MountainAshScalarStringExpressionSystemProtocol", "decode", "strict"),
        ("MountainAshScalarStringExpressionSystemProtocol", "encode", "encoding"),
        ("MountainAshScalarStringExpressionSystemProtocol", "extract_groups", "pattern"),
        ("MountainAshScalarStringExpressionSystemProtocol", "json_decode", "dtype"),
        ("MountainAshScalarStringExpressionSystemProtocol", "json_path_match", "json_path"),
        ("MountainAshScalarStringExpressionSystemProtocol", "regex_contains", "case_sensitivity"),
        ("MountainAshScalarStringExpressionSystemProtocol", "strip_suffix", "suffix"),
        ("MountainAshScalarStringExpressionSystemProtocol", "to_integer", "base"),
        ("MountainAshScalarStringExpressionSystemProtocol", "to_time", "format"),
        ("MountainAshScalarStructExpressionSystemProtocol", "struct_field", "field_name"),
        ("MountainAshScalarTernaryExpressionSystemProtocol", "collect_values", "values"),
        ("MountainAshScalarTernaryExpressionSystemProtocol", "t_eq", "left_unknown"),
        ("MountainAshScalarTernaryExpressionSystemProtocol", "t_eq", "right_unknown"),
        ("MountainAshScalarTernaryExpressionSystemProtocol", "t_ge", "left_unknown"),
        ("MountainAshScalarTernaryExpressionSystemProtocol", "t_ge", "right_unknown"),
        ("MountainAshScalarTernaryExpressionSystemProtocol", "t_gt", "left_unknown"),
        ("MountainAshScalarTernaryExpressionSystemProtocol", "t_gt", "right_unknown"),
        ("MountainAshScalarTernaryExpressionSystemProtocol", "t_le", "left_unknown"),
        ("MountainAshScalarTernaryExpressionSystemProtocol", "t_le", "right_unknown"),
        ("MountainAshScalarTernaryExpressionSystemProtocol", "t_lt", "left_unknown"),
        ("MountainAshScalarTernaryExpressionSystemProtocol", "t_lt", "right_unknown"),
        ("MountainAshScalarTernaryExpressionSystemProtocol", "t_ne", "left_unknown"),
        ("MountainAshScalarTernaryExpressionSystemProtocol", "t_ne", "right_unknown"),
        # Membership sentinel-unknown options (item 60): value-sensitive, covered
        # by the membership semantics suite rather than the argument matrix — the
        # same arg-matrix gap as the comparison ops' *_unknown options above.
        ("MountainAshScalarSetExpressionSystemProtocol", "is_in", "unknown_values"),
        ("MountainAshScalarSetExpressionSystemProtocol", "is_in", "member_unknown_values"),
        ("MountainAshScalarSetExpressionSystemProtocol", "is_not_in", "unknown_values"),
        ("MountainAshScalarSetExpressionSystemProtocol", "is_not_in", "member_unknown_values"),
        ("MountainAshScalarTernaryExpressionSystemProtocol", "t_is_in", "unknown_values"),
        ("MountainAshScalarTernaryExpressionSystemProtocol", "t_is_in", "member_unknown_values"),
        ("MountainAshScalarTernaryExpressionSystemProtocol", "t_is_not_in", "unknown_values"),
        ("MountainAshScalarTernaryExpressionSystemProtocol", "t_is_not_in", "member_unknown_values"),
        ("MountainashWindowExpressionSystemProtocol", "backward_fill", "limit"),
        ("MountainashWindowExpressionSystemProtocol", "cum_count", "reverse"),
        ("MountainashWindowExpressionSystemProtocol", "cum_max", "reverse"),
        ("MountainashWindowExpressionSystemProtocol", "cum_min", "reverse"),
        ("MountainashWindowExpressionSystemProtocol", "cum_prod", "reverse"),
        ("MountainashWindowExpressionSystemProtocol", "cum_sum", "reverse"),
        ("MountainashWindowExpressionSystemProtocol", "diff", "n"),
        ("MountainashWindowExpressionSystemProtocol", "forward_fill", "limit"),
        ("SubstraitAggregateArithmeticExpressionSystemProtocol", "avg", "overflow"),
        ("SubstraitAggregateArithmeticExpressionSystemProtocol", "corr", "rounding"),
        ("SubstraitAggregateArithmeticExpressionSystemProtocol", "median", "rounding"),
        ("SubstraitAggregateArithmeticExpressionSystemProtocol", "product", "overflow"),
        ("SubstraitAggregateArithmeticExpressionSystemProtocol", "quantile", "rounding"),
        ("SubstraitAggregateArithmeticExpressionSystemProtocol", "std_dev", "distribution"),
        ("SubstraitAggregateArithmeticExpressionSystemProtocol", "std_dev", "rounding"),
        ("SubstraitAggregateArithmeticExpressionSystemProtocol", "sum", "overflow"),
        ("SubstraitAggregateArithmeticExpressionSystemProtocol", "sum0", "overflow"),
        ("SubstraitAggregateArithmeticExpressionSystemProtocol", "variance", "distribution"),
        ("SubstraitAggregateArithmeticExpressionSystemProtocol", "variance", "rounding"),
        ("SubstraitAggregateGenericExpressionSystemProtocol", "any_value", "ignore_nulls"),
        ("SubstraitAggregateGenericExpressionSystemProtocol", "count", "overflow"),
        ("SubstraitAggregateGenericExpressionSystemProtocol", "count_records", "overflow"),
        ("SubstraitAggregateStringExpressionSystemProtocol", "string_agg", "separator"),
        ("SubstraitCastExpressionSystemProtocol", "cast", "dtype"),
        # failure_behavior IS behaviorally covered -- see
        # tests/expressions/cross_backend/test_cast.py::TestCastFailureBehavior
        # (throw vs null-on-failure, per-backend) -- but that coverage lives
        # outside the argument_types matrix apparatus (OP_SPECS/TESTED_PARAMS),
        # same precedent as `dtype` immediately above.
        ("SubstraitCastExpressionSystemProtocol", "cast", "failure_behavior"),
        ("SubstraitLiteralExpressionSystemProtocol", "lit", "x"),
        ("SubstraitScalarArithmeticExpressionSystemProtocol", "abs", "overflow"),
        ("SubstraitScalarArithmeticExpressionSystemProtocol", "acos", "on_domain_error"),
        ("SubstraitScalarArithmeticExpressionSystemProtocol", "acos", "rounding"),
        ("SubstraitScalarArithmeticExpressionSystemProtocol", "acosh", "on_domain_error"),
        ("SubstraitScalarArithmeticExpressionSystemProtocol", "acosh", "rounding"),
        ("SubstraitScalarArithmeticExpressionSystemProtocol", "add", "overflow"),
        ("SubstraitScalarArithmeticExpressionSystemProtocol", "asin", "on_domain_error"),
        ("SubstraitScalarArithmeticExpressionSystemProtocol", "asin", "rounding"),
        ("SubstraitScalarArithmeticExpressionSystemProtocol", "asinh", "rounding"),
        ("SubstraitScalarArithmeticExpressionSystemProtocol", "atan", "rounding"),
        ("SubstraitScalarArithmeticExpressionSystemProtocol", "atan2", "on_domain_error"),
        ("SubstraitScalarArithmeticExpressionSystemProtocol", "atan2", "rounding"),
        ("SubstraitScalarArithmeticExpressionSystemProtocol", "atanh", "on_domain_error"),
        ("SubstraitScalarArithmeticExpressionSystemProtocol", "atanh", "rounding"),
        ("SubstraitScalarArithmeticExpressionSystemProtocol", "cos", "rounding"),
        ("SubstraitScalarArithmeticExpressionSystemProtocol", "cosh", "rounding"),
        ("SubstraitScalarArithmeticExpressionSystemProtocol", "degrees", "rounding"),
        ("SubstraitScalarArithmeticExpressionSystemProtocol", "divide", "on_division_by_zero"),
        ("SubstraitScalarArithmeticExpressionSystemProtocol", "divide", "on_domain_error"),
        ("SubstraitScalarArithmeticExpressionSystemProtocol", "divide", "overflow"),
        ("SubstraitScalarArithmeticExpressionSystemProtocol", "exp", "rounding"),
        ("SubstraitScalarArithmeticExpressionSystemProtocol", "factorial", "overflow"),
        ("SubstraitScalarArithmeticExpressionSystemProtocol", "modulus", "division_type"),
        ("SubstraitScalarArithmeticExpressionSystemProtocol", "modulus", "on_domain_error"),
        ("SubstraitScalarArithmeticExpressionSystemProtocol", "modulus", "overflow"),
        ("SubstraitScalarArithmeticExpressionSystemProtocol", "multiply", "overflow"),
        ("SubstraitScalarArithmeticExpressionSystemProtocol", "negate", "overflow"),
        ("SubstraitScalarArithmeticExpressionSystemProtocol", "power", "overflow"),
        ("SubstraitScalarArithmeticExpressionSystemProtocol", "radians", "rounding"),
        ("SubstraitScalarArithmeticExpressionSystemProtocol", "sin", "rounding"),
        ("SubstraitScalarArithmeticExpressionSystemProtocol", "sinh", "rounding"),
        ("SubstraitScalarArithmeticExpressionSystemProtocol", "sqrt", "on_domain_error"),
        ("SubstraitScalarArithmeticExpressionSystemProtocol", "sqrt", "rounding"),
        ("SubstraitScalarArithmeticExpressionSystemProtocol", "subtract", "overflow"),
        ("SubstraitScalarArithmeticExpressionSystemProtocol", "tan", "rounding"),
        ("SubstraitScalarArithmeticExpressionSystemProtocol", "tanh", "rounding"),
        ("SubstraitScalarComparisonExpressionSystemProtocol", "between", "closed"),
        # NOTE: Substrait datetime option params are retagged below with precise,
        # backlog-linked reasons (see the .update(...) calls after this comprehension).
        ("SubstraitScalarLogarithmicExpressionSystemProtocol", "ln", "on_domain_error"),
        ("SubstraitScalarLogarithmicExpressionSystemProtocol", "ln", "on_log_zero"),
        ("SubstraitScalarLogarithmicExpressionSystemProtocol", "ln", "rounding"),
        ("SubstraitScalarLogarithmicExpressionSystemProtocol", "log10", "on_domain_error"),
        ("SubstraitScalarLogarithmicExpressionSystemProtocol", "log10", "on_log_zero"),
        ("SubstraitScalarLogarithmicExpressionSystemProtocol", "log10", "rounding"),
        ("SubstraitScalarLogarithmicExpressionSystemProtocol", "log1p", "on_domain_error"),
        ("SubstraitScalarLogarithmicExpressionSystemProtocol", "log1p", "on_log_zero"),
        ("SubstraitScalarLogarithmicExpressionSystemProtocol", "log1p", "rounding"),
        ("SubstraitScalarLogarithmicExpressionSystemProtocol", "log2", "on_domain_error"),
        ("SubstraitScalarLogarithmicExpressionSystemProtocol", "log2", "on_log_zero"),
        ("SubstraitScalarLogarithmicExpressionSystemProtocol", "log2", "rounding"),
        ("SubstraitScalarLogarithmicExpressionSystemProtocol", "logb", "on_domain_error"),
        ("SubstraitScalarLogarithmicExpressionSystemProtocol", "logb", "on_log_zero"),
        ("SubstraitScalarLogarithmicExpressionSystemProtocol", "logb", "rounding"),
        ("SubstraitScalarRoundingExpressionSystemProtocol", "round", "rounding"),
        ("SubstraitScalarRoundingExpressionSystemProtocol", "round", "s"),
        ("SubstraitScalarStringExpressionSystemProtocol", "center", "padding"),
        ("SubstraitScalarStringExpressionSystemProtocol", "contains", "case_sensitivity"),
        ("SubstraitScalarStringExpressionSystemProtocol", "count_substring", "case_sensitivity"),
        ("SubstraitScalarStringExpressionSystemProtocol", "ends_with", "case_sensitivity"),
        ("SubstraitScalarStringExpressionSystemProtocol", "like", "case_sensitivity"),
        # Regexp positional int options (position/occurrence/group) and the
        # regexp_replace/regexp_string_split dotall/multiline flags are drained
        # by the disposition matrices in test_arg_types_string.py.
        ("SubstraitScalarStringExpressionSystemProtocol", "replace", "case_sensitivity"),
        ("SubstraitScalarStringExpressionSystemProtocol", "starts_with", "case_sensitivity"),
        ("SubstraitScalarStringExpressionSystemProtocol", "strpos", "case_sensitivity"),
    }
}

# Datetime option params — retagged with precise, backlog-linked reasons (PR-C).
# strptime_time is still genuinely unimplemented in the API builder.
_KNOWN_UNTESTED_OPTION_PARAMS.update(
    {
        key: KnownGap(
            gap_kind=GapKind.UNTESTED_OPTION,
            reason=(
                "operation not implemented in API builder — the option cannot be "
                "wired until the op exists; see backlog: substrait-datetime-missing-ops"
            ),
            since="2026-07-25",
        )
        for key in {
            ("SubstraitScalarDatetimeExpressionSystemProtocol", "strptime_time", "format"),
        }
    }
)
# round_temporal/round_calendar (item 74): rounding/unit/multiple ARE real,
# fully implemented, and cross-backend tested -- but via a dedicated plain
# pytest file (tests/expressions/cross_backend/test_datetime_rounding.py),
# not via this module's OPTION_DISPOSITIONS/param_taxonomy machinery (that
# would require building a full per-value disposition matrix mirroring
# truncate/round_dt/ceil_dt/floor_dt's _unit_* helpers above, out of scope
# for this PR). origin is permanently excluded from v1 (real Substrait
# types it as an arguments-channel value, not a string option; any
# non-None value always raises InvalidOptionValueError at build time
# regardless of backend) -- it has no legal value to ever test.
_KNOWN_UNTESTED_OPTION_PARAMS.update(
    {
        ("SubstraitScalarDatetimeExpressionSystemProtocol", "round_calendar", "multiple"): KnownGap(
            gap_kind=GapKind.UNTESTED_OPTION,
            reason=(
                "tested via a dedicated cross-backend test file, not this "
                "module's disposition matrix — see backlog: "
                "round-temporal-calendar-real-implementation"
            ),
            since="2026-08-16",
        ),
        ("SubstraitScalarDatetimeExpressionSystemProtocol", "round_calendar", "rounding"): KnownGap(
            gap_kind=GapKind.UNTESTED_OPTION,
            reason=(
                "tested via a dedicated cross-backend test file, not this "
                "module's disposition matrix — see backlog: "
                "round-temporal-calendar-real-implementation"
            ),
            since="2026-08-16",
        ),
        ("SubstraitScalarDatetimeExpressionSystemProtocol", "round_calendar", "unit"): KnownGap(
            gap_kind=GapKind.UNTESTED_OPTION,
            reason=(
                "tested via a dedicated cross-backend test file, not this "
                "module's disposition matrix — see backlog: "
                "round-temporal-calendar-real-implementation"
            ),
            since="2026-08-16",
        ),
        ("SubstraitScalarDatetimeExpressionSystemProtocol", "round_temporal", "multiple"): KnownGap(
            gap_kind=GapKind.UNTESTED_OPTION,
            reason=(
                "tested via a dedicated cross-backend test file, not this "
                "module's disposition matrix — see backlog: "
                "round-temporal-calendar-real-implementation"
            ),
            since="2026-08-16",
        ),
        ("SubstraitScalarDatetimeExpressionSystemProtocol", "round_temporal", "rounding"): KnownGap(
            gap_kind=GapKind.UNTESTED_OPTION,
            reason=(
                "tested via a dedicated cross-backend test file, not this "
                "module's disposition matrix — see backlog: "
                "round-temporal-calendar-real-implementation"
            ),
            since="2026-08-16",
        ),
        ("SubstraitScalarDatetimeExpressionSystemProtocol", "round_temporal", "unit"): KnownGap(
            gap_kind=GapKind.UNTESTED_OPTION,
            reason=(
                "tested via a dedicated cross-backend test file, not this "
                "module's disposition matrix — see backlog: "
                "round-temporal-calendar-real-implementation"
            ),
            since="2026-08-16",
        ),
    }
)
_KNOWN_UNTESTED_OPTION_PARAMS.update(
    {
        ("SubstraitScalarDatetimeExpressionSystemProtocol", "round_calendar", "origin"): KnownGap(
            gap_kind=GapKind.UNTESTED_OPTION,
            reason=(
                "origin is permanently excluded from v1 — real Substrait types it "
                "as an arguments-channel value, not a string option; any non-None "
                "value always raises InvalidOptionValueError at build time"
            ),
            since="2026-08-16",
        ),
        ("SubstraitScalarDatetimeExpressionSystemProtocol", "round_temporal", "origin"): KnownGap(
            gap_kind=GapKind.UNTESTED_OPTION,
            reason=(
                "origin is permanently excluded from v1 — real Substrait types it "
                "as an arguments-channel value, not a string option; any non-None "
                "value always raises InvalidOptionValueError at build time"
            ),
            since="2026-08-16",
        ),
    }
)

# decimal_rescale_round (item 441): internal conform key with no public builder; behaviour (scale, rounding
# mode, the carry cell, the preserved Narwhals mode refusals) is asserted across all nine identities in
# tests/expressions/cross_backend/test_decimal_rescale_round.py, not this module's disposition matrix.
_KNOWN_UNTESTED_OPTION_PARAMS.update(
    {
        ("MountainAshScalarValueExpressionSystemProtocol", "decimal_rescale_round", option): KnownGap(
            gap_kind=GapKind.UNTESTED_OPTION,
            reason=(
                "internal conform key with no public builder; tested cross-backend in "
                "tests/expressions/cross_backend/test_decimal_rescale_round.py"
            ),
            since="2026-12-14",
        )
        for option in ("s", "rounding")
    }
)

for _case_sensitivity_op in (
    "contains",
    "count_substring",
    "ends_with",
    "like",
    "replace",
    "starts_with",
    "strpos",
):
    _KNOWN_UNTESTED_OPTION_PARAMS.pop(
        (
            "SubstraitScalarStringExpressionSystemProtocol",
            _case_sensitivity_op,
            "case_sensitivity",
        )
    )

_KNOWN_UNTESTED_OPTION_PARAMS.pop(
    ("SubstraitScalarStringExpressionSystemProtocol", "center", "padding")
)
_KNOWN_UNTESTED_OPTION_PARAMS.pop(
    ("SubstraitScalarArithmeticExpressionSystemProtocol", "abs", "overflow")
)
for _overflow_op in (
    "add",
    "subtract",
    "multiply",
    "divide",
    "modulus",
    "negate",
    "power",
):
    _KNOWN_UNTESTED_OPTION_PARAMS.pop(
        (
            "SubstraitScalarArithmeticExpressionSystemProtocol",
            _overflow_op,
            "overflow",
        )
    )
for _semantic_op, _semantic_param in (
    ("acos", "on_domain_error"),
    ("acosh", "on_domain_error"),
    ("asin", "on_domain_error"),
    ("atan2", "on_domain_error"),
    ("atanh", "on_domain_error"),
    ("sqrt", "on_domain_error"),
    ("divide", "on_domain_error"),
    ("divide", "on_division_by_zero"),
    ("modulus", "division_type"),
    ("modulus", "on_domain_error"),
):
    _KNOWN_UNTESTED_OPTION_PARAMS.pop(
        (
            "SubstraitScalarArithmeticExpressionSystemProtocol",
            _semantic_op,
            _semantic_param,
        )
    )
for _rounding_op in (
    "acos",
    "acosh",
    "asin",
    "asinh",
    "atan",
    "atan2",
    "atanh",
    "cos",
    "cosh",
    "degrees",
    "exp",
    "radians",
    "sin",
    "sinh",
    "sqrt",
    "tan",
    "tanh",
):
    _KNOWN_UNTESTED_OPTION_PARAMS.pop(
        (
            "SubstraitScalarArithmeticExpressionSystemProtocol",
            _rounding_op,
            "rounding",
        )
    )
_KNOWN_UNTESTED_OPTION_PARAMS[
    ("SubstraitScalarArithmeticExpressionSystemProtocol", "factorial", "overflow")
] = KnownGap(
    gap_kind=GapKind.UNTESTED_OPTION,
    reason=(
        "operation not implemented (no FKEY) — see backlog: "
        "substrait-arithmetic-missing-ops"
    ),
    since="2026-07-21",
)


# Unit C options are pinned by conform/cross-backend contract suites. Keep them
# registered here until the argument matrix grows diagnostic-aware fixtures.
_KNOWN_UNTESTED_OPTION_PARAMS.update(
    {
            (protocol, operation, param): KnownGap(
                gap_kind=GapKind.UNTESTED_OPTION,
                reason="Option behavior coverage is not implemented yet; Unit C conform contract tests own these options",
                since="2026-08-25",
        )
        for protocol, operation, param in {
            ("MountainAshScalarBooleanExpressionSystemProtocol", "parse_boolean", "failure_behavior"),
            ("MountainAshScalarBooleanExpressionSystemProtocol", "parse_boolean", "false_values"),
            ("MountainAshScalarBooleanExpressionSystemProtocol", "parse_boolean", "true_values"),
            ("MountainAshScalarCategoricalExpressionSystemProtocol", "cast_categorical", "categories"),
            ("MountainAshScalarCategoricalExpressionSystemProtocol", "cast_categorical", "failure_behavior"),
            ("MountainAshScalarCategoricalExpressionSystemProtocol", "cast_categorical", "ordered"),
            ("MountainAshScalarCategoricalExpressionSystemProtocol", "cast_categorical", "value_type"),
            ("MountainAshScalarGeospatialExpressionSystemProtocol", "parse_geojson", "failure_behavior"),
            ("MountainAshScalarGeospatialExpressionSystemProtocol", "parse_geojson", "format"),
            ("MountainAshScalarGeospatialExpressionSystemProtocol", "parse_geopoint", "failure_behavior"),
            ("MountainAshScalarGeospatialExpressionSystemProtocol", "parse_geopoint", "format"),
            ("MountainAshScalarGeospatialExpressionSystemProtocol", "parse_geopoint", "source_representation"),
            ("MountainAshScalarGeospatialExpressionSystemProtocol", "serialize_geojson", "failure_behavior"),
            ("MountainAshScalarGeospatialExpressionSystemProtocol", "serialize_geojson", "format"),
            ("MountainAshScalarListExpressionSystemProtocol", "cast_list_items", "failure_behavior"),
            ("MountainAshScalarListExpressionSystemProtocol", "parse_list", "delimiter"),
            ("MountainAshScalarListExpressionSystemProtocol", "parse_list", "failure_behavior"),
            ("MountainAshScalarListExpressionSystemProtocol", "parse_list", "item_type"),
            ("MountainAshScalarStringExpressionSystemProtocol", "to_time", "failure_behavior"),
            ("MountainAshScalarStructExpressionSystemProtocol", "cast_struct", "failure_behavior"),
            ("SubstraitScalarDatetimeExpressionSystemProtocol", "parse_datetime_default", "failure_behavior"),
            ("SubstraitScalarDatetimeExpressionSystemProtocol", "parse_default", "failure_behavior"),
            ("SubstraitScalarDatetimeExpressionSystemProtocol", "parse_temporal_any", "failure_behavior"),
            ("SubstraitScalarDatetimeExpressionSystemProtocol", "parse_temporal_any", "kind"),
            ("SubstraitScalarDatetimeExpressionSystemProtocol", "parse_xsd_duration", "failure_behavior"),
            ("SubstraitScalarDatetimeExpressionSystemProtocol", "parse_xsd_partial_date", "failure_behavior"),
            ("SubstraitScalarDatetimeExpressionSystemProtocol", "parse_xsd_partial_date", "kind"),
            ("SubstraitScalarDatetimeExpressionSystemProtocol", "strptime_date", "failure_behavior"),
            ("SubstraitScalarDatetimeExpressionSystemProtocol", "strptime_time", "failure_behavior"),
            ("SubstraitScalarDatetimeExpressionSystemProtocol", "strptime_timestamp", "failure_behavior"),
        }
    }
)

_KNOWN_UNTESTED_OPTION_PARAMS[
    ("SubstraitLiteralExpressionSystemProtocol", "lit", "dtype")
] = KnownGap(
    gap_kind=GapKind.OTHER,
    reason=(
        "LiteralNode dtype is structural metadata, not a scalar-registry option; "
        "native dtype and null behavior are covered by "
        "test_value_classification.py::test_declared_literal_dtype_controls_native_value_kind"
    ),
    since="2026-09-14",
)


_KNOWN_UNWIRED_TESTED_OPS: dict[tuple[str, str], KnownGap] = {
    ("SubstraitFieldReferenceExpressionSystemProtocol", "col"): KnownGap(
        gap_kind=GapKind.OTHER,
        reason="Special node type (FieldReferenceNode), not dispatched through scalar function registry",
        since="2026-05-12",
    ),
    ("SubstraitLiteralExpressionSystemProtocol", "lit"): KnownGap(
        gap_kind=GapKind.OTHER,
        reason="Special node type (LiteralNode), not dispatched through scalar function registry",
        since="2026-05-12",
    ),
    **{
        key: KnownGap(
            gap_kind=GapKind.OTHER,
            reason="TESTED_PARAMS operation is covered, but registry protocol_method wiring is not in place yet",
            since="2026-05-12",
        )
        for key in {
            ("MountainAshScalarDatetimeExpressionSystemProtocol", "day"),
            ("MountainAshScalarDatetimeExpressionSystemProtocol", "day_of_week"),
            ("MountainAshScalarDatetimeExpressionSystemProtocol", "day_of_year"),
            ("MountainAshScalarDatetimeExpressionSystemProtocol", "hour"),
            ("MountainAshScalarDatetimeExpressionSystemProtocol", "iso_year"),
            ("MountainAshScalarDatetimeExpressionSystemProtocol", "microsecond"),
            ("MountainAshScalarDatetimeExpressionSystemProtocol", "millisecond"),
            ("MountainAshScalarDatetimeExpressionSystemProtocol", "minute"),
            ("MountainAshScalarDatetimeExpressionSystemProtocol", "month"),
            ("MountainAshScalarDatetimeExpressionSystemProtocol", "nanosecond"),
            ("MountainAshScalarDatetimeExpressionSystemProtocol", "quarter"),
            ("MountainAshScalarDatetimeExpressionSystemProtocol", "second"),
            ("MountainAshScalarDatetimeExpressionSystemProtocol", "timezone_offset"),
            ("MountainAshScalarDatetimeExpressionSystemProtocol", "unix_timestamp"),
            ("MountainAshScalarDatetimeExpressionSystemProtocol", "week_of_year"),
            ("MountainAshScalarDatetimeExpressionSystemProtocol", "year"),
            ("MountainAshScalarListExpressionSystemProtocol", "list_contains"),
            ("MountainAshScalarListExpressionSystemProtocol", "list_explode"),
            ("MountainAshScalarListExpressionSystemProtocol", "list_get"),
            ("MountainAshScalarListExpressionSystemProtocol", "list_join"),
            ("MountainAshScalarListExpressionSystemProtocol", "list_len"),
            ("MountainAshScalarListExpressionSystemProtocol", "list_max"),
            ("MountainAshScalarListExpressionSystemProtocol", "list_mean"),
            ("MountainAshScalarListExpressionSystemProtocol", "list_min"),
            ("MountainAshScalarListExpressionSystemProtocol", "list_sort"),
            ("MountainAshScalarListExpressionSystemProtocol", "list_sum"),
            ("MountainAshScalarListExpressionSystemProtocol", "list_unique"),
            ("MountainAshScalarStringExpressionSystemProtocol", "decode"),
            ("MountainAshScalarStringExpressionSystemProtocol", "encode"),
            ("MountainAshScalarStringExpressionSystemProtocol", "extract_groups"),
            ("MountainAshScalarStringExpressionSystemProtocol", "json_decode"),
            ("MountainAshScalarStringExpressionSystemProtocol", "json_path_match"),
            ("MountainAshScalarStringExpressionSystemProtocol", "to_integer"),
            ("MountainAshScalarStringExpressionSystemProtocol", "to_time"),
            ("MountainAshScalarStructExpressionSystemProtocol", "struct_field"),
            ("MountainAshScalarTernaryExpressionSystemProtocol", "is_false_ternary"),
            ("MountainAshScalarTernaryExpressionSystemProtocol", "is_true_ternary"),
            ("MountainashExtensionAggregateExpressionSystemProtocol", "n_unique"),
            ("MountainashWindowExpressionSystemProtocol", "backward_fill"),
            ("MountainashWindowExpressionSystemProtocol", "cum_count"),
            ("MountainashWindowExpressionSystemProtocol", "cum_max"),
            ("MountainashWindowExpressionSystemProtocol", "cum_min"),
            ("MountainashWindowExpressionSystemProtocol", "cum_prod"),
            ("MountainashWindowExpressionSystemProtocol", "cum_sum"),
            ("MountainashWindowExpressionSystemProtocol", "diff"),
            ("MountainashWindowExpressionSystemProtocol", "forward_fill"),
            ("SubstraitAggregateArithmeticExpressionSystemProtocol", "sum0"),
            ("SubstraitScalarArithmeticExpressionSystemProtocol", "factorial"),
            ("SubstraitScalarBooleanExpressionSystemProtocol", "and_"),
            ("SubstraitScalarBooleanExpressionSystemProtocol", "not_"),
            ("SubstraitScalarBooleanExpressionSystemProtocol", "or_"),
            ("SubstraitScalarComparisonExpressionSystemProtocol", "is_distinct_from"),
            ("SubstraitScalarComparisonExpressionSystemProtocol", "is_not_distinct_from"),
            ("SubstraitScalarComparisonExpressionSystemProtocol", "nullif"),
            ("SubstraitScalarDatetimeExpressionSystemProtocol", "add"),
            ("SubstraitScalarDatetimeExpressionSystemProtocol", "add_intervals"),
            ("SubstraitScalarDatetimeExpressionSystemProtocol", "gt"),
            ("SubstraitScalarDatetimeExpressionSystemProtocol", "gte"),
            ("SubstraitScalarDatetimeExpressionSystemProtocol", "lt"),
            ("SubstraitScalarDatetimeExpressionSystemProtocol", "lte"),
            ("SubstraitScalarDatetimeExpressionSystemProtocol", "multiply"),
            ("SubstraitScalarDatetimeExpressionSystemProtocol", "strptime_time"),
            ("SubstraitScalarDatetimeExpressionSystemProtocol", "subtract"),
            ("SubstraitScalarLogarithmicExpressionSystemProtocol", "ln"),
            ("SubstraitScalarLogarithmicExpressionSystemProtocol", "log1p"),
            ("SubstraitScalarStringExpressionSystemProtocol", "regexp_count_substring"),
            ("SubstraitScalarStringExpressionSystemProtocol", "regexp_match_substring"),
            ("SubstraitScalarStringExpressionSystemProtocol", "regexp_match_substring_all"),
            ("SubstraitScalarStringExpressionSystemProtocol", "regexp_string_split"),
            ("SubstraitScalarStringExpressionSystemProtocol", "regexp_strpos"),
            ("SubstraitScalarStringExpressionSystemProtocol", "string_split"),
        }
    },
}
for _wired_strptime_op in ("strptime_date", "strptime_timestamp"):
    _KNOWN_UNWIRED_TESTED_OPS[
        ("SubstraitScalarDatetimeExpressionSystemProtocol", _wired_strptime_op)
    ] = KnownGap(
        gap_kind=GapKind.OTHER,
        reason=(
            "protocol_method IS registered and the op IS API-reachable via "
            "str.to_date/str.to_datetime; the entry is retained only because the "
            "TESTED_PARAMS keys are plain strings, which forces registry_wired=False"
        ),
        since="2026-07-30",
    )
for _wired_round_op in ("round_temporal", "round_calendar"):
    _KNOWN_UNWIRED_TESTED_OPS[
        ("SubstraitScalarDatetimeExpressionSystemProtocol", _wired_round_op)
    ] = KnownGap(
        gap_kind=GapKind.OTHER,
        reason=(
            "protocol_method IS registered and the op IS API-reachable (item 74, "
            "Task 1-3); the entry is retained only because the legacy plain-string "
            "TESTED_PARAMS key (predating the real OP_SPEC entry) forces "
            "registry_wired=False"
        ),
        since="2026-08-16",
    )


_KNOWN_UNRESOLVED_TESTED_PARAMS: dict[tuple[str, str], KnownGap] = {
    ("buffer", "buffer_radius"): KnownGap(
        gap_kind=GapKind.UNRESOLVED_PARAM,
        reason="String TESTED_PARAMS entry lives in misc; protocol is SubstraitScalarGeometryExpressionSystemProtocol.buffer",
        since="2026-05-12",
    ),
    ("buffer", "geom"): KnownGap(
        gap_kind=GapKind.UNRESOLVED_PARAM,
        reason="String TESTED_PARAMS entry lives in misc; protocol is SubstraitScalarGeometryExpressionSystemProtocol.buffer",
        since="2026-05-12",
    ),
    ("centroid", "geom"): KnownGap(
        gap_kind=GapKind.UNRESOLVED_PARAM,
        reason="String TESTED_PARAMS entry lives in misc; protocol is SubstraitScalarGeometryExpressionSystemProtocol.centroid",
        since="2026-05-12",
    ),
    ("col", "x"): KnownGap(
        gap_kind=GapKind.UNRESOLVED_PARAM,
        reason="String TESTED_PARAMS entry lives in misc; protocol is SubstraitFieldReferenceExpressionSystemProtocol.col",
        since="2026-05-12",
    ),
    ("collection_extract", "geom_collection"): KnownGap(
        gap_kind=GapKind.UNRESOLVED_PARAM,
        reason="String TESTED_PARAMS entry lives in misc; protocol is SubstraitScalarGeometryExpressionSystemProtocol.collection_extract",
        since="2026-05-12",
    ),
    ("dimension", "geom"): KnownGap(
        gap_kind=GapKind.UNRESOLVED_PARAM,
        reason="String TESTED_PARAMS entry lives in misc; protocol is SubstraitScalarGeometryExpressionSystemProtocol.dimension",
        since="2026-05-12",
    ),
    ("envelope", "geom"): KnownGap(
        gap_kind=GapKind.UNRESOLVED_PARAM,
        reason="String TESTED_PARAMS entry lives in misc; protocol is SubstraitScalarGeometryExpressionSystemProtocol.envelope",
        since="2026-05-12",
    ),
    ("flip_coordinates", "geom_collection"): KnownGap(
        gap_kind=GapKind.UNRESOLVED_PARAM,
        reason="String TESTED_PARAMS entry lives in misc; protocol is SubstraitScalarGeometryExpressionSystemProtocol.flip_coordinates",
        since="2026-05-12",
    ),
    ("geometry_type", "geom"): KnownGap(
        gap_kind=GapKind.UNRESOLVED_PARAM,
        reason="String TESTED_PARAMS entry lives in misc; protocol is SubstraitScalarGeometryExpressionSystemProtocol.geometry_type",
        since="2026-05-12",
    ),
    ("is_closed", "geom"): KnownGap(
        gap_kind=GapKind.UNRESOLVED_PARAM,
        reason="String TESTED_PARAMS entry lives in misc; protocol is SubstraitScalarGeometryExpressionSystemProtocol.is_closed",
        since="2026-05-12",
    ),
    ("is_empty", "geom"): KnownGap(
        gap_kind=GapKind.UNRESOLVED_PARAM,
        reason="String TESTED_PARAMS entry lives in misc; protocol is SubstraitScalarGeometryExpressionSystemProtocol.is_empty",
        since="2026-05-12",
    ),
    ("is_ring", "geom"): KnownGap(
        gap_kind=GapKind.UNRESOLVED_PARAM,
        reason="String TESTED_PARAMS entry lives in misc; protocol is SubstraitScalarGeometryExpressionSystemProtocol.is_ring",
        since="2026-05-12",
    ),
    ("is_simple", "geom"): KnownGap(
        gap_kind=GapKind.UNRESOLVED_PARAM,
        reason="String TESTED_PARAMS entry lives in misc; protocol is SubstraitScalarGeometryExpressionSystemProtocol.is_simple",
        since="2026-05-12",
    ),
    ("is_valid", "geom"): KnownGap(
        gap_kind=GapKind.UNRESOLVED_PARAM,
        reason="String TESTED_PARAMS entry lives in misc; protocol is SubstraitScalarGeometryExpressionSystemProtocol.is_valid",
        since="2026-05-12",
    ),
    ("make_line", "geom1"): KnownGap(
        gap_kind=GapKind.UNRESOLVED_PARAM,
        reason="String TESTED_PARAMS entry lives in misc; protocol is SubstraitScalarGeometryExpressionSystemProtocol.make_line",
        since="2026-05-12",
    ),
    ("make_line", "geom2"): KnownGap(
        gap_kind=GapKind.UNRESOLVED_PARAM,
        reason="String TESTED_PARAMS entry lives in misc; protocol is SubstraitScalarGeometryExpressionSystemProtocol.make_line",
        since="2026-05-12",
    ),
    ("minimum_bounding_circle", "geom"): KnownGap(
        gap_kind=GapKind.UNRESOLVED_PARAM,
        reason="String TESTED_PARAMS entry lives in misc; protocol is SubstraitScalarGeometryExpressionSystemProtocol.minimum_bounding_circle",
        since="2026-05-12",
    ),
    ("num_points", "geom"): KnownGap(
        gap_kind=GapKind.UNRESOLVED_PARAM,
        reason="String TESTED_PARAMS entry lives in misc; protocol is SubstraitScalarGeometryExpressionSystemProtocol.num_points",
        since="2026-05-12",
    ),
    ("point", "x"): KnownGap(
        gap_kind=GapKind.UNRESOLVED_PARAM,
        reason="String TESTED_PARAMS entry lives in misc; protocol is SubstraitScalarGeometryExpressionSystemProtocol.point",
        since="2026-05-12",
    ),
    ("point", "y"): KnownGap(
        gap_kind=GapKind.UNRESOLVED_PARAM,
        reason="String TESTED_PARAMS entry lives in misc; protocol is SubstraitScalarGeometryExpressionSystemProtocol.point",
        since="2026-05-12",
    ),
    ("remove_repeated_points", "geom"): KnownGap(
        gap_kind=GapKind.UNRESOLVED_PARAM,
        reason="String TESTED_PARAMS entry lives in misc; protocol is SubstraitScalarGeometryExpressionSystemProtocol.remove_repeated_points",
        since="2026-05-12",
    ),
    ("x_coordinate", "point"): KnownGap(
        gap_kind=GapKind.UNRESOLVED_PARAM,
        reason="String TESTED_PARAMS entry lives in misc; protocol is SubstraitScalarGeometryExpressionSystemProtocol.x_coordinate",
        since="2026-05-12",
    ),
    ("y_coordinate", "point"): KnownGap(
        gap_kind=GapKind.UNRESOLVED_PARAM,
        reason="String TESTED_PARAMS entry lives in misc; protocol is SubstraitScalarGeometryExpressionSystemProtocol.y_coordinate",
        since="2026-05-12",
    ),
}


_KNOWN_SPECIAL_NODE_UNWIRED_OPS: dict[tuple[str, str], KnownGap] = {
    ("SubstraitFieldReferenceExpressionSystemProtocol", "col"): _KNOWN_UNWIRED_TESTED_OPS[
        ("SubstraitFieldReferenceExpressionSystemProtocol", "col")
    ],
    ("SubstraitLiteralExpressionSystemProtocol", "lit"): _KNOWN_UNWIRED_TESTED_OPS[
        ("SubstraitLiteralExpressionSystemProtocol", "lit")
    ],
}


_KNOWN_UNRESOLVED_TESTED_ARGUMENT_PARAM_ALIASES: dict[
    tuple[str, str],
    tuple[str, str, str],
] = {
    ("buffer", "buffer_radius"): (
        "SubstraitScalarGeometryExpressionSystemProtocol",
        "buffer",
        "buffer_radius",
    ),
    ("buffer", "geom"): ("SubstraitScalarGeometryExpressionSystemProtocol", "buffer", "geom"),
    ("centroid", "geom"): (
        "SubstraitScalarGeometryExpressionSystemProtocol",
        "centroid",
        "geom",
    ),
    ("col", "x"): ("SubstraitFieldReferenceExpressionSystemProtocol", "col", "x"),
    ("collection_extract", "geom_collection"): (
        "SubstraitScalarGeometryExpressionSystemProtocol",
        "collection_extract",
        "geom_collection",
    ),
    ("dimension", "geom"): (
        "SubstraitScalarGeometryExpressionSystemProtocol",
        "dimension",
        "geom",
    ),
    ("envelope", "geom"): (
        "SubstraitScalarGeometryExpressionSystemProtocol",
        "envelope",
        "geom",
    ),
    ("flip_coordinates", "geom_collection"): (
        "SubstraitScalarGeometryExpressionSystemProtocol",
        "flip_coordinates",
        "geom_collection",
    ),
    ("geometry_type", "geom"): (
        "SubstraitScalarGeometryExpressionSystemProtocol",
        "geometry_type",
        "geom",
    ),
    ("is_closed", "geom"): (
        "SubstraitScalarGeometryExpressionSystemProtocol",
        "is_closed",
        "geom",
    ),
    ("is_empty", "geom"): (
        "SubstraitScalarGeometryExpressionSystemProtocol",
        "is_empty",
        "geom",
    ),
    ("is_ring", "geom"): (
        "SubstraitScalarGeometryExpressionSystemProtocol",
        "is_ring",
        "geom",
    ),
    ("is_simple", "geom"): (
        "SubstraitScalarGeometryExpressionSystemProtocol",
        "is_simple",
        "geom",
    ),
    ("is_valid", "geom"): (
        "SubstraitScalarGeometryExpressionSystemProtocol",
        "is_valid",
        "geom",
    ),
    ("make_line", "geom1"): (
        "SubstraitScalarGeometryExpressionSystemProtocol",
        "make_line",
        "geom1",
    ),
    ("make_line", "geom2"): (
        "SubstraitScalarGeometryExpressionSystemProtocol",
        "make_line",
        "geom2",
    ),
    ("minimum_bounding_circle", "geom"): (
        "SubstraitScalarGeometryExpressionSystemProtocol",
        "minimum_bounding_circle",
        "geom",
    ),
    ("num_points", "geom"): (
        "SubstraitScalarGeometryExpressionSystemProtocol",
        "num_points",
        "geom",
    ),
    ("point", "x"): ("SubstraitScalarGeometryExpressionSystemProtocol", "point", "x"),
    ("point", "y"): ("SubstraitScalarGeometryExpressionSystemProtocol", "point", "y"),
    ("remove_repeated_points", "geom"): (
        "SubstraitScalarGeometryExpressionSystemProtocol",
        "remove_repeated_points",
        "geom",
    ),
    ("x_coordinate", "point"): (
        "SubstraitScalarGeometryExpressionSystemProtocol",
        "x_coordinate",
        "point",
    ),
    ("y_coordinate", "point"): (
        "SubstraitScalarGeometryExpressionSystemProtocol",
        "y_coordinate",
        "point",
    ),
}


_KNOWN_UNRESOLVED_TESTED_ARGUMENT_PARAM_GAPS: dict[tuple[str, str], KnownGap] = {
    source: KnownGap(
        gap_kind=GapKind.UNRESOLVED_PARAM,
        reason=(
            "String TESTED_PARAMS entry is covered but cannot yet be resolved to a "
            "protocol-qualified key by the category resolver"
        ),
        since="2026-05-12",
    )
    for source in _KNOWN_UNRESOLVED_TESTED_ARGUMENT_PARAM_ALIASES
}


_KNOWN_TESTED_ARGUMENT_PARAM_ALIASES: dict[
    tuple[str, str, str],
    tuple[str, str, str],
] = {
    (
        "SubstraitScalarSetExpressionSystemProtocol",
        "is_in",
        "haystack",
    ): ("MountainAshScalarSetExpressionSystemProtocol", "is_in", "haystack"),
    (
        "SubstraitScalarSetExpressionSystemProtocol",
        "is_in",
        "needle",
    ): ("MountainAshScalarSetExpressionSystemProtocol", "is_in", "needle"),
    (
        "SubstraitScalarSetExpressionSystemProtocol",
        "is_not_in",
        "haystack",
    ): ("MountainAshScalarSetExpressionSystemProtocol", "is_not_in", "haystack"),
    (
        "SubstraitScalarSetExpressionSystemProtocol",
        "is_not_in",
        "needle",
    ): ("MountainAshScalarSetExpressionSystemProtocol", "is_not_in", "needle"),
}


_ALLOWED_CROSS_CATEGORY_TESTED_PARAMS: dict[tuple[str, str, str], KnownGap] = {
    **{
        key: KnownGap(
            gap_kind=GapKind.OTHER,
            reason=(
                "Datetime comparison dispatch is implemented by scalar comparison "
                "registry/backend methods"
            ),
            since="2026-05-12",
        )
        for key in {
            ("SubstraitScalarDatetimeExpressionSystemProtocol", "gt", "x"),
            ("SubstraitScalarDatetimeExpressionSystemProtocol", "gt", "y"),
            ("SubstraitScalarDatetimeExpressionSystemProtocol", "gte", "x"),
            ("SubstraitScalarDatetimeExpressionSystemProtocol", "gte", "y"),
            ("SubstraitScalarDatetimeExpressionSystemProtocol", "lt", "x"),
            ("SubstraitScalarDatetimeExpressionSystemProtocol", "lt", "y"),
            ("SubstraitScalarDatetimeExpressionSystemProtocol", "lte", "x"),
            ("SubstraitScalarDatetimeExpressionSystemProtocol", "lte", "y"),
        }
    },
    **{
        key: KnownGap(
            gap_kind=GapKind.OTHER,
            reason=(
                "Substrait cast argument coverage is centralized in the misc "
                "argument-type module"
            ),
            since="2026-05-12",
        )
        for key in {
            ("SubstraitCastExpressionSystemProtocol", "cast", "x"),
        }
    },
    **{
        key: KnownGap(
            gap_kind=GapKind.OTHER,
            reason=(
                "Substrait conditional argument coverage is centralized in the "
                "misc argument-type module"
            ),
            since="2026-05-12",
        )
        for key in {
            ("SubstraitConditionalExpressionSystemProtocol", "if_then_else", "condition"),
            ("SubstraitConditionalExpressionSystemProtocol", "if_then_else", "if_false"),
            ("SubstraitConditionalExpressionSystemProtocol", "if_then_else", "if_true"),
        }
    },
    **{
        key: KnownGap(
            gap_kind=GapKind.OTHER,
            reason=(
                "Substrait set argument coverage is centralized in the misc "
                "argument-type module"
            ),
            since="2026-05-12",
        )
        for key in {
            ("SubstraitScalarSetExpressionSystemProtocol", "index_in", "haystack"),
            ("SubstraitScalarSetExpressionSystemProtocol", "index_in", "needle"),
        }
    },
}


def test_every_argument_param_is_tested():
    introspected = {
        (p.protocol_name, p.op_name, p.param_name)
        for p in introspect_protocols()
        if p.kind == "argument"
    }
    tested_refs = _collect_tested_param_refs()
    tested_protocol_keys = {
        ref.protocol_param_key
        for ref in tested_refs
        if ref.protocol_param_key is not None
    }
    unresolved_tested_keys = {
        (ref.op_name, ref.param_name)
        for ref in tested_refs
        if ref.protocol_param_key is None
    }
    tested = {
        protocol_key
        for protocol_key in tested_protocol_keys
        if protocol_key not in _KNOWN_TESTED_ARGUMENT_PARAM_ALIASES
        or protocol_key in introspected
    } | {
        target_key
        for source_key, target_key in _KNOWN_TESTED_ARGUMENT_PARAM_ALIASES.items()
        if source_key in tested_protocol_keys
    } | {
        target_key
        for source_key, target_key in _KNOWN_UNRESOLVED_TESTED_ARGUMENT_PARAM_ALIASES.items()
        if source_key in unresolved_tested_keys
    }
    known = set(_KNOWN_UNTESTED_ARGUMENT_PARAMS)
    newly_missing = introspected - tested - known
    extra = tested - introspected
    stale_known = known - introspected
    overlap = known & tested
    stale_unresolved_aliases = (
        set(_KNOWN_UNRESOLVED_TESTED_ARGUMENT_PARAM_ALIASES) - unresolved_tested_keys
    )
    stale_protocol_aliases = set(_KNOWN_TESTED_ARGUMENT_PARAM_ALIASES) - tested_protocol_keys
    assert not newly_missing, (
        "New argument params with no test "
        f"(add test or register in _KNOWN_UNTESTED_ARGUMENT_PARAMS): {sorted(newly_missing)}"
    )
    assert not extra, f"Tested params with no protocol: {sorted(extra)}"
    assert not stale_known, (
        "Entries in _KNOWN_UNTESTED_ARGUMENT_PARAMS that no longer exist in protocols "
        f"(remove them): {sorted(stale_known)}"
    )
    assert not overlap, (
        "Entries in _KNOWN_UNTESTED_ARGUMENT_PARAMS that are already tested "
        f"(remove from _KNOWN_UNTESTED_ARGUMENT_PARAMS): {sorted(overlap)}"
    )
    assert not stale_unresolved_aliases, (
        "Entries in _KNOWN_UNRESOLVED_TESTED_ARGUMENT_PARAM_ALIASES no longer match "
        f"unresolved TESTED_PARAMS rows: {sorted(stale_unresolved_aliases)}"
    )
    assert not stale_protocol_aliases, (
        "Entries in _KNOWN_TESTED_ARGUMENT_PARAM_ALIASES no longer match tested "
        f"protocol-qualified rows: {sorted(stale_protocol_aliases)}"
    )


def test_tested_params_are_backed_by_argument_matrix_or_named_gap():
    """TESTED_PARAMS metadata must not silently imply executed matrix coverage."""
    tested = _collect_tested_param_refs()
    executed = _collect_matrix_executed_param_refs()
    metadata_only = {_param_identity(ref) for ref in tested - executed}
    known = set(_KNOWN_METADATA_ONLY_TESTED_PARAMS)
    newly_metadata_only = metadata_only - known
    stale_known = known - metadata_only
    assert not newly_metadata_only, (
        "TESTED_PARAMS entries without OP_SPEC-backed execution need a named "
        f"_KNOWN_METADATA_ONLY_TESTED_PARAMS gap: {sorted(newly_metadata_only)}"
    )
    assert not stale_known, (
        "Entries in _KNOWN_METADATA_ONLY_TESTED_PARAMS now have OP_SPEC-backed "
        f"TESTED_PARAMS entries and should be removed: {sorted(stale_known)}"
    )


def test_every_option_param_is_tested_or_registered():
    introspected = {
        (p.protocol_name, p.op_name, p.param_name)
        for p in introspect_protocols()
        if p.kind == "option"
    }
    tested_options = _collect_tested_option_params()
    known = set(_KNOWN_UNTESTED_OPTION_PARAMS)
    newly_missing = introspected - tested_options - known
    stale_known = known - introspected
    overlap = known & tested_options
    assert not newly_missing, (
        "Option params with no behavior test or known-gap entry "
        f"(add tests or _KNOWN_UNTESTED_OPTION_PARAMS entries): {sorted(newly_missing)}"
    )
    assert not stale_known, (
        "Entries in _KNOWN_UNTESTED_OPTION_PARAMS that no longer exist in protocols "
        f"(remove them): {sorted(stale_known)}"
    )
    assert not overlap, (
        "Entries in _KNOWN_UNTESTED_OPTION_PARAMS that are already tested "
        f"(remove from _KNOWN_UNTESTED_OPTION_PARAMS): {sorted(overlap)}"
    )


def test_tested_params_have_registry_wiring_or_named_gap():
    tested = _collect_tested_param_refs()
    unwired = {
        ref.operation_key
        for ref in tested
        if ref.operation_key is not None
        and not ref.registry_wired
        and ref.operation_key not in _KNOWN_UNWIRED_TESTED_OPS
    }
    unresolved = {
        (ref.op_name, ref.param_name)
        for ref in tested
        if ref.operation_key is None
        and (ref.op_name, ref.param_name) not in _KNOWN_UNRESOLVED_TESTED_PARAMS
    }
    stale_unresolved_known = {
        key for key in _KNOWN_UNRESOLVED_TESTED_PARAMS
        if key not in {(ref.op_name, ref.param_name) for ref in tested}
    }
    tested_operation_keys = {ref.operation_key for ref in tested}
    stale_known = {
        key for key in _KNOWN_UNWIRED_TESTED_OPS
        if key not in tested_operation_keys
        and key not in _KNOWN_SPECIAL_NODE_UNWIRED_OPS
    }
    wired_operation_keys = {ref.operation_key for ref in tested if ref.registry_wired}
    reason_false_wired = {
        key for key in _KNOWN_UNWIRED_TESTED_OPS if key in wired_operation_keys
    }
    stale_special_nodes = {
        key for key in _KNOWN_SPECIAL_NODE_UNWIRED_OPS
        if not any((p.protocol_name, p.op_name) == key for p in introspect_protocols())
    }
    assert not unresolved, f"TESTED_PARAMS entries with no protocol match: {sorted(unresolved)}"
    assert not unwired, (
        "TESTED_PARAMS operations with no function registry wiring "
        f"(add enum/registry wiring or _KNOWN_UNWIRED_TESTED_OPS entry): {sorted(unwired)}"
    )
    assert not stale_known, (
        "Entries in _KNOWN_UNWIRED_TESTED_OPS no longer referenced by TESTED_PARAMS "
        f"(remove them): {sorted(stale_known)}"
    )
    assert not reason_false_wired, (
        "Entries in _KNOWN_UNWIRED_TESTED_OPS whose operation IS registry-wired "
        "(reason 'registry protocol_method wiring is not in place yet' is no longer "
        f"true — remove them): {sorted(reason_false_wired)}"
    )
    assert not stale_unresolved_known, (
        "Entries in _KNOWN_UNRESOLVED_TESTED_PARAMS no longer referenced by TESTED_PARAMS "
        f"(remove them): {sorted(stale_unresolved_known)}"
    )
    assert not stale_special_nodes, (
        "Entries in _KNOWN_SPECIAL_NODE_UNWIRED_OPS no longer exist in protocols "
        f"(remove them): {sorted(stale_special_nodes)}"
    )


def test_tested_params_match_protocol_category_or_named_dispatch_gap():
    params_by_key = {
        (p.protocol_name, p.op_name, p.param_name): p
        for p in introspect_protocols()
    }
    mismatches = []
    for ref in _collect_tested_param_refs():
        key = ref.protocol_param_key
        if key is None or key in _ALLOWED_CROSS_CATEGORY_TESTED_PARAMS:
            continue
        protocol_param = params_by_key.get(key)
        if protocol_param is None:
            continue
        if protocol_param.category != ref.category:
            mismatches.append(
                f"{key}: tested in {ref.category}, protocol category is {protocol_param.category}"
            )
    stale_known = set(_ALLOWED_CROSS_CATEGORY_TESTED_PARAMS) - set(params_by_key)
    assert not mismatches, "Category provenance mismatches:\n  " + "\n  ".join(mismatches)
    assert not stale_known, (
        "Stale _ALLOWED_CROSS_CATEGORY_TESTED_PARAMS entries: "
        f"{sorted(stale_known)}"
    )


def test_all_protocols_categorized():
    """Every protocol class discovered by _iter_protocol_classes must be in _CATEGORY_MAP."""
    uncategorized = [name for name, _ in _iter_protocol_classes() if name not in _CATEGORY_MAP]
    assert uncategorized == [], f"Uncategorized protocols (add to _CATEGORY_MAP): {uncategorized}"


def test_no_unclassified_params():
    unclassified = [p for p in introspect_protocols() if p.kind == "unclassified"]
    assert not unclassified, (
        f"Protocol params with ambiguous typing (fix in Phase 0): "
        f"{[(p.protocol_name, p.op_name, p.param_name, p.annotation) for p in unclassified]}"
    )


def test_all_protocols_registered_in_category_map():
    """Every expression system protocol must be registered in _CATEGORY_MAP.

    If this fails, a new protocol was added but not registered in
    _introspection._CATEGORY_MAP. Add it with the appropriate category
    so drift detection covers it.
    """
    from expressions.argument_types._introspection import _iter_protocol_classes, _CATEGORY_MAP

    unregistered = [
        name for name, _ in _iter_protocol_classes()
        if name not in _CATEGORY_MAP
    ]
    assert not unregistered, (
        f"Expression system protocols not in _CATEGORY_MAP "
        f"(add them to _introspection._CATEGORY_MAP): {sorted(unregistered)}"
    )


# ---------------------------------------------------------------------------
# Mixed-capability drift detection
# ---------------------------------------------------------------------------

_BACKEND_CLASSES: list[tuple[str, type]] = []


def _get_backend_classes() -> list[tuple[str, type]]:
    """Lazily import the three composed expression system classes."""
    if _BACKEND_CLASSES:
        return _BACKEND_CLASSES
    from mountainash.expressions.backends.expression_systems.polars import PolarsExpressionSystem
    from mountainash.expressions.backends.expression_systems.ibis import IbisExpressionSystem
    from mountainash.expressions.backends.expression_systems.narwhals import NarwhalsExpressionSystem
    _BACKEND_CLASSES.extend([
        ("Polars", PolarsExpressionSystem),
        ("Ibis", IbisExpressionSystem),
        ("Narwhals", NarwhalsExpressionSystem),
    ])
    return _BACKEND_CLASSES


_EXPR_TYPE_MARKERS = {"Expr", "ExpressionT", "PolarsExpr", "NarwhalsExpr", "IbisNumericExpr",
                      "IbisValueExpr", "IbisBooleanExpr", "IbisStringExpr", "IbisColumnExpr"}


def _backend_accepts_expr(backend_cls: type, method_name: str, param_name: str) -> bool:
    """Check if a backend method's parameter annotation suggests it accepts expressions."""
    method = getattr(backend_cls, method_name, None)
    if method is None:
        return False
    try:
        hints = get_type_hints(method)
    except Exception:
        hints = {}
    sig = inspect.signature(method)
    param = sig.parameters.get(param_name)
    if param is None:
        return False
    ann = hints.get(param_name, param.annotation)
    ann_str = str(ann)
    if any(marker in ann_str for marker in _EXPR_TYPE_MARKERS):
        return True
    origin = typing.get_origin(ann)
    if origin is typing.Union:
        return any(any(m in str(a) for m in _EXPR_TYPE_MARKERS) for a in typing.get_args(ann))
    return False


def test_option_params_not_widened_by_backends():
    """Detect mixed-capability drift: option-typed protocol params that a backend widens.

    If a backend accepts expressions for a parameter that the protocol types as
    option (concrete int/str/bool), the protocol needs updating to argument channel.
    See: d.cross-backend/arguments-vs-options.md "Mixed-capability parameters".
    """
    option_params = [p for p in introspect_protocols() if p.kind == "option"]
    mismatches = []
    for p in option_params:
        for backend_name, backend_cls in _get_backend_classes():
            if _backend_accepts_expr(backend_cls, p.op_name, p.param_name):
                mismatches.append(
                    f"{p.protocol_name}.{p.op_name}({p.param_name}) is option "
                    f"in protocol but {backend_name} accepts expressions"
                )
    assert not mismatches, (
        "Option-typed protocol params widened by backends (should be arguments):\n"
        + "\n".join(f"  - {m}" for m in mismatches)
    )


def test_untested_option_param_custom_reasons_still_hold():
    """Per-reason-class machine-verification for the CUSTOM-reason rows of
    ``_KNOWN_UNTESTED_OPTION_PARAMS``.

    ``test_every_option_param_is_tested_or_registered``'s ``overlap`` check only
    catches a DEFAULT-reason row becoming tested. A custom reason can go stale
    without the option ever being tested — the op gets exposed in the API builder,
    an FKEY is registered, the option starts reaching the backend, or the
    placeholder stub is made real — and no existing check notices. These per-class
    assertions close that gap; the trailing ``unclassified`` guard is
    closed-by-default so a NEW custom reason class cannot escape verification.
    """
    ExpressionFunctionRegistry._init_registry()

    registry_ops: set[tuple[str, str]] = set()
    options_by_op: dict[tuple[str, str], tuple[str, ...]] = {}
    for fk in ExpressionFunctionRegistry._functions:
        ref = registry_protocol_ref(fk)
        if ref is None:
            continue
        key = (ref.protocol_name, ref.op_name)
        registry_ops.add(key)
        options_by_op[key] = options_by_op.get(key, ()) + ExpressionFunctionRegistry.get(fk).options
    api_builder_methods = _api_builder_method_names()

    _DEFAULT_REASON = "Option behavior coverage is not implemented yet"
    reason_false: list[tuple[tuple[str, str, str], str]] = []
    unclassified: list[tuple[tuple[str, str, str], str]] = []
    for (proto, op, param), gap in _KNOWN_UNTESTED_OPTION_PARAMS.items():
        r = gap.reason
        if _DEFAULT_REASON in r:
            continue  # default-reason rows are covered by the `overlap` check
        if "not implemented in API builder" in r:
            if op in api_builder_methods:
                reason_false.append(((proto, op, param), "op IS exposed by the API builder"))
        elif "operation not implemented (no FKEY)" in r:
            if (proto, op) in registry_ops:
                reason_false.append(((proto, op, param), "op HAS a registered FKEY"))
        elif "structural metadata, not a scalar-registry option" in r:
            structural = _KNOWN_UNWIRED_TESTED_OPS.get((proto, op))
            if (
                (proto, op) in registry_ops
                or structural is None
                or "Special node type" not in structural.reason
            ):
                reason_false.append(
                    ((proto, op, param), "operation is not an unregistered structural node")
                )
        elif "declares only options=('format',)" in r:
            if param in options_by_op.get((proto, op), ()):
                reason_false.append(((proto, op, param), f"{param!r} now reaches the backend (in FKEY options)"))
        elif "placeholder stub" in r:
            if not _is_dst_returns_constant_false():
                reason_false.append(((proto, op, param), "is_dst no longer returns constant False"))
        elif "tested via a dedicated cross-backend test file" in r:
            if not _round_temporal_calendar_still_works():
                reason_false.append(((proto, op, param), "round_temporal/round_calendar no longer works — its dedicated test file coverage claim needs re-examining"))
        elif "internal conform key with no public builder" in r:
            if op in api_builder_methods or (proto, op) not in registry_ops:
                reason_false.append(
                    ((proto, op, param), "op is exposed by the API builder or is no longer a registered key")
                )
        elif "origin is permanently excluded from v1" in r:
            if not _round_origin_always_rejected():
                reason_false.append(((proto, op, param), "round_temporal/round_calendar origin no longer always raises"))
        else:
            unclassified.append(((proto, op, param), r))

    assert not unclassified, (
        "Custom-reason _KNOWN_UNTESTED_OPTION_PARAMS entries with no machine-check "
        "(add a per-reason-class assertion — closed-by-default): "
        f"{unclassified}"
    )
    assert not reason_false, (
        "Custom-reason _KNOWN_UNTESTED_OPTION_PARAMS entries whose stated reason is "
        "no longer true (add a behavior test and drain the row, or fix the reason): "
        f"{reason_false}"
    )
