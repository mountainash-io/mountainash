"""Python collections and models from one Arrow-to-Python implementation (A3, A6)."""
from __future__ import annotations

import datetime
import decimal
from dataclasses import dataclass
from typing import Optional

import polars as pl
import pytest

from mountainash.pydata.egress.egress_pydata import EgressPydata

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# Inline type definitions
# ---------------------------------------------------------------------------


@dataclass
class SamplePerson:
    name: str
    age: int
    score: Optional[float]


from pydantic import BaseModel


class SamplePersonModel(BaseModel):
    name: str
    age: int
    score: Optional[float]


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


FRAME = {
    "name": ["Alice", "Bob", "Charlie"],
    "age": [30, 25, 35],
    "score": [1.5, None, 3.0],
}


@pytest.fixture(params=["polars", "arrow"])
def test_df(request):
    """The same result as a Polars frame and as an Arrow table: one implementation serves both."""
    frame = pl.DataFrame(FRAME)
    return frame if request.param == "polars" else frame.to_arrow()


@pytest.fixture
def test_df_with_date():
    return pl.DataFrame({
        "name": ["Alice", "Bob"],
        "age": [30, 25],
        "birth_date": [datetime.date(1994, 1, 1), datetime.date(1999, 5, 15)],
    })


# ---------------------------------------------------------------------------
# TestEgressPythonData
# ---------------------------------------------------------------------------


class TestEgressPythonData:
    def test_to_dictionary_of_lists(self, test_df):
        result = EgressPydata._to_dictionary_of_lists(test_df)
        assert isinstance(result, dict)
        assert set(result.keys()) == {"name", "age", "score"}
        assert result["name"] == ["Alice", "Bob", "Charlie"]
        assert result["age"] == [30, 25, 35]

    def test_to_list_of_dictionaries(self, test_df):
        result = EgressPydata._to_list_of_dictionaries(test_df)
        assert isinstance(result, list)
        assert len(result) == 3
        assert result[0] == {"name": "Alice", "age": 30, "score": 1.5}
        assert isinstance(result[0], dict)

    def test_to_list_of_tuples(self, test_df):
        result = EgressPydata._to_list_of_tuples(test_df)
        assert isinstance(result, list)
        assert len(result) == 3
        assert isinstance(result[0], tuple)
        assert result[0][0] == "Alice"
        assert result[0][1] == 30


# ---------------------------------------------------------------------------
# TestEgressNamedTuples
# ---------------------------------------------------------------------------


class TestEgressNamedTuples:
    def test_to_list_of_named_tuples(self, test_df):
        result = EgressPydata._to_list_of_named_tuples(test_df)
        assert isinstance(result, list)
        assert len(result) == 3
        row = result[0]
        assert hasattr(row, "name")
        assert hasattr(row, "age")
        assert hasattr(row, "score")
        assert row.name == "Alice"
        assert row.age == 30

    def test_to_list_of_typed_named_tuples_default(self, test_df):
        result = EgressPydata._to_list_of_typed_named_tuples(test_df)
        assert isinstance(result, list)
        assert len(result) == 3
        row = result[0]
        assert hasattr(row, "name")
        assert row.name == "Alice"

    def test_to_list_of_typed_named_tuples_with_date_preserve_false(self, test_df_with_date):
        result = EgressPydata._to_list_of_typed_named_tuples(
            test_df_with_date, preserve_dates=False
        )
        assert len(result) == 2
        row = result[0]
        assert hasattr(row, "birth_date")

    def test_to_list_of_typed_named_tuples_with_date_preserve_true(self, test_df_with_date):
        result = EgressPydata._to_list_of_typed_named_tuples(
            test_df_with_date, preserve_dates=True
        )
        assert len(result) == 2
        row = result[0]
        assert hasattr(row, "birth_date")
        # preserve_dates=True maps date column annotation to datetime.date
        # The actual row values are native Python dates from df.rows()
        assert isinstance(row.birth_date, datetime.date)

    def test_typed_named_tuples_annotations_set(self, test_df):
        result = EgressPydata._to_list_of_typed_named_tuples(test_df)
        assert len(result) > 0
        row_class = type(result[0])
        assert hasattr(row_class, "__annotations__")
        assert "name" in row_class.__annotations__
        assert "age" in row_class.__annotations__


# ---------------------------------------------------------------------------
# TestEgressIndexed
# ---------------------------------------------------------------------------


class TestEgressIndexed:
    def test_to_index_of_dictionaries_single_key(self, test_df):
        result = EgressPydata._to_index_of_dictionaries(test_df, index_fields="name")
        assert isinstance(result, dict)
        assert "Alice" in result
        assert "Bob" in result
        assert "Charlie" in result
        # Each value is a list of rows
        assert isinstance(result["Alice"], list)

    def test_to_index_of_tuples(self, test_df):
        result = EgressPydata._to_index_of_tuples(test_df, index_fields="name")
        assert isinstance(result, dict)
        assert "Alice" in result
        rows = result["Alice"]
        assert isinstance(rows, list)
        assert isinstance(rows[0], tuple)

    def test_to_index_of_named_tuples(self, test_df):
        result = EgressPydata._to_index_of_named_tuples(test_df, index_fields="name")
        assert isinstance(result, dict)
        assert "Alice" in result
        rows = result["Alice"]
        assert isinstance(rows, list)
        row = rows[0]
        assert hasattr(row, "name")
        assert row.name == "Alice"

    def test_to_index_of_typed_named_tuples(self, test_df):
        result = EgressPydata._to_index_of_typed_named_tuples(
            test_df, index_fields="name"
        )
        assert isinstance(result, dict)
        assert "Alice" in result
        rows = result["Alice"]
        assert isinstance(rows, list)
        row = rows[0]
        assert hasattr(row, "name")

    def test_to_index_of_dictionaries_composite_key(self):
        df = pl.DataFrame({
            "name": ["Alice", "Alice", "Bob"],
            "age": [30, 30, 25],
            "score": [1.5, 2.0, 3.0],
        })
        result = EgressPydata._to_index_of_dictionaries(df, index_fields=["name", "age"])
        assert isinstance(result, dict)
        # Composite key → tuple keys
        assert ("Alice", 30) in result
        assert ("Bob", 25) in result

    def test_to_index_of_tuples_composite_key(self):
        df = pl.DataFrame({
            "dept": ["eng", "eng", "mkt"],
            "role": ["senior", "junior", "senior"],
            "name": ["Alice", "Bob", "Charlie"],
        })
        result = EgressPydata._to_index_of_tuples(df, index_fields=["dept", "role"])
        assert isinstance(result, dict)
        assert ("eng", "senior") in result


# ---------------------------------------------------------------------------
# TestEgressTypedOutput
# ---------------------------------------------------------------------------


class TestEgressTypedOutput:
    def test_to_list_of_dataclasses(self, test_df):
        result = EgressPydata._to_list_of_dataclasses(test_df, SamplePerson)
        assert result == [SamplePerson("Alice", 30, 1.5), SamplePerson("Bob", 25, None), SamplePerson("Charlie", 35, 3.0)]

    def test_to_list_of_pydantic(self, test_df):
        result = EgressPydata._to_list_of_pydantic(test_df, SamplePersonModel)
        assert result == [
            SamplePersonModel(name="Alice", age=30, score=1.5),
            SamplePersonModel(name="Bob", age=25, score=None),
            SamplePersonModel(name="Charlie", age=35, score=3.0),
        ]


# ---------------------------------------------------------------------------
# Scalar types: the values are what Polars rows() gave, from any result
# ---------------------------------------------------------------------------


def rich_frame() -> pl.DataFrame:
    return pl.DataFrame({
        "aware": [datetime.datetime(2020, 1, 1, tzinfo=datetime.timezone.utc)],
        "nanos": pl.Series([1_500_000_001], dtype=pl.Datetime("ns")),
        "clock": pl.Series([3_723_000_000_001], dtype=pl.Time),
        "span": pl.Series([1_500], dtype=pl.Duration("ns")),
        "category": pl.Series(["a"], dtype=pl.Categorical),
        "struct": [{"x": 1}],
        "listed": [[1, 2]],
        "nested_nanos": pl.Series([[1_500_000_001]], dtype=pl.List(pl.Datetime("ns"))),
        "money": [decimal.Decimal("1.5")],
        "blob": [b"\x00"],
    })


def test_python_values_match_polars_rows_for_every_exportable_dtype():
    frame = rich_frame()
    expected = frame.rows(named=True)
    assert EgressPydata._to_list_of_dictionaries(frame) == expected
    assert EgressPydata._to_list_of_dictionaries(frame.to_arrow()) == expected


def test_nanosecond_values_are_truncated_to_python_microseconds_not_pandas_timestamps():
    row = EgressPydata._to_list_of_dictionaries(rich_frame().to_arrow())[0]
    assert type(row["nanos"]) is datetime.datetime and row["nanos"].microsecond == 500000
    assert row["span"] == datetime.timedelta(microseconds=1)
    assert row["clock"] == datetime.time(1, 2, 3)
    assert type(row["nested_nanos"][0]) is datetime.datetime


def test_object_and_int128_columns_are_read_natively_beside_arrow_columns():
    marker = object()
    frame = pl.DataFrame([
        pl.Series("o", [marker], dtype=pl.Object),
        pl.Series("wide", [2**100], dtype=pl.Int128),
        pl.Series("n", [1]),
    ])
    (row,) = EgressPydata._to_list_of_dictionaries(frame)
    assert row["o"] is marker and row["wide"] == 2**100 and row["n"] == 1


def test_empty_and_columnless_results_keep_their_shape():
    assert EgressPydata._to_list_of_dictionaries(pl.DataFrame({"a": []}, schema={"a": pl.Int64})) == []
    assert EgressPydata._to_dictionary_of_lists(pl.DataFrame({"a": []}, schema={"a": pl.Int64})) == {"a": []}
    assert EgressPydata._to_list_of_dictionaries(pl.DataFrame([{}])) == [{}]


def test_index_groups_keep_row_order_and_a_single_key_list_is_a_scalar_key():
    frame = pl.DataFrame({"a": [1, 2, 1], "b": ["x", "y", "z"]})
    assert EgressPydata._to_index_of_tuples(frame, index_fields=["a"]) == {1: [(1, "x"), (1, "z")], 2: [(2, "y")]}
    assert EgressPydata._to_index_of_dictionaries(frame, index_fields=None)[1] == [
        {"a": 1, "b": "x"}, {"a": 1, "b": "z"},
    ]
