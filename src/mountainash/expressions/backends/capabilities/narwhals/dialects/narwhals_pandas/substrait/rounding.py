"""Scope-owned capability declarations; import-safe data only."""
from mountainash.core.capabilities.declarations import CapabilitySegment, Domain
from mountainash.expressions.backends.capabilities.narwhals._decimal_round_refusal import decimal_round_refusal
from mountainash.expressions.backends.capabilities.narwhals._round_refusal import round_mode_refusal
from .._scope import SCOPE

_MODE_INFORMATION, _MODE_POLICY = round_mode_refusal(SCOPE)
_DECIMAL_INFORMATION, _DECIMAL_POLICY = decimal_round_refusal(SCOPE)

SEGMENT = CapabilitySegment(
    domain=Domain.ROUNDING,
    information=(_MODE_INFORMATION, _DECIMAL_INFORMATION),
    policies=(_MODE_POLICY, _DECIMAL_POLICY),
)
