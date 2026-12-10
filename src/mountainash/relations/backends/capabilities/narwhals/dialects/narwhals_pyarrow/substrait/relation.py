"""Scope-owned capability declarations; import-safe data only."""

from __future__ import annotations

from mountainash.core.capabilities.applicability import unbounded
from mountainash.core.capabilities.declarations import CapabilityPolicyRule, CapabilitySegment, Domain
from mountainash.core.capabilities.schema import CapabilityLevel, PolicyAction, PolicyConsumer
from mountainash.relations.backends.capabilities.narwhals.family.substrait.relation import (
    SORT_MIXED_NULLS_KEY,
    SORT_MIXED_NULLS_MESSAGE,
)

SEGMENT = CapabilitySegment(
    domain=Domain.RELATION,
    policies=(
        CapabilityPolicyRule(
            key=SORT_MIXED_NULLS_KEY,
            level=CapabilityLevel.UNSUPPORTED,
            message=SORT_MIXED_NULLS_MESSAGE,
            consumer=PolicyConsumer.GATE,
            action=PolicyAction.BLOCK,
            applicability=unbounded,
        ),
    ),
)
