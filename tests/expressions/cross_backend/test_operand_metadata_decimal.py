"""Decimal is a declared logical kind on every route (item 441)."""
from __future__ import annotations

import sqlite3
from decimal import Decimal as D

import pandas as pd
import pyarrow as pa
import pytest

import mountainash as ma
from mountainash.core.types import BackendCapabilityError
from mountainash.core.dtypes.metadata import OperandType
from fixtures.backend_registry import ALL_BACKENDS, REGISTRY
from fixtures.operand_metadata import resolve_descriptor


def _table() -> pa.Table:
    return pa.table(
        {
            "d": pa.array([D("9.5"), D("1.0")], pa.decimal128(2, 1)),
            "f": pa.array([1.5, 2.5]),
            "i": pa.array([1, 2]),
        }
    )


DECIMAL_CASES = {
    "col d": (lambda: ma.col("d"), "decimal"),
    "lit D": (lambda: ma.lit(D("1.5")), "decimal"),
    "cast D": (
        lambda: ma.col("i").cast(ma.DecimalDtype(5, 2), rounding="half_to_even"),
        "decimal",
    ),
}
PLAIN_CASES = {
    "col f": (lambda: ma.col("f"), "float"),
    "col i": (lambda: ma.col("i"), "integer"),
    "lit float": (lambda: ma.lit(1.5), "float"),
}


# The Decimal cast itself is refused at compile time on the Narwhals routes (narwhals#3698/#3702; SQLite has no fixed-precision decimal), so its
# metadata is never resolved there; the declaration is exercised on the routes that compile it.
DECIMAL_CAST_REFUSED = {
    "pandas", "narwhals-polars", "narwhals-pandas", "narwhals-lazy", "narwhals-pyarrow", "ibis-sqlite",
}


@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
@pytest.mark.parametrize("case", list(DECIMAL_CASES))
def test_decimal_declarations_resolve_decimal(backend_name, case):
    build, expected = DECIMAL_CASES[case]
    if backend_name == "ibis-sqlite":
        with pytest.raises(sqlite3.ProgrammingError):
            REGISTRY[backend_name].build_typed(_table(), "t")
        if case == "col d":
            return
        frame = REGISTRY[backend_name].build_typed(_table().drop_columns(["d"]), "t")
    else:
        frame = REGISTRY[backend_name].build_typed(_table(), "t")
    if case == "cast D" and backend_name in DECIMAL_CAST_REFUSED:
        with pytest.raises(BackendCapabilityError):
            resolve_descriptor(frame, build())
        return
    assert resolve_descriptor(frame, build()).logical_kind == expected


@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
@pytest.mark.parametrize("case", list(PLAIN_CASES))
def test_plain_declarations_are_unchanged(backend_name, case):
    build, expected = PLAIN_CASES[case]
    table = _table().drop_columns(["d"]) if backend_name == "ibis-sqlite" else _table()
    frame = REGISTRY[backend_name].build_typed(table, "t")
    assert resolve_descriptor(frame, build()).logical_kind == expected


@pytest.mark.parametrize("backend_name", ["pandas", "narwhals-pandas"])
def test_arrow_decimal_column_is_pandas_arrow_storage(backend_name):
    frame = REGISTRY[backend_name].build_typed(_table(), "t")
    descriptor = resolve_descriptor(frame, ma.col("d"))
    assert (descriptor.logical_kind, descriptor.storage_kind) == ("decimal", "pandas_arrow")


def test_object_dtype_decimal_column_stays_unknown():
    frame = pd.DataFrame({"d": pd.Series([D("9.5"), D("1.0")], dtype=object)})
    assert resolve_descriptor(frame, ma.col("d")) == OperandType("unknown", "pandas_object", None)
