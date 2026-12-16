"""GEOJSON fields validate their values on non-empty data (backlog 404).

Conform passes GeoJSON JSON text through (struct sources are serialized on Polars); the ``<field>_type_format`` and
``<field>_geojson`` checks decode that text with conform's strict structured loader
(unique object keys, finite numbers, object root) before judging it. Valid values pass,
invalid ones fail with row-level failure cases, undecodable text fails ``type_format`` and
is unknown to the other value checks, and null passes.

Two levels are tested. The value rules run on every backend over a text column, with no
conform step. The compiled datacontract also runs conform, which passes GEOJSON text through
unchanged on every backend; the checks decode it.
"""
from __future__ import annotations

import pytest

import mountainash as ma
from fixtures.backend_registry import ALL_BACKENDS
from mountainash.datacontracts import compile_datacontract
from mountainash.typespec import UniversalType
from mountainash.validation import ValidationRunner, ValueRule, ValueValidatorKey

VALID = '{"type":"Point","coordinates":[1.0,2.0]}'
INVALID = '{"type":"Point"}'
NOT_JSON = "not json"
DUPLICATE_KEYS = '{"type":"Point","type":"Point","coordinates":[1,2]}'
TOPOLOGY = '{"type":"Topology","objects":{},"arcs":[]}'
CLOCKWISE = '{"type":"Polygon","coordinates":[[[0,0],[0,1],[1,1],[1,0],[0,0]]]}'
COUNTER_CLOCKWISE = '{"type":"Polygon","coordinates":[[[0,0],[1,0],[1,1],[0,1],[0,0]]]}'


def _counts(frame, validator, options):
    rule = ValueRule(id="r", fields=["area"], validator=validator, options=options)
    result = ValidationRunner().validate_relation(ma.relation(frame), [rule])
    summary = result.check_summaries.to_dicts()[0]
    return summary, result


def _failed_values(failure_cases):
    """The ``area`` text of each failure case row (one row per diagnostic)."""
    return failure_cases["row"].struct.field("area").to_list()


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
class TestValueRulesDecodeText:
    def test_geojson_valid_invalid_null_and_undecodable(self, backend_name, backend_factory):
        frame = backend_factory.create(
            {"area": [VALID, INVALID, None, NOT_JSON, DUPLICATE_KEYS]}, backend_name
        )

        summary, result = _counts(frame, ValueValidatorKey.GEOJSON, {})

        assert summary["pass_count"] == 2  # VALID and null
        assert summary["fail_count"] == 1  # INVALID
        assert summary["unknown_count"] == 2  # NOT_JSON and DUPLICATE_KEYS never decode
        assert set(_failed_values(result.failure_cases)) == {INVALID}

    def test_type_format_geojson_requires_decodable_objects(self, backend_name, backend_factory):
        frame = backend_factory.create(
            {"area": [VALID, INVALID, None, NOT_JSON, DUPLICATE_KEYS]}, backend_name
        )

        summary, result = _counts(frame, ValueValidatorKey.TYPE_FORMAT, {"type": "geojson"})

        assert summary["fail_count"] == 2  # NOT_JSON and DUPLICATE_KEYS
        assert summary["pass_count"] == 3  # VALID, INVALID (still an object) and null
        assert sorted(set(_failed_values(result.failure_cases))) == sorted([NOT_JSON, DUPLICATE_KEYS])

    def test_winding_reads_decoded_values(self, backend_name, backend_factory):
        frame = backend_factory.create(
            {"area": [COUNTER_CLOCKWISE, CLOCKWISE, NOT_JSON]}, backend_name
        )

        summary, _ = _counts(frame, ValueValidatorKey.GEOJSON_WINDING, {})

        assert summary["pass_count"] == 1
        assert summary["fail_count"] == 1
        assert summary["unknown_count"] == 1

    def test_topojson_valid_invalid_and_undecodable(self, backend_name, backend_factory):
        frame = backend_factory.create({"area": [TOPOLOGY, INVALID, NOT_JSON]}, backend_name)

        summary, _ = _counts(frame, ValueValidatorKey.TOPOJSON, {})

        assert summary["pass_count"] == 1
        assert summary["fail_count"] == 1
        assert summary["unknown_count"] == 1


def _contract_summaries(backend_name, backend_factory, values):
    schema = ma.TableSchema(
        fields={"area": ma.FieldDefinition(type=UniversalType.GEOJSON)}
    )
    frame = backend_factory.create({"area": values}, backend_name)
    result = ValidationRunner().validate_relation(
        ma.relation(frame), plan=compile_datacontract(schema)
    )
    return {row["check_id"]: row for row in result.check_summaries.to_dicts()}, result


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
class TestCompiledDatacontract:
    def test_valid_geojson_passes_type_format_and_geojson(self, backend_name, backend_factory):
        summaries, result = _contract_summaries(backend_name, backend_factory, [VALID, VALID])

        assert summaries["area_type_format"]["status"] == "passed"
        assert summaries["area_geojson"]["status"] == "passed"
        assert summaries["area_geojson"]["pass_count"] == 2
        assert result.failure_cases.height == 0

    def test_invalid_geojson_fails_with_a_row_level_failure_case(
        self, backend_name, backend_factory
    ):
        summaries, result = _contract_summaries(backend_name, backend_factory, [VALID, INVALID])

        assert summaries["area_type_format"]["status"] == "passed"
        assert summaries["area_geojson"]["status"] == "failed"
        assert summaries["area_geojson"]["fail_count"] == 1
        failing = result.failure_cases.filter(result.failure_cases["check_id"] == "area_geojson")
        assert failing.height >= 1
        assert set(_failed_values(failing)) == {INVALID}

    def test_null_passes(self, backend_name, backend_factory):
        summaries, _ = _contract_summaries(backend_name, backend_factory, [VALID, None])

        assert summaries["area_type_format"]["status"] == "passed"
        assert summaries["area_geojson"]["status"] == "passed"


STRUCT_ROWS = [{"type": "Point", "coordinates": [1.0, 2.0]}, None]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_struct_source_serializes_on_polars_and_is_a_declared_refusal_elsewhere(
    backend_name, backend_factory
):
    """Struct-typed GEOJSON sources are serialized to JSON text on Polars only.

    Every other backend refuses through the declared GATE/BLOCK capability on
    ``serialize_geojson`` (public information, no backend-raised error).
    """
    schema = ma.TableSchema(
        fields={"area": ma.FieldDefinition(type=UniversalType.GEOJSON)}
    )
    from ibis.common.exceptions import UnsupportedBackendType

    from fixtures.call_expectations import expect_call_failure

    with expect_call_failure(
        when=backend_name == "ibis-sqlite",
        errors=(UnsupportedBackendType,),
        reason="ibis-sqlite has no struct type, so a struct source cannot exist (intrinsic)",
    ):
        frame = backend_factory.create({"area": STRUCT_ROWS}, backend_name)

        def run():
            return ValidationRunner().validate_relation(
                ma.relation(frame), plan=compile_datacontract(schema)
            )

        if backend_name in ("polars", "polars-lazy"):
            summaries = {r["check_id"]: r for r in run().check_summaries.to_dicts()}
            assert summaries["area_type_format"]["status"] == "passed"
            assert summaries["area_geojson"]["status"] == "passed"
            return
        errors = {r["check_id"]: r["error"] for r in run().check_summaries.to_dicts()}
        with expect_call_failure(
            when=backend_name in ("pandas", "narwhals-pandas"),
            errors=(AssertionError,),
            reason="pandas object columns carry no struct shape evidence: "
            "UnresolvedSourceTypeError precedes the serialize_geojson gate",
        ):
            assert errors["area_type_format"] is not None
            assert errors["area_type_format"].startswith("BackendCapabilityError:"), errors


# -- GEOJSON embedded as an object inside OBJECT / ARRAY text (backlog 404) ----

def _embedded_summaries(backend_name, backend_factory, field, texts):
    schema = ma.TableSchema(fields_match="open", fields={"payload": field})
    frame = backend_factory.create({"payload": texts}, backend_name)
    result = ValidationRunner().validate_relation(
        ma.relation(frame), plan=compile_datacontract(schema)
    )
    return {r["check_id"]: r for r in result.check_summaries.to_dicts()}, result


_SHAPE_OBJECT = ma.FieldDefinition(
    type=UniversalType.OBJECT,
    fields={"shape": ma.FieldDefinition(type=UniversalType.GEOJSON)},
)
_SHAPE_ARRAY = ma.FieldDefinition(
    type=UniversalType.ARRAY, element=ma.FieldDefinition(type=UniversalType.GEOJSON)
)


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
class TestEmbeddedGeojsonObjects:
    def test_object_text_with_valid_and_null_members_passes(self, backend_name, backend_factory):
        summaries, result = _embedded_summaries(
            backend_name, backend_factory, _SHAPE_OBJECT,
            ['{"shape": {"type":"Point","coordinates":[1,2]}}', '{"shape": null}'],
        )

        assert summaries["payload_type_format"]["status"] == "passed"
        assert summaries["payload_nested"]["status"] == "passed"
        assert result.failure_cases.height == 0

    def test_object_text_with_invalid_member_fails_at_the_member_path(
        self, backend_name, backend_factory
    ):
        summaries, result = _embedded_summaries(
            backend_name, backend_factory, _SHAPE_OBJECT,
            ['{"shape": {"type":"Point","coordinates":[1,2]}}', '{"shape": {"type":"Point"}}'],
        )

        assert summaries["payload_nested"]["status"] == "failed"
        cases = result.failure_cases.filter(result.failure_cases["check_id"] == "payload_nested")
        assert cases.height >= 1
        assert all(path.startswith("/shape") for path in cases["instance_path"].to_list())

    def test_array_text_with_geojson_elements(self, backend_name, backend_factory):
        summaries, result = _embedded_summaries(
            backend_name, backend_factory, _SHAPE_ARRAY,
            ['[{"type":"Point","coordinates":[1,2]}, null]', '[{"type":"Point"}]'],
        )

        assert summaries["payload_nested"]["status"] == "failed"
        cases = result.failure_cases.filter(result.failure_cases["check_id"] == "payload_nested")
        assert cases.height >= 1
        assert all(path.startswith("/0") for path in cases["instance_path"].to_list())
