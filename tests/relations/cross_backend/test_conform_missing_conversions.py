"""Decision 13: conversions `conform` lacks on a backend keep raising the existing typed capability error.

Nothing here implements a conversion. These tests pin today's behaviour so a request can never take a
silent wrong path while backlog 432 (conform conversion gaps) is open. Known divergences that are NOT
errors are recorded in the last test, not asserted away.
"""
from __future__ import annotations

import pytest

import mountainash as ma
from fixtures.backend_registry import ALL_BACKENDS
from mountainash.core.types import BackendCapabilityError
from mountainash.typespec.spec import FieldDefinition, TableSchema
from mountainash.typespec.universal_types import UniversalType

DATETIME_REFUSED = {name for name in ALL_BACKENDS if not name.startswith("polars")}
BOOLEAN_REFUSED = {"ibis-sqlite"}


def conform(backend_factory, backend_name, column, field):
    df = backend_factory.create({"x": [column]}, backend_name)
    schema = TableSchema(fields={"x": field}, fields_match="open")
    return ma.relation(df).conform(schema).to_polars()


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_text_to_datetime_is_a_capability_error_where_conform_lacks_it(backend_name, backend_factory):
    field = FieldDefinition(type=UniversalType.DATETIME)
    if backend_name in DATETIME_REFUSED:
        with pytest.raises(BackendCapabilityError):
            conform(backend_factory, backend_name, "2020-01-01T00:00:00", field)
    else:
        assert conform(backend_factory, backend_name, "2020-01-01T00:00:00", field)["x"].dtype.is_temporal()


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_text_to_boolean_is_a_capability_error_on_sqlite_only(backend_name, backend_factory):
    field = FieldDefinition(type=UniversalType.BOOLEAN)
    if backend_name in BOOLEAN_REFUSED:
        with pytest.raises(BackendCapabilityError):
            conform(backend_factory, backend_name, "true", field)
    else:
        assert conform(backend_factory, backend_name, "true", field)["x"].to_list() == [True]


def test_integer_rounding_is_rejected_at_declaration_so_no_request_can_take_a_backend_default():
    from mountainash.typespec.errors import InvalidDtypeDeclaration

    with pytest.raises(InvalidDtypeDeclaration):
        FieldDefinition(type=UniversalType.INTEGER, rounding="half_even")
    # Known divergences recorded for backlog 432, deliberately not asserted here: float 1.5 -> integer is 1 on
    # Polars/SQLite/Narwhals but 2 on DuckDB, and UTF-8 bytes -> text on DuckDB returns escaped text.
