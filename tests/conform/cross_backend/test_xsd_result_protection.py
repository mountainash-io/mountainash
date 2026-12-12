"""Conform raises for invalid XSD lexicals on every route that parses them silently (backlog 408)."""
from __future__ import annotations

import polars as pl
import pytest

import mountainash as ma
from mountainash.core.backend_detection import native_identity
from mountainash.core.capabilities import CapabilityRegistry, ResidueSignal
from mountainash.core.types import BackendCapabilityError
from mountainash.expressions.core.expression_system.function_keys.enums import (
    FKEY_MOUNTAINASH_SCALAR_DATETIME as FK_DT,
)
from mountainash.typespec import FieldDefinition, TableSchema
from mountainash.typespec.universal_types import UniversalType as U

from fixtures.backend_registry import ALL_BACKENDS
from fixtures.xsd_protection_routes import ENGINE_RAISES, PROTECTED, REFUSED

CASES = [
    pytest.param(U.DURATION, ["P1D", "bogus", None], id="duration"),
    pytest.param(U.YEAR, ["2024", "bogus", None], id="year"),
    pytest.param(U.YEARMONTH, ["2024-01", "bogus", None], id="yearmonth"),
]


def _schema(kind):
    return TableSchema(fields_match="open", fields={"v": FieldDefinition(type=kind)})


def test_route_table_is_closed_over_all_backends():
    assert sorted(PROTECTED + ENGINE_RAISES + REFUSED) == sorted(ALL_BACKENDS)


@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_declaration_matches_route_table(backend_name, backend_factory):
    identity = native_identity(backend_factory.create({"v": ["P1D"]}, backend_name))
    for key in (FK_DT.PARSE_XSD_DURATION, FK_DT.PARSE_XSD_PARTIAL_DATE):
        facts = CapabilityRegistry.residue_candidates(identity.family, identity.dialect, operation_key=key)
        has_fact = any(f.residue_signal is ResidueSignal.NON_NULL_TO_NULL for f in facts)
        assert has_fact is (backend_name in PROTECTED)


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
@pytest.mark.parametrize("kind,values", CASES)
def test_conform_invalid_lexical_is_not_silent(backend_name, backend_factory, kind, values):
    frame = backend_factory.create({"v": values, "k": [1, 2, 3]}, backend_name)
    expected = pl.exceptions.PolarsError if backend_name in ENGINE_RAISES else BackendCapabilityError
    with pytest.raises(expected) as raised:
        ma.relation(frame).conform(_schema(kind)).to_dicts()
    assert "bogus" not in str(raised.value)  # a raw value never reaches the message


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", PROTECTED + ENGINE_RAISES)
@pytest.mark.parametrize("kind,values", CASES)
def test_conform_valid_and_null_lexicals_are_unchanged(backend_name, backend_factory, kind, values):
    valid = [values[0], values[0], None]
    frame = backend_factory.create({"v": valid, "k": [1, 2, 3]}, backend_name)
    rows = ma.relation(frame).conform(_schema(kind)).to_dicts()
    assert [r["v"] for r in rows] == valid
    assert list(rows[0]) == ["v", "k"]  # no marker column leaks


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
@pytest.mark.parametrize("kind,values", CASES)
def test_conform_discard_value_is_the_explicit_null_policy(backend_name, backend_factory, kind, values):
    frame = backend_factory.create({"v": values, "k": [1, 2, 3]}, backend_name)
    rows = ma.relation(frame).conform(_schema(kind), contract={"data_type": "discard_value"}).to_dicts()
    assert [r["v"] for r in rows] == [values[0], None, None]
