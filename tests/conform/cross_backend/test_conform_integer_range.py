"""Float / narrow-width / int -> int overflow is a typed error under coerce, null / dropped under discard (443)."""
from __future__ import annotations

import pyarrow as pa
import pytest

from fixtures.backend_registry import ALL_BACKENDS
from fixtures.conform_helpers import DISCARD_ROW, DISCARD_VALUE, INF, conformed
from mountainash.conform import FractionalIntegerConversionError, IntegerOverflowConversionError
from mountainash.core.dtypes import MountainashDtype
from mountainash.typespec import FieldDefinition, UniversalType

INTEGER = FieldDefinition(type=UniversalType.INTEGER)
I8 = FieldDefinition(type=UniversalType.INTEGER, dtype=MountainashDtype.I8)
I32 = FieldDefinition(type=UniversalType.INTEGER, dtype=MountainashDtype.I32)
U8 = FieldDefinition(type=UniversalType.INTEGER, dtype=MountainashDtype.U8)


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
@pytest.mark.parametrize("typed", [pa.float64(), None], ids=["arrow-backed", "numpy-backed"])
@pytest.mark.parametrize("bad", [1e20, -1e20, 9.3e18, 2.0**63, INF, -INF])
def test_float_outside_int64_raises_typed(backend_name, typed, bad):
    # ``typed=None`` builds the source from a plain Python list: numpy-backed pandas / Narwhals-pandas, the routes
    # that saturated 1e20 to int64 max before this change. Replaces the deleted
    # ``test_overflow_under_coerce_keeps_engine_behaviour``; MUST stay parametrised over both representations.
    with pytest.raises(IntegerOverflowConversionError):
        conformed(backend_name, [bad, 2.0], INTEGER, typed=typed)


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
@pytest.mark.parametrize("field,values", [(I32, [3e9]), (I32, [-2147483649.0]), (I8, [300.0]), (U8, [-1.0])])
def test_float_outside_declared_width_raises_typed(backend_name, field, values):
    with pytest.raises(IntegerOverflowConversionError):
        conformed(backend_name, values, field, typed=pa.float64())


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_float_boundaries_inside_width_convert(backend_name):
    assert conformed(backend_name, [127.0, -128.0], I8, typed=pa.float64()) == [127, -128]
    assert conformed(backend_name, [2147483647.0, -2147483648.0], I32, typed=pa.float64()) == [2147483647, -2147483648]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
@pytest.mark.parametrize(
    "field,values", [(I8, [127, 128]), (I8, [-128, -129]), (I32, [3000000000]), (U8, [255, -1]), (U8, [256])],
)
def test_integer_narrowing_outside_range_raises_typed(backend_name, field, values):
    with pytest.raises(IntegerOverflowConversionError):
        conformed(backend_name, values, field, typed=pa.int64())


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_integer_widening_and_in_range_narrowing_are_untouched(backend_name):
    assert conformed(backend_name, [1, -3], INTEGER, typed=pa.int32()) == [1, -3]
    assert conformed(backend_name, [127, -128], I8, typed=pa.int64()) == [127, -128]
    assert conformed(backend_name, [0, 255], U8, typed=pa.int64()) == [0, 255]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_overflow_under_discard_value_is_null_and_discard_row_drops(backend_name):
    assert conformed(backend_name, [1e20, 2.0, 300.0], I8, contract=DISCARD_VALUE, typed=pa.float64()) == [None, 2, None]
    assert conformed(backend_name, [1e20, 2.0, 300.0], I8, contract=DISCARD_ROW, typed=pa.float64()) == [2]
    # typed int64 input is Arrow-backed on every route, so item 445 does not apply (probed: no route shows it)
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
def test_overflow_with_error_policy_and_fraction_is_typed(backend_name):
    strict = FieldDefinition(type=UniversalType.INTEGER, dtype=MountainashDtype.I8, rounding="error")
    with pytest.raises((FractionalIntegerConversionError, IntegerOverflowConversionError)):
        conformed(backend_name, [300.5], strict, typed=pa.float64())


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_null_floats_stay_null(backend_name):
    # typed float64 input is Arrow-backed on every route, so item 445 does not apply here
    assert conformed(backend_name, [None, 2.0], INTEGER, typed=pa.float64()) == [None, 2]
