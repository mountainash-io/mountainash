"""Acceptance witnesses across backends: typed empties, A5 projection, A7 cross-family join, A9 no evaluation."""
from __future__ import annotations

import uuid
from typing import Optional

import polars as pl
import pytest
from pydantic import BaseModel

import mountainash as ma
from fixtures.backend_registry import ALL_BACKENDS
from mountainash.core.dtypes import ListDtype, MountainashDtype as D
from mountainash.core.errors import BackendConversionError
from mountainash.pydata.ingress.pydata_ingress import PydataIngress
from mountainash.typespec.spec import FieldDefinition, TableSchema
from mountainash.typespec.universal_types import UniversalType


NESTED_LIMITS = {
    "pandas": "pandas destinations import nested columns NumPy-backed (item 391's retained policy)",
    "narwhals-pandas": "pandas destinations import nested columns NumPy-backed (item 391's retained policy)",
    "ibis-sqlite": "SQLite has no storage for nested types",
    "narwhals-pyarrow": "PyArrow joins cannot carry a list column as a non-key field",
}


def limited(names):
    return [
        pytest.param(name, marks=pytest.mark.xfail(reason=NESTED_LIMITS[name], strict=True)) if name in NESTED_LIMITS
        else name
        for name in names
    ]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", limited(ALL_BACKENDS))
def test_a_typed_empty_nested_python_source_meets_an_anchor_of_every_backend(backend_name, backend_factory):
    source = TableSchema(fields={
        "id": FieldDefinition(dtype=D.I64), "tags": FieldDefinition(dtype=ListDtype(D.STRING)),
    })
    empty = PydataIngress.convert({"id": [], "tags": []}, source_table_schema=source)
    anchor = backend_factory.create({"id": [1, 2]}, backend_name)
    joined = ma.relation(anchor).join(ma.relation(empty), on="id", how="left").to_polars().sort("id")
    assert joined["id"].to_list() == [1, 2]
    assert joined["tags"].to_list() == [None, None]
    assert joined.schema["tags"] == pl.List(pl.String)


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_a_renamed_source_is_replaced_on_every_backend(backend_name, backend_factory):
    # The custom-converter fan-out runs in Python before any backend sees the data (see test_inline_conform.py);
    # the projection itself is the shared conform and must agree everywhere.
    df = backend_factory.create({"raw": ["1", "2"], "keep": ["x", "y"]}, backend_name)
    schema = TableSchema(
        fields={"new": FieldDefinition(rename_from="raw", type=UniversalType.INTEGER)}, fields_match="open",
    )
    result = ma.relation(df).conform(schema).to_polars()
    assert set(result.columns) == {"new", "keep"}
    assert result.sort("new").to_dicts() == [{"new": 1, "keep": "x"}, {"new": 2, "keep": "y"}]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", [name for name in ALL_BACKENDS if name.startswith("ibis")])
def test_an_object_bearing_source_cannot_cross_to_a_non_polars_anchor(backend_name, backend_factory):
    anchor = backend_factory.create({"id": [1]}, backend_name)
    objects = ma.relation([{"id": 1, "payload": uuid.uuid4()}])
    with pytest.raises(BackendConversionError):
        ma.relation(anchor).join(objects, on="id", how="inner").to_polars()


def test_an_object_bearing_source_joins_a_polars_anchor_and_keeps_its_instances():
    marker = uuid.uuid4()
    joined = ma.relation(pl.DataFrame({"id": [1]})).join(
        ma.relation([{"id": 1, "payload": marker}]), on="id", how="inner",
    ).to_polars()
    assert joined["payload"].to_list()[0] is marker


def test_schema_inspection_does_not_execute_a_lazy_polars_source():
    runs: list[int] = []
    lazy = pl.LazyFrame({"a": [1], "b": ["x"]}).map_batches(lambda frame: (runs.append(1), frame)[1])
    relation = ma.relation(lazy).filter(ma.col("a") > 0)
    assert list(relation.schema) == ["a", "b"] and relation.columns == ["a", "b"]
    assert runs == []


def test_schema_inspection_does_not_execute_an_ibis_source():
    import ibis

    connection = ibis.duckdb.connect()
    table = connection.create_table("t", ibis.memtable({"a": [1], "b": ["x"]}).to_pyarrow())
    calls: list[str] = []
    originals = {name: getattr(type(connection), name) for name in ("to_pyarrow", "execute", "raw_sql")}

    def counted(name):
        def wrapper(self, *args, **kwargs):
            calls.append(name)
            return originals[name](self, *args, **kwargs)
        return wrapper

    for name in originals:
        setattr(type(connection), name, counted(name))
    try:
        relation = ma.relation(table).filter(ma.col("a") > 0)
        assert list(relation.schema) == ["a", "b"] and relation.columns == ["a", "b"]
    finally:
        for name, original in originals.items():
            setattr(type(connection), name, original)
    assert calls == []


class Inner(BaseModel):
    k: int


class Outer(BaseModel):
    id: int
    inner: Inner
    note: Optional[str] = "default"


def test_nested_models_and_defaults_are_rebuilt_from_a_python_source():
    rows = [{"id": 1, "inner": {"k": 7}}, {"id": 2, "inner": {"k": 8}}]
    result = ma.relation(rows).to_pydantic(Outer)
    assert result == [Outer(id=1, inner=Inner(k=7)), Outer(id=2, inner=Inner(k=8))]
    assert [item.note for item in result] == ["default", "default"]
