"""The two representation limits of the Arrow boundary (acceptance A7, A2).

Polars cannot import ``decimal256`` (its importer panics) and cannot export ``Object``
columns (they would become pointer bytes). Both refuse with ``BackendConversionError``
at the shared owners, so every route (relation terminals, family transfer, Narwhals over
Polars, the logical snapshot) inherits the refusal.
"""
from __future__ import annotations

import uuid
from decimal import Decimal

import narwhals as nw
import polars as pl
import pyarrow as pa
import pytest

import mountainash as ma
from mountainash.core.capabilities.identity import BackendIdentity
from mountainash.core.constants import CONST_BACKEND
from mountainash.core.errors import BackendConversionError
from mountainash.relations.backends.relation_systems.narwhals.base import NarwhalsBaseRelationSystem
from mountainash.relations.core.execution.location import ExecutionLocation
from mountainash.relations.core.logical_snapshot import logical_terminal_snapshot
from mountainash.relations.core.materialization import (
    DiagnosticFrameView,
    ExecutionForm,
    NativeExecutionValue,
    diagnostic_polars_view,
)


def decimal256_table(nested: bool = False) -> pa.Table:
    wide = pa.array([Decimal(10) ** 39], pa.decimal256(40, 0))
    return pa.table({"d": pa.array([[Decimal(10) ** 39]], pa.list_(pa.decimal256(40, 0))) if nested else wide})


def object_frame() -> tuple[pl.DataFrame, object]:
    marker = object()
    return pl.DataFrame([pl.Series("o", [marker], dtype=pl.Object), pl.Series("i", [1])]), marker


@pytest.mark.parametrize("nested", [False, True], ids=["column", "nested-in-list"])
def test_decimal256_is_refused_before_it_reaches_the_polars_importer(nested):
    with pytest.raises(BackendConversionError):
        ma.from_arrow(decimal256_table(nested))


def test_decimal256_is_refused_by_narwhals_over_polars_and_not_by_narwhals_over_arrow():
    def location(dialect: str) -> ExecutionLocation:
        return ExecutionLocation(CONST_BACKEND.NARWHALS, dialect, ExecutionForm.EAGER, "bound")

    system = NarwhalsBaseRelationSystem()
    with pytest.raises(BackendConversionError):
        system.import_into(decimal256_table(), location=location("narwhals-polars"))
    imported = system.import_into(decimal256_table(), location=location("narwhals-pyarrow")).value
    assert imported.to_native().schema.field("d").type == pa.decimal256(40, 0)


def test_decimal128_at_the_limit_still_imports():
    table = pa.table({"d": pa.array([Decimal(10) ** 37], pa.decimal128(38, 0))})
    assert ma.from_arrow(table).to_polars()["d"].to_list() == [Decimal(10) ** 37]


@pytest.mark.parametrize("terminal", ["to_pyarrow", "to_ibis", "to_pandas"])
def test_object_columns_are_never_exported_as_pointer_bytes(terminal):
    frame, _ = object_frame()
    with pytest.raises(BackendConversionError):
        getattr(ma.relation(frame), terminal)()


def test_object_columns_are_refused_when_narwhals_wraps_polars():
    frame, _ = object_frame()
    with pytest.raises(BackendConversionError):
        ma.relation(nw.from_native(frame)).to_pyarrow()


def test_object_columns_stay_native_through_to_polars():
    frame, marker = object_frame()
    assert ma.relation(frame).to_polars()["o"].to_list()[0] is marker


def test_logical_snapshot_of_narwhals_over_polars_refuses_object_columns():
    frame, _ = object_frame()
    wrapped = nw.from_native(frame)
    identity = BackendIdentity(CONST_BACKEND.NARWHALS, "narwhals-polars")
    native = NativeExecutionValue(wrapped, identity, identity, ExecutionForm.EAGER, target=None)
    with pytest.raises(BackendConversionError):
        logical_terminal_snapshot(native)


def test_diagnostic_view_of_narwhals_over_polars_keeps_the_object_column_in_place():
    frame, marker = object_frame()
    identity = BackendIdentity(CONST_BACKEND.NARWHALS, "narwhals-polars")
    native = NativeExecutionValue(nw.from_native(frame), identity, identity, ExecutionForm.EAGER, target=None)
    view = diagnostic_polars_view(native)
    assert isinstance(view, DiagnosticFrameView)
    assert view.frame["o"].to_list()[0] is marker


@pytest.mark.parametrize("target", ["polars", "narwhals-polars"])
@pytest.mark.parametrize("shape", ["map-value", "map-key", "fixed-size-list", "dictionary"])
def test_decimal256_is_refused_in_every_nested_container(shape, target):
    inner = pa.decimal256(40, 0)
    value = Decimal(10) ** 39
    column = {
        "map-value": pa.array([[("a", value)]], type=pa.map_(pa.string(), inner)),
        "map-key": pa.array([[(value, 1)]], type=pa.map_(inner, pa.int64())),
        "fixed-size-list": pa.array([[value]], type=pa.list_(inner, 1)),
        "dictionary": pa.DictionaryArray.from_arrays(pa.array([0]), pa.array([value], type=inner)),
    }[shape]
    table = pa.table({"v": column})
    if target == "polars":
        with pytest.raises(BackendConversionError):
            ma.from_arrow(table)
    else:
        location = ExecutionLocation(CONST_BACKEND.NARWHALS, "narwhals-polars", ExecutionForm.EAGER, "bound")
        with pytest.raises(BackendConversionError):
            NarwhalsBaseRelationSystem().import_into(table, location=location)
