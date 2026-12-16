"""Everything downstream of the constructor builds Python values with the same rules (A1, A9)."""
from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass
from decimal import Decimal

import polars as pl
import pyarrow as pa
import pytest

from mountainash.core.dtypes import MountainashDtype
from mountainash.core.errors import PydataConstructionError
from mountainash.relations.core.execution.location import schema_prototype
from mountainash.relations.core.materialization import columns_to_arrow, rows_to_arrow
from mountainash.relations.schema_inference import SchemaTypeStatus, _schema_from_source_data


def test_rows_to_arrow_keeps_every_key_in_first_seen_order():
    table = rows_to_arrow([{"a": 1}, {"b": 2}, {"c": 3, "a": 4}])
    assert table.column_names == ["a", "b", "c"]
    assert table.column("a").to_pylist() == [1, None, 4]


def test_rows_to_arrow_applies_the_construction_table():
    assert rows_to_arrow([{"v": 1}, {"v": 2.5}]).schema.field("v").type == pa.float64()
    assert rows_to_arrow([{"v": Decimal("1.5")}, {"v": 2}]).schema.field("v").type == pa.decimal128(2, 1)
    with pytest.raises(PydataConstructionError) as caught:
        rows_to_arrow([{"v": 1}, {"v": "x"}])
    assert (caught.value.column, caught.value.python_type, caught.value.row) == ("v", str, 1)


def test_rows_to_arrow_has_no_object_column_to_hand_over():
    with pytest.raises(PydataConstructionError):
        rows_to_arrow([{"v": uuid.uuid4()}])


def test_columns_to_arrow_uses_the_same_constructor():
    table = columns_to_arrow({"a": [1, None], "b": [[1], [2.5]]})
    assert table.schema == pa.schema([("a", pa.int64()), ("b", pa.list_(pa.float64()))])
    with pytest.raises(PydataConstructionError):
        columns_to_arrow({"a": [2**53 + 1, 2.5]})


def test_schema_of_python_dicts_is_read_from_every_value():
    assert _schema_from_source_data({"a": [1] * 150 + [2.5]})["a"] is MountainashDtype.FP64
    assert _schema_from_source_data([{"a": 1}] * 150 + [{"a": 2.5}])["a"] is MountainashDtype.FP64


def test_schema_of_an_object_column_reports_the_native_object_not_a_guess():
    schema = _schema_from_source_data([{"u": uuid.uuid4(), "n": 1}])
    assert schema["n"] is MountainashDtype.I64
    assert schema["u"].value == pl.Object


@dataclass
class Stamped:
    at: dt.time
    when: dt.datetime
    n: int


def test_annotation_only_time_evidence_is_not_asserted_but_datetime_and_int_are():
    schema = _schema_from_source_data(Stamped(dt.time(1), dt.datetime(2020, 1, 1), 1))
    assert schema["at"] is SchemaTypeStatus.UNKNOWN  # an aware time becomes an Object column
    assert schema["when"] is MountainashDtype.TIMESTAMP
    assert schema["n"] is MountainashDtype.I64


def test_schema_prototype_of_raw_rows_is_typed_by_the_constructor():
    assert schema_prototype([{"a": 1}, {"a": 2.5}]).collect_schema() == {"a": pl.Float64}
    assert schema_prototype({"a": [1, 2], "b": ["x", None]}).collect_schema() == {"a": pl.Int64, "b": pl.String}
    assert schema_prototype([]).collect_schema() == {}
