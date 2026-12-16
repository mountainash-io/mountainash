"""Conform's Decimal rescale rounds through an internal, gate-free ``DECIMAL_RESCALE_ROUND`` (item 441).

The public Decimal ``round`` is refused on the Arrow routes. Conform's rescale is carry-safe by construction
(one integer digit of headroom, or a guarded near-maximum branch), so it keeps working through its own key,
which keeps the Narwhals rounding-mode refusals.
"""
from __future__ import annotations

import sqlite3
from decimal import ROUND_DOWN, ROUND_HALF_EVEN, ROUND_HALF_UP, Decimal as D

import pyarrow as pa
import pytest

import mountainash as ma
from mountainash.core.types import BackendCapabilityError
from mountainash.typespec import FieldDefinition, TableSchema, UniversalType
from fixtures.backend_registry import ALL_BACKENDS, REGISTRY

_Q = {"half_to_even": ROUND_HALF_EVEN, "to_zero": ROUND_DOWN, "half_away_from_zero": ROUND_HALF_UP}
NARWHALS_REFUSING = {"pandas", "narwhals-pandas", "narwhals-polars", "narwhals-lazy", "narwhals-pyarrow"}
MODE_REFUSED = ("to_zero", "half_away_from_zero")


def _spec(precision: int, scale: int, rounding: str) -> TableSchema:
    return TableSchema(
        fields={"x": FieldDefinition(type=UniversalType.NUMBER, dtype=ma.DecimalDtype(precision, scale))},
        rounding=rounding,
    )


def _frame(route: str, precision: int, scale: int, values):
    table = pa.table({"x": pa.array(values, pa.decimal128(precision, scale))})
    return REGISTRY[route].build_typed(table, "t")


def _oracle(values, scale: int, mode: str):
    quantum = D(1).scaleb(-scale)
    return [None if v is None else v.quantize(quantum, rounding=_Q[mode]) for v in values]


def _conform(route: str, source: tuple[int, int], target: tuple[int, int], mode: str, values):
    frame = _frame(route, *source, values)
    return ma.relation(frame).conform(_spec(*target, mode)).to_polars()["x"].to_list()


WIDENED = [D("12.345"), D("9.995"), D("-0.005"), None]


@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
@pytest.mark.parametrize("mode", list(_Q))
def test_widened_rescale_matches_the_oracle(backend_name, mode):
    """Decimal(7,3) -> Decimal(6,2), including the carry cell 9.995 -> 10.00 (the widened digit)."""
    if backend_name == "ibis-sqlite":
        with pytest.raises(sqlite3.ProgrammingError):
            _frame(backend_name, 7, 3, WIDENED)
        return
    if backend_name in NARWHALS_REFUSING and mode in MODE_REFUSED:
        with pytest.raises(BackendCapabilityError, match="narwhals#3698"):
            _conform(backend_name, (7, 3), (6, 2), mode, WIDENED)
        return
    actual = _conform(backend_name, (7, 3), (6, 2), mode, WIDENED)
    # Narwhals-PyArrow rounds ties away from zero with no mode (NW-MATH-11, declared): 12.345 -> 12.35.
    effective = "half_away_from_zero" if backend_name == "narwhals-pyarrow" and mode == "half_to_even" else mode
    assert actual == _oracle(WIDENED, 2, effective)
    if mode != "to_zero":
        assert D("10.00") in actual


GUARDED = [D("9" * 36 + ".99"), D("1.25"), None]


@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_guarded_near_maximum_branch(backend_name):
    """Decimal(38,2) -> Decimal(38,1): the near-maximum value carries into a 37th integer digit."""
    if backend_name == "ibis-sqlite":
        with pytest.raises(sqlite3.ProgrammingError):
            _frame(backend_name, 38, 2, GUARDED)
        return
    actual = _conform(backend_name, (38, 2), (38, 1), "half_to_even", GUARDED)
    assert actual[0] == D("1" + "0" * 36 + ".0")
    # 1.25 is a tie: even on every route but Narwhals-PyArrow (declared NW-MATH-11).
    assert actual[1] == (D("1.3") if backend_name == "narwhals-pyarrow" else D("1.2"))
    assert actual[2] is None
