"""Computed-operand metadata on the Arrow-capable routes: faithful or unresolved, never different (item 441).

The zero-row native schema is trusted only when its kind equals the kind of the same expression evaluated on
the real frame; shapes where the empty evaluation disagrees (Decimal aggregates) must be unresolved.
"""
from __future__ import annotations

from decimal import Decimal as D

import narwhals as nw
import pandas as pd
import pyarrow as pa
import pytest

import mountainash as ma
from mountainash.core.types import BackendCapabilityError
from fixtures.backend_registry import REGISTRY
from fixtures.operand_metadata import resolve_descriptor

ROUTES = ["pandas", "narwhals-pandas", "narwhals-pyarrow"]

SHAPES = {
    "d": lambda: ma.col("d"),
    "d+1": lambda: ma.col("d") + 1,
    "d*f": lambda: ma.col("d") * ma.col("f"),
    "d/i": lambda: ma.col("d") / ma.col("i"),
    "abs(d)": lambda: ma.col("d").abs(),
    "-d": lambda: -ma.col("d"),
    "d.cast(fp64)": lambda: ma.col("d").cast("fp64"),
    "d.fill_null": lambda: ma.col("d").fill_null(ma.lit(D("1.0"))),
    "when(d)": lambda: ma.when(ma.col("f") > 1).then(ma.col("d")).otherwise(ma.col("d")),
    "d.sum()": lambda: ma.col("d").sum(),
    "d.mean()": lambda: ma.col("d").mean(),
    "d.min()": lambda: ma.col("d").min(),
    "d.sum().over(s)": lambda: ma.col("d").sum().over("s"),
    "f*2": lambda: ma.col("f") * 2,
    "f+i": lambda: ma.col("f") + ma.col("i"),
    "i/2": lambda: ma.col("i") / 2,
    "abs(f)": lambda: ma.col("f").abs(),
    "f.sum()": lambda: ma.col("f").sum(),
    "f.mean()": lambda: ma.col("f").mean(),
    "floor(f)": lambda: ma.col("f").floor(),
    "sqrt(f)": lambda: ma.col("f").sqrt(),
    "f**2": lambda: ma.col("f") ** 2,
    "f.over(s)": lambda: ma.col("f").sum().over("s"),
    "str.len": lambda: ma.col("s").str.len_chars(),
}
DECIMAL_SHAPES = [name for name in SHAPES if name.startswith(("d", "-d", "abs(d)", "when(d)"))]
PLAIN_SHAPES = [name for name in SHAPES if name not in DECIMAL_SHAPES]
DECIMAL_AGGREGATES = {"d.sum()", "d.mean()", "d.min()"}
UNFAITHFUL = {
    "pandas": ["d.mean()"],
    "narwhals-pandas": ["d.mean()", "d.sum()", "d.min()"],
    "narwhals-pyarrow": ["d.sum()", "d.mean()"],
}


def _table() -> pa.Table:
    return pa.table(
        {
            "d": pa.array([D("9.5"), D("1.0")], pa.decimal128(3, 1)),
            "f": pa.array([1.5, 2.5]),
            "i": pa.array([1, 2]),
            "s": pa.array(["a", "b"]),
        }
    )


def _frame(route: str):
    return REGISTRY[route].build_typed(_table(), "t")


def _kind_of(dtype) -> str:
    name = type(dtype).__name__
    if name == "Decimal":
        return "decimal"
    if name.startswith("Float"):
        return "float"
    if name.startswith(("Int", "UInt")):
        return "integer"
    if name == "String":
        return "text"
    if name == "Boolean":
        return "boolean"
    if name == "Null":
        return "null"
    if name == "Object":
        return "unknown"
    return "other"


def _real_kind(frame, expression) -> str:
    """The kind visible in the dtype of the evaluated result (pandas: the result series dtype)."""
    result = ma.relation(frame).select(expression.alias("r")).collect()
    native = result.to_native() if hasattr(result, "to_native") else result
    if hasattr(native, "dtypes"):
        return _pandas_kind(native.dtypes["r"])
    return _kind_of(nw.from_native(native, eager_only=True).schema["r"])


def _pandas_kind(dtype) -> str:
    if str(dtype) == "object":
        return "unknown"
    lower = str(getattr(dtype, "pyarrow_dtype", dtype)).lower()
    if lower.startswith("decimal"):
        return "decimal"
    if lower.startswith(("float", "double")):
        return "float"
    if lower.startswith(("int", "uint")):
        return "integer"
    if lower in {"bool", "boolean"}:
        return "boolean"
    if lower.startswith(("str", "string", "large_string")):
        return "text"
    return "other"


def _resolved(frame, expression):
    try:
        return resolve_descriptor(frame, expression).logical_kind
    except BackendCapabilityError as error:
        assert "unresolved" in str(error)
        return None


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("shape", list(SHAPES))
def test_zero_row_kind_matches_real_kind(route, shape):
    frame = _frame(route)
    expression = SHAPES[shape]()
    resolved = _resolved(frame, expression)
    if resolved is not None:
        real = _real_kind(frame, expression)
        if shape in DECIMAL_AGGREGATES and real == "unknown":
            # Over Arrow decimals pandas reduces to an object scalar holding a Decimal: the declared
            # aggregate kind is the faithful one, the dtype alone shows nothing.
            assert resolved == "decimal"
            return
        assert resolved == real


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("shape", PLAIN_SHAPES)
def test_float_and_int_shapes_resolve(route, shape):
    """No over-refusal of float / int / text operands (item 441, P3)."""
    frame = _frame(route)
    assert _resolved(frame, SHAPES[shape]()) is not None


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("shape", ["d", "d+1", "abs(d)", "-d", "d.fill_null", "d.sum().over(s)", "when(d)"])
def test_decimal_shapes_resolve_decimal_or_are_unresolved(route, shape):
    frame = _frame(route)
    assert _resolved(frame, SHAPES[shape]()) in {"decimal", None}


@pytest.mark.parametrize("route", ROUTES)
def test_unfaithful_decimal_shapes_are_unresolved_not_misclassified(route):
    frame = _frame(route)
    for shape in UNFAITHFUL[route]:
        resolved = _resolved(frame, SHAPES[shape]())
        assert resolved in {"decimal", None}, (route, shape, resolved)


@pytest.mark.parametrize("route", ["narwhals-pandas", "narwhals-pyarrow"])
def test_native_operand_is_unresolved(route):
    frame = _frame(route)
    with pytest.raises(BackendCapabilityError, match="unresolved"):
        resolve_descriptor(frame, ma.native(nw.col("f") * 2))


def test_declared_decimal_kinds_are_not_storage_inferred():
    frame = pd.DataFrame({"d": pd.Series([D("9.5"), D("1.0")], dtype=object)})
    assert resolve_descriptor(frame, ma.lit(D("1.5"))).logical_kind == "decimal"
    assert resolve_descriptor(frame, ma.col("d")).logical_kind == "unknown"


@pytest.mark.parametrize("route", ["pandas", "narwhals-pandas"])
@pytest.mark.parametrize("shape", ["f*2", "f+i", "i/2", "abs(f)", "f.sum()", "floor(f)", "f.over(s)"])
def test_numpy_backed_pandas_shapes_resolve(route, shape):
    data = pd.DataFrame({"f": [1.5, 2.5], "i": [1, 2], "s": ["a", "b"]})
    frame = data if route == "pandas" else nw.from_native(data, eager_only=True)
    expression = SHAPES[shape]()
    resolved = _resolved(frame, expression)
    assert resolved is not None
    assert resolved == _real_kind(frame, expression)

