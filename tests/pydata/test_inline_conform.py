"""Target conformance of Python data is the shared ``Relation.conform`` (acceptance A5, A8, A4 half).

These tests drive ``ingest_columns`` / ``ingest_frame`` directly; Task 4 routes every handler through them.
"""
from __future__ import annotations

import datetime as dt
import uuid

import polars as pl
import pyarrow as pa
import pytest

from mountainash.conform.errors import ExactFieldsMismatchError
from mountainash.core.errors import PydataConstructionError
from mountainash.pydata.ingress.arrow_construction import rows_to_columns
from mountainash.pydata.ingress.custom_type_helpers import (
    convert_columns,
    ingest_columns,
    ingest_frame,
    separate_conversions,
)
from mountainash.typespec.custom_types import CustomTypeRegistry, _register_standard_converters
from mountainash.typespec.spec import FieldDefinition, TableSchema
from mountainash.typespec.universal_types import UniversalType


@pytest.fixture(autouse=True)
def standard_converters():
    _register_standard_converters()


def from_rows(rows, schema=None, **kwargs):
    columns, count = rows_to_columns(rows)
    return ingest_columns(columns, count, schema, **kwargs)


def test_renaming_a_source_removes_it_and_keeps_unrelated_columns():
    schema = TableSchema(
        fields={"new": FieldDefinition(rename_from="raw", type=UniversalType.INTEGER)}, fields_match="open",
    )
    result = from_rows([{"raw": "1", "keep": "x"}, {"raw": "2", "keep": "y"}], schema)
    assert isinstance(result, pa.Table)
    assert result.column_names == ["new", "keep"]
    assert result.to_pylist() == [{"new": 1, "keep": "x"}, {"new": 2, "keep": "y"}]


def test_exact_mode_is_enforced_by_the_shared_conform_for_every_input():
    schema = TableSchema(fields={"new": FieldDefinition(rename_from="raw", type=UniversalType.INTEGER)})
    with pytest.raises(ExactFieldsMismatchError):
        from_rows([{"raw": "1", "keep": "x"}], schema)


def test_inline_conform_false_is_source_typing_only():
    source = {"raw": pa.string()}
    schema = TableSchema(fields={"day": FieldDefinition(rename_from="raw", type=UniversalType.DATE)})
    plain = from_rows([{"raw": "2026-10-12"}], schema, declared=source, inline_conform=False)
    assert plain.schema == pa.schema([("raw", pa.string())])
    converted = from_rows([{"raw": "2026-10-12"}], schema, declared=source)
    assert converted.to_pylist() == [{"day": dt.date(2026, 10, 12)}]


def test_python_only_fan_out_converts_once_per_target_from_the_original_value(tagging_converter):
    name, calls = tagging_converter
    schema = TableSchema(fields={
        "x": FieldDefinition(rename_from="raw", custom_cast=name),
        "y": FieldDefinition(rename_from="raw", custom_cast=name),
    })
    result = from_rows([{"raw": "v"}, {"raw": "w"}], schema)
    assert result.to_pylist() == [{"x": "<v>", "y": "<v>"}, {"x": "<w>", "y": "<w>"}]
    assert sorted(calls) == ["v", "v", "w", "w"]


def test_python_only_swap_reads_the_original_sources(tagging_converter):
    name, calls = tagging_converter
    schema = TableSchema(fields={
        "left": FieldDefinition(rename_from="right", custom_cast=name),
        "right": FieldDefinition(rename_from="left", custom_cast=name),
    }, fields_match="open")
    assert from_rows([{"left": "L", "right": "R"}], schema).to_pylist() == [{"left": "<R>", "right": "<L>"}]
    assert calls == ["R", "L"]


def test_a_python_converter_rescues_a_column_no_declaration_can_type(tagging_converter):
    name, calls = tagging_converter
    rows = [{"x": 1}, {"x": "002"}, {"x": None}]
    with pytest.raises(PydataConstructionError):
        from_rows(rows)
    schema = TableSchema(fields={"x": FieldDefinition(custom_cast=name)}, fields_match="open")
    assert from_rows(rows, schema).to_pylist() == [{"x": "<1>"}, {"x": "<002>"}, {"x": "<None>"}]
    assert calls == [1, "002", None]


@pytest.mark.parametrize("mode", ["open", "exact"])
def test_custom_results_follow_native_row_discard(tagging_converter, mode):
    name, calls = tagging_converter
    fields = {
        "n": FieldDefinition(type=UniversalType.INTEGER),
        "label": FieldDefinition(custom_cast=name),
        "number": FieldDefinition(rename_from="raw", custom_cast="safe_float"),
    }
    schema = TableSchema(fields=fields, fields_match=mode, contract={"data_type": "discard_row"})
    rows = [{"n": "1", "label": "A", "raw": "10"}, {"n": "bad", "label": "B", "raw": "20"},
            {"n": "3", "label": "C", "raw": "30"}]
    assert from_rows(rows, schema).to_pylist() == [
        {"n": 1, "label": "<A>", "number": 10.0}, {"n": 3, "label": "<C>", "number": 30.0},
    ]
    assert calls == ["A", "B", "C"]


def test_source_typing_does_not_undo_a_custom_conversion():
    source = {"x": pa.string()}
    schema = TableSchema(fields={"x": FieldDefinition(custom_cast="safe_float")})
    result = from_rows([{"x": "00123"}, {"x": None}, {"x": "00456"}], schema, declared=source)
    assert result.column("x").to_pylist() == [123.0, None, 456.0]
    plain = from_rows([{"x": "00123"}, {"x": None}], schema, declared=source, inline_conform=False)
    assert plain.column("x").to_pylist() == ["00123", None]


def test_an_arrow_origin_stays_arrow_after_a_vectorized_converter():
    schema = TableSchema(
        fields={"amount": FieldDefinition(type=UniversalType.ANY, custom_cast="safe_float")}, fields_match="open",
    )
    result = from_rows([{"amount": "1.5", "keep": "x"}], schema)
    assert isinstance(result, pa.Table)
    assert result.to_pylist() == [{"keep": "x", "amount": 1.5}]


def test_object_columns_survive_conform_as_original_instances():
    marker = uuid.uuid4()
    schema = TableSchema(
        fields={"n": FieldDefinition(rename_from="raw", type=UniversalType.INTEGER)}, fields_match="open",
    )
    result = from_rows([{"id": marker, "raw": "1"}], schema)
    assert isinstance(result, pl.DataFrame)
    assert result["id"].to_list()[0] is marker
    assert result["n"].to_list() == [1]


@pytest.mark.parametrize("empty", [False, True])
def test_frame_conform_keeps_untouched_columns_exactly(tagging_converter, empty):
    from decimal import Decimal

    name, calls = tagging_converter
    source = pl.DataFrame({
        "label": ["001", "002"],
        "at": pl.Series([1, 1001]).cast(pl.Datetime("ns", "UTC")),
        "amount": pl.Series([Decimal("1.2345"), Decimal("9.8765")], dtype=pl.Decimal(8, 4)),
    }).with_columns(pl.struct("at").alias("payload"))
    if empty:
        source = source.clear()
    schema = TableSchema(fields={"label": FieldDefinition(custom_cast=name)}, fields_match="open")
    result = ingest_frame(source, schema)
    untouched = ["at", "amount", "payload"]
    assert result.select(untouched).equals(source.select(untouched))
    assert result.select(untouched).schema == source.select(untouched).schema
    assert result["label"].to_list() == ([] if empty else ["<001>", "<002>"])
    assert calls == ([] if empty else ["001", "002"])


def test_convert_columns_converts_each_target_from_its_source_without_mutating_the_input():
    schema = TableSchema(fields={"price": FieldDefinition(type=UniversalType.ANY, custom_cast="_digits_")})
    CustomTypeRegistry.register(
        name="_digits_", target_universal_type="integer",
        python_converter=lambda value, **kwargs: None if value is None else int(value),
    )
    try:
        python_only, _, _ = separate_conversions(schema)
        columns = {"price": ["10", None, "7"], "other": ["a", "b", "c"]}
        assert convert_columns(columns, python_only) == {"price": [10, None, 7]}
        assert columns == {"price": ["10", None, "7"], "other": ["a", "b", "c"]}
        assert convert_columns({"other": ["a"]}, python_only) == {}  # absent source: no output
        assert convert_columns(columns, {}) == {}
    finally:
        CustomTypeRegistry.unregister("_digits_")


def test_a_failing_python_converter_keeps_the_original_value():
    CustomTypeRegistry.register(
        name="_explodes_", target_universal_type="string", python_converter=lambda value, **kwargs: 1 / 0,
    )
    try:
        schema = TableSchema(fields={"x": FieldDefinition(custom_cast="_explodes_")}, fields_match="open")
        assert from_rows([{"x": "a"}], schema).to_pylist() == [{"x": "a"}]
    finally:
        CustomTypeRegistry.unregister("_explodes_")


def test_geopoint_conversion_uses_the_field_format():
    schema = TableSchema(fields={"point": FieldDefinition(type=UniversalType.GEOPOINT, format="array")})
    result = ingest_frame(pl.DataFrame({"point": [[1.0, 2.0]]}), schema)
    assert result["point"].to_list() == [[1.0, 2.0]]
    assert result.shape == (1, 1)
