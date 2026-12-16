"""Narwhals framed-window refusal (backlog 398 part 1)."""

from __future__ import annotations

from mountainash.core.capabilities.declarations import CapabilitySegment, Domain
from mountainash.expressions.backends.capabilities._framed_window import (
    FRAMED_MOUNTAINASH_AGGREGATE_KEYS,
    FRAMED_MESSAGE_NARWHALS,
    with_refusals,
)
from mountainash.expressions.backends.capabilities.narwhals.dialects.narwhals_pyarrow._scope import SCOPE

SEGMENT = with_refusals(
    CapabilitySegment(domain=Domain.AGGREGATE),
    SCOPE,
    FRAMED_MOUNTAINASH_AGGREGATE_KEYS,
    FRAMED_MESSAGE_NARWHALS,
)
