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


def test_json_dtype_leaf_refuses_non_finite_numbers() -> None:
    field = FieldDefinition(type=UniversalType.ANY, dtype=MountainashDtype.JSON)

    with pytest.raises(ValueError):
        _convert_declared_value({"x": float("nan")}, field)
