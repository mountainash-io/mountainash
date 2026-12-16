"""Custom-cast field rename handling in egress (the conform projection and the deferred converters)."""
from __future__ import annotations

from dataclasses import make_dataclass

import polars as pl
import pytest

import mountainash as ma
from mountainash.pydata.egress.egress_helpers import apply_native_conversions_for_egress
from mountainash.pydata.egress.egress_pydata import PythonColumns
from mountainash.typespec.custom_types import CustomTypeRegistry
from mountainash.typespec.spec import FieldDefinition, TableSchema
from mountainash.typespec.universal_types import UniversalType


@pytest.fixture(autouse=True)
def register_test_converter():
    """Register a simple non-vectorized (Python-only) converter for tests."""
    name = "_test_upper"
    if not CustomTypeRegistry.has_converter(name):
        CustomTypeRegistry.register(
            name=name,
            target_universal_type="string",
            python_converter=lambda v, **_: str(v).upper() if v is not None else v,
            narwhals_converter=None,
            description="Test converter: upper-case string",
        )
    yield
    CustomTypeRegistry.unregister(name)


def converted(df, schema):
    source, python_only = apply_native_conversions_for_egress(df, schema)
    return PythonColumns.of(source), python_only


class TestCustomCastRename:
    def test_custom_field_with_rename_gets_renamed(self):
        """A custom-cast field (python-only) whose source differs from its name should be renamed."""
        df = pl.DataFrame({"raw_val": ["hello", "world"]})
        schema = TableSchema(fields={
            "val": FieldDefinition(type=UniversalType.STRING, rename_from="raw_val", custom_cast="_test_upper"),
        })
        columns, python_only = converted(df, schema)
        assert columns.names == ("val",)
        # The deferred python-only conversions are keyed by the target name.
        assert set(python_only) == {"val"}

    def test_custom_field_without_rename_unchanged(self):
        """A custom-cast field whose source is its own name needs no rename."""
        df = pl.DataFrame({"val": ["hello", "world"]})
        schema = TableSchema(fields={"val": FieldDefinition(type=UniversalType.STRING, custom_cast="_test_upper")})
        columns, _ = converted(df, schema)
        assert columns.names == ("val",)

    def test_mixed_native_and_custom_with_renames(self):
        """Native fields go through conform; custom fields get rename-only projections."""
        df = pl.DataFrame({"raw_id": ["1", "2"], "raw_label": ["hello", "world"]})
        schema = TableSchema(fields={
            "id": FieldDefinition(type=UniversalType.INTEGER, rename_from="raw_id"),
            "label": FieldDefinition(
                type=UniversalType.STRING, rename_from="raw_label", custom_cast="_test_upper",
            ),
        })
        columns, _ = converted(df, schema)
        assert dict(zip(columns.names, columns.values)) == {"id": [1, 2], "label": ["hello", "world"]}

    def test_rename_projection_does_not_mutate_declarations(self):
        """The rename-only projection is a copy; the caller's custom_cast survives."""
        df = pl.DataFrame({"raw_val": ["hello"]})
        label = FieldDefinition(type=UniversalType.STRING, rename_from="raw_val", custom_cast="_test_upper")
        schema = TableSchema(fields={"val": label})
        _, python_only = apply_native_conversions_for_egress(df, schema)
        assert schema.fields["val"] is label
        assert label.custom_cast == "_test_upper"
        assert python_only["val"].custom_cast == "_test_upper"

    @pytest.mark.parametrize("rename", [False, True])
    def test_custom_conversion_receives_uncast_source_with_native_fanout(self, rename):
        target = "label" if rename else "raw"
        definition = FieldDefinition(
            type=UniversalType.INTEGER, custom_cast="_test_upper", rename_from="raw" if rename else None,
        )
        schema = TableSchema(fields={
            target: definition,
            "id": FieldDefinition(type=UniversalType.INTEGER, rename_from="raw"),
        }, fields_match="open")
        record = make_dataclass("Out", [("keep", str), (target, str), ("id", int)])
        result = ma.relation(pl.DataFrame({"keep": ["K"], "raw": ["001"]})).to_dataclasses(
            record, spec=schema, auto_derive_schema=False,
        )
        assert [(row.keep, getattr(row, target), row.id) for row in result] == [("K", "001", 1)]
        assert definition.custom_cast == "_test_upper"
        assert definition.type is UniversalType.INTEGER
