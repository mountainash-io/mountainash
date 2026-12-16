"""Post-implementation review regressions: declared exactness inside maps and dictionaries, wide NumPy floats,
unspellable offsets, and offender row/type for violations Arrow itself would report without a position."""
from __future__ import annotations

import datetime as dt
from decimal import Decimal

import numpy as np
import pyarrow as pa
import pytest

from mountainash.core.errors import PydataConstructionError
from mountainash.pydata.ingress.pydata_ingress import PydataIngress
from mountainash.typespec.spec import FieldDefinition, TableSchema


def declared(arrow_type) -> TableSchema:
    return TableSchema(fields={"v": FieldDefinition(backend_type=arrow_type)})


def convert(values: list, arrow_type=None):
    return PydataIngress.convert(
        [{"v": value} for value in values],
        source_table_schema=declared(arrow_type) if arrow_type is not None else None,
    )


def test_a_declared_dictionary_refuses_a_fractional_float_instead_of_truncating():
    with pytest.raises(PydataConstructionError) as caught:
        convert([1, 1.5], pa.dictionary(pa.int8(), pa.int64()))
    assert (caught.value.column, caught.value.python_type, caught.value.row) == ("v", float, 1)


def test_a_declared_map_refuses_a_fractional_float_value_and_a_bad_key():
    map_type = pa.map_(pa.string(), pa.int64())
    with pytest.raises(PydataConstructionError) as value:
        convert([{"k": 1}, {"k": 1.5}], map_type)
    assert (value.value.column.split("[")[0], value.value.python_type, value.value.row) == ("v", float, 1)
    with pytest.raises(PydataConstructionError) as key:
        convert([{1: 1}], map_type)
    assert (key.value.column.split("[")[0], key.value.python_type, key.value.row) == ("v", int, 0)


def test_declared_maps_and_dictionaries_accept_what_they_hold_exactly():
    table = convert([{"k": 2.0, "j": None}, None, {}], pa.map_(pa.string(), pa.int64()))
    assert table.column("v").type == pa.map_(pa.string(), pa.int64())
    assert table.column("v").to_pylist(maps_as_pydicts="strict") == [{"k": 2, "j": None}, None, {}]
    pairs = convert([[("k", 1)]], pa.map_(pa.string(), pa.int64()))
    assert pairs.column("v").to_pylist() == [[("k", 1)]]
    dictionary = convert([1, 2.0, None, 1], pa.dictionary(pa.int8(), pa.int64()))
    assert dictionary.column("v").to_pylist() == [1, 2, None, 1]


LONG = np.longdouble("1.0000000000000000001")


@pytest.mark.parametrize("arrow_type", [pa.float64(), pa.float32(), None], ids=["float64", "float32", "undeclared"])
def test_an_extended_precision_float_is_never_rounded_to_a_double(arrow_type):
    if np.dtype(np.longdouble).itemsize <= 8:
        pytest.skip("this platform's longdouble is a double")
    with pytest.raises(PydataConstructionError) as caught:
        convert([1.5, LONG], arrow_type)
    assert (caught.value.column, caught.value.python_type, caught.value.row) == ("v", np.longdouble, 1)


@pytest.mark.parametrize("arrow_type", [pa.float64(), None], ids=["float64", "undeclared"])
def test_an_extended_precision_float_that_a_double_holds_exactly_is_built(arrow_type):
    table = convert([np.longdouble("1.5"), None], arrow_type)
    assert table.column("v").type == pa.float64()
    assert table.column("v").to_pylist() == [1.5, None]


def test_an_offset_arrow_cannot_spell_is_a_typed_error_not_a_utc_instant():
    value = dt.datetime(2020, 1, 1, tzinfo=dt.timezone(dt.timedelta(microseconds=1)))
    with pytest.raises(PydataConstructionError) as caught:
        convert([None, value])
    assert (caught.value.column, caught.value.python_type, caught.value.row) == ("v", dt.datetime, 1)


OFFENDERS = [
    pytest.param([Decimal("1"), 1000], pa.decimal128(2, 0), int, 1, id="int-beyond-declared-decimal-precision"),
    pytest.param([Decimal("1"), -1000], pa.decimal128(3, 1), int, 1, id="int-beyond-declared-decimal-scale"),
    pytest.param([b"ab", b"abc"], pa.binary(2), bytes, 1, id="fixed-size-binary-length"),
    pytest.param([[1, 2], [1, 2, 3]], pa.list_(pa.int64(), 2), list, 1, id="fixed-size-list-length"),
    pytest.param([dt.datetime(2020, 1, 1), dt.datetime(3000, 1, 1)], pa.timestamp("ns"), dt.datetime, 1,
                 id="timestamp-ns-overflow"),
    pytest.param([dt.timedelta(0), dt.timedelta(days=200_000)], pa.duration("ns"), dt.timedelta, 1,
                 id="duration-ns-overflow"),
]


@pytest.mark.parametrize("values, arrow_type, python_type, row", OFFENDERS)
def test_a_declared_violation_names_the_offending_value_and_row(values, arrow_type, python_type, row):
    with pytest.raises(PydataConstructionError) as caught:
        convert(values, arrow_type)
    assert (caught.value.column, caught.value.python_type, caught.value.row) == ("v", python_type, row)


def test_declared_widths_that_hold_the_values_exactly_still_build():
    assert convert([b"ab", None], pa.binary(2)).column("v").to_pylist() == [b"ab", None]
    assert convert([[1, 2]], pa.list_(pa.int64(), 2)).column("v").to_pylist() == [[1, 2]]
    assert convert([dt.datetime(2262, 1, 1)], pa.timestamp("ns")).column("v").to_pylist()
    assert convert([Decimal("1"), 99], pa.decimal128(2, 0)).column("v").to_pylist() == [Decimal(1), Decimal(99)]


def test_integer_zero_fits_a_fractional_only_decimal():
    table = convert([0, None], pa.decimal128(2, 2))
    assert table.column("v").to_pylist() == [Decimal("0.00"), None]
    with pytest.raises(PydataConstructionError) as caught:
        convert([0, 1], pa.decimal128(2, 2))
    assert (caught.value.column, caught.value.python_type, caught.value.row) == ("v", int, 1)
