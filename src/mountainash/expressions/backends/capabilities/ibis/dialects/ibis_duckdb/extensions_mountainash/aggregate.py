"""Ibis (duckdb) refusal of a framed window that mixes a rank function with a frame-sensitive one (backlog 376)."""

from __future__ import annotations

from mountainash.core.capabilities.declarations import CapabilitySegment, Domain
from mountainash.expressions.backends.capabilities._framed_window import (
    IBIS_MIXED_MESSAGE,
    MIXED_MOUNTAINASH_AGGREGATE_KEYS,
    with_refusals,
)
from mountainash.expressions.backends.capabilities.ibis.dialects.ibis_duckdb._scope import SCOPE

SEGMENT = with_refusals(
    CapabilitySegment(domain=Domain.AGGREGATE),
    SCOPE,
    MIXED_MOUNTAINASH_AGGREGATE_KEYS,
    IBIS_MIXED_MESSAGE,
)
