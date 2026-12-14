"""Decimal ``round`` is refused on the Arrow routes with pyarrow>=26.0.0 (item 441).

Arrow's decimal round kernels reset the shared status per element: a carry into a new digit
(``Decimal(2,1) [9.5, 1.0].round(0)``) silently returns ``[0.0, 1.0]`` and negative digits beyond
``precision - scale`` raise a late ``ArrowInvalid``. Owner decision 441 (option 1): a declared GATE/BLOCK keyed
on the operand's metadata (``logical_kind == "decimal"``), open-ended from pyarrow 26.0.0. Float and integer
operands, object-dtype pandas and the six other routes are unchanged.
"""
from __future__ import annotations

import sqlite3
from decimal import Decimal as D

import narwhals as nw
import pandas as pd
import polars as pl
import pyarrow as pa
import pytest

import mountainash as ma
from mountainash.core.backend_detection import native_identity
from mountainash.core.capabilities.policy import CapabilityPolicy, _new_execution_context
from mountainash.core.types import BackendCapabilityError
from mountainash.expressions.core.expression_system.expsys_base import get_expression_system
from mountainash.expressions.core.unified_visitor import UnifiedExpressionVisitor
from expressions.cross_backend.test_round_modes import oracle_round
from fixtures.backend_registry import ALL_BACKENDS, REGISTRY
from fixtures.call_expectations import expect_call_failure

ARROW_ROUTES = {"pandas", "narwhals-pandas", "narwhals-pyarrow"}
REFUSAL_REASON = (
    "Decimal round is refused on the Arrow routes (pyarrow>=26.0.0; Arrow decimal kernel loses overflow "
    "status, item 441)"
)


def _frame(route: str, columns: dict):
    return REGISTRY[route].build_typed(pa.table(columns), "t")


def _decimal_table(values, precision: int, scale: int, *, wide: bool = False) -> dict:
    kind = pa.decimal256 if wide else pa.decimal128
    return {"v": pa.array(values, kind(precision, scale))}


def _run(route: str, columns: dict, expression) -> list:
    frame = _frame(route, columns)
    return ma.relation(frame).select(expression.alias("r")).to_polars()["r"].to_list()


def _decimal_cell(route: str, columns: dict, expression, expected: list) -> None:
    """Refused on the Arrow routes (a strict expected failure); exact on every other route."""
    if route == "ibis-sqlite":
        with pytest.raises(sqlite3.ProgrammingError):
            _frame(route, columns)
        return
    with expect_call_failure(
        reason=REFUSAL_REASON, errors=(BackendCapabilityError,), when=route in ARROW_ROUTES,
    ):
        assert _run(route, columns, expression) == expected


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_decimal_round_is_refused_on_arrow_routes_carry(backend_name):
    """The reported defect: a carry into a new digit (Decimal(2,1) [9.5, 1.0].round(0))."""
    _decimal_cell(
        backend_name, _decimal_table([D("9.5"), D("1.0")], 2, 1), ma.col("v").round(0), [D("10.0"), D("1.0")],
    )


@pytest.mark.parametrize("route", sorted(ARROW_ROUTES))
def test_refusal_message_names_the_routes_the_item_and_the_fault(route):
    with pytest.raises(BackendCapabilityError) as caught:
        _run(route, _decimal_table([D("9.5"), D("1.0")], 2, 1), ma.col("v").round(0))
    message = str(caught.value)
    assert "Polars" in message and "Ibis" in message and "441" in message and "overflow status" in message


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
@pytest.mark.parametrize(
    ("values", "precision", "scale", "digits"),
    [
        ([D("9.5"), D("1.0")], 3, 1, 0),  # the control: room for the carry
        ([D("12.34"), D("-0.5")], 12, 2, 2),  # an identity round
    ],
    ids=["control-3-1", "identity-12-2"],
)
def test_valid_decimal_round_is_also_refused(backend_name, values, precision, scale, digits):
    """The accepted cost of a kind-level gate: a round that is correct natively is refused too."""
    expected = [oracle_round(v, digits) for v in values]
    _decimal_cell(
        backend_name, _decimal_table(values, precision, scale), ma.col("v").round(digits), expected,
    )


@pytest.mark.parametrize("route", sorted(ARROW_ROUTES))
def test_decimal256_round_is_refused(route):
    """A direct decimal256 column (Narwhals has no dtype for it; the native Arrow schema classifies it)."""
    with pytest.raises(BackendCapabilityError, match="441"):
        _run(route, _decimal_table([D("9.5"), D("1.0")], 5, 1, wide=True), ma.col("v").round(0))


@pytest.mark.parametrize("route", sorted(ARROW_ROUTES))
def test_aliased_decimal_column_is_still_direct_and_refused(route):
    with pytest.raises(BackendCapabilityError, match="441"):
        _run(route, _decimal_table([D("9.5"), D("1.0")], 3, 1), ma.col("v").alias("w").round(0))


COMPUTED_DECIMAL_CARRY = {
    "abs": lambda: ma.col("v").abs(),
    "fill_null": lambda: ma.col("v").fill_null(ma.lit(D("1.0"))),
}


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", [b for b in ALL_BACKENDS if b != "ibis-sqlite"])
@pytest.mark.parametrize("shape", list(COMPUTED_DECIMAL_CARRY))
def test_computed_decimal_is_not_gated_known_arrow_carry_limit(backend_name, shape):
    """Owner decision (item 441): only DIRECT Decimal operands are gated. A computed Decimal that keeps the
    column's precision still meets the Arrow carry defect on the three routes (known limit, strict)."""
    columns = _decimal_table([D("9.5"), D("1.0")], 2, 1)
    expected = [D("10.0"), D("1.0")]
    with expect_call_failure(
        reason="computed Decimal round is not gated: Arrow's decimal round loses the carry (item 441 known limit)",
        errors=(AssertionError, pa.lib.ArrowInvalid),
        when=backend_name in ARROW_ROUTES,
    ):
        actual = _run(backend_name, columns, COMPUTED_DECIMAL_CARRY[shape]().round(0))
        assert actual == expected


FLOAT_INT_SHAPES = {
    "f": (lambda: ma.col("f"), [1.5, 2.5, 3.25]),
    "i": (lambda: ma.col("i"), [1, 2, 3]),
    "f*2": (lambda: ma.col("f") * 2, [3.0, 5.0, 6.5]),
    "f+i": (lambda: ma.col("f") + ma.col("i"), [2.5, 4.5, 6.25]),
    "abs(f)": (lambda: ma.col("f").abs(), [1.5, 2.5, 3.25]),
    "f.sum()": (lambda: ma.col("f").sum(), [7.25]),
    "d.cast(fp64)": (lambda: ma.col("d").cast("fp64"), [9.5, 1.0, 2.25]),
    "when/then": (
        lambda: ma.when(ma.col("f") > 1).then(ma.col("f")).otherwise(ma.col("f") * 3), [1.5, 2.5, 3.25],
    ),
}


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", [b for b in ALL_BACKENDS if b != "ibis-sqlite"])
@pytest.mark.parametrize("shape", list(FLOAT_INT_SHAPES))
@pytest.mark.parametrize("digits", [1, -1])
def test_float_and_int_round_unchanged_on_arrow_routes(backend_name, shape, digits):
    columns = {
        "f": pa.array([1.5, 2.5, 3.25]),
        "i": pa.array([1, 2, 3]),
        "d": pa.array([D("9.5"), D("1.0"), D("2.25")], pa.decimal128(3, 2)),
    }
    build, values = FLOAT_INT_SHAPES[shape]
    actual = _run(backend_name, columns, build().round(digits))
    mode = "half_to_even"
    if backend_name == "narwhals-pyarrow":
        # NW-MATH-11 (declared, unchanged): Narwhals-PyArrow rounds float ties away from zero.
        mode = "half_away_from_zero"
    # A bare aggregate is one row on most routes and broadcast on Ibis: compare the values the oracle lists.
    assert actual[: len(values)] == [oracle_round(v, digits, mode) for v in values]


@pytest.mark.parametrize("route", ["pandas", "narwhals-pandas"])
def test_object_dtype_pandas_is_not_gated(route):
    """Object storage is Python rounding, not the Arrow kernel (and correct)."""
    data = pd.DataFrame(
        {
            "d": pd.Series([D("9.5"), D("1.0")], dtype=object),
            "f": pd.Series([1.5, 2.5], dtype=object),
        }
    )
    frame = data if route == "pandas" else nw.from_native(data, eager_only=True)
    decimals = ma.relation(frame).select(ma.col("d").round(0).alias("r")).to_polars()["r"].to_list()
    assert [D(str(v)) for v in decimals] == [D("10"), D("1")]
    floats = ma.relation(frame).select(ma.col("f").round(0).alias("r")).to_polars()["r"].to_list()
    assert floats == [2.0, 2.0]


NATIVE = {
    "polars-eager": lambda frame: pl.col("f") * 2,
    "polars-lazy": lambda frame: pl.col("f") * 2,
    "pandas": lambda frame: nw.col("f") * 2,
    "narwhals": lambda frame: nw.col("f") * 2,
    "ibis": lambda frame: frame["f"] * 2,
}


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_native_operand_is_not_gated(backend_name):
    """A native operand is computed (no inference, no gate): round proceeds as on every other route."""
    spec = REGISTRY[backend_name]
    frame = spec.build_typed(pa.table({"f": pa.array([1.5, 2.5])}), "t")
    expression = ma.native(NATIVE[spec.family](frame)).round(1)
    assert ma.relation(frame).select(expression.alias("r")).to_polars()["r"].to_list() == [3.0, 5.0]


@pytest.mark.parametrize("route", sorted(ARROW_ROUTES))
@pytest.mark.parametrize("mode", ["to_zero", "half_away_from_zero"])
def test_decimal_round_with_refused_mode_reports_both_reasons(route, mode):
    columns = _decimal_table([D("1.25"), D("-1.25")], 3, 2)
    with pytest.raises(BackendCapabilityError) as caught:
        _run(route, columns, ma.col("v").round(1, mode=mode))
    message = str(caught.value)
    assert "narwhals#3698" in message and "item 441" in message


@pytest.mark.parametrize("route", sorted(ARROW_ROUTES))
def test_float_operand_with_refused_mode_reports_only_the_mode_reason(route):
    with pytest.raises(BackendCapabilityError) as caught:
        _run(route, {"v": pa.array([1.25, -1.25])}, ma.col("v").round(1, mode="to_zero"))
    message = str(caught.value)
    assert "narwhals#3698" in message and "441" not in message


def test_narwhals_polars_decimal_with_refused_mode_reports_only_the_mode_reason():
    with pytest.raises(BackendCapabilityError) as caught:
        _run("narwhals-polars", _decimal_table([D("1.25"), D("-1.25")], 3, 2), ma.col("v").round(1, mode="to_zero"))
    message = str(caught.value)
    assert "narwhals#3698" in message and "441" not in message


def _compile_decimal_round(route: str, **context):
    frame = _frame(route, _decimal_table([D("9.5"), D("1.0")], 2, 1))
    identity = native_identity(frame)
    execution_context = _new_execution_context(frame, **context)
    system = get_expression_system(identity.family)(dialect=identity.dialect, execution_context=execution_context)
    visitor = UnifiedExpressionVisitor(system, input_data=frame, execution_context=execution_context)
    return visitor.visit(ma.col("v").round(0).node)


@pytest.mark.parametrize("route", ["narwhals-pandas", "narwhals-pyarrow"])
@pytest.mark.parametrize("pyarrow_version", ["26.0.0", "26.0.1", "27.1.0"])
def test_gate_applies_from_pyarrow_26_open_ended(route, pyarrow_version):
    with pytest.raises(BackendCapabilityError, match="441"):
        _compile_decimal_round(route, package_versions={"pyarrow": pyarrow_version})


@pytest.mark.parametrize("route", ["narwhals-pandas", "narwhals-pyarrow"])
def test_gate_does_not_apply_before_pyarrow_26(route):
    assert _compile_decimal_round(route, package_versions={"pyarrow": "25.0.0"}) is not None


@pytest.mark.parametrize("route", ["narwhals-pandas", "narwhals-pyarrow"])
def test_trusted_policy_leaves_the_gate_unselected(route):
    assert _compile_decimal_round(route, policy=CapabilityPolicy.trusted()) is not None

