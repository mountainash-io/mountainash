"""``ValueRule`` closes its option vocabulary per validator (backlog 419).

A misspelt option key used to be accepted and ignored, silently changing a rule's
meaning. Declarations are construction-time and backend-independent, so these
tests carry no backend parameter; execution semantics are covered per backend in
``tests/validation/cross_backend``.
"""

from __future__ import annotations

import pytest

from mountainash.validation import ValueRule, ValueValidatorKey
from mountainash.validation.errors import CheckDeclarationError
from mountainash.validation.value import VALUE_RULE_REGISTRY

NESTED_DEFINITION = {"type": "object"}

# One valid option mapping per validator, and the full key vocabulary it accepts.
VALID_OPTIONS = {
    ValueValidatorKey.TYPE_FORMAT: {"type": "string", "format": "default"},
    ValueValidatorKey.LENGTH: {"min_length": 1, "max_length": 3},
    ValueValidatorKey.RANGE: {
        "minimum": 0,
        "maximum": 9,
        "exclusive_minimum": -1,
        "exclusive_maximum": 10,
    },
    ValueValidatorKey.STRING_FORMAT: {"format": "email"},
    ValueValidatorKey.XSD_PATTERN: {"pattern": "^a"},
    ValueValidatorKey.MEMBERSHIP: {"allowed": ["a"]},
    ValueValidatorKey.UNIQUE: {"path": ["member", None]},
    ValueValidatorKey.NESTED: {"definition": NESTED_DEFINITION, "severity": "blocking"},
    ValueValidatorKey.JSON_SCHEMA: {"schema": {"type": "object"}},
    ValueValidatorKey.GEOJSON: {"format": "default"},
    ValueValidatorKey.GEOJSON_WINDING: {},
    ValueValidatorKey.TOPOJSON: {},
}


def _rule(validator: ValueValidatorKey, options: dict) -> ValueRule:
    return ValueRule(id="x", fields=["s"], validator=validator, options=options)


def test_every_validator_declares_an_option_vocabulary() -> None:
    """Closed-discovery guard: a new validator must declare its accepted keys here."""
    assert set(VALID_OPTIONS) == set(ValueValidatorKey)
    assert set(VALUE_RULE_REGISTRY) == set(ValueValidatorKey)


@pytest.mark.parametrize("validator", list(ValueValidatorKey), ids=lambda key: key.name)
def test_every_accepted_key_is_accepted(validator: ValueValidatorKey) -> None:
    rule = _rule(validator, VALID_OPTIONS[validator])

    assert set(rule.options) == set(VALID_OPTIONS[validator])


@pytest.mark.parametrize("validator", list(ValueValidatorKey), ids=lambda key: key.name)
def test_unknown_option_key_is_rejected_naming_key_and_accepted_keys(
    validator: ValueValidatorKey,
) -> None:
    options = {**VALID_OPTIONS[validator], "bogus": 1}

    with pytest.raises(CheckDeclarationError) as raised:
        _rule(validator, options)

    message = str(raised.value)
    assert "'bogus'" in message
    for accepted in VALID_OPTIONS[validator]:
        assert accepted in message
    if not VALID_OPTIONS[validator]:
        assert "accepts no options" in message


@pytest.mark.parametrize("validator", list(ValueValidatorKey), ids=lambda key: key.name)
def test_unknown_option_key_is_rejected_when_it_is_the_only_option(
    validator: ValueValidatorKey,
) -> None:
    with pytest.raises(CheckDeclarationError, match="'bogus'"):
        _rule(validator, {"bogus": 1})


def test_misspelt_required_key_is_reported_as_unknown_key() -> None:
    with pytest.raises(CheckDeclarationError, match="'alowed'.*'allowed'"):
        _rule(ValueValidatorKey.MEMBERSHIP, {"alowed": ["a"]})


def test_misspelt_bound_is_not_silently_ignored() -> None:
    with pytest.raises(CheckDeclarationError, match="'min_lenght'"):
        _rule(ValueValidatorKey.LENGTH, {"max_length": 3, "min_lenght": 1})


def test_all_unknown_keys_are_named() -> None:
    with pytest.raises(CheckDeclarationError) as raised:
        _rule(ValueValidatorKey.MEMBERSHIP, {"allowed": ["a"], "bogus": 1, "other": 2})

    assert "'bogus'" in str(raised.value)
    assert "'other'" in str(raised.value)
