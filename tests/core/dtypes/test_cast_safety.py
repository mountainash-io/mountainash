# tests/core/dtypes/test_cast_safety.py
import pytest

from mountainash.core.dtypes import CastSafety, DecimalDtype, MountainashDtype as D, classify_cast, is_safe_cast
from mountainash.core.dtypes.casts import LOSSY_CASTS, SAFE_CASTS


class TestClassifyCast:
    def test_identity_is_safe(self):
        assert classify_cast(D.I64, D.I64) is CastSafety.SAFE

    def test_widening_is_safe(self):
        assert classify_cast(D.I32, D.I64) is CastSafety.SAFE

    def test_narrowing_is_unsafe(self):
        assert classify_cast(D.I64, D.I32) is CastSafety.UNSAFE

    def test_string_to_int_is_unsafe(self):
        assert classify_cast(D.STRING, D.I64) is CastSafety.UNSAFE

    def test_enum_values_are_strings(self):
        assert CastSafety.SAFE.value == "safe"
        assert CastSafety.UNSAFE.value == "unsafe"
        assert CastSafety.LOSSY.value == "lossy"
        assert CastSafety.NARROWING.value == "narrowing"

    def test_exhaustive_consistency_with_is_safe_cast(self):
        assert LOSSY_CASTS.isdisjoint(SAFE_CASTS)
        for a in D:
            for b in D:
                if (a, b) in LOSSY_CASTS:
                    expected = CastSafety.LOSSY
                elif is_safe_cast(a, b):
                    expected = CastSafety.SAFE
                else:
                    expected = CastSafety.UNSAFE
                assert classify_cast(a, b) is expected


@pytest.mark.parametrize("a,b", [(D.I64, D.FP64), (D.U64, D.FP64), (D.TIMESTAMP, D.DATE)])
def test_lossy_pairs(a, b):
    assert classify_cast(a, b) is CastSafety.LOSSY


def test_unchanged_pairs():
    assert classify_cast(D.I32, D.FP64) is CastSafety.SAFE
    assert classify_cast(D.DATE, D.TIMESTAMP) is CastSafety.SAFE
    assert classify_cast(D.I64, D.I32) is CastSafety.UNSAFE
    assert classify_cast(D.FP64, D.STRING) is CastSafety.SAFE       # rejected PR 353 flip stays rejected


@pytest.mark.parametrize("src,dst,expected", [
    (DecimalDtype(5, 2), DecimalDtype(4, 2), CastSafety.NARROWING),  # integer digits 3 -> 2
    (DecimalDtype(5, 3), DecimalDtype(5, 2), CastSafety.LOSSY),      # scale only
    (DecimalDtype(5, 2), DecimalDtype(4, 1), CastSafety.LOSSY),      # integer digits 3 -> 3, scale 2 -> 1
    (DecimalDtype(5, 2), DecimalDtype(3, 1), CastSafety.NARROWING),  # integer digits 3 -> 2 and scale 2 -> 1
    (DecimalDtype(5, 2), DecimalDtype(6, 3), CastSafety.SAFE),
    (DecimalDtype(5, 2), DecimalDtype(5, 2), CastSafety.SAFE),
    (DecimalDtype(5, 2), D.I64, CastSafety.UNSAFE),
    (D.I64, DecimalDtype(5, 2), CastSafety.UNSAFE),
])
def test_decimal_pairs(src, dst, expected):
    assert classify_cast(src, dst) is expected
