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
            key=CapabilityKey(FKEY_MOUNTAINASH_SCALAR_ARITHMETIC.SUM_HORIZONTAL, "operands", variant="unsupported-storage"),
            layer=InformationLayer.NATIVE,
            level=CapabilityLevel.UNSUPPORTED,
            message=(
                "SQLite has no UInt64, fixed-precision decimal or duration storage: such operands cannot be stored, or resolve to unknown(ubigint) so no typed zero exists."
            ),
            kinds=frozenset({CapabilityIssueClass.AVAILABILITY}),
            applicability=unbounded,
        ),
        CapabilityInformation(
            key=CapabilityKey(FKEY_MOUNTAINASH_SCALAR_ARITHMETIC.SUM_HORIZONTAL, "operands", variant="nan-null-arithmetic"),
            layer=InformationLayer.NATIVE,
            level=CapabilityLevel.EXPR_CAPABLE,
            message=(
                "SQLite stores NaN as NULL and evaluates -inf + inf as NULL, so the null-skipping fold returns inf or -inf where Polars returns NaN."
            ),
            kinds=frozenset({CapabilityIssueClass.SEMANTICS}),
            applicability=unbounded,
        ),
    ),
)
