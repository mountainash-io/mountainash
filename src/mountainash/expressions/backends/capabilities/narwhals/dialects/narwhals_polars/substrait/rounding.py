"""Scope-owned capability declarations; import-safe data only."""
from mountainash.core.capabilities.declarations import CapabilitySegment, Domain
from mountainash.expressions.backends.capabilities.narwhals._round_refusal import round_mode_refusal
from mountainash.expressions.backends.capabilities.polars.dialects.polars.substrait.rounding import (
    LARGE_FLOAT_NEGATIVE_DECIMALS,
)
from .._scope import SCOPE

_INFORMATION, _POLICY = round_mode_refusal(SCOPE)

SEGMENT = CapabilitySegment(
    domain=Domain.ROUNDING,
    information=(_INFORMATION, LARGE_FLOAT_NEGATIVE_DECIMALS),
    policies=(_POLICY,),
)
