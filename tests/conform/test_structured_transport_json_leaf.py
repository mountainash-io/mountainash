"""A decoded container reaching a JSON-dtype leaf becomes compact JSON text (backlog 404)."""
from __future__ import annotations

import pytest

from mountainash.conform.structured_transport import _convert_declared_value
from mountainash.core.dtypes import MountainashDtype
from mountainash.typespec.spec import FieldDefinition
from mountainash.typespec.universal_types import UniversalType


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ({"type": "Point", "coordinates": [1, 2]}, '{"type":"Point","coordinates":[1,2]}'),
        ([1, {"a": None}], '[1,{"a":null}]'),
    ],
)
def test_json_dtype_leaf_serializes_decoded_containers(value, expected) -> None:
    field = FieldDefinition(type=UniversalType.ANY, dtype=MountainashDtype.JSON)

    assert _convert_declared_value(value, field) == expected


@pytest.mark.parametrize(
    ("field", "text"),
    [
        (
            FieldDefinition(
                type=UniversalType.OBJECT,
                fields={"shape": FieldDefinition(type=UniversalType.GEOJSON)},
            ),
            '{"shape":{"type":"Point","coordinates":[NaN,0]}}',
        ),
        (
            FieldDefinition(
                type=UniversalType.ARRAY, element=FieldDefinition(type=UniversalType.GEOJSON)
            ),
            '[{"type":"Point","coordinates":[NaN,0]}]',
        ),
    ],
    ids=["object-member", "array-element"],
)
def test_embedded_non_finite_number_fails_row_level_like_top_level(field, text) -> None:
    """Non-finite numbers are rejected by the structured decode (an invalid structured value,
    not a conform error), exactly as for top-level GEOJSON text: the checks fail row-level."""
    import polars as pl

    from mountainash.datacontracts import compile_datacontract
    from mountainash.typespec.spec import TableSchema
    from mountainash.validation import ValidationRunner

    plan = compile_datacontract(TableSchema(fields_match="open", fields={"payload": field}))
    result = ValidationRunner().validate_relation(pl.DataFrame({"payload": [text]}), plan=plan)

    summaries = {r["check_id"]: r for r in result.check_summaries.to_dicts()}
    assert summaries["payload_type_format"]["status"] == "failed"
    assert all(row["error"] is None for row in summaries.values())
    assert result.failure_cases.height == 1


def test_structured_integer_leaf_with_rounding_is_still_refused() -> None:
    """Integer ``rounding`` is a conform conversion instruction the direct Arrow cast cannot honour."""
    from mountainash.core.types import BackendCapabilityError

    field = FieldDefinition(type=UniversalType.INTEGER, rounding="half_to_even")
    with pytest.raises(BackendCapabilityError):
        _convert_declared_value(2.5, field)
