"""Polars refusal of a frame-sensitive call nested in another under a row frame (backlog 398)."""

from __future__ import annotations

from mountainash.core.capabilities.declarations import CapabilitySegment, Domain
from mountainash.expressions.backends.capabilities._framed_window import (
    NESTED_MESSAGE_POLARS,
    NESTED_SUBSTRAIT_WINDOW_KEYS,
    with_refusals,
)
from mountainash.expressions.backends.capabilities.polars.dialects.polars._scope import SCOPE

SEGMENT = with_refusals(
    CapabilitySegment(domain=Domain.WINDOW),
    SCOPE,
    NESTED_SUBSTRAIT_WINDOW_KEYS,
    NESTED_MESSAGE_POLARS,
)
