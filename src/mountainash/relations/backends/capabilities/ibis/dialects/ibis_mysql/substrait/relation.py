"""Scope-owned capability declarations; import-safe data only."""

from __future__ import annotations

from mountainash.core.capabilities.applicability import unbounded
from mountainash.core.capabilities.declarations import CapabilityPolicyRule, CapabilitySegment, Domain
from mountainash.core.capabilities.schema import CapabilityLevel, PolicyAction, PolicyConsumer
from mountainash.relations.backends.capabilities.ibis.family.substrait.relation import (
    UNIQUE_FIRST_LAST_KEY,
    UNIQUE_FIRST_LAST_MESSAGE,
    UNIQUE_MAINTAIN_ORDER_KEY,
    UNIQUE_MAINTAIN_ORDER_MESSAGE,
)

SEGMENT = CapabilitySegment(
    domain=Domain.RELATION,
    policies=(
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
