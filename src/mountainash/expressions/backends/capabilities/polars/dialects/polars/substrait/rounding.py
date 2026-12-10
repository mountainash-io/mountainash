"""Scope-owned capability declarations; import-safe data only."""

from __future__ import annotations

from mountainash.core.capabilities.applicability import unbounded
from mountainash.core.capabilities.declarations import (
    CapabilityInformation, CapabilityKey, CapabilitySegment, Domain,
)
from mountainash.core.capabilities.schema import CapabilityLevel, InformationLayer
from mountainash.expressions.core.expression_system.function_keys.enums import FKEY_SUBSTRAIT_SCALAR_ROUNDING

# Shared with the Narwhals-on-Polars dialects (same engine, same arithmetic lowering).
LARGE_FLOAT_NEGATIVE_DECIMALS = CapabilityInformation(
    key=CapabilityKey(FKEY_SUBSTRAIT_SCALAR_ROUNDING.ROUND, "*"),
    layer=InformationLayer.NATIVE,
    level=CapabilityLevel.EXPR_CAPABLE,
    message=(
        "round() with negative decimals on floats of magnitude 2**52 or more can be a few ulps "
        "inexact on Polars-engine routes: Polars float % is a - floor(a / p) * p, which is "
        "inexact at that size (round(5.4340135638844944e23, -1) differs from the exact value by "
        "one ulp). Integers, Decimals and floats below 2**52 are exact. No runtime refusal is "
        "applied."
    ),
    applicability=unbounded,
)

SEGMENT = CapabilitySegment(
    domain=Domain.ROUNDING,
    information=(LARGE_FLOAT_NEGATIVE_DECIMALS,),
)
