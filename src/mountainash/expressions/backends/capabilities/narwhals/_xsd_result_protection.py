"""Narwhals-on-PyArrow and Narwhals lazy parse invalid XSD lexicals to NULL even for throw: declare result protection."""
from __future__ import annotations

import dataclasses

from mountainash.core.capabilities.applicability import unbounded
from mountainash.core.capabilities.declarations import CapabilityKey, CapabilityPolicyRule, CapabilitySegment, Domain
from mountainash.core.capabilities.schema import CapabilityLevel, PolicyAction, PolicyConsumer
from mountainash.expressions.core.expression_system.function_keys.enums import FKEY_MOUNTAINASH_SCALAR_DATETIME

_MESSAGES = {
    FKEY_MOUNTAINASH_SCALAR_DATETIME.PARSE_XSD_DURATION: "Invalid XSD duration lexicals silently become null during native parsing.",
    FKEY_MOUNTAINASH_SCALAR_DATETIME.PARSE_XSD_PARTIAL_DATE: "Invalid XSD partial-date lexicals silently become null during native parsing.",
}
POLICIES = tuple(
    CapabilityPolicyRule(
        key=CapabilityKey(operation, "*"), level=CapabilityLevel.UNSUPPORTED, message=message,
        consumer=PolicyConsumer.RESULT_PROTECTION, action=PolicyAction.DETECT_NON_NULL_TO_NULL,
        applicability=unbounded,
    )
    for operation, message in _MESSAGES.items()
)


def with_xsd_result_protection(segment: CapabilitySegment | None) -> CapabilitySegment:
    if segment is None:
        return CapabilitySegment(domain=Domain.DATETIME, information=(), policies=POLICIES)
    return dataclasses.replace(segment, policies=(*segment.policies, *POLICIES))
