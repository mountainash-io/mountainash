"""Typed egress states what it returns and never invents values (backlog 411).

``to_typed_named_tuples`` annotates every column with the Python type its values
have, from the canonical dtype mapping; ``to_dataclasses`` and ``to_pydantic``
raise ``MissingModelFieldsError`` when a required model field has no column and
keep the declared default for an optional field with no column.
"""
from __future__ import annotations

import datetime as dt
import decimal
from dataclasses import dataclass, field
from typing import Any, Optional

import ibis
import narwhals as nw
import polars as pl
import pyarrow as pa
import pytest
from pydantic import BaseModel

import mountainash as ma
from fixtures.backend_registry import ALL_BACKENDS
from mountainash.exceptions import MissingModelFieldsError, MountainashError

SCALARS = {
    "i": [1, 2],
    "f": [1.5, 2.5],
    "s": ["a", "b"],
    "b": [True, False],
    "d": [dt.date(2026, 1, 1), dt.date(2026, 1, 2)],
    "ts": [dt.datetime(2026, 1, 1, 1, 2, 3), dt.datetime(2026, 1, 2, 4, 5, 6)],
}
SCALAR_ANNOTATIONS = {
    "i": int,
    "f": float,
    "s": str,
    "b": bool,
    "d": dt.date,
    "ts": dt.datetime,
}


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
class TestAnnotationsMatchValues:
    def test_scalar_annotations_come_from_the_dtype(self, backend_name, backend_factory):
        relation = ma.relation(backend_factory.create(SCALARS, backend_name))

        rows = relation.to_typed_named_tuples()

        assert rows[0].__class__.__annotations__ == SCALAR_ANNOTATIONS

    def test_every_value_is_an_instance_of_its_annotation(
        self, backend_name, backend_factory
    ):
        relation = ma.relation(backend_factory.create(SCALARS, backend_name))

        row = relation.to_typed_named_tuples()[0]

        for name, annotation in row.__class__.__annotations__.items():
            assert isinstance(getattr(row, name), annotation), name

    def test_indexed_typed_named_tuples_use_the_same_annotations(
        self, backend_name, backend_factory
    ):
        relation = ma.relation(backend_factory.create(SCALARS, backend_name))

        groups = relation.to_index_of_typed_named_tuples("i")

        assert groups[1][0].__class__.__annotations__ == SCALAR_ANNOTATIONS


def _pa_table() -> pa.Table:
    return pa.table(
        {
            "tm": pa.array([dt.time(1, 2, 3)], pa.time64("us")),
            "dec": pa.array([decimal.Decimal("1.25")], pa.decimal128(10, 2)),
            "blob": pa.array([b"x"], pa.binary()),
            "ts_utc": pa.array(
                [dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc)], pa.timestamp("us", tz="UTC")
            ),
            "ints": pa.array([[1, 2]], pa.list_(pa.int64())),
            "floats": pa.array([[1.5]], pa.list_(pa.float64())),
            "dates": pa.array([[dt.date(2026, 1, 1)]], pa.list_(pa.date32())),
            "nested": pa.array([[[1]]], pa.list_(pa.list_(pa.int32()))),
            "rec": pa.array([{"a": 1}], pa.struct([("a", pa.int64())])),
            "recs": pa.array([[{"a": 1}]], pa.list_(pa.struct([("a", pa.int64())]))),
        }
    )


EXPECTED_RICH = {
    "tm": dt.time,
    "dec": decimal.Decimal,
    "blob": bytes,
    "ts_utc": dt.datetime,
    "ints": list[int],
    "floats": list[float],
    "dates": list[dt.date],
    "nested": list[list[int]],
    "rec": dict,
    "recs": list[dict],
}


def _rich_native(backend_name: str):
    table = _pa_table()
    if backend_name == "polars":
        return pl.from_arrow(table)
    if backend_name == "narwhals-pyarrow":
        return nw.from_native(table, eager_only=True)
    if backend_name == "ibis-duckdb":
        return ibis.duckdb.connect().create_table("rich", table)
    raise AssertionError(backend_name)


# pandas and ibis-sqlite cannot hold these dtypes natively (no time, decimal or nested
# storage), so the relation-level matrix is the backends that can.
RICH_BACKENDS = ["polars", "narwhals-pyarrow", "ibis-duckdb"]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", RICH_BACKENDS)
class TestRichDtypeAnnotations:
    def test_temporal_decimal_binary_list_and_struct_annotations(self, backend_name):
        rows = ma.relation(_rich_native(backend_name)).to_typed_named_tuples()

        assert rows[0].__class__.__annotations__ == EXPECTED_RICH

    def test_every_value_is_an_instance_of_its_annotation(self, backend_name):
        row = ma.relation(_rich_native(backend_name)).to_typed_named_tuples()[0]

        for name, annotation in row.__class__.__annotations__.items():
            runtime = getattr(annotation, "__origin__", annotation)
            assert isinstance(getattr(row, name), runtime), name


@pytest.mark.cross_backend
@pytest.mark.parametrize(
    "backend_name",
    [
        "polars",
        "narwhals-pyarrow",
        pytest.param(
            "ibis-duckdb",
            marks=pytest.mark.xfail(
                strict=True,
                reason="DuckDB INTERVAL exports as Arrow month_day_nano_interval, which Python "
                "egress cannot read (to_dicts fails the same way); outside backlog 411",
            ),
        ),
    ],
)
def test_duration_annotation(backend_name):
    table = pa.table({"dur": pa.array([dt.timedelta(seconds=90)], pa.duration("us"))})
    native = {
        "polars": lambda: pl.from_arrow(table),
        "narwhals-pyarrow": lambda: nw.from_native(table, eager_only=True),
        "ibis-duckdb": lambda: ibis.duckdb.connect().create_table("dur", table),
    }[backend_name]()

    row = ma.relation(native).to_typed_named_tuples()[0]

    assert row.__class__.__annotations__ == {"dur": dt.timedelta}
    assert isinstance(row.dur, dt.timedelta)


class TestArrowTypeAnnotations:
    """Egress reads an Arrow table whatever backend produced it, so every Arrow type is
    annotated here once; the relation-level classes above cover the backend matrix."""

    @pytest.mark.parametrize(
        ("arrow_type", "value", "annotation"),
        [
            (pa.int8(), 1, int),
            (pa.uint64(), 1, int),
            (pa.float32(), 1.5, float),
            (pa.float64(), 1.5, float),
            (pa.bool_(), True, bool),
            (pa.string(), "a", str),
            (pa.large_string(), "a", str),
            (pa.binary(), b"a", bytes),
            (pa.large_binary(), b"a", bytes),
            (pa.date32(), dt.date(2026, 1, 1), dt.date),
            (pa.date64(), dt.date(2026, 1, 1), dt.date),
            (pa.timestamp("s"), dt.datetime(2026, 1, 1), dt.datetime),
            (pa.timestamp("ms"), dt.datetime(2026, 1, 1), dt.datetime),
            (pa.timestamp("ns", tz="UTC"), dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc), dt.datetime),
            (pa.time32("s"), dt.time(1, 2, 3), dt.time),
            (pa.time64("ns"), dt.time(1, 2, 3), dt.time),
            (pa.duration("ms"), dt.timedelta(seconds=1), dt.timedelta),
            (pa.duration("ns"), dt.timedelta(seconds=1), dt.timedelta),
            (pa.decimal128(5, 2), decimal.Decimal("1.50"), decimal.Decimal),
            (pa.decimal256(40, 2), decimal.Decimal("1.50"), decimal.Decimal),
            (pa.large_list(pa.int64()), [1], list[int]),
            (pa.list_(pa.int64(), 1), [1], list[int]),
            (pa.list_(pa.large_string()), ["a"], list[str]),
            (pa.list_(pa.timestamp("ms")), [dt.datetime(2026, 1, 1)], list[dt.datetime]),
            (pa.map_(pa.string(), pa.int64()), [("a", 1)], dict),
            (pa.dictionary(pa.int8(), pa.string()), "a", str),
            (pa.null(), None, Any),
        ],
        ids=str,
    )
    def test_annotation_follows_the_arrow_type(self, arrow_type, value, annotation):
        from mountainash.pydata.egress.egress_pydata import EgressPydata

        table = pa.table({"c": pa.array([value], arrow_type)})

        row = EgressPydata._to_list_of_typed_named_tuples(table)[0]

        assert row.__class__.__annotations__ == {"c": annotation}


def test_a_column_without_an_arrow_form_is_annotated_any() -> None:
    """Polars ``Object`` columns are read natively and carry no scalar dtype."""

    class Opaque:
        pass

    frame = pl.DataFrame({"o": pl.Series("o", [Opaque()], dtype=pl.Object), "i": [1]})

    annotations = ma.relation(frame).to_typed_named_tuples()[0].__class__.__annotations__

    assert annotations == {"o": Any, "i": int}


def test_preserve_dates_is_no_longer_a_parameter() -> None:
    """The annotation always names the value type; there is no flag to misstate it."""
    relation = ma.relation(pl.DataFrame({"d": [dt.date(2026, 1, 1)]}))

    with pytest.raises(TypeError):
        relation.to_typed_named_tuples(preserve_dates=False)  # type: ignore[call-arg]
    with pytest.raises(TypeError):
        relation.to_index_of_typed_named_tuples("d", preserve_dates=True)  # type: ignore[call-arg]


@dataclass
class NeedsB:
    a: int
    b: int


@dataclass
class Defaulted:
    a: int
    b: Optional[int] = None
    c: int = 5
    d: list = field(default_factory=list)


@dataclass
class OptionalButRequired:
    a: int
    b: Optional[int]


class NeedsBModel(BaseModel):
    a: int
    b: int


class DefaultedModel(BaseModel):
    a: int
    b: Optional[int] = None
    c: int = 5


class OptionalButRequiredModel(BaseModel):
    a: int
    b: Optional[int]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
class TestMissingModelFields:
    @pytest.fixture
    def relation(self, backend_name, backend_factory):
        return ma.relation(backend_factory.create({"a": [1, 2]}, backend_name)).sort("a")

    def test_dataclass_missing_required_field_raises(self, relation):
        with pytest.raises(MissingModelFieldsError) as raised:
            relation.to_dataclasses(NeedsB)

        assert raised.value.missing_fields == ["b"]
        assert raised.value.model is NeedsB
        assert isinstance(raised.value, MountainashError)
        assert isinstance(raised.value, ValueError)
        assert "'b'" in str(raised.value)

    def test_optional_annotation_without_default_is_still_required(self, relation):
        with pytest.raises(MissingModelFieldsError) as raised:
            relation.to_dataclasses(OptionalButRequired)

        assert raised.value.missing_fields == ["b"]

    def test_missing_defaulted_fields_keep_their_defaults(self, relation):
        rows = relation.to_dataclasses(Defaulted)

        assert rows == [Defaulted(a=1), Defaulted(a=2)]
        assert rows[0].d == [] and rows[0].d is not rows[1].d

    def test_apply_defaults_does_not_change_the_missing_field_contract(self, relation):
        assert relation.to_dataclasses(Defaulted, apply_defaults=True) == [
            Defaulted(a=1),
            Defaulted(a=2),
        ]
        with pytest.raises(MissingModelFieldsError):
            relation.to_dataclasses(NeedsB, apply_defaults=True)

    def test_pydantic_missing_required_field_raises_the_typed_error(self, relation):
        with pytest.raises(MissingModelFieldsError) as raised:
            relation.to_pydantic(NeedsBModel)

        assert raised.value.missing_fields == ["b"]
        assert raised.value.model is NeedsBModel

    def test_pydantic_optional_annotation_without_default_is_required(self, relation):
        with pytest.raises(MissingModelFieldsError):
            relation.to_pydantic(OptionalButRequiredModel)

    def test_pydantic_missing_defaulted_fields_keep_their_defaults(self, relation):
        assert relation.to_pydantic(DefaultedModel) == [
            DefaultedModel(a=1),
            DefaultedModel(a=2),
        ]

    def test_error_is_raised_for_an_empty_result(self, relation):
        empty = relation.filter(ma.col("a") > 100)

        with pytest.raises(MissingModelFieldsError):
            empty.to_dataclasses(NeedsB)
        with pytest.raises(MissingModelFieldsError):
            empty.to_pydantic(NeedsBModel)

    def test_a_present_column_with_nulls_is_not_missing(self, backend_name, backend_factory):
        relation = ma.relation(
            backend_factory.create({"a": [1, 2], "b": [None, 3]}, backend_name)
        ).sort("a")

        assert relation.to_dataclasses(NeedsB) == [NeedsB(1, None), NeedsB(2, 3)]
