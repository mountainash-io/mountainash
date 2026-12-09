"""Ingress → egress round trips: Python data → Arrow → the same Python data."""
from __future__ import annotations

from collections import namedtuple
from dataclasses import dataclass
from typing import Optional

import pyarrow as pa
import pytest
from pydantic import BaseModel

from mountainash.pydata.egress.egress_pydata import EgressPydata
from mountainash.pydata.ingress.pydata_ingress import PydataIngress


@dataclass
class SamplePerson:
    name: str
    age: int
    score: Optional[float] = None


class SamplePersonModel(BaseModel):
    name: str
    age: int
    score: Optional[float] = None


SampleNamedTuple = namedtuple("SampleNamedTuple", ["name", "age", "score"])

SAMPLE_DICT_OF_LISTS = {"name": ["Alice", "Bob", "Charlie"], "age": [30, 25, 35], "score": [1.5, 2.0, 3.0]}
SAMPLE_DICTS = [{"name": "Alice", "age": 30, "score": 1.5}, {"name": "Bob", "age": 25, "score": 2.0}]


def test_dict_of_lists_roundtrip():
    table = PydataIngress.convert(SAMPLE_DICT_OF_LISTS)
    assert isinstance(table, pa.Table)
    assert EgressPydata._to_dictionary_of_lists(table) == SAMPLE_DICT_OF_LISTS


def test_list_of_dicts_roundtrip_preserves_every_value():
    assert EgressPydata._to_list_of_dictionaries(PydataIngress.convert(SAMPLE_DICTS)) == SAMPLE_DICTS


def test_dataclass_roundtrip():
    people = [SamplePerson("Alice", 30, 1.5), SamplePerson("Bob", 25, 2.0)]
    assert EgressPydata._to_list_of_dataclasses(PydataIngress.convert(people), SamplePerson) == people


def test_pydantic_roundtrip():
    people = [SamplePersonModel(name="Alice", age=30, score=1.5), SamplePersonModel(name="Bob", age=25, score=2.0)]
    assert EgressPydata._to_list_of_pydantic(PydataIngress.convert(people), SamplePersonModel) == people


def test_named_tuple_roundtrip():
    rows = [SampleNamedTuple("Alice", 30, 1.5), SampleNamedTuple("Bob", 25, 2.0)]
    result = EgressPydata._to_list_of_named_tuples(PydataIngress.convert(rows))
    assert [tuple(row) for row in result] == [tuple(row) for row in rows]
    assert result[0]._fields == ("name", "age", "score")


def test_plain_tuple_roundtrip():
    data = [(1, "a"), (2, "b")]
    assert EgressPydata._to_list_of_tuples(PydataIngress.convert(data)) == data


@pytest.mark.parametrize("data", [[10, 20, 30], ["alpha", "beta", "gamma"]])
def test_collection_roundtrip(data):
    table = PydataIngress.convert(data)
    assert (table.num_rows, table.column_names) == (3, ["value"])
    assert EgressPydata._to_dictionary_of_lists(table) == {"value": data}
