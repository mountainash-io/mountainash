"""Padded text is rejected for NUMBER / DATE; text -> DATE is validated guard-first (443, 444)."""
from __future__ import annotations


import pyarrow as pa
import pytest
from ibis.common.exceptions import OperationNotDefinedError

from fixtures.backend_registry import ALL_BACKENDS
from fixtures.call_expectations import expect_call_failure
from fixtures.conform_helpers import DISCARD_ROW, DISCARD_VALUE, conform_column, conformed
from mountainash.conform import InvalidTextConversionError
from mountainash.core.types import BackendCapabilityError
from mountainash.typespec import FieldDefinition, UniversalType

NUMBER = FieldDefinition(type=UniversalType.NUMBER)
DATE = FieldDefinition(type=UniversalType.DATE)

PADDED = [" 2.5", "2.5 ", "\t2.5\n", " "]
NUMBER_DISCARD_ROUTES = {"polars", "polars-lazy", "ibis-duckdb"}  # today's text -> NUMBER discard support
NO_DISCARD_REASON = "text -> NUMBER discard needs a null-on-failure cast: only Polars, Polars-lazy and DuckDB have one"


def _refusal(backend_name):
    return (OperationNotDefinedError,) if backend_name == "ibis-sqlite" else (BackendCapabilityError,)


def _dates(values):
    return [None if v is None else str(v) for v in values]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_padded_text_to_number_raises_typed(backend_name):
    for bad in PADDED:
        with pytest.raises(InvalidTextConversionError):
            conformed(backend_name, [bad], NUMBER, typed=pa.string())


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_unpadded_number_text_converts_and_keeps_nulls(backend_name):
    assert conformed(backend_name, [None, "2.5", "-1e3", "7"], NUMBER, typed=pa.string()) == [None, 2.5, -1000.0, 7.0]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_padded_number_discard(backend_name):
    supported = backend_name in NUMBER_DISCARD_ROUTES
    values = [" 2.5", "2.5 ", "2.5", None]
    with expect_call_failure(when=not supported, reason=NO_DISCARD_REASON, errors=_refusal(backend_name)):
        assert conformed(backend_name, values, NUMBER, contract=DISCARD_VALUE, typed=pa.string()) == [None, None, 2.5, None]
    with expect_call_failure(when=not supported, reason=NO_DISCARD_REASON, errors=_refusal(backend_name)):
        assert conformed(backend_name, values, NUMBER, contract=DISCARD_ROW, typed=pa.string()) == [2.5, None]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_invalid_date_text_raises_typed(backend_name):
    # padded, impossible (never rolled over), leap rule, and non-ISO spellings
    for bad in (" 2026-01-02", "2026-01-02 ", "2026-02-30", "2026-04-31", "2100-02-29", "2026-1-2", "2026/01/02",
                "2026-01-02T00:00:00"):
        with pytest.raises(InvalidTextConversionError):
            conformed(backend_name, [bad], DATE, typed=pa.string())


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_valid_dates_convert_and_keep_nulls(backend_name):
    values = [None, "2026-01-02", "2024-02-29", "2000-02-29", "0001-01-01"]
    assert _dates(conformed(backend_name, values, DATE, typed=pa.string())) == values


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_date_discard_is_guard_first(backend_name):
    values = ["2026-02-30", " 2026-01-02", "2026-01-02", None]
    assert _dates(conformed(backend_name, values, DATE, contract=DISCARD_VALUE, typed=pa.string())) == [
        None, None, "2026-01-02", None,
    ]
    assert _dates(conformed(backend_name, values, DATE, contract=DISCARD_ROW, typed=pa.string())) == ["2026-01-02", None]


@pytest.mark.parametrize("field", [NUMBER, DATE], ids=["number", "date"])
def test_text_guard_sql_has_no_regex_or_udf_on_sqlite(field):
    import ibis

    relation = conform_column("ibis-sqlite", ["2026-01-02"], field, typed=pa.string())
    sql = ibis.to_sql(relation.to_ibis(), dialect="sqlite").upper()
    for banned in ("REGEX", "_IBIS", "LPAD"):
        assert banned not in sql
