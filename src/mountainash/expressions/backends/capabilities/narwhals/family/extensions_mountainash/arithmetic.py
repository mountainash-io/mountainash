"""Scope-owned capability declarations; import-safe data only."""

from __future__ import annotations

from mountainash.core.capabilities.applicability import unbounded
from mountainash.core.capabilities.declarations import (
    CapabilityInformation,
    CapabilityKey,
    CapabilitySegment,
    Domain,
)
from mountainash.core.capabilities.schema import CapabilityIssueClass, CapabilityLevel, InformationLayer
from mountainash.expressions.core.expression_system.function_keys.enums import (
    FKEY_MOUNTAINASH_SCALAR_ARITHMETIC,
)

SEGMENT = CapabilitySegment(
    domain=Domain.ARITHMETIC,
    information=(
        CapabilityInformation(
            key=CapabilityKey(FKEY_MOUNTAINASH_SCALAR_ARITHMETIC.SUM_HORIZONTAL, "ignore_nulls"),
            layer=InformationLayer.NATIVE,
            level=CapabilityLevel.EXPR_CAPABLE,
            message=(
                "Narwhals 2.27 sum_horizontal has no ignore_nulls parameter: ignore_nulls=True maps to nw.sum_horizontal and ignore_nulls=False is compiled as a + fold."
            ),
            kinds=frozenset({CapabilityIssueClass.SEMANTICS}),
            applicability=unbounded,
        ),
    ),
)
