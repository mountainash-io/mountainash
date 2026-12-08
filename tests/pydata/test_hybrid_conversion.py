"""Routing of conversion tiers and the Narwhals-vectorized tier (TableSchema/FieldDefinition API).

The end-to-end behaviour of inline conformance is covered by ``test_inline_conform.py`` and
``test_inline_conform_shapes.py``.
"""
from __future__ import annotations

import polars as pl
import pyarrow as pa
import pytest

from mountainash.pydata.ingress.custom_type_helpers import (
    _apply_narwhals_custom_converters,
    separate_conversions,
    source_column_name,
)
from mountainash.pydata.ingress.pydata_ingress import PydataIngress
from mountainash.typespec.custom_types import CustomTypeRegistry, _register_standard_converters
from mountainash.typespec.spec import FieldDefinition, TableSchema
from mountainash.typespec.universal_types import UniversalType


def test_ingress_native_override_is_authoritative():
    from mountainash import MountainashDtype
    schema = TableSchema(fields={"id": FieldDefinition(dtype=MountainashDtype.I8, backend_type=pl.Int64)})
    with pytest.warns(UserWarning):
        out = PydataIngress.convert([{"id": 300}], schema)
    assert out.column("id").to_pylist() == [300]
    assert out.schema.field("id").type == pa.int64()


@pytest.fixture(autouse=True)
def ensure_standard_converters():
    """Ensure standard converters are registered before each test."""
    _register_standard_converters()


# ---------------------------------------------------------------------------


class TestSeparateConversions:
    """Tests for the standalone separate_conversions() function."""

    def test_native_integer(self):
        """A field with type=INTEGER and no custom_cast goes to native tier."""
        schema = TableSchema(fields={"id": FieldDefinition(type=UniversalType.INTEGER)})
        python_only, narwhals, native = separate_conversions(schema)
        assert "id" in native
        assert "id" not in python_only
        assert "id" not in narwhals

    def test_custom_safe_float_is_narwhals(self):
        """safe_float has a Narwhals converter → goes to narwhals tier."""
        schema = TableSchema(fields={
            "amount": FieldDefinition(type=UniversalType.ANY, custom_cast="safe_float"),
        })
        python_only, narwhals, native = separate_conversions(schema)
        assert "amount" in narwhals
        assert "amount" not in python_only
        assert "amount" not in native

    def test_no_cast_is_native(self):
        """Field with no cast type goes to native (nothing to do but pass through)."""
        schema = TableSchema(fields={"label": FieldDefinition(type=UniversalType.ANY)})
        python_only, narwhals, native = separate_conversions(schema)
        assert "label" in native
        assert "label" not in python_only
        assert "label" not in narwhals

    def test_mixed_routing(self):
        """Mixed schema routes each field to the correct tier, keyed by target name."""
        schema = TableSchema(
            fields={
                "amount": FieldDefinition(type=UniversalType.ANY, custom_cast="safe_float"),   # → narwhals
                "id": FieldDefinition(type=UniversalType.INTEGER),      # → native
                "tag": FieldDefinition(type=UniversalType.ANY, rename_from="label"),            # → native
            }
        )
        python_only, narwhals, native = separate_conversions(schema)

        assert "amount" in narwhals
        # tag is declared under its target name; its source column is "label"
        assert "tag" in native
        assert source_column_name("tag", native["tag"]) == "label"
        assert "id" in native
        assert len(python_only) == 0

    def test_fan_out_targets_keep_distinct_entries(self):
        """Two targets reading one source are both routed (neither replaces the other)."""
        schema = TableSchema(fields={
            "x": FieldDefinition(type=UniversalType.INTEGER, rename_from="raw"),
            "y": FieldDefinition(type=UniversalType.STRING, rename_from="raw"),
        })
        _, _, native = separate_conversions(schema)
        assert list(native) == ["x", "y"]

    def test_python_only_converter_goes_to_python_only(self):
        """A custom_cast with no Narwhals implementation goes to python_only."""
        # Register a Python-only converter for this test
        def _dummy(value, *, field_name=None):
            return value

        name = "_test_python_only_dummy_"
        if not CustomTypeRegistry.has_converter(name):
            CustomTypeRegistry.register(
                name=name,
                target_universal_type="string",
                python_converter=_dummy,
                description="Test Python-only converter",
            )

        try:
            schema = TableSchema(fields={"col": FieldDefinition(type=UniversalType.ANY, custom_cast=name)})
            python_only, narwhals, native = separate_conversions(schema)
            assert "col" in python_only
            assert "col" not in narwhals
            assert "col" not in native
        finally:
            CustomTypeRegistry.unregister(name)

    def test_tier_assignment(self):
        """separate_conversions routes safe_float to narwhals, integer to native."""
        schema = TableSchema(
            fields={
                "amount": FieldDefinition(type=UniversalType.ANY, custom_cast="safe_float"),
                "id": FieldDefinition(type=UniversalType.INTEGER),
                "tag": FieldDefinition(type=UniversalType.ANY, rename_from="label"),
            },
        )
        python_only, narwhals_custom, native = separate_conversions(schema)

        # safe_float is vectorized → narwhals tier
        assert "amount" in narwhals_custom

        # integer → native tier
        assert "id" in native

        # rename (source column is "label") → native tier, keyed by target
        assert "tag" in native

        # safe_float must NOT be in python_only
        assert "amount" not in python_only

# ---------------------------------------------------------------------------
# TestTier2NarwhalsVectorized
# ---------------------------------------------------------------------------


class TestTier2NarwhalsVectorized:
    """Tests for _apply_narwhals_custom_converters."""

    def test_safe_float_vectorized(self):
        """safe_float via Narwhals converts string column to Float64."""
        df = pl.DataFrame({"amount": ["1.5", "2.7", "10.0"]})
        definition = FieldDefinition(type=UniversalType.ANY, custom_cast="safe_float")
        narwhals_custom = {"amount": definition}
        result = _apply_narwhals_custom_converters(df, narwhals_custom)
        assert result["amount"].dtype == pl.Float64
        assert result["amount"].to_list() == [1.5, 2.7, 10.0]

    def test_safe_float_vectorized_with_none(self):
        """safe_float via Narwhals converts NaN values to None."""
        df = pl.DataFrame({"amount": ["1.5", None, "3.0"]})
        definition = FieldDefinition(type=UniversalType.ANY, custom_cast="safe_float")
        narwhals_custom = {"amount": definition}
        result = _apply_narwhals_custom_converters(df, narwhals_custom)
        assert result["amount"].dtype == pl.Float64
        vals = result["amount"].to_list()
        assert vals[0] == 1.5
        assert vals[1] is None
        assert vals[2] == 3.0

    def test_swapped_targets_read_unchanged_source_columns(self):
        df = pl.DataFrame({"a": ["1.5"], "b": ["2.5"]})
        narwhals_custom = {
            "a": FieldDefinition(rename_from="b", custom_cast="safe_float"),
            "b": FieldDefinition(rename_from="a", custom_cast="safe_float"),
        }
        result = _apply_narwhals_custom_converters(df, narwhals_custom)
        assert result["a"].to_list() == [2.5]
        assert result["b"].to_list() == [1.5]

    def test_fan_out_reads_the_original_source_for_each_target(self):
        df = pl.DataFrame({"raw": ["1.5"]})
        narwhals_custom = {
            "x": FieldDefinition(rename_from="raw", custom_cast="safe_float"),
            "y": FieldDefinition(rename_from="raw", custom_cast="safe_float"),
        }
        result = _apply_narwhals_custom_converters(df, narwhals_custom)
        assert result["x"].to_list() == [1.5]
        assert result["y"].to_list() == [1.5]
        assert result["raw"].to_list() == ["1.5"]
