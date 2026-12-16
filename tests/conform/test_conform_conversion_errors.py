"""Typed conform conversion errors and integer ``rounding`` declaration."""
from __future__ import annotations

import pytest

import mountainash as ma
from mountainash.conform import FractionalIntegerConversionError, IntegerOverflowConversionError, InvalidBooleanValueError
from mountainash.typespec import FieldDefinition, UniversalType
from mountainash.typespec.errors import InvalidDtypeDeclaration
from mountainash.typespec.frictionless import table_schema_from_frictionless, table_schema_to_frictionless


@pytest.mark.parametrize("mode", ["half_to_even", "half_away_from_zero", "to_zero"])
def test_rounding_allowed_on_integer_field(mode):
    assert FieldDefinition(type=UniversalType.INTEGER, rounding=mode).rounding == mode


def test_rounding_still_rejected_on_text_field():
    with pytest.raises(InvalidDtypeDeclaration):
        FieldDefinition(type=UniversalType.STRING, rounding="half_to_even")


def test_integer_rounding_rejects_unknown_mode():
    with pytest.raises(InvalidDtypeDeclaration):
        FieldDefinition(type=UniversalType.INTEGER, rounding="up")


def test_integer_dtype_rounding_allowed():
    field = FieldDefinition(type=UniversalType.INTEGER, dtype=ma.MountainashDtype.I32, rounding="to_zero")
    assert field.rounding == "to_zero"


def test_integer_rounding_round_trips_frictionless():
    descriptor = {"fields": [{"name": "n", "type": "integer", "x-mountainash": {"rounding": "half_away_from_zero"}}]}
    spec = table_schema_from_frictionless(descriptor)
    assert spec.fields["n"].rounding == "half_away_from_zero"
    assert table_schema_to_frictionless(spec) == descriptor


def test_error_messages_are_value_safe():
    assert "__invalid_boolean_token__" not in str(InvalidBooleanValueError("flag"))
    assert "'n'" in str(FractionalIntegerConversionError("n", "integer"))


def test_integer_overflow_error_names_field_and_target_not_values():
    message = str(IntegerOverflowConversionError("n", "i8"))
    assert "'n'" in message
    assert "i8" in message
    assert not any(ch.isdigit() for ch in message.replace("i8", ""))
