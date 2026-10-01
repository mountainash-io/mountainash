"""Point observations retain attempts and assess native declarations by snapshot."""

from dataclasses import replace

import pytest

from mountainash.core.capabilities.applicability import (
    Applicability,
    ApplicabilityResult,
    CoordinateConstraint,
    Region,
)
from mountainash.core.capabilities.capture import (
    CapturedAddress,
    CapturedAssertion,
    Environment,
    EnvironmentCoordinate,
    SourceOrigin,
)
from mountainash.core.capabilities.gaps import GapKey, InventoryWide
from mountainash.core.capabilities.declarations import (
    CapabilityInformation,
    CapabilityKey,
    Domain,
    FactSource,
    QualifiedInformation,
    QualifiedInformationKey,
    Selector,
)
from mountainash.core.capabilities.identity import BackendIdentity, Dialect, FamilyWide, Scope
from mountainash.core.capabilities.schema import (
    CapabilityLevel,
    EntrypointStage,
    ExternalCallableRef,
    ExternalEntrypointTarget,
    InformationLayer,
    OperationTarget,
)
from mountainash.core.constants import CONST_BACKEND
from mountainash.expressions.core.expression_system.function_keys.enums import (
    FKEY_SUBSTRAIT_SCALAR_STRING as FK_STR,
)
from mountainash.core.capabilities.observations import (
    DeclarationAssessment,
    ObservationCapture,
    ObservationOutcome,
    PointObservation,
    assess_observation,
)


def address(entry):
    return CapturedAddress("fixture", "case.py", entry, artifact=entry.encode())


def captured_declaration(specifier, *, scope=None, layer=InformationLayer.NATIVE, selector=None):
    scope = scope or Scope(CONST_BACKEND.IBIS, Dialect("ibis-duckdb"))
    local = CapabilityKey(FK_STR.CENTER, "length", selector or Selector())
    key = QualifiedInformationKey(scope, local, layer)
    assertion = CapabilityInformation(
        local,
        layer,
        CapabilityLevel.LITERAL_ONLY,
        "fixture claim",
        applicability=Applicability(
            (Region((CoordinateConstraint("package", "ibis", specifier=specifier),)),)
        ),
    )
    origin = SourceOrigin(
        "fixture.case", scope, FactSource.SUBSTRAIT, Domain.STRING, "claim", address(specifier)
    )
    record = QualifiedInformation(key, assertion, (origin,))
    return CapturedAssertion("capability", key, record, address(specifier))


def observation(*subjects, backend=None, layer=InformationLayer.NATIVE, environment=None):
    return PointObservation(
        "attempt-a/case",
        tuple(subjects),
        backend or BackendIdentity(CONST_BACKEND.IBIS, "ibis-duckdb"),
        layer,
        "call",
        address("source"),
        address("oracle"),
        environment or Environment((EnvironmentCoordinate("package", "ibis", "11.2"),)),
        ObservationOutcome.PASS,
        (address("result"),),
    )


def test_attempts_survive_and_reassessment_preserves_full_snapshot_history():
    old = captured_declaration(">=11,<13")
    new = captured_declaration(">=12,<13")
    first = observation(old.key)
    second = replace(
        first,
        observation_id="attempt-b/case",
        outcome=ObservationOutcome.FAIL,
        evidence_refs=(address("second-result"),),
    )
    original = tuple(
        assess_observation(item, old, assessed_by=address("assessor")) for item in (first, second)
    )
    revised = assess_observation(
        first, new, assessed_by=address("new-assessor"), kind="reassessment"
    )
    evidence = ObservationCapture((first, second), (*original, revised))

    assert evidence.for_declaration(old) == (first, second)
    assert evidence.for_declaration(new) == (first,)
    assert original[0].applicability.value == "applicable"
    assert revised.applicability.value == "not_applicable"
    assert first.outcome is ObservationOutcome.PASS


def test_open_target_observation_does_not_require_a_declaration():
    target = OperationTarget(FK_STR.CENTER)
    point = observation(target)

    assert point.subjects == (target,)
    assert ObservationCapture((point,), ()).for_declaration(captured_declaration("==11")) == ()


def test_overlapping_regions_assess_once_without_multiplying_point_evidence():
    declaration = captured_declaration("==11")
    record = declaration.payload
    overlapping = replace(
        declaration,
        payload=replace(
            record,
            assertion=replace(
                record.assertion,
                applicability=Applicability(
                    (
                        Region((CoordinateConstraint("package", "ibis", specifier=">=11"),)),
                        Region((CoordinateConstraint("package", "ibis", specifier="<12"),)),
                    )
                ),
            ),
        ),
    )
    point = observation(overlapping.key)

    assessment = assess_observation(point, overlapping, assessed_by=address("assessor"))
    evidence = ObservationCapture((point,), (assessment,))

    assert assessment.applicability.value == "applicable"
    assert evidence.for_declaration(overlapping) == (point,)


def test_rejects_unrelated_layer_selector_backend_and_inconsistent_capture():
    declaration = captured_declaration("==11")
    point = observation(declaration.key)

    with pytest.raises(ValueError):
        replace(point, layer=InformationLayer.PUBLIC)
    other_key = replace(declaration.key, local=replace(declaration.key.local, selector=Selector("exact", "x")))
    wrong_selector = replace(point, subjects=(other_key,))
    with pytest.raises(ValueError):
        replace(point, backend=BackendIdentity(CONST_BACKEND.POLARS, "polars"))

    with pytest.raises(ValueError):
        assess_observation(wrong_selector, declaration, assessed_by=address("assessor"))
    inconsistent = replace(declaration, key=other_key)
    with pytest.raises(ValueError):
        assess_observation(point, inconsistent, assessed_by=address("assessor"))


def test_family_declaration_matches_without_widening_observed_backend():
    family = Scope(CONST_BACKEND.IBIS, FamilyWide())
    declaration = captured_declaration("==11.*", scope=family)
    concrete_key = QualifiedInformationKey(
        Scope(CONST_BACKEND.IBIS, Dialect("ibis-duckdb")),
        declaration.key.local,
        declaration.key.layer,
    )
    point = observation(concrete_key)

    assessment = assess_observation(point, declaration, assessed_by=address("assessor"))

    assert point.backend == BackendIdentity(CONST_BACKEND.IBIS, "ibis-duckdb")
    assert assessment.applicability.value == "applicable"


def test_observation_capture_rejects_duplicate_ids_and_dangling_assessments():
    declaration = captured_declaration("==11")
    point = observation(declaration.key)
    assessment = assess_observation(point, declaration, assessed_by=address("assessor"))

    with pytest.raises(ValueError):
        ObservationCapture((point, point), ())
    with pytest.raises(ValueError):
        ObservationCapture((point,), (replace(assessment, observation_id="missing"),))


def test_observation_capture_rejects_assessment_for_unrelated_same_id_observation():
    declaration = captured_declaration("==11")
    point = observation(declaration.key)
    assessment = DeclarationAssessment(
        point.observation_id,
        declaration,
        ApplicabilityResult.APPLICABLE,
        address("assessor"),
        "original",
    )
    unrelated = observation(OperationTarget(FK_STR.CENTER))

    with pytest.raises(ValueError):
        ObservationCapture((unrelated,), (assessment,))


def test_point_observation_validates_scoped_gap_and_external_target_identity():
    ibis_scope = Scope(CONST_BACKEND.IBIS, Dialect("ibis-duckdb"))
    scoped_gap = GapKey(
        "fixture",
        OperationTarget(FK_STR.CENTER),
        "unverified obligation",
        ibis_scope,
    )
    polars = BackendIdentity(CONST_BACKEND.POLARS, "polars")

    with pytest.raises(ValueError):
        observation(scoped_gap, backend=polars)

    wide_gap = GapKey(
        "fixture",
        OperationTarget(FK_STR.CENTER),
        "unverified obligation",
        InventoryWide(),
    )
    assert observation(wide_gap, backend=polars).subjects == (wide_gap,)

    external = ExternalEntrypointTarget(
        ExternalCallableRef("ibis.backends.duckdb", "Backend.create_table"),
        EntrypointStage.CONSTRUCTION,
    )
    with pytest.raises(ValueError):
        observation(external, backend=polars)
