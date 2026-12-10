"""Inline conformance through every Python input shape, via the public entry point (A5, A8, A1)."""
from __future__ import annotations

from collections import namedtuple
from dataclasses import make_dataclass
from datetime import datetime, timezone
from decimal import Decimal

import pandas as pd
import polars as pl
import pyarrow as pa
import pytest
from pydantic import create_model

from mountainash.conform.errors import DecimalConversionRequiredError
from mountainash.core.dtypes import DecimalDtype, ListDtype, StructDtype, TimestampDtype
from mountainash.pydata.ingress.pydata_ingress import PydataIngress
from mountainash.typespec.custom_types import CustomTypeRegistry, _register_standard_converters
from mountainash.typespec.spec import FieldDefinition, TableSchema
from mountainash.typespec.universal_types import UniversalType


@pytest.fixture(autouse=True)
def standard_converters():
    _register_standard_converters()


ROW = {"col_0": "untouched", "col_1": "1", "col_2": "2", "col_3": "3"}
RECORD_TUPLE = namedtuple("RecordTuple", ROW)
RECORD_CLASS = make_dataclass("RecordClass", [(key, str) for key in ROW])
RECORD_MODEL = create_model("RecordModel", **{key: (str, ...) for key in ROW})

SHAPES = {
    "rows": lambda: [ROW], "columns": lambda: {key: [value] for key, value in ROW.items()},
    "tuple": lambda: tuple(ROW.values()), "tuples": lambda: [tuple(ROW.values())],
    "namedtuple": lambda: RECORD_TUPLE(**ROW), "namedtuples": lambda: [RECORD_TUPLE(**ROW)],
    "dataclass": lambda: RECORD_CLASS(**ROW), "dataclasses": lambda: [RECORD_CLASS(**ROW)],
    "pydantic": lambda: RECORD_MODEL(**ROW), "pydantics": lambda: [RECORD_MODEL(**ROW)],
    "indexed": lambda: {"group": [ROW]},
    "polars_series": lambda: {key: pl.Series([value]) for key, value in ROW.items()},
    "pandas_series": lambda: {key: pd.Series([value]) for key, value in ROW.items()},
    "frame": lambda: pl.DataFrame([ROW]),
}
ARROW_SHAPES = {"rows", "columns", "tuple", "tuples", "namedtuple", "namedtuples", "dataclass", "dataclasses",
                "pydantic", "pydantics", "indexed"}


@pytest.mark.parametrize("shape", SHAPES)
def test_mixed_tier_rotation_reads_original_sources_in_every_shape(tagging_converter, shape):
    name, calls = tagging_converter
    schema = TableSchema(fields={
        "copy": FieldDefinition(type=UniversalType.INTEGER, rename_from="col_2"),
        "col_1": FieldDefinition(rename_from="col_2", custom_cast=name),
        "col_2": FieldDefinition(rename_from="col_3", custom_cast="safe_float"),
        "col_3": FieldDefinition(type=UniversalType.INTEGER, rename_from="col_1"),
    }, fields_match="open")
    result = PydataIngress.convert(SHAPES[shape](), table_schema=schema)
    assert isinstance(result, pa.Table) == (shape in ARROW_SHAPES)
    frame = pl.from_arrow(result) if isinstance(result, pa.Table) else result
    expected = {"col_0": "untouched", "col_3": 1, "copy": 2, "col_1": "<2>", "col_2": 3.0}
    if shape == "indexed":
        expected["index"] = "group"
    assert frame.to_dicts() == [expected]
    assert frame.columns == list(expected)  # one conform contract: the same order in every shape
    assert calls == ["2"]
    assert ROW == {"col_0": "untouched", "col_1": "1", "col_2": "2", "col_3": "3"}


@pytest.mark.parametrize("container", [list, set, frozenset])
def test_scalar_collection_fan_out_uses_the_original_value(tagging_converter, container):
    name, calls = tagging_converter
    schema = TableSchema(fields={
        "value": FieldDefinition(custom_cast=name),
        "number": FieldDefinition(rename_from="value", custom_cast="safe_float"),
        "integer": FieldDefinition(type=UniversalType.INTEGER, rename_from="value"),
    }, fields_match="open")
    result = PydataIngress.convert(container(["2"]), table_schema=schema)
    assert result.to_pylist() == [{"integer": 2, "value": "<2>", "number": 2.0}]
    assert calls == ["2"]


@pytest.mark.parametrize("mode", ["open", "exact"])
@pytest.mark.parametrize("values, indices", [(["1", "bad", "3"], [0, 2]), (["bad", "bad", "bad"], [])])
def test_native_frame_custom_results_follow_native_row_discard(tagging_converter, values, indices, mode):
    name, calls = tagging_converter
    source = pl.DataFrame({"n": values, "label": ["A", "B", "C"], "raw": ["10", "20", "30"],
                           "__ma_pydata_row_index": ["user-A", "user-B", "user-C"]})
    fields = {
        "n": FieldDefinition(type=UniversalType.INTEGER),
        "label": FieldDefinition(custom_cast=name),
        "number": FieldDefinition(rename_from="raw", custom_cast="safe_float"),
    }
    if mode == "exact":
        fields["__ma_pydata_row_index"] = FieldDefinition()
    schema = TableSchema(fields=fields, fields_match=mode, contract={"data_type": "discard_row"})
    result = PydataIngress.convert(source, table_schema=schema)
    expected = [
        {"n": 1, "label": "<A>", "__ma_pydata_row_index": "user-A", "number": 10.0},
        {"n": 2, "label": "<B>", "__ma_pydata_row_index": "user-B", "number": 20.0},
        {"n": 3, "label": "<C>", "__ma_pydata_row_index": "user-C", "number": 30.0},
    ]
    assert result.to_dicts() == [expected[index] for index in indices]
    assert set(result.columns) == {"n", "label", "__ma_pydata_row_index", "number"}
    assert calls == ["A", "B", "C"]
    assert source["label"].to_list() == ["A", "B", "C"]


def test_decimal_target_precision_relative_to_the_inferred_source():
    """An undeclared Decimal is the smallest decimal(p, s); under policy "error" only a non-SAFE target is refused (281)."""
    widening = TableSchema(fields={"amount": FieldDefinition(
        rename_from="raw", type=UniversalType.NUMBER, dtype=DecimalDtype(precision=38, scale=2),
    )}, fields_match="open", rounding="error")
    result = PydataIngress.convert([{"raw": Decimal("1.25")}], widening)
    assert result.to_pylist() == [{"amount": Decimal("1.25")}]
    lossy = TableSchema(fields={"amount": FieldDefinition(
        rename_from="raw", type=UniversalType.NUMBER, dtype=DecimalDtype(precision=2, scale=1),
    )}, fields_match="open", rounding="error")
    with pytest.raises(DecimalConversionRequiredError):
        PydataIngress.convert([{"raw": Decimal("1.25")}], lossy)
    source = TableSchema(fields={"raw": FieldDefinition(
        type=UniversalType.NUMBER, dtype=DecimalDtype(precision=38, scale=2),
    )})
    result = PydataIngress.convert([{"raw": Decimal("1.25")}], widening, source_table_schema=source)
    assert result.to_pylist() == [{"amount": Decimal("1.25")}]


@pytest.mark.parametrize("inline", [False, True])
@pytest.mark.parametrize("vectorized", [False, True])
def test_source_typing_does_not_undo_custom_conversion(inline, vectorized):
    name = "safe_float" if vectorized else "_item302_digits_to_integer"
    if not vectorized:
        CustomTypeRegistry.register(
            name=name, target_universal_type="integer",
            python_converter=lambda value, **kwargs: None if value is None else int(value),
        )
    source = TableSchema(fields={"x": FieldDefinition(type=UniversalType.STRING)})
    target = TableSchema(fields={"x": FieldDefinition(custom_cast=name)})
    try:
        result = PydataIngress.convert(
            [{"x": "00123"}, {"x": None}, {"x": "00456"}],
            table_schema=target, source_table_schema=source, inline_conform=inline,
        )
        if inline:
            assert result.schema.field("x").type == (pa.float64() if vectorized else pa.int64())
            assert result.column("x").to_pylist() == [123, None, 456]
        else:
            assert result.schema.field("x").type == pa.string()
            assert result.column("x").to_pylist() == ["00123", None, "00456"]
    finally:
        if not vectorized:
            CustomTypeRegistry.unregister(name)


def test_declared_nested_timestamp_parameters_are_kept_exactly():
    dtype = ListDtype(StructDtype((("at", TimestampDtype(9, True, "UTC")),)))
    source = TableSchema(fields={"events": FieldDefinition(dtype=dtype)})
    value = datetime(2026, 1, 1, tzinfo=timezone.utc)
    result = PydataIngress.convert([{"events": [{"at": value}]}], source_table_schema=source, inline_conform=False)
    assert result.schema.field("events").type == pa.list_(pa.struct([("at", pa.timestamp("ns", tz="UTC"))]))
    assert result.column("events").to_pylist() == [[{"at": value}]]
