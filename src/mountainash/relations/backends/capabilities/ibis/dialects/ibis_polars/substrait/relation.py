"""Scope-owned capability declarations; import-safe data only."""

from __future__ import annotations

from mountainash.core.capabilities.applicability import unbounded
from mountainash.core.capabilities.declarations import (
    CapabilityInformation,
    CapabilityKey,
    CapabilityPolicyRule,
    CapabilitySegment,
    Domain,
    Selector,
)
from mountainash.core.capabilities.schema import (
    CapabilityLevel,
    Clause,
    ClauseOp,
    InformationLayer,
    PolicyAction,
    PolicyConsumer,
    Predicate,
)
from mountainash.relations.backends.capabilities.ibis.family.substrait.relation import (
    UNIQUE_FIRST_LAST_KEY,
    UNIQUE_FIRST_LAST_MESSAGE,
    UNIQUE_MAINTAIN_ORDER_KEY,
    UNIQUE_MAINTAIN_ORDER_MESSAGE,
)
from mountainash.relations.core.relation_system.relation_keys.enums import RKEY_SUBSTRAIT_REL

_ROW_NUMBER_KEY = CapabilityKey(
    operation=RKEY_SUBSTRAIT_REL.DISTINCT,
    subject="keep",
    selector=Selector(
        "predicate",
        Predicate((
            Clause("keep", ClauseOp.IS_SET),
            Clause("needs_row_number", ClauseOp.EQ, True),
        )),
    ),
)
_ROW_NUMBER_MESSAGE = (
    "Keyed/keep DISTINCT lowers to row_number() over a partition; the ibis Polars backend "
    "has no WindowFunction translation rule."
)

SEGMENT = CapabilitySegment(
    domain=Domain.RELATION,
    information=(
        CapabilityInformation(
            key=_ROW_NUMBER_KEY,
            layer=InformationLayer.PUBLIC,
            level=CapabilityLevel.UNSUPPORTED,
            message=_ROW_NUMBER_MESSAGE,
            workaround="Use ibis-duckdb/ibis-sqlite, or polars/narwhals backends; whole-row unique() is unaffected.",
            issue="IB-REL-01",
            applicability=unbounded,
        ),
    ),
    policies=(
        CapabilityPolicyRule(
            key=_ROW_NUMBER_KEY,
            level=CapabilityLevel.UNSUPPORTED,
            message=_ROW_NUMBER_MESSAGE,
            consumer=PolicyConsumer.GATE,
            action=PolicyAction.BLOCK,
            applicability=unbounded,
        ),
        CapabilityPolicyRule(
            key=UNIQUE_FIRST_LAST_KEY,
            level=CapabilityLevel.UNSUPPORTED,
            message=UNIQUE_FIRST_LAST_MESSAGE,
            consumer=PolicyConsumer.GATE,
            action=PolicyAction.BLOCK,
            applicability=unbounded,
        ),
        CapabilityPolicyRule(
            key=UNIQUE_MAINTAIN_ORDER_KEY,
            level=CapabilityLevel.UNSUPPORTED,
            message=UNIQUE_MAINTAIN_ORDER_MESSAGE,
            consumer=PolicyConsumer.GATE,
            action=PolicyAction.BLOCK,
            applicability=unbounded,
        ),
    ),
)
