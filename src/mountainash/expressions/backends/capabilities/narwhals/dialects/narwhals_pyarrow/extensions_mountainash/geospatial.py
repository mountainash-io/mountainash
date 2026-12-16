"""Scope-owned capability declarations; import-safe data only."""

from __future__ import annotations

from mountainash.core.capabilities.applicability import unbounded
from mountainash.core.capabilities.declarations import (
    CapabilityInformation,
    CapabilityKey,
    CapabilityPolicyRule,
    CapabilitySegment,
    Domain,
    QualifiedInformationKey,
)
from mountainash.core.capabilities.identity import Dialect, Scope
from mountainash.core.capabilities.schema import (
    CapabilityLevel,
    InformationLayer,
    PolicyAction,
    PolicyConsumer,
)
from mountainash.core.constants import CONST_BACKEND
from mountainash.expressions.core.expression_system.function_keys.enums import (
    FKEY_MOUNTAINASH_SCALAR_GEOSPATIAL,
)

_SCOPE = Scope(CONST_BACKEND.NARWHALS, Dialect("narwhals-pyarrow"))
_MESSAGE = (
    "Narwhals has no native JSON text validation or struct-to-JSON serialization, so GeoJSON parse and serialize are unavailable; JSON text sources pass through conform and are decoded by the checks."
)
_KEYS = (
    CapabilityKey(FKEY_MOUNTAINASH_SCALAR_GEOSPATIAL.PARSE_GEOJSON, "*"),
    CapabilityKey(FKEY_MOUNTAINASH_SCALAR_GEOSPATIAL.SERIALIZE_GEOJSON, "*"),
)

SEGMENT = CapabilitySegment(
    domain=Domain.GEOSPATIAL,
    information=tuple(
        CapabilityInformation(
            key=key,
            layer=InformationLayer.PUBLIC,
            level=CapabilityLevel.UNSUPPORTED,
            message=_MESSAGE,
            applicability=unbounded,
        )
        for key in _KEYS
    ),
    policies=tuple(
        CapabilityPolicyRule(
            key=key,
            level=CapabilityLevel.UNSUPPORTED,
            message=_MESSAGE,
            consumer=PolicyConsumer.GATE,
            action=PolicyAction.BLOCK,
            information=QualifiedInformationKey(_SCOPE, key, InformationLayer.PUBLIC),
            applicability=unbounded,
        )
        for key in _KEYS
    ),
)
