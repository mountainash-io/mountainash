"""Scope-owned capability declarations; import-safe data only."""
from mountainash.expressions.backends.capabilities.narwhals._default_datetime_null_refusal import with_default_datetime_null_refusal
from .._scope import SCOPE

SEGMENT = with_default_datetime_null_refusal(None, SCOPE)
