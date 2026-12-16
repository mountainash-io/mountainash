"""Scope-owned capability declarations; import-safe data only."""
from mountainash.expressions.backends.capabilities.narwhals._round_refusal import round_mode_refusal_segment
from .._scope import SCOPE

SEGMENT = round_mode_refusal_segment(SCOPE)
