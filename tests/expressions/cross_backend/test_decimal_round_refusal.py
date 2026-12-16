"""Direct Decimal ``round`` is refused on the Arrow routes with pyarrow>=26.0.0 (item 441).

Arrow's decimal round kernel loses the overflow status: ``Decimal(2,1) [9.5, 1.0].round(0)`` silently
returns ``[0.0, 1.0]``. Owner decision: a declared GATE/BLOCK for DIRECT Decimal operands only (a bare column,
also through an alias, a typed Decimal literal or a cast to Decimal), open-ended from pyarrow 26.0.0.
Computed operands are never refused and nothing is inferred for them.
"""
from __future__ import annotations

import sqlite3
from contextlib import nullcontext
from decimal import Decimal as D

import pyarrow as pa
import pytest

import mountainash as ma
from mountainash.core.backend_detection import native_identity
from mountainash.core.capabilities.policy import CapabilityPolicy, _new_execution_context
from mountainash.core.types import BackendCapabilityError
from mountainash.expressions.core.expression_nodes import CastNode
from mountainash.expressions.core.expression_system.expsys_base import get_expression_system
from mountainash.expressions.core.unified_visitor import UnifiedExpressionVisitor
from expressions.cross_backend.test_round_modes import oracle_round
from fixtures.backend_registry import ALL_BACKENDS, REGISTRY
from fixtures.call_expectations import ARROW_GATE_ACTIVE, expect_call_failure

ARROW_ROUTES = {"pandas", "narwhals-pandas", "narwhals-pyarrow"}
REFUSAL_REASON = "Decimal round is refused on the Arrow routes (pyarrow>=26.0.0, item 441)"


def _refused():
    """The refusal where the gate is selected (pyarrow>=26.0.0); below it the call is unconstrained here."""
    return pytest.raises(BackendCapabilityError, match="441") if ARROW_GATE_ACTIVE else nullcontext()


def _run(route: str, columns: dict, expression) -> list:
    frame = REGISTRY[route].build_typed(pa.table(columns), "t")
    return ma.relation(frame).select(expression.alias("r")).to_polars()["r"].to_list()


def _decimals(values, precision: int, scale: int, *, wide: bool = False) -> dict:
    return {"v": pa.array(values, (pa.decimal256 if wide else pa.decimal128)(precision, scale))}


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
@pytest.mark.parametrize(
    ("values", "precision", "scale"),
    [([D("9.5"), D("1.0")], 2, 1), ([D("9.5"), D("1.0")], 3, 1)],
    ids=["carry-overflows", "room-for-carry"],
)
def test_direct_decimal_round(backend_name, values, precision, scale):
    """Refused on the three routes (even where the native result would be right); exact elsewhere."""
    columns = _decimals(values, precision, scale)
    if backend_name == "ibis-sqlite":
        with pytest.raises(sqlite3.ProgrammingError):
            REGISTRY[backend_name].build_typed(pa.table(columns), "t")
        return
    with expect_call_failure(
        reason=REFUSAL_REASON, errors=(BackendCapabilityError,), when=backend_name in ARROW_ROUTES and ARROW_GATE_ACTIVE,
    ):
        assert _run(backend_name, columns, ma.col("v").round(0)) == [oracle_round(v, 0) for v in values]


@pytest.mark.parametrize("route", ["narwhals-pandas", "narwhals-pyarrow"])
def test_refusal_names_the_alternatives_and_the_fault(route):
    with pytest.raises(BackendCapabilityError) as caught:
        _compile_decimal_round(route, package_versions={"pyarrow": "26.0.0"})
    message = str(caught.value)
    assert "Polars" in message and "Ibis" in message and "441" in message and "overflow status" in message


@pytest.mark.parametrize("route", sorted(ARROW_ROUTES))
@pytest.mark.parametrize(
    "build",
    [
        lambda: ma.col("v").alias("w").round(0),
        lambda: ma.lit(D("9.5")).round(0),
    ],
    ids=["aliased-column", "decimal-literal"],
)
def test_other_direct_forms_are_refused(route, build):
    with _refused():
        _run(route, _decimals([D("9.5"), D("1.0")], 3, 1), build())


@pytest.mark.parametrize("route", sorted(ARROW_ROUTES))
def test_decimal256_column_is_refused(route):
    with _refused():
        _run(route, _decimals([D("9.5"), D("1.0")], 5, 1, wide=True), ma.col("v").round(0))


@pytest.mark.parametrize("route", sorted(ARROW_ROUTES))
def test_explicit_cast_node_to_decimal_is_direct(route):
    from mountainash.core.dtypes import DecimalDtype

    cast = ma.col("v")
    cast = cast.create(CastNode(input=cast._node, target_type=DecimalDtype(3, 1), failure_behavior="throw"))
    with _refused():
        _run(route, _decimals([D("9.5"), D("1.0")], 3, 1), cast.round(0))


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", [b for b in ALL_BACKENDS if b != "ibis-sqlite"])
def test_computed_decimal_operand_is_not_refused(backend_name):
    """A computed operand proceeds exactly as before the gate (no inference); values with room are right."""
    columns = {
        "a": pa.array([D("1.6"), D("2.25")], pa.decimal128(5, 2)),
        "b": pa.array([D("1.0"), D("0.5")], pa.decimal128(5, 2)),
    }
    actual = _run(backend_name, columns, (ma.col("a") + ma.col("b")).round(0))
    assert [D(str(v)) for v in actual] == [D("3"), D("3")]


FLOAT_INT_SHAPES = {
    "f": (lambda: ma.col("f"), [1.5, 2.5, 3.25]),
    "i": (lambda: ma.col("i"), [1, 2, 3]),
    "f*2": (lambda: ma.col("f") * 2, [3.0, 5.0, 6.5]),
    "f+i": (lambda: ma.col("f") + ma.col("i"), [2.5, 4.5, 6.25]),
    "i*2": (lambda: ma.col("i") * 2, [2, 4, 6]),
    "cast(f*2, fp64)": (lambda: (ma.col("f") * 2).cast("fp64"), [3.0, 5.0, 6.5]),
}


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
@pytest.mark.parametrize("shape", list(FLOAT_INT_SHAPES))
def test_float_and_int_round_unchanged(backend_name, shape):
    columns = {"f": pa.array([1.5, 2.5, 3.25]), "i": pa.array([1, 2, 3])}
    build, values = FLOAT_INT_SHAPES[shape]
    # NW-MATH-11 (declared, unchanged): Narwhals-PyArrow rounds float ties away from zero.
    mode = "half_away_from_zero" if backend_name == "narwhals-pyarrow" else "half_to_even"
    assert _run(backend_name, columns, build().round(1)) == [oracle_round(v, 1, mode) for v in values]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", [b for b in ALL_BACKENDS if b != "ibis-sqlite"])
def test_cast_to_float_over_decimal_column_is_not_refused(backend_name):
    columns = _decimals([D("9.5"), D("1.0")], 3, 2)
    assert _run(backend_name, columns, ma.col("v").cast("fp64").round(0)) == [10.0, 1.0]


@pytest.mark.parametrize("route", sorted(ARROW_ROUTES))
def test_cast_node_to_decimal_over_computed_input_is_refused_by_target(route):
    """A cast is classified by its declared target; the computed input is not inspected."""
    from mountainash.core.dtypes import DecimalDtype

    computed = ma.col("f") * 2
    cast = computed.create(CastNode(input=computed._node, target_type=DecimalDtype(5, 1), failure_behavior="throw"))
    with _refused():
        _run(route, {"f": pa.array([1.5, 2.5])}, cast.round(0))


def _compile_decimal_round(route: str, **context):
    frame = REGISTRY[route].build_typed(pa.table(_decimals([D("9.5"), D("1.0")], 2, 1)), "t")
    identity = native_identity(frame)
    execution_context = _new_execution_context(frame, **context)
    system = get_expression_system(identity.family)(dialect=identity.dialect, execution_context=execution_context)
    visitor = UnifiedExpressionVisitor(system, input_data=frame, execution_context=execution_context)
    return visitor.visit(ma.col("v").round(0).node)


@pytest.mark.parametrize("route", ["narwhals-pandas", "narwhals-pyarrow"])
@pytest.mark.parametrize("pyarrow_version", ["26.0.0", "27.1.0"])
def test_gate_applies_from_pyarrow_26_open_ended(route, pyarrow_version):
    with pytest.raises(BackendCapabilityError, match="441"):
        _compile_decimal_round(route, package_versions={"pyarrow": pyarrow_version})


@pytest.mark.parametrize("route", ["narwhals-pandas", "narwhals-pyarrow"])
def test_gate_does_not_apply_before_pyarrow_26(route):
    assert _compile_decimal_round(route, package_versions={"pyarrow": "25.0.0"}) is not None


@pytest.mark.parametrize("route", ["narwhals-pandas", "narwhals-pyarrow"])
def test_trusted_policy_leaves_the_gate_unselected(route):
    assert _compile_decimal_round(route, policy=CapabilityPolicy.trusted()) is not None
