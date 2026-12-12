"""Polars framed-window refusals: aggregates with no lowering, and nested frame-sensitive calls (backlog 398)."""

from __future__ import annotations

from mountainash.core.capabilities.declarations import CapabilitySegment, Domain
from mountainash.expressions.backends.capabilities._framed_window import (
    FRAMED_MESSAGE_POLARS_UNSUPPORTED,
    FRAMED_POLARS_UNSUPPORTED_KEYS,
    NESTED_MESSAGE_POLARS,
    NESTED_SUBSTRAIT_AGGREGATE_KEYS,
    with_refusals,
)
from mountainash.expressions.backends.capabilities.polars.dialects.polars._scope import SCOPE

SEGMENT = with_refusals(
    with_refusals(
        CapabilitySegment(domain=Domain.AGGREGATE),
        SCOPE,
        FRAMED_POLARS_UNSUPPORTED_KEYS,
        FRAMED_MESSAGE_POLARS_UNSUPPORTED,
    ),
    SCOPE,
    NESTED_SUBSTRAIT_AGGREGATE_KEYS,
    NESTED_MESSAGE_POLARS,
)
