"""Standalone validation-source preparation (spec section 6, Task 6).

``ValidationRunner.validate_relation()`` used to collapse the (possibly
conform-laden) plan via ``Relation.collect(unwrap=False)`` -- a generic
``NATIVE_COLLECT`` purpose that leaves an Ibis source ``DEFERRED``, so every
per-check executor re-executed the whole query plan from scratch. This
module compiles the relation exactly once and materializes it with the
dedicated ``VALIDATION_SOURCE`` purpose instead, which forces an Ibis table
eager via a single owned copy, held by the caller's
``MaterializationScope``.

The shared logical-terminal snapshot (Tasks 3/4) is resolved with
``StructuredActionConsumer.VALIDATION`` on first demand only (249 F1):
every value check, the transported ``required`` interception, identity and
uniqueness read the same decoded logical values and row ordinals, and a run
with no such consumer never moves the source into Python.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from mountainash.core.errors import BackendConversionError

if TYPE_CHECKING:
    from mountainash.conform.structured_transport import StructuredFieldPlanMap
    from mountainash.relations import Relation
    from mountainash.relations.core.logical_snapshot import (
        LogicalTerminalSnapshot,
        ResolvedLogicalSnapshot,
    )
    from mountainash.relations.core.materialization import (
        MaterializationScope,
        NativeExecutionValue,
    )
    from mountainash.core.capabilities.policy import _ExecutionContext
    from mountainash.relations.dag.materialization import DAGMaterializationSession

__all__ = [
    "PreparedValidationInput",
    "assert_prepared_identity",
    "prepare_validation_input",
    "prepare_validation_input_from_session",
]


@dataclass(frozen=True)
class PreparedValidationInput:
    """One compiled-once, materialized-once validation source (spec section 6).

    ``snapshot`` and ``logical_snapshot`` are built on first access and
    memoised, including a failure: one attempt per prepared source. Access
    them only while the owning scope is open.
    """

    relation: "Relation"
    native: "NativeExecutionValue"
    structured_field_plans: "StructuredFieldPlanMap"
    execution_context: "_ExecutionContext"

    def _view(self) -> "tuple[LogicalTerminalSnapshot, ResolvedLogicalSnapshot]":
        outcome = self.__dict__.get("_outcome")
        if outcome is None:
            try:
                outcome = (True, _build_snapshot(self.native, self.structured_field_plans))
            except Exception as exc:  # noqa: BLE001 — memoised, re-raised to each consumer
                outcome = (False, exc)
            object.__setattr__(self, "_outcome", outcome)
        built, value = outcome
        if not built:
            raise value
        return value

    @property
    def snapshot(self) -> "LogicalTerminalSnapshot":
        return self._view()[0]

    @property
    def logical_snapshot(self) -> "ResolvedLogicalSnapshot":
        return self._view()[1]


def assert_prepared_identity(native: "NativeExecutionValue", value: Any) -> None:
    """Re-verify *value*'s independently detected backend identity matches
    *native*'s recorded ``value_identity``.

    The recorded identity is authoritative -- this independent
    :func:`~mountainash.core.backend_detection.native_identity`
    re-check is only a consistency assertion, never a second source of
    truth.
    """
    from mountainash.core.backend_detection import native_identity

    detected = native_identity(value)
    if detected != native.value_identity:
        raise BackendConversionError(
            "prepared validation input's independently detected backend "
            "identity diverges from its recorded native.value_identity",
            boundary_key=None,
            source_family=str(native.value_identity.family),
            source_dialect=native.value_identity.dialect,
            destination_family=str(detected.family),
            destination_dialect=detected.dialect,
            source_type=type(value).__name__,
            route="assert_prepared_identity",
            reason=(
                "materialize_native()'s recorded value_identity must match "
                "an independent native_identity() re-check"
            ),
        )


def _normalize_invalid_structured_values(
    logical_snapshot: "ResolvedLogicalSnapshot",
    structured_field_plans: "StructuredFieldPlanMap",
) -> "ResolvedLogicalSnapshot":
    """Map the conform layer's ``InvalidStructuredValue`` sentinel to
    validation's own ``INVALID_VALUE`` sentinel (spec 12.2) -- the one
    boundary crossing from the relations layer's structured-transport
    domain into the validation layer's logical-value domain, so every
    check, identity, and uniqueness consumer recognizes an unresolved
    ``coerce`` value via a single ``is INVALID_VALUE`` check instead of
    each learning the conform-layer sentinel too."""
    import dataclasses
    from types import MappingProxyType

    from mountainash.conform.structured_transport import INVALID_STRUCTURED_VALUE
    from mountainash.validation.value import INVALID_VALUE

    normalized = dict(logical_snapshot.logical_columns)
    for field_name in structured_field_plans:
        column = normalized.get(field_name)
        if column is None or INVALID_STRUCTURED_VALUE not in column:
            continue
        normalized[field_name] = tuple(
            INVALID_VALUE if value is INVALID_STRUCTURED_VALUE else value for value in column
        )
    return dataclasses.replace(logical_snapshot, logical_columns=MappingProxyType(normalized))


def _build_snapshot(
    native: "NativeExecutionValue",
    structured_field_plans: "StructuredFieldPlanMap",
) -> "tuple[LogicalTerminalSnapshot, ResolvedLogicalSnapshot]":
    """The shared physical snapshot, resolved for validation consumers.

    Built by the first consumer that needs local values; every later
    consumer reads through it. The read is recorded as a ``result_fetch``
    when it executes (an Ibis or lazy value), not when it reads an
    already-eager frame.
    """
    from mountainash.conform.structured_transport import StructuredActionConsumer
    from mountainash.relations.core.execution.observation import is_unexecuted, record
    from mountainash.relations.core.logical_snapshot import (
        logical_terminal_snapshot,
        resolve_logical_snapshot,
    )

    if is_unexecuted(native.value):
        identity = native.value_identity
        record("result_fetch", identity.family, identity.dialect)
    snapshot = logical_terminal_snapshot(native)
    logical_snapshot = resolve_logical_snapshot(
        snapshot, structured_field_plans, consumer=StructuredActionConsumer.VALIDATION
    )
    logical_snapshot = _normalize_invalid_structured_values(
        logical_snapshot, structured_field_plans
    )
    return snapshot, logical_snapshot


def prepare_validation_input(
    relation: "Relation | Any",
    *,
    backend: str | None = None,
    scope: "MaterializationScope",
    execution_context: "_ExecutionContext",
) -> PreparedValidationInput:
    """Compile *relation* once and materialize it with the dedicated
    ``VALIDATION_SOURCE`` purpose (spec section 6).

    An Ibis source is forced eager via exactly one owned copy, held
    by *scope*, so every downstream check executor reuses the same
    materialized result instead of re-executing the whole query plan once
    per check. Local values (the logical-terminal snapshot) are read only
    when a consumer asks for them.
    """
    from mountainash.core.capabilities.identity import BackendIdentity
    from mountainash.relations import Relation
    from mountainash.relations import relation as as_relation
    from mountainash.core.backend_detection import native_identity
    from mountainash.core.types import is_ibis_table
    from mountainash.relations.core.materialization import (
        ExecutionForm,
        MaterializationPurpose,
        NativeExecutionValue,
        materialize_native,
    )

    rel = relation if isinstance(relation, Relation) else as_relation(relation)
    from mountainash.relations.core.execution.preparation import ExecutionPhase, prepare_execution
    from mountainash.relations.core.owned_copy import require_copy_idle, reusable_snapshot_leaf

    dag = getattr(rel, "_dag", None)
    prepared = prepare_execution(
        rel._node, phase=ExecutionPhase.EXPLAIN, target=backend,
        identity_resolver=(lambda name: dag.relations[name]._node) if dag is not None else None,
        execution_context=execution_context,
    )
    require_copy_idle(prepared.locations[prepared.root_key].connection)
    result, visitor = rel._compile_and_execute_with_visitor(
        target=backend, execution_context=execution_context,
    )
    compiler_identity = BackendIdentity(visitor.backend.backend_type, visitor.backend.dialect)
    leaf = None if prepared.root_key in prepared.transfers else reusable_snapshot_leaf(rel._node)
    if leaf is not None:
        # An untouched snapshot at its own location is already prepared.
        native = NativeExecutionValue(
            leaf, compiler_identity, native_identity(leaf),
            ExecutionForm.DEFERRED if is_ibis_table(leaf) else ExecutionForm.EAGER,
            target=visitor.execution_context.target,
        )
    else:
        residue_checks = visitor.terminal_residue_checks()
        if residue_checks:
            # A conform's typed value checks (text, float and integer range) are markers on the result: discharge them
            # while the source is prepared, so a failing value is never validated as its in-range stand-in.
            from dataclasses import replace

            from mountainash.core.limitations import enrich_materialization

            materialized: list[Any] = []

            def _materialize() -> Any:
                native_value = materialize_native(
                    result, compiler_identity, MaterializationPurpose.VALIDATION_SOURCE,
                    execution_context=visitor.execution_context, scope=scope,
                )
                materialized.append(native_value)
                return native_value.value

            frame = enrich_materialization(
                visitor.backend, _materialize,
                diagnostic_trace=visitor._active_diagnostic_trace(),
                residue_checks=residue_checks,
                execution_context=visitor.execution_context,
            )
            native = replace(materialized[0], value=frame)
        else:
            native = materialize_native(
                result, compiler_identity, MaterializationPurpose.VALIDATION_SOURCE,
                execution_context=visitor.execution_context, scope=scope,
            )
    assert_prepared_identity(native, native.value)
    return PreparedValidationInput(
        relation=as_relation(native.value),
        native=native,
        structured_field_plans=visitor.structured_field_plans,
        execution_context=visitor.execution_context,
    )


def prepare_validation_input_from_session(
    session: "DAGMaterializationSession", name: str
) -> PreparedValidationInput:
    """Build a :class:`PreparedValidationInput` for a DAG-registered *name*
    from an already-shared :class:`~mountainash.relations.dag.materialization.DAGMaterializationSession`
    (Task 8, spec section 10/18: "the Unit D node transform hook for
    planned resources").

    Unlike :func:`prepare_validation_input`, this never *compiles* *name*
    itself -- ``session.compile_registered()`` already compiles and
    materializes it (memoized, shared with every other consumer in the
    same session: a dependency, another planned resource's foreign-key
    reference, ...), so multiple validated resources referencing the same
    upstream DAG relation share one compile instead of each re-running
    ``prepare_validation_input()`` independently.

    A Polars/Narwhals DAG-canonical native intentionally stays lazy (spec
    10.2/10.4's documented lazy-when-possible contract, so Polars' own
    optimizer can fuse shared subexpressions); a keyed/row identity check
    and a logical-terminal snapshot both need concrete columns, so
    ``session.validation_native()`` forces exactly one ``.collect()`` on
    top of that shared canonical value the first time *name* is
    validated, memoized per name -- an Ibis DAG-canonical native is
    already forced eager via an owned copy at DAG_CANONICAL compile time
    (spec 10.2) and passes through unchanged.
    """
    from mountainash.relations import relation as as_relation

    native, visitor = session.validation_native(name)
    assert_prepared_identity(native, native.value)
    return PreparedValidationInput(
        relation=as_relation(native.value),
        native=native,
        structured_field_plans=visitor.structured_field_plans,
        execution_context=visitor.execution_context,
    )
