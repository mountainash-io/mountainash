"""Every ingress handler through ``PydataIngress.convert``: Arrow for Python values, native for native input."""
from __future__ import annotations

from collections import namedtuple
from dataclasses import dataclass
from datetime import date
from typing import Any

import pandas as pd
import polars as pl
import pyarrow as pa
import pytest
from pydantic import BaseModel

from mountainash.pydata.ingress.pydata_ingress import PydataIngress
from mountainash.pydata.ingress.pydata_ingress_factory import PydataIngressFactory
from mountainash.typespec.spec import FieldDefinition, TableSchema
from mountainash.typespec.universal_types import UniversalType


@dataclass
class Person:
    name: str
    age: int
    score: float


class PersonModel(BaseModel):
    name: str
    age: int
    score: float


Row = namedtuple("Row", ["name", "age", "score"])

SAMPLE_DICTS = [
    {"name": "Alice", "age": 30, "score": 1.5},
    {"name": "Bob", "age": 25, "score": 2.0},
    {"name": "Charlie", "age": 35, "score": 3.0},
]
SAMPLE_DICT_OF_LISTS = {
    "name": ["Alice", "Bob", "Charlie"],
    "age": [30, 25, 35],
    "score": [1.5, 2.0, 3.0],
}
PEOPLE = [{"name": "Alice", "age": 30, "score": 1.5}, {"name": "Bob", "age": 25, "score": 2.0}]
PEOPLE_SCHEMA = pa.schema([("name", pa.string()), ("age", pa.int64()), ("score", pa.float64())])


class TestPythonShapesMaterializeToArrow:
    @pytest.mark.parametrize("data, expected", [
        pytest.param(SAMPLE_DICTS, SAMPLE_DICTS, id="list-of-dicts"),
        pytest.param(SAMPLE_DICT_OF_LISTS, SAMPLE_DICTS, id="dict-of-lists"),
        pytest.param([Person("Alice", 30, 1.5), Person("Bob", 25, 2.0)], PEOPLE, id="dataclasses"),
        pytest.param(Person("Alice", 30, 1.5), PEOPLE[:1], id="dataclass"),
        pytest.param([PersonModel(name="Alice", age=30, score=1.5), PersonModel(name="Bob", age=25, score=2.0)],
                     PEOPLE, id="pydantics"),
        pytest.param(PersonModel(name="Alice", age=30, score=1.5), PEOPLE[:1], id="pydantic"),
        pytest.param([Row("Alice", 30, 1.5), Row("Bob", 25, 2.0)], PEOPLE, id="namedtuples"),
        pytest.param(Row("Alice", 30, 1.5), PEOPLE[:1], id="namedtuple"),
    ])
    def test_named_shapes(self, data, expected):
        result = PydataIngress.convert(data)
        assert isinstance(result, pa.Table)
        assert result.to_pylist() == expected
        if len(expected) == 2:
            assert result.schema == PEOPLE_SCHEMA

    def test_plain_tuples_get_positional_names(self):
        assert PydataIngress.convert([(1, "a"), (2, "b")]).to_pylist() == [
            {"col_0": 1, "col_1": "a"}, {"col_0": 2, "col_1": "b"},
        ]
        assert PydataIngress.convert((1, "a")).to_pylist() == [{"col_0": 1, "col_1": "a"}]

    def test_indexed_data_carries_its_index_as_trailing_columns(self):
        data = {"group_a": [{"x": 1}, {"x": 2}], "group_b": [{"x": 3}]}
        assert PydataIngress.convert(data).to_pylist() == [
            {"x": 1, "index": "group_a"}, {"x": 2, "index": "group_a"}, {"x": 3, "index": "group_b"},
        ]
        composite = {("2024", "Q1"): [(1,), (2,)]}
        assert PydataIngress.convert(composite).column_names == ["col_0", "index_0", "index_1"]

    @pytest.mark.parametrize("container", [list, tuple, set, frozenset])
    def test_scalar_collections_are_one_value_column(self, container):
        result = PydataIngress.convert(container([1, 2, 3]) if container is not tuple else [1, 2, 3])
        assert result.column_names == ["value"]
        assert sorted(result.column("value").to_pylist()) == [1, 2, 3]

    def test_column_and_first_seen_key_order_are_preserved(self):
        assert PydataIngress.convert({"c": [1, 2], "a": [3, 4], "b": [5, 6]}).column_names == ["c", "a", "b"]
        assert PydataIngress.convert([{"b": 1}, {"a": 2, "b": 3}]).column_names == ["b", "a"]

    def test_none_values_become_null(self):
        result = PydataIngress.convert([{"a": 1, "b": None}, {"a": 2, "b": "x"}])
        assert result.column("b").to_pylist() == [None, "x"]


class TestNativeInputBypassesPythonConstruction:
    def test_polars_series_dictionary_stays_a_native_frame(self):
        result = PydataIngress.convert({"a": pl.Series([1, 2, 3]), "b": pl.Series(["x", "y", "z"])})
        assert isinstance(result, pl.DataFrame)
        assert result.to_dict(as_series=False) == {"a": [1, 2, 3], "b": ["x", "y", "z"]}

    def test_pandas_series_dictionary_keeps_pandas_alignment(self):
        result = PydataIngress.convert({"a": pd.Series([1, 2], index=[2, 3]), "b": pd.Series([5, 6], index=[3, 4])})
        assert isinstance(result, pl.DataFrame)
        assert result.to_dicts() == [{"a": 1.0, "b": None}, {"a": 2.0, "b": 5.0}, {"a": None, "b": 6.0}]

    def test_an_object_series_keeps_its_exact_instance(self):
        marker = object()
        result = PydataIngress.convert({"o": pl.Series([marker], dtype=pl.Object), "n": pl.Series([1])})
        assert isinstance(result, pl.DataFrame)
        assert result["o"].to_list()[0] is marker

    def test_a_polars_frame_routes_to_the_default_handler_and_stays_native(self):
        frame = pl.DataFrame(SAMPLE_DICT_OF_LISTS)
        assert PydataIngressFactory.get_strategy(frame) is not None
        result = PydataIngress.convert(frame)
        assert isinstance(result, pl.DataFrame)
        assert result.equals(frame)


@dataclass
class SourceCell:
    amount: float | None
    source_text: str | None


class SourceCellModel(BaseModel):
    amount: float | None
    source_text: str | None


@dataclass
class AnnotatedSource:
    code: int | None
    label: str | None
    inferred: Any


@dataclass
class MixedSource:
    value: int | str | None


class TestDeclaredIngress:
    @pytest.mark.parametrize("model", [SourceCell, SourceCellModel])
    @pytest.mark.parametrize("late_text", ["N/A", None])
    def test_model_evidence_retains_late_and_all_null_columns(self, model, late_text):
        rows = [model(amount=1.5, source_text=None) for _ in range(108)]
        rows.append(model(amount=None, source_text=late_text))
        result = PydataIngress.convert(rows)
        assert result.schema == pa.schema([("amount", pa.float64()), ("source_text", pa.string())])
        assert result.to_pylist() == [{"amount": 1.5, "source_text": None}] * 108 + [
            {"amount": None, "source_text": late_text}
        ]

    def test_explicit_source_precedence_is_per_column(self):
        rows = [AnnotatedSource(None, None, 7)] * 100
        rows.append(AnnotatedSource("00123", "N/A", 8))
        source = TableSchema(fields={"code": FieldDefinition(type=UniversalType.STRING)})
        result = PydataIngress.convert(rows, source_table_schema=source)
        assert result.schema == pa.schema([("code", pa.string()), ("label", pa.string()), ("inferred", pa.int64())])
        assert result.to_pylist() == [{"code": None, "label": None, "inferred": 7}] * 100 + [
            {"code": "00123", "label": "N/A", "inferred": 8}
        ]

    def test_any_source_falls_through_to_model_and_value_evidence(self):
        source = TableSchema(fields={
            "code": FieldDefinition(type=UniversalType.ANY),
            "inferred": FieldDefinition(type=UniversalType.ANY),
        })
        result = PydataIngress.convert([AnnotatedSource(42, None, 7)], source_table_schema=source)
        assert result.schema == pa.schema([("code", pa.int64()), ("label", pa.string()), ("inferred", pa.int64())])
        assert result.to_pylist() == [{"code": 42, "label": None, "inferred": 7}]

    def test_multi_type_model_union_leaves_value_inference(self):
        result = PydataIngress.convert([MixedSource("00123"), MixedSource(None)])
        assert result.schema == pa.schema([("value", pa.string())])
        assert result.to_pylist() == [{"value": "00123"}, {"value": None}]

    @pytest.mark.parametrize("columnar", [False, True])
    @pytest.mark.parametrize("inline", [False, True])
    def test_source_text_and_target_date_are_separate(self, columnar, inline):
        values = [None] * 100 + ["2026-10-12"]
        data = {"raw": values} if columnar else [{"raw": value} for value in values]
        source = TableSchema(fields={"raw": FieldDefinition(type=UniversalType.STRING)})
        target = TableSchema(fields={"day": FieldDefinition(rename_from="raw", type=UniversalType.DATE)})
        result = PydataIngress.convert(
            data, table_schema=target, source_table_schema=source, inline_conform=inline,
        )
        if inline:
            assert result.schema == pa.schema([("day", pa.date32())])
            assert result.column("day").to_pylist() == [None] * 100 + [date(2026, 10, 12)]
        else:
            assert result.schema == pa.schema([("raw", pa.string())])
            assert result.to_pylist() == [{"raw": value} for value in values]

    def test_target_does_not_supply_source_evidence(self):
        target = TableSchema(fields={"x": FieldDefinition(type=UniversalType.DATE)})
        rows = [{"x": None}] * 101
        result = PydataIngress.convert(rows, table_schema=target, inline_conform=False)
        assert result.schema == pa.schema([("x", pa.null())])
        assert result.to_pylist() == rows

    def test_source_names_do_not_apply_target_transforms_or_drop_columns(self):
        source = TableSchema(fields={
            "renamed": FieldDefinition(rename_from="raw", type=UniversalType.STRING, null_fill="filled")
        })
        result = PydataIngress.convert([{"other": 7, "raw": None}], source_table_schema=source)
        assert result.schema == pa.schema([("other", pa.int64()), ("raw", pa.string())])
        assert result.to_pylist() == [{"other": 7, "raw": None}]

    def test_source_alias_cannot_replace_another_model_column_dtype(self):
        source = TableSchema(fields={"code": FieldDefinition(rename_from="label", type=UniversalType.STRING)})
        result = PydataIngress.convert([AnnotatedSource(42, "00123", 7)], source_table_schema=source)
        assert result.schema == pa.schema([("code", pa.int64()), ("label", pa.string()), ("inferred", pa.int64())])
        assert result.to_pylist() == [{"code": 42, "label": "00123", "inferred": 7}]

    @pytest.mark.parametrize("series_type", [pl.Series, pd.Series])
    def test_explicit_native_refinement_overrides_series_type(self, series_type):
        source = TableSchema(fields={"x": FieldDefinition(type=UniversalType.ANY, backend_type="Int8")})
        result = PydataIngress.convert({"x": series_type([1, 2])}, source_table_schema=source)
        assert result.schema == {"x": pl.Int8}
        assert result.to_dicts() == [{"x": 1}, {"x": 2}]


class TestDefaultHandlerBuildsArrowForPythonValues:
    def test_a_dictionary_of_scalars_is_one_arrow_row(self):
        result = PydataIngress.convert({"a": 1, "b": "x"})
        assert isinstance(result, pa.Table)
        assert result.to_pylist() == [{"a": 1, "b": "x"}]

    def test_numpy_arrays_are_arrow_with_their_widths(self):
        import numpy as np

        one = PydataIngress.convert(np.array([1, 2, 3], dtype=np.int32))
        assert isinstance(one, pa.Table) and one.schema == pa.schema([("column_0", pa.int32())])
        two = PydataIngress.convert(np.array([[1, 2], [3, 4]]))
        assert isinstance(two, pa.Table) and two.column_names == ["column_0", "column_1"]
        assert two.to_pylist() == [{"column_0": 1, "column_1": 2}, {"column_0": 3, "column_1": 4}]
        named = PydataIngress.convert(np.array([(1, 2.5)], dtype=[("a", "i4"), ("b", "f8")]))
        assert named.schema == pa.schema([("a", pa.int32()), ("b", pa.float64())])

    @pytest.mark.parametrize("build", [
        lambda: ({"a": x} for x in [1] * 200 + [2.5]),
        lambda: ((x,) for x in [1] * 200 + [2.5]),
        lambda: (x for x in [1] * 200 + [2.5]),
        lambda: iter([1] * 200 + [2.5]),
    ], ids=["dicts", "tuples", "scalars", "iterator"])
    def test_a_late_float_in_a_generator_is_never_truncated(self, build):
        result = PydataIngress.convert(build())
        assert isinstance(result, pa.Table)
        assert result.schema.types == [pa.float64()]
        assert result.column(0).to_pylist()[-1] == 2.5


class TestDefaultHandlerKeepsItsEstablishedShapes:
    def test_tuple_iterators_keep_the_default_handler_column_names_so_declarations_still_bind(self):
        result = PydataIngress.convert(iter([(1, "a")]))
        assert isinstance(result, pa.Table) and result.column_names == ["column_0", "column_1"]
        source = TableSchema(fields={"column_0": FieldDefinition(type=UniversalType.INTEGER)})
        from mountainash.core.errors import PydataConstructionError

        with pytest.raises(PydataConstructionError):
            PydataIngress.convert(iter([(1.5,)]), source_table_schema=source)

    def test_multidimensional_numpy_column_values_are_array_valued_rows(self):
        import numpy as np

        result = PydataIngress.convert({"v": np.array([[1, 2], [3, 4]])})
        assert isinstance(result, pa.Table)
        assert result.to_pylist() == [{"v": [1, 2]}, {"v": [3, 4]}]

    def test_a_zero_width_numpy_matrix_keeps_its_rows(self):
        import numpy as np

        result = PydataIngress.convert(np.empty((2, 0)))
        assert isinstance(result, pa.Table)
        assert (result.num_rows, result.num_columns) == (2, 0)
        assert result.to_pylist() == [{}, {}]

    @pytest.mark.parametrize("build, expected", [
        pytest.param(lambda: range(3), [0, 1, 2], id="range"),
        pytest.param(lambda: __import__("collections").deque([1, 2.5]), [1.0, 2.5], id="deque"),
        pytest.param(lambda: memoryview(b"ab"), [97, 98], id="memoryview"),
        pytest.param(lambda: {"a": 1, "b": 2}.values(), [1, 2], id="dict-values"),
        pytest.param(lambda: __import__("array").array("d", [1.5, 2.5]), [1.5, 2.5], id="array-array"),
        pytest.param(lambda: type("Rows", (), {"__iter__": lambda self: iter([1, 2.5])})(), [1.0, 2.5],
                     id="custom-iterable"),
    ])
    def test_every_python_iterable_goes_through_the_arrow_constructor(self, build, expected):
        result = PydataIngress.convert(build())
        assert isinstance(result, pa.Table)
        assert result.column_names == ["column_0"]
        assert result.column(0).to_pylist() == expected

    @pytest.mark.parametrize("build", [
        lambda: pl.DataFrame({"a": [1]}),
        lambda: pd.DataFrame({"a": [1]}),
        lambda: pa.table({"a": [1]}),
        lambda: pl.Series("a", [1]),
    ], ids=["polars-frame", "pandas-frame", "arrow-table", "polars-series"])
    def test_native_carriers_stay_polars_frames(self, build):
        assert isinstance(PydataIngress.convert(build()), pl.DataFrame)


class TestDefaultHandlerHasNoLenientPath:
    @pytest.mark.parametrize("build", [
        lambda: __import__("collections").UserDict({"a": [1, 2], "b": [3, 4]}),
        lambda: __import__("types").MappingProxyType({"a": [1, 2], "b": [3, 4]}),
    ], ids=["user-dict", "mapping-proxy"])
    def test_any_mapping_is_the_equivalent_dict(self, build):
        assert PydataIngress.convert(build()).to_pylist() == PydataIngress.convert(
            {"a": [1, 2], "b": [3, 4]}).to_pylist() == [{"a": 1, "b": 3}, {"a": 2, "b": 4}]

    def test_a_scalar_mapping_is_one_row(self):
        from types import MappingProxyType

        result = PydataIngress.convert(MappingProxyType({"a": 1, "b": "x"}))
        assert isinstance(result, pa.Table) and result.to_pylist() == [{"a": 1, "b": "x"}]

    def test_masked_arrays_and_ndarray_subclasses_keep_the_matrix_shape(self):
        import numpy as np

        masked = PydataIngress.convert(np.ma.array([[1, 2], [3, 4]], mask=[[0, 1], [0, 0]]))
        assert isinstance(masked, pa.Table)
        assert masked.to_pylist() == [{"column_0": 1, "column_1": None}, {"column_0": 3, "column_1": 4}]

        class Sub(np.ndarray):
            pass

        sub = PydataIngress.convert(np.arange(4).reshape(2, 2).view(Sub))
        assert isinstance(sub, pa.Table)
        assert sub.to_pylist() == [{"column_0": 0, "column_1": 1}, {"column_0": 2, "column_1": 3}]

    def test_text_and_bytes_keep_their_established_shapes_but_are_built_exactly(self):
        from mountainash.core.errors import PydataConstructionError

        assert PydataIngress.convert("ab").to_pylist() == [{"column_0": "a"}, {"column_0": "b"}]
        for raw in (b"ab", bytearray(b"ab")):
            result = PydataIngress.convert(raw)
            assert isinstance(result, pa.Table) and result.to_pylist() == [{"column_0": 97}, {"column_0": 98}]
        for empty in ("", None, b""):
            result = PydataIngress.convert(empty)
            assert isinstance(result, pa.Table) and (result.num_rows, result.num_columns) == (0, 0)
        integer = TableSchema(fields={"column_0": FieldDefinition(type=UniversalType.INTEGER)})
        with pytest.raises(PydataConstructionError):
            PydataIngress.convert("12", source_table_schema=integer, inline_conform=False)
        string = TableSchema(fields={"column_0": FieldDefinition(type=UniversalType.STRING)})
        assert PydataIngress.convert("12", source_table_schema=string).to_pylist() == [
            {"column_0": "1"}, {"column_0": "2"}]

    def test_values_that_are_not_data_are_typed_errors(self):
        import numpy as np

        for scalar in (5, 1.5, True, np.float64(1.5), object()):
            with pytest.raises(TypeError):
                PydataIngress.convert(scalar)
        for array in (np.array(5), np.zeros((1, 2, 2))):
            with pytest.raises(ValueError):
                PydataIngress.convert(array)

    def test_a_dictionary_mixing_native_series_with_python_values_builds_the_python_values_exactly(self):
        from mountainash.core.errors import PydataConstructionError

        data = {"late": [1] * 149 + [2.5], "s": pl.Series(list(range(150))), "one": "x"}
        result = PydataIngress.convert(data)
        assert isinstance(result, pl.DataFrame)
        assert result.schema == {"late": pl.Float64, "s": pl.Int64, "one": pl.String}
        assert result["late"].to_list()[-1] == 2.5 and set(result["one"].to_list()) == {"x"}
        source = TableSchema(fields={"late": FieldDefinition(type=UniversalType.INTEGER)})
        with pytest.raises(PydataConstructionError):
            PydataIngress.convert(data, source_table_schema=source)


class TestDefaultHandlerKeepsNumpyEvidence:
    def test_array_valued_columns_keep_their_numpy_dtypes(self):
        import numpy as np

        stamps = np.array([["2020-01-01T00:00:00.000000001"]], dtype="datetime64[ns]")
        small = np.array([[1, 2], [3, 4]], dtype=np.int8)
        for array in (stamps, small):
            from_array = PydataIngress.convert({"v": array})
            from_scalars = PydataIngress.convert({"v": [list(row) for row in array]})
            assert from_array.schema == from_scalars.schema
            assert from_array.to_pylist() == from_scalars.to_pylist()
        assert PydataIngress.convert({"v": stamps}).schema.field("v").type == pa.list_(pa.timestamp("ns"))
        assert PydataIngress.convert({"v": small}).schema.field("v").type == pa.list_(pa.int8())

    def test_structured_arrays_with_subarray_fields_are_array_valued_rows(self):
        import numpy as np

        flat = np.array([([1, 2],), ([3, 4],)], dtype=[("v", np.int8, (2,))])
        result = PydataIngress.convert(flat)
        assert isinstance(result, pa.Table)
        assert result.schema == pa.schema([("v", pa.list_(pa.int8()))])
        assert result.to_pylist() == [{"v": [1, 2]}, {"v": [3, 4]}]
        nested = np.array([([[1, 2], [3, 4]],)], dtype=[("v", np.int8, (2, 2))])
        assert PydataIngress.convert(nested).to_pylist() == [{"v": [[1, 2], [3, 4]]}]
        matrix = np.array([[(1, 2.5), (3, 4.5)]], dtype=[("a", "i4"), ("b", "f8")])
        assert PydataIngress.convert(matrix).to_pylist() == [{"a": [1, 3], "b": [2.5, 4.5]}]

    def test_a_zero_dimensional_structured_array_is_one_row(self):
        import numpy as np

        result = PydataIngress.convert(np.array((1, 2.5), dtype=[("a", "i4"), ("b", "f8")]))
        assert isinstance(result, pa.Table)
        assert result.schema == pa.schema([("a", pa.int32()), ("b", pa.float64())])
        assert result.to_pylist() == [{"a": 1, "b": 2.5}]

    def test_a_dictionary_mixing_series_runs_python_converters_before_construction(self, tagging_converter):
        name, calls = tagging_converter
        schema = TableSchema(fields={"x": FieldDefinition(custom_cast=name)}, fields_match="open")
        data = {"x": [1, "2"], "s": pl.Series("s", [3, 4])}
        result = PydataIngress.convert(data, schema)
        assert isinstance(result, pl.DataFrame)
        assert result.to_dicts() == [{"x": "<1>", "s": 3}, {"x": "<2>", "s": 4}]
        assert calls == [1, "2"]

    def test_a_python_converter_may_read_a_native_series_column(self, tagging_converter):
        name, calls = tagging_converter
        schema = TableSchema(fields={"label": FieldDefinition(rename_from="s", custom_cast=name)}, fields_match="open")
        result = PydataIngress.convert({"x": [1.5, 2.5], "s": pl.Series("s", [3, 4])}, schema)
        assert result.to_dicts() == [{"x": 1.5, "label": "<3>"}, {"x": 2.5, "label": "<4>"}]
        assert calls == [3, 4]
