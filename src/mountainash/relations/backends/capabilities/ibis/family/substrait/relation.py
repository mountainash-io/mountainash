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
    selector=Selector(
        "predicate",
        Predicate((
            Clause("keep", ClauseOp.IN, frozenset({"first", "last"})),
            Clause("order_by", ClauseOp.IS_NULL),
        )),
    ),
)
UNIQUE_MAINTAIN_ORDER_KEY = CapabilityKey(
    operation=RKEY_SUBSTRAIT_REL.DISTINCT,
    subject="maintain_order",
    selector=Selector(
        "predicate",
        Predicate((
            Clause("maintain_order", ClauseOp.EQ, True),
            Clause("order_by", ClauseOp.IS_NULL),
        )),
    ),
)
UNIQUE_FIRST_LAST_MESSAGE = (
    "unique(keep='first'/'last') over a subset needs a row order, which SQL/Ibis relations do not have; "
    "a prior sort does not define it. Pass order_by= (ascending, nulls first) for a portable result."
)
UNIQUE_MAINTAIN_ORDER_MESSAGE = (
    "unique(maintain_order=True) needs a row order, which SQL/Ibis relations do not have; "
    "a prior sort does not define it. Pass order_by= (ascending, nulls first) for a portable result."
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
        CapabilityInformation(
            key=UNIQUE_MAINTAIN_ORDER_KEY,
            layer=InformationLayer.PUBLIC,
            level=CapabilityLevel.UNSUPPORTED,
            message=UNIQUE_MAINTAIN_ORDER_MESSAGE,
            applicability=unbounded,
        ),
    ),
)
