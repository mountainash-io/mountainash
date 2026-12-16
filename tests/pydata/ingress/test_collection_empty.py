"""Empty inputs keep their row and column counts: no fabricated column, and no lost row (§12.3)."""
from __future__ import annotations

import pyarrow as pa
import pytest

from mountainash.pydata.ingress.pydata_ingress import PydataIngress
from mountainash.typespec.spec import FieldDefinition, TableSchema
from mountainash.typespec.universal_types import UniversalType


@pytest.mark.parametrize("empty", [[], {}, set(), frozenset()])
def test_empty_collection_is_columnless(empty):
    result = PydataIngress.convert(empty)
    assert isinstance(result, pa.Table)
    assert (result.num_rows, result.num_columns) == (0, 0)


@pytest.mark.parametrize("data", [(), [{}]])
def test_one_row_with_no_columns_is_one_row(data):
    result = PydataIngress.convert(data)
    assert isinstance(result, pa.Table)
    assert (result.num_rows, result.num_columns) == (1, 0)


def test_populated_collection_unchanged():
    result = PydataIngress.convert([1, 2, 3])
    assert (result.num_rows, result.column_names) == (3, ["value"])


@pytest.mark.parametrize("empty", [[], {}, set(), frozenset()])
def test_empty_inputs_with_a_source_declaration_keep_the_declared_zero_length_column(empty):
    source = TableSchema(fields={"v": FieldDefinition(type=UniversalType.STRING)})
    result = PydataIngress.convert(empty, source_table_schema=source)
    assert (result.num_rows, result.schema) == (0, pa.schema([("v", pa.string())]))


@pytest.mark.parametrize("data", [(), [{}]])
def test_one_row_inputs_stay_columnless_even_with_a_source_declaration(data):
    source = TableSchema(fields={"v": FieldDefinition(type=UniversalType.STRING)})
    result = PydataIngress.convert(data, source_table_schema=source)
    assert (result.num_rows, result.num_columns) == (1, 0)


def test_empty_column_is_null_typed_unless_declared():
    undeclared = PydataIngress.convert({"v": []})
    assert undeclared.schema == pa.schema([("v", pa.null())]) and undeclared.num_rows == 0
    source = TableSchema(fields={"v": FieldDefinition(type=UniversalType.STRING)})
    declared = PydataIngress.convert({"v": []}, source_table_schema=source)
    assert declared.schema == pa.schema([("v", pa.string())]) and declared.num_rows == 0
