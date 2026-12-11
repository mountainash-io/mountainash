"""Backlog 350: ``time_unit`` of the default datetime parse is validated.

Nanosecond retention and microsecond truncation are asserted per route in
``tests/conform/cross_backend/test_conform_conversion_matrix.py``.
"""
from __future__ import annotations

import pytest

import mountainash as ma


@pytest.mark.parametrize("unit", ["s", "ms", "", None])
def test_invalid_time_unit_is_rejected(unit):
    from mountainash.exceptions import InvalidOptionValueError

    with pytest.raises(InvalidOptionValueError):
        ma.col("x").dt.parse_default(field_name="x", time_unit=unit)
