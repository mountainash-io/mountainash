"""Scope-owned capability declarations; import-safe data only."""

from __future__ import annotations

from mountainash.expressions.backends.capabilities._framed_window import (
    FRAMED_SUBSTRAIT_AGGREGATE_KEYS as _FRAMED_KEYS,
    FRAMED_MESSAGE_NARWHALS,
    with_refusals,
)
from mountainash.expressions.backends.capabilities.narwhals.dialects.narwhals_pandas._scope import SCOPE as _DIALECT_SCOPE

from mountainash.core.capabilities.declarations import CapabilitySegment

from mountainash.core.capabilities.declarations import Domain


_SEGMENT = CapabilitySegment(
    domain=Domain.AGGREGATE,
    changes=(),
)

SEGMENT = with_refusals(_SEGMENT, _DIALECT_SCOPE, _FRAMED_KEYS, FRAMED_MESSAGE_NARWHALS)
