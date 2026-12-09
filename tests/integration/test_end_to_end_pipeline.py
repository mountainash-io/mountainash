"""End-to-end pipeline integration tests.

Tests the full pipeline: Python data -> ingress -> conform -> relation -> expression filter -> output.
Validates that typespec, conform, pydata, relations, and expressions modules work together.
"""

import pytest
import polars as pl
import pyarrow as pa
import mountainash as ma
from mountainash.typespec.spec import FieldDefinition, TableSchema
from mountainash.typespec.universal_types import UniversalType
from mountainash.pydata.ingress.pydata_ingress_factory import PydataIngressFactory


@pytest.fixture
def ingress_factory():
    return PydataIngressFactory()


@pytest.fixture
def sample_records():
    return [
        {"age": "25", "name": "alice", "score": "88.5"},
        {"age": "35", "name": "bob", "score": "92.1"},
        {"age": "20", "name": "charlie", "score": "76.3"},
        {"age": "42", "name": "diana", "score": "95.0"},
    ]


class TestPydataIngress:
    """Test Python data -> DataFrame conversion."""

    def test_dict_to_dataframe(self, ingress_factory):
        data = {"col1": [1, 2, 3], "col2": ["a", "b", "c"]}
        result = ingress_factory.convert(data)
        assert isinstance(result, pa.Table)
        assert (result.num_rows, result.num_columns) == (3, 2)

    def test_list_of_dicts_to_dataframe(self, ingress_factory, sample_records):
        result = ingress_factory.convert(sample_records)
        assert isinstance(result, pa.Table)
        assert (result.num_rows, result.num_columns) == (4, 3)
        assert set(result.column_names) == {"age", "name", "score"}

    def test_ingress_preserves_string_types(self, ingress_factory, sample_records):
        result = ingress_factory.convert(sample_records)
        assert result.schema.types == [pa.string()] * 3


class TestConformTransform:
    """Test DataFrame -> conform-transformed DataFrame."""

    def test_cast_string_to_integer(self):
        df = pl.DataFrame({"age": ["25", "35"], "name": ["alice", "bob"]})
        spec = TableSchema(fields_match="open",
            fields={
                "age": FieldDefinition(type=UniversalType.INTEGER),
                "name": FieldDefinition(type=UniversalType.STRING),
            },
        )
        result = ma.relation(df).conform(spec).to_polars()
        assert result["age"].dtype == pl.Int64

    def test_cast_string_to_float(self):
        df = pl.DataFrame({"score": ["88.5", "92.1"]})
        spec = TableSchema(fields_match="open",
            fields={"score": FieldDefinition(type=UniversalType.NUMBER)},
        )
        result = ma.relation(df).conform(spec).to_polars()
        assert result["score"].dtype == pl.Float64

    def test_cast_multiple_columns(self):
        df = pl.DataFrame({"age": ["25", "35"], "score": ["88.5", "92.1"], "name": ["a", "b"]})
        spec = TableSchema(fields_match="open",
            fields={
                "age": FieldDefinition(type=UniversalType.INTEGER),
                "score": FieldDefinition(type=UniversalType.NUMBER),
                "name": FieldDefinition(type=UniversalType.STRING),
            },
        )
        result = ma.relation(df).conform(spec).to_polars()
        assert result["age"].dtype == pl.Int64
        assert result["score"].dtype == pl.Float64
        assert result["name"].dtype == pl.String


ALL_BACKENDS = [
    "polars",
    "pandas",
    "narwhals-polars",
    "narwhals-pandas",
    "ibis-duckdb",
    "ibis-sqlite",
]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
class TestRelationExpressionFilter:
    """Test DataFrame -> relation -> expression filter -> output."""

    def test_filter_with_expression(self, backend_name, backend_factory):
        df = backend_factory.create(
            {"age": [25, 35, 20, 42], "name": ["alice", "bob", "charlie", "diana"]},
            backend_name,
        )
        result = ma.relation(df).filter(ma.col("age").gt(ma.lit(30))).sort("name").to_dict()
        assert len(result["name"]) == 2, f"[{backend_name}]"
        assert set(result["name"]) == {"bob", "diana"}, f"[{backend_name}]"

    def test_sort_and_head(self, backend_name, backend_factory):
        df = backend_factory.create(
            {"age": [25, 35, 20, 42], "name": ["alice", "bob", "charlie", "diana"]},
            backend_name,
        )
        result = ma.relation(df).sort("age").head(2).to_dict()
        assert len(result["name"]) == 2, f"[{backend_name}]"
        assert result["name"] == ["charlie", "alice"], f"[{backend_name}]"

    def test_select_columns(self, backend_name, backend_factory):
        df = backend_factory.create(
            {"age": [25, 35], "name": ["alice", "bob"], "score": [88, 92]},
            backend_name,
        )
        result = ma.relation(df).select("name", "score").to_dict()
        assert set(result.keys()) == {"name", "score"}, f"[{backend_name}]"


class TestFullPipeline:
    """End-to-end: Python data -> ingress -> conform -> relation filter -> output."""

    def test_full_pipeline(self, ingress_factory, sample_records):
        df = ingress_factory.convert(sample_records)
        assert df.schema.types == [pa.string()] * 3

        spec = TableSchema(fields_match="open",
            fields={
                "age": FieldDefinition(type=UniversalType.INTEGER),
                "score": FieldDefinition(type=UniversalType.NUMBER),
                "name": FieldDefinition(type=UniversalType.STRING),
            },
        )
        result = (
            ma.relation(df)
            .conform(spec)
            .filter(ma.col("age").gt(ma.lit(25)))
            .sort("score")
            .to_polars()
        )

        assert result.shape[0] == 2
        assert result["name"].to_list() == ["bob", "diana"]
        assert result["score"].to_list() == [92.1, 95.0]

    def test_pipeline_with_aggregation(self, ingress_factory):
        records = [
            {"dept": "eng", "salary": "100000"},
            {"dept": "eng", "salary": "120000"},
            {"dept": "sales", "salary": "90000"},
            {"dept": "sales", "salary": "95000"},
        ]

        df = ingress_factory.convert(records)
        spec = TableSchema(fields_match="open",
            fields={
                "salary": FieldDefinition(type=UniversalType.INTEGER),
                "dept": FieldDefinition(type=UniversalType.STRING),
            },
        )
        df = ma.relation(df).conform(spec).to_polars()

        result = (
            ma.relation(df)
            .group_by("dept")
            .agg(pl.col("salary").mean().alias("avg_salary"))
            .sort("dept")
            .to_polars()
        )

        assert result.shape[0] == 2
        assert result["dept"].to_list() == ["eng", "sales"]

    def test_pipeline_with_select_and_rename(self, ingress_factory, sample_records):
        df = ingress_factory.convert(sample_records)
        spec = TableSchema(fields_match="open",
            fields={
                "age": FieldDefinition(type=UniversalType.INTEGER),
                "name": FieldDefinition(type=UniversalType.STRING),
            },
        )

        result = (
            ma.relation(df)
            .conform(spec)
            .select("age", "name")
            .rename({"name": "person"})
            .filter(ma.col("age").lt(ma.lit(30)))
            .to_polars()
        )

        assert result.columns == ["age", "person"]
        assert result.shape[0] == 2
