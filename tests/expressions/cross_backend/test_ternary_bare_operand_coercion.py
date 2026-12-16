"""A bare column operand of a ternary logic operator is coerced at compile time from resolved
metadata (backlog 424): Boolean -> to_ternary, ternary integer -> pass through, other dtype ->
TernaryOperandTypeError, unresolvable metadata -> BackendCapabilityError."""

from __future__ import annotations

import ibis
import narwhals as nw
import polars as pl
import pyarrow as pa
import pytest

import mountainash as ma
from fixtures.backend_registry import ALL_BACKENDS, MATRIX_BACKENDS
from mountainash.exceptions import BackendCapabilityError, TernaryOperandTypeError

pytestmark = pytest.mark.cross_backend

TABLE = pa.table({
    "active": pa.array([True, False, None], pa.bool_()),
    "other": pa.array([True, True, False], pa.bool_()),
    "r": pa.array([1, -1, 0], pa.int64()),
    "n": pa.array([40, 20, None], pa.int64()),
    "score": pa.array([80.5, 20.0, None], pa.float64()),
    "label": pa.array(["a", "b", None], pa.string()),
})


def native_column(backend_name):
    """A native expression of the backend's own family (ma.native(...) operand)."""
    family = MATRIX_BACKENDS[backend_name].family
    if family in ("polars-eager", "polars-lazy"):
        return pl.col("r")
    if family == "ibis":
        return ibis.literal(1)
    return nw.col("r")


BOOLEAN_OPERAND_CASES = [
    ("t_and_true", lambda: ma.col("active").t_and(ma.always_true()), [1, -1, 0]),
    ("t_or_false", lambda: ma.col("active").t_or(ma.always_false()), [1, -1, 0]),
    ("t_not", lambda: ma.col("active").t_not(), [-1, 1, 0]),
    ("t_xor_true", lambda: ma.col("active").t_xor(ma.always_true()), [-1, 1, 0]),
    ("t_xor_parity_true", lambda: ma.col("active").t_xor_parity(ma.always_true()), [-1, 1, 0]),
    ("t_and_alone", lambda: ma.col("active").t_and(), [1, -1, 0]),
    ("two_bare_columns", lambda: ma.col("active").t_and(ma.col("other")), [1, -1, -1]),
]


@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
class TestBareColumnOperands:
    @pytest.mark.parametrize("name,build,expected", BOOLEAN_OPERAND_CASES, ids=[c[0] for c in BOOLEAN_OPERAND_CASES])
    def test_boolean_column_reads_as_ternary(self, backend_name, typed_frame, collect_expr, name, build, expected):
        frame = typed_frame(TABLE)
        assert collect_expr(frame, build()) == expected, f"[{backend_name}] {name}: True=1, False=-1, null=0"

    def test_ternary_integer_column_passes_through_unchanged(self, backend_name, typed_frame, collect_expr):
        frame = typed_frame(TABLE)
        assert collect_expr(frame, ma.col("r").t_and(ma.always_true())) == [1, -1, 0]
        assert collect_expr(frame, ma.col("r").t_not()) == [-1, 1, 0]
        assert collect_expr(frame, ma.col("active").t_and(ma.col("r"))) == [1, -1, 0]

    @pytest.mark.parametrize("column", ["score", "label"])
    def test_other_dtypes_raise_a_typed_error(self, backend_name, typed_frame, collect_expr, column):
        frame = typed_frame(TABLE)
        with pytest.raises(TernaryOperandTypeError, match="Boolean"):
            collect_expr(frame, ma.col(column).t_and(ma.always_true()))

    def test_unresolvable_metadata_is_a_capability_error(self, backend_name, backend_factory, collect_expr):
        df = backend_factory.create({"active": [True, False, None]}, backend_name)
        expr = ma.col("active").t_and(ma.always_true())
        if backend_name in {"pandas", "narwhals-pandas"}:
            # Object dtype (a Python list with None) has no resolvable Boolean/integer kind.
            with pytest.raises(BackendCapabilityError, match="unresolved"):
                collect_expr(df, expr)
        else:
            assert collect_expr(df, expr) == [1, -1, 0]

    def test_absent_column_is_a_capability_error(self, backend_name, typed_frame, collect_expr):
        frame = typed_frame(TABLE)
        with pytest.raises(BackendCapabilityError, match="absent"):
            collect_expr(frame, ma.col("missing").t_and(ma.always_true()))

    @pytest.mark.parametrize("position", ["first", "second", "alone"])
    def test_native_operand_is_a_capability_error(self, backend_name, typed_frame, collect_expr, position):
        # ma.native(...) is a LiteralNode(is_native=True): it has no resolvable metadata,
        # so it must take the same declared-metadata path as a bare column, not bypass it.
        frame = typed_frame(TABLE)
        native = ma.native(native_column(backend_name))
        expr = {
            "first": lambda: native.t_and(ma.always_true()),
            "second": lambda: ma.always_true().t_and(native),
            "alone": lambda: native.t_not(),
        }[position]()
        with pytest.raises(BackendCapabilityError, match="unresolved"):
            collect_expr(frame, expr)

    def test_projected_ternary_column_round_trips_through_bare_operand_and_filter(self, backend_name, typed_frame):
        frame = typed_frame(TABLE)
        projected = ma.relation(frame).select(ma.col("n").t_gt(30).alias("r"))
        assert projected.select(ma.col("r").t_and(ma.always_true()).alias("x")).to_dict()["x"] == [1, -1, 0]
        assert projected.filter(ma.col("r").t_and(ma.always_true())).to_dict()["r"] == [1]

    def test_boolean_column_in_a_filter_position(self, backend_name, typed_frame):
        frame = typed_frame(TABLE)
        kept = ma.relation(frame).filter(ma.col("active").t_and(ma.always_true())).to_dict()["active"]
        assert kept == [True]

    def test_compile_path_resolves_the_same_way(self, backend_name, typed_frame, select_and_extract):
        frame = typed_frame(TABLE)
        compiled = ma.col("active").t_and(ma.always_true()).compile(frame, booleanizer=None)
        # `select_and_extract` selects through the Narwhals API for the pandas family, while
        # `typed_frame` hands back a native pandas frame (whose own `select` takes labels).
        target = nw.from_native(frame) if backend_name == "pandas" else frame
        assert select_and_extract(target, compiled, "x", backend_name) == [1, -1, 0]
