"""Scope-owned capability declarations; import-safe data only."""
from mountainash.expressions.backends.capabilities.narwhals._default_datetime_null_refusal import with_default_datetime_null_refusal
from mountainash.expressions.backends.capabilities.narwhals._xsd_result_protection import with_xsd_result_protection
from .._scope import SCOPE

SEGMENT = with_default_datetime_null_refusal(with_xsd_result_protection(None), SCOPE)
