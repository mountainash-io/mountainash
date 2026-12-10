"""Shared Ibis Substrait relation capability constants and information."""

from __future__ import annotations

from mountainash.core.capabilities.applicability import unbounded
from mountainash.core.capabilities.declarations import (
    CapabilityInformation,
    CapabilityKey,
    CapabilitySegment,
    Domain,
    Selector,
)
from mountainash.core.capabilities.schema import (
    CapabilityLevel,
    Clause,
    ClauseOp,
    InformationLayer,
    Predicate,
)
from mountainash.relations.core.relation_system.relation_keys.enums import RKEY_SUBSTRAIT_REL

UNIQUE_FIRST_LAST_KEY = CapabilityKey(
    operation=RKEY_SUBSTRAIT_REL.DISTINCT,
    subject="keep",
    selector=Selector("predicate", Predicate((Clause("keep", ClauseOp.IN, frozenset({"first", "last"})),))),
)
UNIQUE_FIRST_LAST_MESSAGE = (
    "unique(keep='first'/'last') over a subset needs a row order, which SQL/Ibis relations do not have; "
    "a prior sort does not define it. Use keep='any' or 'none'."
)

SEGMENT = CapabilitySegment(
    domain=Domain.RELATION,
    information=(
        CapabilityInformation(
            key=UNIQUE_FIRST_LAST_KEY,
            layer=InformationLayer.PUBLIC,
            level=CapabilityLevel.UNSUPPORTED,
            message=UNIQUE_FIRST_LAST_MESSAGE,
            applicability=unbounded,
        ),
    ),
)
