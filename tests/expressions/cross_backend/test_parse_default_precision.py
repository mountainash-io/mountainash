"""Backlog 350: the default datetime parse keeps nanoseconds on a declared nanosecond field."""
from __future__ import annotations

import polars as pl
import pytest

import mountainash as ma
from mountainash.core.dtypes import TimestampDtype
from mountainash.typespec import FieldDefinition, TableSchema, UniversalType

TEXT = "2026-01-01T00:00:00.123456789"


def _conformed(dtype):
    field = FieldDefinition(type=UniversalType.DATETIME, dtype=dtype)
    frame = pl.DataFrame({"x": [TEXT]})
    return ma.relation(frame).conform(TableSchema(fields={"x": field})).to_polars()


def test_nanosecond_field_keeps_nanoseconds():
    out = _conformed(TimestampDtype(9, False, None))
    assert out.schema["x"] == pl.Datetime("ns")
    assert out.select(pl.col("x").dt.epoch("ns"))["x"].to_list() == [1767225600123456789]


def test_default_field_truncates_to_microseconds():
    out = _conformed(None)
    assert out.schema["x"] == pl.Datetime("us")
    assert out.select(pl.col("x").dt.epoch("ns"))["x"].to_list() == [1767225600123456000]


@pytest.mark.parametrize("unit", ["s", "ms", "", None])
def test_invalid_time_unit_is_rejected(unit):
    from mountainash.exceptions import InvalidOptionValueError

    with pytest.raises(InvalidOptionValueError):
        ma.col("x").dt.parse_default(field_name="x", time_unit=unit)
