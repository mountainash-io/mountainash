"""Scope-owned capability declarations; import-safe data only."""

from __future__ import annotations

from mountainash.core.capabilities.declarations import CapabilitySegment, Domain
from mountainash.expressions.backends.capabilities.narwhals._round_refusal import round_mode_refusal
from mountainash.expressions.core.expression_system.function_keys.enums import (
    FKEY_MOUNTAINASH_SCALAR_VALUE,
)

from .._scope import SCOPE

_INFORMATION, _POLICY = round_mode_refusal(SCOPE, FKEY_MOUNTAINASH_SCALAR_VALUE.DECIMAL_RESCALE_ROUND)

SEGMENT = CapabilitySegment(domain=Domain.VALUE, information=(_INFORMATION,), policies=(_POLICY,))
