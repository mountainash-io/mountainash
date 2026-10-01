"""Immutable point observations and their native declaration assessments."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Literal, TypeAlias

from mountainash.core.capabilities.applicability import (
    ApplicabilityResult,
    prepare_environment,
)
from mountainash.core.capabilities.capture import (
    CapturedAddress,
    CapturedAssertion,
    Environment,
    require_immutable,
)
from mountainash.core.capabilities.declarations import (
    QualifiedCapabilityKey,
    QualifiedInformation,
    QualifiedInformationKey,
    QualifiedPolicy,
)
from mountainash.core.capabilities.gaps import GapKey
from mountainash.core.capabilities.identity import BackendIdentity, Dialect, Scope
from mountainash.core.capabilities.schema import (
    CompositionTarget,
    EntrypointStageTarget,
    ExternalEntrypointTarget,
    InformationLayer,
    OperationTarget,
    ProtocolMethodTarget,
    _validate_external_target_scope,
)
from mountainash.core.constants import CONST_BACKEND


ObservationSubject: TypeAlias = (
    OperationTarget
    | CompositionTarget
    | ProtocolMethodTarget
    | EntrypointStageTarget
    | ExternalEntrypointTarget
    | QualifiedCapabilityKey
    | QualifiedInformationKey
    | GapKey
)


class ObservationOutcome(str, Enum):
    """Result classification for a single observed witness, not a process."""

    PASS = "pass"
    FAIL = "fail"
    EXPECTED_LIMITATION = "expected_limitation"
    UNEXPECTED_IMPROVEMENT = "unexpected_improvement"
    SETUP_FAILURE = "setup_failure"
    INCONCLUSIVE = "inconclusive"
    SKIPPED = "skipped"


def _is_subject(value: object) -> bool:
    return type(value) in (
        OperationTarget,
        CompositionTarget,
        ProtocolMethodTarget,
        EntrypointStageTarget,
        ExternalEntrypointTarget,
        QualifiedCapabilityKey,
        QualifiedInformationKey,
        GapKey,
    )


def _validate_backend(backend: BackendIdentity) -> None:
    if type(backend) is not BackendIdentity:
        raise TypeError("observation requires BackendIdentity")
    if type(backend.family) is not CONST_BACKEND:
        raise TypeError("observation backend family must be CONST_BACKEND")
    if backend.dialect is not None and (type(backend.dialect) is not str or not backend.dialect):
        raise TypeError("observation backend dialect must be nonempty text or None")


def _declaration_record(declaration: CapturedAssertion) -> QualifiedInformation | QualifiedPolicy:
    if type(declaration) is not CapturedAssertion or declaration.family != "capability":
        raise TypeError("assessment requires a captured capability declaration")
    record = declaration.payload
    if type(record) is QualifiedInformation:
        if declaration.key != record.key:
            raise ValueError("captured information key disagrees with its native payload")
    elif type(record) is QualifiedPolicy:
        if declaration.key != record.key:
            raise ValueError("captured policy key disagrees with its native payload")
    else:
        raise TypeError("assessment requires native QualifiedInformation or QualifiedPolicy payload")
    return record


@dataclass(frozen=True)
class PointObservation:
    observation_id: str
    subjects: tuple[ObservationSubject, ...]
    backend: BackendIdentity
    layer: InformationLayer
    stage: str
    source: CapturedAddress
    oracle: CapturedAddress
    environment: Environment
    outcome: ObservationOutcome
    evidence_refs: tuple[CapturedAddress, ...]

    def __post_init__(self) -> None:
        if type(self.observation_id) is not str or not self.observation_id:
            raise ValueError("observation requires a stable nonempty ID")
        if type(self.subjects) is not tuple or not self.subjects or any(
            not _is_subject(subject) for subject in self.subjects
        ):
            raise TypeError("observation subjects require a nonempty immutable tuple of native subjects")
        _validate_backend(self.backend)
        if type(self.layer) is not InformationLayer:
            raise TypeError("observation layer must be InformationLayer")
        for subject in self.subjects:
            _validate_point_subject(subject, self.backend, self.layer)
        if type(self.stage) is not str or not self.stage:
            raise ValueError("observation stage must be nonempty text")
        if type(self.source) is not CapturedAddress or type(self.oracle) is not CapturedAddress:
            raise TypeError("observation source and oracle require captured addresses")
        if type(self.environment) is not Environment:
            raise TypeError("observation environment must be Environment")
        if type(self.outcome) is not ObservationOutcome:
            raise TypeError("observation outcome must be ObservationOutcome")
        if type(self.evidence_refs) is not tuple or any(
            type(reference) is not CapturedAddress for reference in self.evidence_refs
        ):
            raise TypeError("observation evidence references require an immutable address tuple")
        require_immutable(self)


@dataclass(frozen=True)
class DeclarationAssessment:
    observation_id: str
    declaration: CapturedAssertion
    applicability: ApplicabilityResult
    assessed_by: CapturedAddress
    kind: Literal["original", "reassessment"]

    def __post_init__(self) -> None:
        if type(self.observation_id) is not str or not self.observation_id:
            raise ValueError("assessment requires an observation ID")
        _declaration_record(self.declaration)
        if type(self.applicability) is not ApplicabilityResult:
            raise TypeError("assessment applicability must be ApplicabilityResult")
        if type(self.assessed_by) is not CapturedAddress:
            raise TypeError("assessment requires a captured assessor address")
        if type(self.kind) is not str or self.kind not in ("original", "reassessment"):
            raise ValueError("assessment kind must be original or reassessment")
        require_immutable(self)


@dataclass(frozen=True)
class ObservationCapture:
    observations: tuple[PointObservation, ...]
    assessments: tuple[DeclarationAssessment, ...]

    def __post_init__(self) -> None:
        if type(self.observations) is not tuple or any(
            type(observation) is not PointObservation for observation in self.observations
        ):
            raise TypeError("observation capture requires an immutable PointObservation tuple")
        if type(self.assessments) is not tuple or any(
            type(assessment) is not DeclarationAssessment for assessment in self.assessments
        ):
            raise TypeError("observation capture requires an immutable DeclarationAssessment tuple")
        observation_ids = tuple(observation.observation_id for observation in self.observations)
        if len(set(observation_ids)) != len(observation_ids):
            raise ValueError("duplicate observation ID")
        observations_by_id = {observation.observation_id: observation for observation in self.observations}
        for assessment in self.assessments:
            observation = observations_by_id.get(assessment.observation_id)
            if observation is None:
                raise ValueError("assessment refers to an unknown observation ID")
            record = _declaration_record(assessment.declaration)
            if not _subject_relevant(observation, record):
                raise ValueError("assessment declaration is unrelated to its observation")
        require_immutable(self)

    def for_declaration(self, declaration: CapturedAssertion) -> tuple[PointObservation, ...]:
        _declaration_record(declaration)
        observed_ids = {
            assessment.observation_id
            for assessment in self.assessments
            if assessment.declaration == declaration
        }
        return tuple(
            observation
            for observation in self.observations
            if observation.observation_id in observed_ids
        )


def _scope_relevant(scope: Scope, backend: BackendIdentity) -> bool:
    if scope.backend is not backend.family:
        return False
    return scope.dialect is None or scope.dialect == backend.dialect


def _validate_point_subject(
    subject: ObservationSubject,
    backend: BackendIdentity,
    layer: InformationLayer,
) -> None:
    if type(subject) is QualifiedInformationKey:
        if subject.layer is not layer:
            raise ValueError("qualified information subject layer disagrees with observation")
        if not _scope_relevant(subject.scope, backend):
            raise ValueError("qualified information subject scope disagrees with observation backend")
    elif type(subject) is QualifiedCapabilityKey:
        if not _scope_relevant(subject.scope, backend):
            raise ValueError("qualified capability subject scope disagrees with observation backend")
    elif type(subject) is GapKey:
        scope = subject.coverage_scope
        if type(scope) is Scope and not _scope_relevant(scope, backend):
            raise ValueError("scoped gap subject scope disagrees with observation backend")
    elif type(subject) is ExternalEntrypointTarget:
        if backend.dialect is None:
            raise ValueError("external target observation requires its exact native dialect")
        try:
            scope = Scope(backend.family, Dialect(backend.dialect))
            _validate_external_target_scope(subject, scope)
        except (TypeError, ValueError) as error:
            raise ValueError("external target identity disagrees with observation backend") from error


def _subject_relevant(
    observation: PointObservation,
    record: QualifiedInformation | QualifiedPolicy,
) -> bool:
    key = record.key
    if type(record) is QualifiedInformation:
        if key.layer is not observation.layer:
            return False
        if not _scope_relevant(key.scope, observation.backend):
            return False
        for subject in observation.subjects:
            if (
                type(subject) is QualifiedInformationKey
                and subject.local == key.local
                and subject.layer is key.layer
                and _scope_relevant(subject.scope, observation.backend)
            ):
                return True
            if (
                type(subject) is QualifiedCapabilityKey
                and subject.local == key.local
                and _scope_relevant(subject.scope, observation.backend)
            ):
                return True
        return False

    # Policy declarations govern Mountainash's public execution path.
    if observation.layer is not InformationLayer.PUBLIC or not _scope_relevant(key.scope, observation.backend):
        return False
    return any(
        type(subject) is QualifiedCapabilityKey
        and subject.local == key.local
        and _scope_relevant(subject.scope, observation.backend)
        for subject in observation.subjects
    )


def assess_observation(
    observation: PointObservation,
    declaration: CapturedAssertion,
    *,
    assessed_by: CapturedAddress,
    kind: Literal["original", "reassessment"] = "original",
) -> DeclarationAssessment:
    """Assess a relevant native declaration against the observed environment."""
    if type(observation) is not PointObservation:
        raise TypeError("assessment requires PointObservation")
    record = _declaration_record(declaration)
    if type(assessed_by) is not CapturedAddress:
        raise TypeError("assessment requires a captured assessor address")
    if type(kind) is not str or kind not in ("original", "reassessment"):
        raise ValueError("assessment kind must be original or reassessment")
    if not _subject_relevant(observation, record):
        raise ValueError("declaration is unrelated to the observed subject, layer, or backend")

    applicability = record.assertion.applicability
    result = applicability.match(prepare_environment(observation.environment, applicability.requirements))
    return DeclarationAssessment(observation.observation_id, declaration, result, assessed_by, kind)
