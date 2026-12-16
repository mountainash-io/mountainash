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
    Selector,
)
from mountainash.core.capabilities.identity import Dialect, Scope
from mountainash.core.capabilities.schema import (
    CapabilityLevel,
    Clause,
    ClauseOp,
    InformationLayer,
    PolicyAction,
    PolicyConsumer,
    Predicate,
)
from mountainash.core.constants import CONST_BACKEND
from mountainash.expressions.core.expression_system.function_keys.enums import FKEY_MOUNTAINASH_SCALAR_GEOSPATIAL

_SCOPE = Scope(CONST_BACKEND.IBIS, Dialect("ibis-sqlite"))
_GEOJSON_MESSAGE = (
    "SQLite has no struct type to serialize and cannot raise on invalid JSON text, so GeoJSON parse "
    "and serialize are unavailable; JSON text sources pass through conform and are decoded by the checks."
)
_GEOJSON_KEYS = (
    CapabilityKey(FKEY_MOUNTAINASH_SCALAR_GEOSPATIAL.PARSE_GEOJSON, "*"),
    CapabilityKey(FKEY_MOUNTAINASH_SCALAR_GEOSPATIAL.SERIALIZE_GEOJSON, "*"),
)

SEGMENT = CapabilitySegment(
    domain=Domain.GEOSPATIAL,
    information=(
        *(
            CapabilityInformation(
                key=key,
                layer=InformationLayer.PUBLIC,
                level=CapabilityLevel.UNSUPPORTED,
                message=_GEOJSON_MESSAGE,
                applicability=unbounded,
            )
            for key in _GEOJSON_KEYS
        ),
        CapabilityInformation(
            key=CapabilityKey(
                operation=FKEY_MOUNTAINASH_SCALAR_GEOSPATIAL.PARSE_GEOPOINT,
                subject="format",
                selector=Selector(
                    kind="predicate",
                    value=Predicate(
                        clauses=(
                            Clause(path="format", op=ClauseOp.EQ, operand="array"),
                            Clause(path="source_representation", op=ClauseOp.EQ, operand="native"),
                        )
                    ),
                ),
            ),
            level=CapabilityLevel.UNSUPPORTED,
            message="This backend cannot execute the requested geospatial operation cell",
            layer=InformationLayer.NATIVE,
            applicability=unbounded,
        ),
        CapabilityInformation(
            key=CapabilityKey(
                operation=FKEY_MOUNTAINASH_SCALAR_GEOSPATIAL.PARSE_GEOPOINT,
                subject="format",
                selector=Selector(
                    kind="predicate",
                    value=Predicate(
                        clauses=(
                            Clause(path="format", op=ClauseOp.EQ, operand="object"),
                            Clause(path="source_representation", op=ClauseOp.EQ, operand="native"),
                        )
                    ),
                ),
            ),
            level=CapabilityLevel.UNSUPPORTED,
            message="This backend cannot execute the requested geospatial operation cell",
            layer=InformationLayer.NATIVE,
            applicability=unbounded,
        ),
        CapabilityInformation(
            key=CapabilityKey(
                operation=FKEY_MOUNTAINASH_SCALAR_GEOSPATIAL.PARSE_GEOPOINT,
                subject="format",
                selector=Selector(
                    kind="predicate",
                    value=Predicate(
                        clauses=(
                            Clause(path="failure_behavior", op=ClauseOp.EQ, operand="throw"),
                            Clause(path="format", op=ClauseOp.EQ, operand="default"),
                            Clause(path="source_representation", op=ClauseOp.EQ, operand="lexical"),
                        )
                    ),
                ),
            ),
            level=CapabilityLevel.UNSUPPORTED,
            message="This backend cannot execute the requested geospatial operation cell",
            layer=InformationLayer.NATIVE,
            applicability=unbounded,
        ),
    ),
    policies=tuple(
        CapabilityPolicyRule(
            key=key,
            level=CapabilityLevel.UNSUPPORTED,
            message=_GEOJSON_MESSAGE,
            consumer=PolicyConsumer.GATE,
            action=PolicyAction.BLOCK,
            information=QualifiedInformationKey(_SCOPE, key, InformationLayer.PUBLIC),
            applicability=unbounded,
        )
        for key in _GEOJSON_KEYS
    ),
)
