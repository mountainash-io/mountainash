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
            key=CapabilityKey(FKEY_MOUNTAINASH_SCALAR_ARITHMETIC.SUM_HORIZONTAL, "operands", variant="boolean-null-literal"),
            layer=InformationLayer.NATIVE,
            level=CapabilityLevel.UNSUPPORTED,
            message=(
                "Boolean operands fail natively (nw.sum_horizontal raises ArrowInvalid; the + fold used for ignore_nulls=False raises ArrowNotImplementedError: no add kernel for (bool, bool)) and a null literal operand is refused (ArrowInvalid: Invalid null value)."
            ),
            kinds=frozenset({CapabilityIssueClass.AVAILABILITY}),
            applicability=unbounded,
        ),
        CapabilityInformation(
            key=CapabilityKey(FKEY_MOUNTAINASH_SCALAR_ARITHMETIC.SUM_HORIZONTAL, "operands", variant="decimal-precision"),
            layer=InformationLayer.NATIVE,
            level=CapabilityLevel.EXPR_CAPABLE,
            message=(
                "Decimals sum to decimal(p+1, s) rather than Polars' decimal(38, s)."
            ),
            kinds=frozenset({CapabilityIssueClass.PRECISION}),
            applicability=unbounded,
        ),
    ),
)
