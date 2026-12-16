"""Float / narrow-width / int -> int overflow is a typed error under coerce, null / dropped under discard (443)."""
from __future__ import annotations

import pyarrow as pa
import pytest
from ibis.common.exceptions import IbisTypeError

from fixtures.backend_registry import ALL_BACKENDS
from fixtures.call_expectations import expect_call_failure
from fixtures.conform_helpers import DISCARD_ROW, DISCARD_VALUE, INF, conformed
from mountainash.conform import IntegerOverflowConversionError
from mountainash.core.dtypes import MountainashDtype
from mountainash.typespec import FieldDefinition, UniversalType

INTEGER = FieldDefinition(type=UniversalType.INTEGER)

I8 = FieldDefinition(type=UniversalType.INTEGER, dtype=MountainashDtype.I8)
I16 = FieldDefinition(type=UniversalType.INTEGER, dtype=MountainashDtype.I16)
I32 = FieldDefinition(type=UniversalType.INTEGER, dtype=MountainashDtype.I32)
U8 = FieldDefinition(type=UniversalType.INTEGER, dtype=MountainashDtype.U8)


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
@pytest.mark.parametrize("typed,bad", [(pa.float64(), 2.0**63), (pa.float64(), -INF), (None, 1e20)], ids=["2**63", "-inf", "1e20-numpy"])
def test_float_outside_int64_raises_typed(backend_name, typed, bad):
    # ``typed=None`` builds from a plain Python list: numpy-backed pandas, the routes that saturated 1e20 before.
    with pytest.raises(IntegerOverflowConversionError):
        conformed(backend_name, [bad, 2.0], INTEGER, typed=typed)


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_declared_widths_for_float_and_integer_sources(backend_name):
    assert conformed(backend_name, [32767.0, -32768.0], I16, typed=pa.float64()) == [32767, -32768]
    assert conformed(backend_name, [127, -128], I8, typed=pa.int64()) == [127, -128]
    assert conformed(backend_name, [0, 255], U8, typed=pa.int64()) == [0, 255]
    assert conformed(backend_name, [1, -3], INTEGER, typed=pa.int32()) == [1, -3]
    for field, values, typed in (
        (I8, [300.0], pa.float64()), (U8, [-1.0], pa.float64()), (I16, [32768.0], pa.float64()),
        (I32, [3000000000], pa.int64()), (U8, [256], pa.int64()), (I8, [-129], pa.int64()),
    ):
        with pytest.raises(IntegerOverflowConversionError):
            conformed(backend_name, values, field, typed=typed)


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_overflow_under_discard_value_is_null_and_discard_row_drops(backend_name):
    assert conformed(backend_name, [1e20, 2.0, 300.0], I8, contract=DISCARD_VALUE, typed=pa.float64()) == [None, 2, None]
    assert conformed(backend_name, [1e20, 2.0, 300.0], I8, contract=DISCARD_ROW, typed=pa.float64()) == [2]
    assert conformed(backend_name, [3000000000, 5], I32, contract=DISCARD_VALUE, typed=pa.int64()) == [None, 5]
    assert conformed(backend_name, [3000000000, 5], I32, contract=DISCARD_ROW, typed=pa.int64()) == [5]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_rounding_happens_before_the_range_test(backend_name):
    rounded = FieldDefinition(type=UniversalType.INTEGER, dtype=MountainashDtype.I8, rounding="half_to_even")
    assert conformed(backend_name, [127.4], rounded, typed=pa.float64()) == [127]
    with pytest.raises(IntegerOverflowConversionError):
        conformed(backend_name, [127.5], rounded, typed=pa.float64())  # 127.5 -> 128 under half_to_even


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_unsigned_source_above_the_signed_range(backend_name):
    big = [2**63, 5]
    with expect_call_failure(
        reason="ibis-sqlite cannot read an unsigned 64-bit source column (backlog 457)",
        errors=(IbisTypeError,), when=backend_name == "ibis-sqlite",
    ):
        assert conformed(backend_name, [2**63 - 1, 5], INTEGER, typed=pa.uint64()) == [2**63 - 1, 5]
        assert conformed(backend_name, big, INTEGER, contract=DISCARD_VALUE, typed=pa.uint64()) == [None, 5]
        assert conformed(backend_name, big, INTEGER, contract=DISCARD_ROW, typed=pa.uint64()) == [5]
        with pytest.raises(IntegerOverflowConversionError):
            conformed(backend_name, big, INTEGER, typed=pa.uint64())
