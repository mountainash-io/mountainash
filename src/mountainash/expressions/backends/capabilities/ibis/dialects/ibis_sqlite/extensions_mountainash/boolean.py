"""Scope-owned capability declarations; import-safe data only."""

from __future__ import annotations

from mountainash.core.capabilities.applicability import unbounded
from mountainash.core.capabilities.declarations import (
    CapabilityInformation,
    CapabilityKey,
    CapabilityPolicyRule,
    CapabilitySegment,
    Domain,
    QualifiedInformationKey,
    Selector,
)
from mountainash.core.capabilities.identity import Dialect, Scope
from mountainash.core.constants import CONST_BACKEND
from mountainash.core.capabilities.schema import (
    CapabilityLevel, Clause, ClauseOp, InformationLayer, PolicyAction, PolicyConsumer, Predicate,
)
from mountainash.expressions.core.expression_system.function_keys.enums import FKEY_MOUNTAINASH_SCALAR_BOOLEAN

_SCOPE = Scope(CONST_BACKEND.IBIS, Dialect("ibis-sqlite"))
_KEY = CapabilityKey(
    operation=FKEY_MOUNTAINASH_SCALAR_BOOLEAN.PARSE_TOKENS,
    subject="failure_behavior",
    selector=Selector(
        kind="predicate",
        value=Predicate(clauses=(Clause(path="failure_behavior", op=ClauseOp.EQ, operand="throw"),)),
    ),
)
_MESSAGE = (
    "ibis-sqlite cannot enforce throw-on-invalid boolean tokens: SQLite CAST maps unrecognised text "
    "to a value instead of failing (known-divergences: SQLite CAST leniency)."
)

SEGMENT = CapabilitySegment(
    domain=Domain.BOOLEAN,
    information=(
        CapabilityInformation(
            key=_KEY,
            level=CapabilityLevel.UNSUPPORTED,
            message=_MESSAGE,
            workaround="Use the null failure policy (data_type: discard_value) or convert on another backend",
            layer=InformationLayer.NATIVE,
            applicability=unbounded,
        ),
    ),
    policies=(
        CapabilityPolicyRule(
            key=_KEY,
            level=CapabilityLevel.UNSUPPORTED,
            message=_MESSAGE,
            consumer=PolicyConsumer.GATE,
            action=PolicyAction.BLOCK,
            information=QualifiedInformationKey(_SCOPE, _KEY, InformationLayer.NATIVE),
            applicability=unbounded,
        ),
    ),
)
