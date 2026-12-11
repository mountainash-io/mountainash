"""Narwhals has no null-on-failure datetime parse: the null policy of the default format is refused."""
from __future__ import annotations

import dataclasses

from mountainash.core.capabilities.applicability import unbounded
from mountainash.core.capabilities.declarations import (
    CapabilityInformation, CapabilityKey, CapabilityPolicyRule, CapabilitySegment,
    Domain, QualifiedInformationKey, Selector,
)
from mountainash.core.capabilities.identity import Scope
from mountainash.core.capabilities.schema import (
    CapabilityLevel, Clause, ClauseOp, InformationLayer, PolicyAction, PolicyConsumer, Predicate,
)
from mountainash.expressions.core.expression_system.function_keys.enums import FKEY_MOUNTAINASH_SCALAR_DATETIME

MESSAGE = (
    "Narwhals cannot implement failure_behavior='null' for default datetime parsing: native parsing "
    "raises on invalid input. Use the throw policy, or Polars or Ibis DuckDB for null-on-invalid."
)
KEY = CapabilityKey(
    FKEY_MOUNTAINASH_SCALAR_DATETIME.PARSE_DEFAULT,
    "failure_behavior",
    Selector("predicate", Predicate((Clause("failure_behavior", ClauseOp.EQ, "null"),))),
)


def with_default_datetime_null_refusal(segment: CapabilitySegment | None, scope: Scope) -> CapabilitySegment:
    information = CapabilityInformation(
        key=KEY, layer=InformationLayer.NATIVE, level=CapabilityLevel.UNSUPPORTED,
        message=MESSAGE, applicability=unbounded,
    )
    policy = CapabilityPolicyRule(
        key=KEY, level=CapabilityLevel.UNSUPPORTED, message=MESSAGE,
        consumer=PolicyConsumer.GATE, action=PolicyAction.BLOCK,
        information=QualifiedInformationKey(scope, KEY, InformationLayer.NATIVE),
        applicability=unbounded,
    )
    if segment is None:
        return CapabilitySegment(domain=Domain.DATETIME, information=(information,), policies=(policy,))
    return dataclasses.replace(
        segment,
        information=(*segment.information, information),
        policies=(*segment.policies, policy),
    )
