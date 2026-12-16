"""String-form ``FieldDefinition.type`` behaves exactly like the enum form (410 item 2)."""

from __future__ import annotations

import pytest

import mountainash as ma
from mountainash.core.types import BackendCapabilityError
from mountainash.typespec.spec import FieldDefinition, TableSchema
from mountainash.typespec.universal_types import UniversalType

from fixtures.backend_registry import ALL_BACKENDS
from fixtures.call_expectations import expect_call_failure

_CASES = {
    "year": [2020, 2021],
    "yearmonth": ["2020-01"],
    "geopoint": ["1.5,2.5"],
    "array": ["[1,2]"],
}


def _conform(df, type_):
    spec = TableSchema(fields={"v": FieldDefinition(type=type_)})
    return ma.relation(df).conform(spec).to_polars()["v"].to_list()


@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
@pytest.mark.parametrize("name", list(_CASES))
def test_string_form_matches_enum_form(backend_name, name, backend_factory):
    df = backend_factory.create({"v": _CASES[name]}, backend_name)
    # ibis-sqlite cannot compile these parsers in raise mode for either form.
    with expect_call_failure(
        when=backend_name == "ibis-sqlite" and name in ("year", "yearmonth", "geopoint"),
        errors=(BackendCapabilityError,),
        reason="ibis-sqlite cannot raise for invalid lexicals of this type (both forms)",
    ):
        expected = _conform(df, UniversalType(name))
        assert _conform(df, name) == expected
