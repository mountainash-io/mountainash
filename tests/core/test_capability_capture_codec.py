"""Lossless native capture encoding and consumer-facing decoding."""

from __future__ import annotations

import json

import pytest

from mountainash.core.capabilities.applicability import (
    Applicability,
    ApplicabilityResult,
    CoordinateConstraint,
    Region,
    prepare_environment,
)
from mountainash.core.capabilities.capture import (
    CapturedAddress,
    CapturedAssertion,
    Environment,
    EnvironmentCoordinate,
)
from mountainash.core.capabilities.declarations import (
    CapabilityInformation,
    CapabilityKey,
    QualifiedInformationKey,
    Selector,
)
from mountainash.core.capabilities.identity import Dialect, FamilyWide, Scope
from mountainash.core.capabilities.schema import (
    CapabilityLevel,
    Clause,
    ClauseOp,
    InformationLayer,
    Predicate,
)
from mountainash.core.constants import CONST_BACKEND
from mountainash.expressions.core.expression_system.function_keys.enums import FKEY_SUBSTRAIT_SCALAR_STRING as FK


def _authority(*, artifact: bytes = b"schema-v1") -> CapturedAddress:
    return CapturedAddress("fixture", "codec.py", "schema", artifact=artifact)


def _codec():
    from mountainash.core.capabilities.capture_codec import decode_capture, encode_capture

    return encode_capture, decode_capture


def test_encoder_rejects_payload_exceeding_its_decoder_wire_depth():
    from mountainash.core.capabilities.capture_codec import CaptureCodecError

    encode_capture, _ = _codec()
    value = None
    for _ in range(64):
        value = (value,)
    with pytest.raises(CaptureCodecError):
        encode_capture(value, authority=_authority())


def test_predicate_capture_preserves_typed_operands_and_native_identity():
    encode_capture, decode_capture = _codec()
    boolean_key = CapabilityKey(
        FK.CONTAINS, "needle", Selector("predicate", Predicate((Clause("needle", ClauseOp.EQ, True),)))
    )
    integer_key = CapabilityKey(
        FK.CONTAINS, "needle", Selector("predicate", Predicate((Clause("needle", ClauseOp.EQ, 1),)))
    )

    boolean = decode_capture(encode_capture(boolean_key, authority=_authority())).value
    integer = decode_capture(encode_capture(integer_key, authority=_authority())).value

    assert type(boolean) is CapabilityKey
    assert boolean.selector.value.clauses[0].operand is True
    assert integer.selector.value.clauses[0].operand == 1
    assert type(integer.selector.value.clauses[0].operand) is int
    assert boolean != integer


def test_qualified_information_key_retains_variant_scope_and_layer():
    encode_capture, decode_capture = _codec()
    local = CapabilityKey(FK.CONTAINS, "needle", variant="nullable")
    qualified = QualifiedInformationKey(
        Scope(CONST_BACKEND.IBIS, Dialect("ibis-duckdb")),
        local,
        InformationLayer.PUBLIC,
    )

    decoded = decode_capture(encode_capture(qualified, authority=_authority())).value

    assert type(decoded) is QualifiedInformationKey
    assert decoded.scope == qualified.scope
    assert decoded.local.variant == "nullable"
    assert decoded.layer is InformationLayer.PUBLIC


def test_family_and_dialect_scope_remain_distinct_native_authorities():
    encode_capture, decode_capture = _codec()
    local = CapabilityKey(FK.CONTAINS, "needle")
    family = Scope(CONST_BACKEND.IBIS, FamilyWide())
    dialect = Scope(CONST_BACKEND.IBIS, Dialect("ibis-duckdb"))

    family_key = decode_capture(
        encode_capture(QualifiedInformationKey(family, local, InformationLayer.NATIVE), authority=_authority())
    ).value
    dialect_key = decode_capture(
        encode_capture(QualifiedInformationKey(dialect, local, InformationLayer.NATIVE), authority=_authority())
    ).value

    assert type(family_key.scope.applicability) is FamilyWide
    assert family_key.scope.dialect is None
    assert dialect_key.scope.dialect == "ibis-duckdb"
    assert family_key != dialect_key


def test_unknown_environment_round_trip_keeps_native_applicability_indeterminate():
    encode_capture, decode_capture = _codec()
    environment = Environment((EnvironmentCoordinate("engine", "duckdb", None),))
    claim = Applicability((Region((CoordinateConstraint("engine", "duckdb", specifier=">=1"),)),))

    decoded = decode_capture(encode_capture(environment, authority=_authority())).value
    result = claim.match(prepare_environment(decoded, claim.requirements))

    assert type(decoded) is Environment
    assert decoded.coordinates[0].version is None
    assert result is ApplicabilityResult.INDETERMINATE


def test_repeated_retained_bytes_are_interned_and_restored_as_bytes():
    encode_capture, decode_capture = _codec()
    artifact = b"same immutable producer bytes"
    source = _authority(artifact=artifact)
    assertion = CapturedAssertion("capability", "native-key", "native-payload", source, (source,))

    wire = encode_capture(assertion, authority=source)
    envelope = json.loads(wire)
    decoded = decode_capture(wire)

    assert len(envelope["blobs"]) == 1
    assert decoded.authority.artifact == artifact
    assert type(decoded.authority.artifact) is bytes
    assert decoded.value.address.artifact == artifact
    assert decoded.value.reference_context[0].artifact == artifact
    assert decoded.value.address.artifact is decoded.authority.artifact


def test_capability_history_decodes_fact_payload_and_disposition_as_native_types():
    encode_capture, decode_capture = _codec()
    from mountainash.core.capabilities.retired import AssertionChange, ChangeDisposition
    from mountainash.core.capabilities.schema import CapabilityFact

    address = _authority()
    key = CapabilityKey(FK.CONTAINS, "needle")
    fact = CapabilityFact(FK.CONTAINS, "needle", CapabilityLevel.UNSUPPORTED, CONST_BACKEND.POLARS)
    prior = CapturedAssertion("capability", key, fact, address)
    change = AssertionChange(
        address,
        prior,
        ChangeDisposition.UPSTREAM_FIX,
        "2026-09-30T12:00:00+00:00",
        "Retained historical capability evidence",
    )

    decoded = decode_capture(encode_capture(change, authority=address)).value

    assert type(decoded) is AssertionChange
    assert decoded.disposition is ChangeDisposition.UPSTREAM_FIX
    assert type(decoded.prior.payload) is CapabilityFact
    assert decoded.prior.payload.operation_key is FK.CONTAINS
    assert decoded.prior.payload.level is CapabilityLevel.UNSUPPORTED


def test_decoded_qualified_key_is_accepted_by_native_catalogue_lookup():
    encode_capture, decode_capture = _codec()
    scope = Scope(CONST_BACKEND.POLARS, Dialect("polars"))
    local = CapabilityKey(FK.CONTAINS, "substring")
    information = CapabilityInformation(
        local,
        InformationLayer.NATIVE,
        CapabilityLevel.UNSUPPORTED,
        "native-only description",
        applicability=Applicability(),
    )
    from mountainash.core.capabilities.declarations import (
        BoundSegment,
        CapabilitySegment,
        Domain,
        FactSource,
        QualifiedInformation,
    )
    from mountainash.core.capabilities.capture import SourceOrigin

    key = QualifiedInformationKey(scope, local, InformationLayer.NATIVE)
    origin = SourceOrigin(
        "mountainash.expressions.backends.capabilities.polars.dialects.polars.substrait.string",
        scope,
        FactSource.SUBSTRAIT,
        Domain.STRING,
        "information[0]",
    )
    record = QualifiedInformation(key, information, (origin,))
    from types import MappingProxyType

    from mountainash.core.capabilities.catalogue import CatalogueCapture

    segment = BoundSegment(
        origin.module,
        scope,
        CapabilitySegment(Domain.STRING, information=(information,)),
    )
    catalogue = CatalogueCapture(frozenset({scope}), (segment,), MappingProxyType({record.key: record}), MappingProxyType({}))
    decoded_key = decode_capture(encode_capture(record.key, authority=_authority())).value

    assert catalogue.get(decoded_key) is record


def test_codec_rejects_unknown_python_objects_instead_of_importing_them():
    encode_capture, _ = _codec()

    with pytest.raises((TypeError, ValueError)):
        encode_capture(object(), authority=_authority())


def test_codec_does_not_accept_enum_authority_from_untrusted_python_class():
    from enum import Enum

    class UnregisteredAuthority(Enum):
        MEMBER = "member"

    encode_capture, _ = _codec()

    with pytest.raises((TypeError, ValueError)):
        encode_capture(UnregisteredAuthority.MEMBER, authority=_authority())


def test_decoder_rejects_malformed_payload_tag_instead_of_returning_partial_value():
    encode_capture, decode_capture = _codec()
    envelope = json.loads(encode_capture(Environment(), authority=_authority()))
    envelope["payload"] = {}

    with pytest.raises((TypeError, ValueError)):
        decode_capture(json.dumps(envelope).encode())


def test_codec_rejects_unsupported_versions_and_corrupt_blob_digest():
    encode_capture, decode_capture = _codec()
    envelope = json.loads(encode_capture(_authority(), authority=_authority()))
    envelope["schema_version"] = 999
    with pytest.raises((TypeError, ValueError)):
        decode_capture(json.dumps(envelope).encode())

    envelope = json.loads(encode_capture(_authority(), authority=_authority()))
    assert envelope["blobs"]
    digest = next(iter(envelope["blobs"]))
    envelope["blobs"][digest] = "00"
    with pytest.raises((TypeError, ValueError)):
        decode_capture(json.dumps(envelope).encode())


def test_invalid_json_duplicate_keys_are_rejected_at_decode_boundary():
    _, decode_capture = _codec()

    with pytest.raises((TypeError, ValueError)):
        decode_capture(b'{"schema_version":1,"schema_version":1,"authority":{},"payload":{},"blobs":[]}')


def test_point_observation_round_trip_keeps_native_association_and_unknown_coordinate():
    encode_capture, decode_capture = _codec()
    from mountainash.core.capabilities.identity import BackendIdentity
    from mountainash.core.capabilities.observations import (
        ObservationCapture,
        ObservationOutcome,
        PointObservation,
    )

    subject = QualifiedInformationKey(
        Scope(CONST_BACKEND.IBIS, Dialect("ibis-duckdb")),
        CapabilityKey(FK.CONTAINS, "needle"),
        InformationLayer.NATIVE,
    )
    point = PointObservation(
        "attempt-a/case",
        (subject,),
        BackendIdentity(CONST_BACKEND.IBIS, "ibis-duckdb"),
        InformationLayer.NATIVE,
        "call",
        _authority(),
        _authority(),
        Environment((EnvironmentCoordinate("package", "ibis", None),)),
        ObservationOutcome.PASS,
        (_authority(),),
    )

    from mountainash.core.capabilities.capture import SourceOrigin
    from mountainash.core.capabilities.declarations import Domain, FactSource, QualifiedInformation
    from mountainash.core.capabilities.observations import assess_observation

    claim = Applicability((Region((CoordinateConstraint("package", "ibis", specifier=">=1"),)),))
    assertion = CapabilityInformation(
        subject.local,
        InformationLayer.NATIVE,
        CapabilityLevel.UNSUPPORTED,
        "Historical native evidence",
        applicability=claim,
    )
    record = QualifiedInformation(
        subject,
        assertion,
        (
            SourceOrigin(
                "mountainash.expressions.backends.capabilities.ibis.dialects.ibis_duckdb.substrait.string",
                subject.scope,
                FactSource.SUBSTRAIT,
                Domain.STRING,
                "information[0]",
            ),
        ),
    )
    declaration = CapturedAssertion("capability", subject, record, _authority())
    assessment = assess_observation(point, declaration, assessed_by=_authority())
    history = ObservationCapture((point,), (assessment,))

    decoded = decode_capture(encode_capture(history, authority=_authority())).value

    assert decoded.observations[0].subjects == (subject,)
    assert decoded.assessments[0].applicability is ApplicabilityResult.INDETERMINATE
    assert decoded.for_declaration(declaration) == decoded.observations
