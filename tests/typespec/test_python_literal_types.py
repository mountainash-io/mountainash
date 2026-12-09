"""``typing.Literal`` annotations keep their scalar type (backlog 339).

A ``Literal`` of values of one exact type normalizes to that type's canonical dtype
(``bool`` is not ``int``). Mixed value types, ``Enum`` members and ``None`` have no single
scalar type and raise ``UnknownDtypeError`` rather than picking one. Extraction keeps its
existing fallback for an unrecognized hint. The allowed values are not retained as a
constraint. These are Python type-hint normalization tests with no backend dimension.
"""
from __future__ import annotations

import enum
import logging
from dataclasses import dataclass
from typing import Literal, Optional

import pydantic
import pytest

from mountainash.core.dtypes import MountainashDtype as D
from mountainash.core.dtypes import TypeTarget, registry
from mountainash.core.dtypes.errors import UnknownDtypeError
from mountainash.typespec import UniversalType
from mountainash.typespec.extraction import extract_from_dataclass, extract_from_pydantic

Publicness = Literal["public", "internal", "unresolved"]


class Color(enum.Enum):
    RED = "red"


@pytest.mark.parametrize(
    ("hint", "expected"),
    [
        (Literal["a"], D.STRING),
        (Literal["public", "internal", "unresolved"], D.STRING),
        (Literal[1, 2, 3], D.I64),
        (Literal[-1], D.I64),
        (Literal[True], D.BOOL),
        (Literal[True, False], D.BOOL),
        (Publicness, D.STRING),
        (Literal[Literal["a", "b"], "c"], D.STRING),
    ],
    ids=str,
)
def test_homogeneous_literal_normalizes_to_its_scalar_type(hint, expected) -> None:
    assert registry.from_native(hint, target=TypeTarget.PYTHON) == expected


def test_plain_str_is_unchanged() -> None:
    assert registry.from_native(str, target=TypeTarget.PYTHON) == D.STRING


def test_literal_composes_inside_a_list_hint() -> None:
    from mountainash.core.dtypes.canonical import ListDtype

    assert registry.from_native(list[Literal["a", "b"]], target=TypeTarget.PYTHON) == ListDtype(
        element=D.STRING
    )


@pytest.mark.parametrize(
    "hint",
    [
        Literal["a", 1],
        Literal[1, True],
        Literal[b"x"],
        Literal[b"x", b"y"],
        Literal[None],
        Literal["a", None],
        Literal[Color.RED],
        Literal[Color.RED, "red"],
    ],
    ids=str,
)
def test_mixed_enum_and_none_literals_are_not_a_scalar_type(hint) -> None:
    with pytest.raises(UnknownDtypeError):
        registry.from_native(hint, target=TypeTarget.PYTHON)


@dataclass
class Constrained:
    publicness: Publicness


@dataclass
class Plain:
    publicness: str


@dataclass
class Variants:
    s: Literal["a", "b"]
    i: Literal[1, 2]
    b: Literal[True]
    maybe: Optional[Literal["a", "b"]]
    many: list[Literal["a", "b"]]
    alias: Publicness | None


def test_dataclass_extraction_keeps_the_string_type_of_a_literal() -> None:
    assert extract_from_dataclass(Constrained).get_field("publicness").type is UniversalType.STRING
    assert extract_from_dataclass(Plain).get_field("publicness").type is UniversalType.STRING


def test_dataclass_extraction_of_every_supported_literal_form(caplog) -> None:
    with caplog.at_level(logging.WARNING):
        schema = extract_from_dataclass(Variants)

    assert schema.get_field("s").type is UniversalType.STRING
    assert schema.get_field("i").type is UniversalType.INTEGER
    assert schema.get_field("b").type is UniversalType.BOOLEAN
    assert schema.get_field("maybe").type is UniversalType.STRING
    assert schema.get_field("many").type is UniversalType.ARRAY
    assert schema.get_field("alias").type is UniversalType.STRING
    assert "normalize" not in caplog.text


@dataclass
class Mixed:
    value: Literal["a", 1]


def test_mixed_literal_follows_the_documented_extraction_fallback(caplog) -> None:
    with caplog.at_level(logging.WARNING):
        schema = extract_from_dataclass(Mixed)

    assert schema.get_field("value").type is UniversalType.ANY
    assert "Could not normalize type" in caplog.text


def test_literal_values_are_not_retained_as_a_constraint() -> None:
    field = extract_from_dataclass(Constrained).get_field("publicness")

    assert field.constraints is None or field.constraints.enum is None


class ConstrainedModel(pydantic.BaseModel):
    publicness: Publicness
    maybe: Optional[Literal[1, 2]] = None


def test_pydantic_extraction_keeps_the_scalar_type_of_a_literal() -> None:
    schema = extract_from_pydantic(ConstrainedModel)

    assert schema.get_field("publicness").type is UniversalType.STRING
    assert schema.get_field("maybe").type is UniversalType.INTEGER


@dataclass
class BytesLiteral:
    value: Literal[b"a", b"b"]


class BytesLiteralModel(pydantic.BaseModel):
    value: Literal[b"a", b"b"]


@dataclass
class ScalarLiterals:
    s: Literal["a", "b"]
    i: Literal[1, 2]
    flag: Literal[True]


class ScalarLiteralsModel(pydantic.BaseModel):
    s: Literal["a", "b"]
    i: Literal[1, 2]
    flag: Literal[True]


def test_bytes_literal_sources_collect_as_bytes() -> None:
    """bytes stays outside the Literal whitelist: extraction lowers BINARY to a string column
    (a plain ``bytes`` field already fails ingress), so the hint keeps its unconstrained type."""
    import mountainash as ma

    assert ma.relation([BytesLiteral(b"a")]).to_dicts() == [{"value": b"a"}]
    assert ma.relation([BytesLiteralModel(value=b"a")]).to_dicts() == [{"value": b"a"}]


def test_scalar_literal_sources_collect_with_their_declared_types() -> None:
    import mountainash as ma

    expected = [{"s": "a", "i": 1, "flag": True}]

    assert ma.relation([ScalarLiterals("a", 1, True)]).to_dicts() == expected
    assert ma.relation([ScalarLiteralsModel(s="a", i=1, flag=True)]).to_dicts() == expected
