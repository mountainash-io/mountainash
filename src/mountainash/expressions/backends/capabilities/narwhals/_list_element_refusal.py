"""Narwhals has no native list-element expression (declared fact).

Consequence consumed by conform: float list elements / struct members declared integer cannot be
checked for fractional values on Narwhals routes, so they keep the direct container cast (whole
values convert, fractional values truncate). See known-divergences.md.
"""
from __future__ import annotations

import dataclasses

from mountainash.core.capabilities.applicability import unbounded
from mountainash.core.capabilities.declarations import (
    CapabilityInformation, CapabilityKey, CapabilitySegment, Domain,
)
from mountainash.core.capabilities.schema import CapabilityLevel, InformationLayer
from mountainash.expressions.core.expression_system.function_keys.enums import FKEY_MOUNTAINASH_SCALAR_LIST

MESSAGE = (
    "Narwhals has no native list-element expression: list or array elements cannot be converted per "
    "element on this route. Nested float to integer conversion therefore truncates fractional values "
    "instead of raising FractionalIntegerConversionError; convert the elements upstream or use a "
    "Polars or Ibis route."
)
KEY = CapabilityKey(FKEY_MOUNTAINASH_SCALAR_LIST.ELEMENT, "*")


def with_list_element_fact(segment: CapabilitySegment | None) -> CapabilitySegment:
    information = CapabilityInformation(
        key=KEY, layer=InformationLayer.NATIVE, level=CapabilityLevel.UNSUPPORTED,
        message=MESSAGE, applicability=unbounded,
    )
    if segment is None:
        return CapabilitySegment(domain=Domain.LIST, information=(information,))
    return dataclasses.replace(segment, information=(*segment.information, information))
