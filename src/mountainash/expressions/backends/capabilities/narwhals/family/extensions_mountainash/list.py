"""Scope-owned capability declarations; import-safe data only."""

from __future__ import annotations

from mountainash.core.capabilities.applicability import unbounded
from mountainash.core.capabilities.declarations import CapabilityInformation, CapabilityKey, CapabilitySegment, Domain
from mountainash.core.capabilities.schema import CapabilityLevel, InformationLayer
from mountainash.expressions.core.expression_system.function_keys.enums import FKEY_MOUNTAINASH_SCALAR_LIST

SEGMENT = CapabilitySegment(
    domain=Domain.LIST,
    information=(
        CapabilityInformation(
            key=CapabilityKey(FKEY_MOUNTAINASH_SCALAR_LIST.ELEMENT, "*"),
            layer=InformationLayer.NATIVE,
            level=CapabilityLevel.UNSUPPORTED,
            message=(
                "Narwhals has no native list-element expression: list or array elements cannot be converted "
                "per element on this route. Nested float to integer conversion therefore truncates fractional "
                "values instead of raising FractionalIntegerConversionError; convert the elements upstream or "
                "use a Polars or Ibis route."
            ),
            applicability=unbounded,
        ),
    ),
)
