"""Scope-owned capability declarations; import-safe data only."""

from __future__ import annotations

from mountainash.core.capabilities.applicability import unbounded
from mountainash.core.capabilities.declarations import (
    CapabilityInformation,
    CapabilityPolicyRule,
    CapabilitySegment,
    Domain,
)
from mountainash.core.capabilities.schema import (
    CapabilityLevel,
    InformationLayer,
    PolicyAction,
    PolicyConsumer,
)
from mountainash.relations.backends.capabilities.narwhals.family.substrait.relation import (
    SORT_MIXED_NULLS_KEY,
    SORT_MIXED_NULLS_MESSAGE,
    UNIQUE_FIRST_LAST_KEY,
    UNIQUE_FIRST_LAST_MESSAGE,
    UNIQUE_MAINTAIN_ORDER_KEY,
    UNIQUE_MAINTAIN_ORDER_MESSAGE,
)

SEGMENT = CapabilitySegment(
    domain=Domain.RELATION,
    information=(
        CapabilityInformation(
            key=UNIQUE_FIRST_LAST_KEY,
            layer=InformationLayer.PUBLIC,
            level=CapabilityLevel.UNSUPPORTED,
            message=UNIQUE_FIRST_LAST_MESSAGE,
            applicability=unbounded,
        ),
        CapabilityInformation(
            key=UNIQUE_MAINTAIN_ORDER_KEY,
            layer=InformationLayer.PUBLIC,
            level=CapabilityLevel.UNSUPPORTED,
            message=UNIQUE_MAINTAIN_ORDER_MESSAGE,
            applicability=unbounded,
        ),
    ),
    policies=(
        CapabilityPolicyRule(
            key=SORT_MIXED_NULLS_KEY,
            level=CapabilityLevel.UNSUPPORTED,
            message=SORT_MIXED_NULLS_MESSAGE,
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
