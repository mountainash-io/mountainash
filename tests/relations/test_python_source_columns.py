"""Build-time columns of every Python-data source equal the collected columns (backlog 425).

``relation(python_data).columns`` is answered before the plan runs. Pydantic and named-tuple
sources reported ``[]`` there while collecting fine, so anything that read ``.columns``
(schema inference, ``conform``, user code) saw no fields. The sources are Python values read
by one Polars-located plan, so the matrix here is the ingress handler, not the backend.
"""
from __future__ import annotations

import dataclasses
import typing
from collections import namedtuple
from typing import Optional

import pandas as pd
import polars as pl
import pydantic
import pytest

import mountainash as ma
from mountainash.pydata.constants import CONST_PYTHON_DATAFORMAT as Format
from mountainash.pydata.ingress.pydata_ingress_factory import PydataIngressFactory


@dataclasses.dataclass
class DC:
    a: int
    b: str


class PM(pydantic.BaseModel):
    a: int
    b: str


class PMOptional(pydantic.BaseModel):
    a: int
    b: Optional[str] = None


class PMNested(pydantic.BaseModel):
    a: int
    inner: PM
    tags: list[str]


class PMExcluded(pydantic.BaseModel):
    a: int
    secret: str = pydantic.Field(default="s", exclude=True)
    b: str = "b"


class PMComputed(pydantic.BaseModel):
    a: int

    @pydantic.computed_field  # type: ignore[prop-decorator]
    @property
    def doubled(self) -> int:
        return self.a * 2


class PMExtra(pydantic.BaseModel):
    model_config = pydantic.ConfigDict(extra="allow")

    a: int


class PMSerializationAlias(pydantic.BaseModel):
    model_config = pydantic.ConfigDict(serialize_by_alias=True)

    a: int = pydantic.Field(serialization_alias="wire")
    b: int = pydantic.Field(alias="bee", serialization_alias="bee_out")

    @pydantic.model_validator(mode="before")
    @classmethod
    def _accept_names(cls, data):
        return {("bee" if key == "b" else key): value for key, value in data.items()}


class PMAliasConfig(pydantic.BaseModel):
    model_config = pydantic.ConfigDict(serialize_by_alias=True, populate_by_name=True)

    b: int = pydantic.Field(alias="bee")
    c: int = pydantic.Field(validation_alias="cc", default=3)


class PMExtraComputed(pydantic.BaseModel):
    model_config = pydantic.ConfigDict(extra="allow")

    a: int

    @pydantic.computed_field  # type: ignore[prop-decorator]
    @property
    def doubled(self) -> int:
        return self.a * 2


class PMCombined(pydantic.BaseModel):
    model_config = pydantic.ConfigDict(extra="allow", serialize_by_alias=True)

    a: int = pydantic.Field(serialization_alias="wire")
    b: int = pydantic.Field(exclude=True)

    @pydantic.computed_field(alias="dbl")  # type: ignore[prop-decorator]
    @property
    def doubled(self) -> int:
        return self.a * 2


class PMCustomSerializer(pydantic.BaseModel):
    a: int

    @pydantic.model_serializer
    def _serialize(self):
        return {"renamed": self.a}


PlainNT = namedtuple("PlainNT", ["a", "b"])


class TypedNT(typing.NamedTuple):
    a: int
    b: str


def _extra_model() -> PMExtra:
    return PMExtra(a=1, late="x")


# One case per ingress handler (``CONST_PYTHON_DATAFORMAT``), plus the model shapes each
# handler reads. The format is asserted so a case cannot silently exercise another handler.
CASES = {
    "dataclass list": (Format.DATACLASS, lambda: [DC(1, "x")]),
    "dataclass single": (Format.DATACLASS, lambda: DC(1, "x")),
    "pydantic list": (Format.PYDANTIC, lambda: [PM(a=1, b="x")]),
    "pydantic single": (Format.PYDANTIC, lambda: PM(a=1, b="x")),
    "pydantic optional field": (Format.PYDANTIC, lambda: [PMOptional(a=1)]),
    "pydantic nested model": (Format.PYDANTIC, lambda: [PMNested(a=1, inner=PM(a=2, b="y"), tags=["t"])]),
    "pydantic excluded field": (Format.PYDANTIC, lambda: [PMExcluded(a=1)]),
    "pydantic computed field": (Format.PYDANTIC, lambda: [PMComputed(a=1)]),
    "pydantic extra fields": (Format.PYDANTIC, lambda: [_extra_model()]),
    "pydantic serialization alias": (Format.PYDANTIC, lambda: [PMSerializationAlias(a=1, b=2)]),
    "pydantic alias in model_dump": (Format.PYDANTIC, lambda: [PMAliasConfig(bee=2, c=3)]),
    "pydantic extras and computed order": (Format.PYDANTIC, lambda: [PMExtraComputed(a=1, late="x")]),
    "pydantic combined": (Format.PYDANTIC, lambda: [PMCombined(a=1, b=2, late="x")]),
    "pydict": (Format.PYDICT, lambda: {"a": [1], "b": ["x"]}),
    "pylist": (Format.PYLIST, lambda: [{"a": 1, "b": "x"}]),
    "namedtuple list": (Format.NAMEDTUPLE, lambda: [PlainNT(1, "x")]),
    "typed namedtuple list": (Format.NAMEDTUPLE, lambda: [TypedNT(1, "x")]),
    "tuple list": (Format.TUPLE, lambda: [(1, "x")]),
    "indexed dicts": (Format.INDEXED_DATA, lambda: {"k": [{"a": 1, "b": "x"}]}),
    "indexed tuples": (Format.INDEXED_DATA, lambda: {"k": [(1, "x")]}),
    "series dict polars": (Format.SERIES_DICT, lambda: {"a": pl.Series([1]), "b": pl.Series(["x"])}),
    "series dict pandas": (Format.SERIES_DICT, lambda: {"a": pd.Series([1]), "b": pd.Series(["x"])}),
    "collection": (Format.COLLECTION, lambda: [1, 2]),
    "default scalar dict": (Format.UNKNOWN, lambda: {"a": 1, "b": "x"}),
}

# Not covered here: single tuples, sets and arrays never reach ``ma.relation`` as Python-data
# sources (they take the opaque-object path, backlog 418).


def test_every_ingress_handler_has_a_case() -> None:
    """Closed-discovery guard: a new handler format must add a case here."""
    assert {fmt for fmt, _ in CASES.values()} == set(Format)


@pytest.mark.parametrize("case", CASES)
def test_case_exercises_the_declared_handler(case: str) -> None:
    fmt, make = CASES[case]

    assert PydataIngressFactory._get_strategy_key(make()) is fmt


@pytest.mark.parametrize("case", CASES)
def test_build_time_columns_and_schema_names_equal_collected_columns(case: str) -> None:
    _, make = CASES[case]
    relation = ma.relation(make())

    built = relation.columns
    schema_names = list(relation.schema)

    collected = list(relation.to_dict())
    assert built == collected
    assert schema_names == collected
    assert built, "a Python-data source with fields must not report no columns"


@pytest.mark.parametrize("case", CASES)
def test_columns_survive_a_projection_before_collect(case: str) -> None:
    _, make = CASES[case]
    relation = ma.relation(make())
    first = list(relation.to_dict())[0]

    assert relation.select(first).columns == [first]
    assert relation.with_columns(ma.lit(1).alias("added")).columns == [*relation.columns, "added"]


def test_pydantic_columns_match_dataclass_columns_and_types() -> None:
    dataclass_relation = ma.relation([DC(1, "x")])
    pydantic_relation = ma.relation([PM(a=1, b="x")])

    assert pydantic_relation.columns == dataclass_relation.columns == ["a", "b"]
    assert pydantic_relation.schema == dataclass_relation.schema


def test_pydantic_optional_field_keeps_its_declared_name_and_a_resolved_schema() -> None:
    relation = ma.relation([PMOptional(a=1)])

    assert list(relation.schema) == ["a", "b"]
    assert relation.to_dicts() == [{"a": 1, "b": None}]


def test_mixed_pydantic_classes_report_the_union_of_their_fields() -> None:
    relation = ma.relation([PM(a=1, b="x"), PMOptional(a=2)])

    assert relation.columns == list(relation.to_dict()) == ["a", "b"]


def test_schema_inspection_of_a_pydantic_source_never_reads_its_row_values() -> None:
    reads: list[str] = []

    class Spy(pydantic.BaseModel):
        id: int
        label: str

        def __getattribute__(self, name):
            if name in ("id", "label"):
                reads.append(name)
            return super().__getattribute__(name)

    relation = ma.relation([Spy(id=1, label="a")])

    assert list(relation.schema) == ["id", "label"]
    assert relation.columns == ["id", "label"]
    assert reads == []
    assert relation.to_dicts() == [{"id": 1, "label": "a"}]


def test_namedtuple_source_with_values_schema_inspection_cannot_read_still_reports_its_fields() -> None:
    relation = ma.relation([PlainNT(object(), "x")])

    assert relation.columns == ["a", "b"]


def test_consumer_reading_columns_then_values_stays_aligned() -> None:
    """The reviewer's consumers: ``select(*columns)`` and ``zip(columns, row)``."""
    relation = ma.relation([PMExtraComputed(a=1, late="x")])

    assert dict(zip(relation.columns, relation.to_tuples()[0])) == {"a": 1, "late": "x", "doubled": 2}
    assert relation.select(*relation.columns).to_dicts() == relation.to_dicts()


def test_custom_model_serializer_has_no_declarable_columns() -> None:
    """The output shape is the serializer's, so declaration names must not be claimed."""
    from mountainash.relations.core.errors import IncompleteSchemaError

    relation = ma.relation([PMCustomSerializer(a=1)])

    assert relation.to_dicts() == [{"renamed": 1}]
    assert "a" not in relation.columns
    with pytest.raises(IncompleteSchemaError):
        relation.collect_schema()


class PMExcludeIf(pydantic.BaseModel):
    a: int
    b: Optional[int] = pydantic.Field(default=None, exclude_if=lambda value: value is None)


class PMComputedExcludeIf(pydantic.BaseModel):
    a: int

    @pydantic.computed_field(exclude_if=lambda value: value == 0)  # type: ignore[prop-decorator]
    @property
    def doubled(self) -> int:
        return self.a * 2


@pytest.mark.parametrize(
    "make",
    [
        lambda: [PMExcludeIf(a=1), PMExcludeIf(a=2, b=3)],
        lambda: [PMExcludeIf(a=1)],
        lambda: [PMComputedExcludeIf(a=0), PMComputedExcludeIf(a=2)],
    ],
    ids=["field exclude_if mixed rows", "field exclude_if omitted", "computed exclude_if"],
)
def test_conditional_membership_has_no_declarable_columns(make) -> None:
    """``exclude_if`` decides per value whether a key is emitted, like a custom serializer."""
    from mountainash.relations.core.errors import IncompleteSchemaError

    relation = ma.relation(make())

    assert relation.to_dicts()  # collection works; only the build-time shape is unknown
    assert relation.columns == []
    with pytest.raises(IncompleteSchemaError):
        relation.collect_schema()
