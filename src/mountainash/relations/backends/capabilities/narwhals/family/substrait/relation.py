"""Shared Narwhals Substrait relation capability constants and information."""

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

SORT_MIXED_NULLS_KEY = CapabilityKey(
    operation=RKEY_SUBSTRAIT_REL.SORT,
    subject="sort_fields",
    selector=Selector("predicate", Predicate((
            Clause("sort_fields", ClauseOp.IS_SET),
            Clause("mixed_nulls_last", ClauseOp.EQ, True),
        ))),
)
SORT_MIXED_NULLS_MESSAGE = (
    "Narwhals sort accepts one nulls_last flag for all sort keys; mixed per-column "
    "nulls_last values are unsupported."
)

UNIQUE_FIRST_LAST_KEY = CapabilityKey(
    operation=RKEY_SUBSTRAIT_REL.DISTINCT,
    subject="keep",
    selector=Selector("predicate", Predicate((Clause("keep", ClauseOp.IN, frozenset({"first", "last"})),))),
)
UNIQUE_FIRST_LAST_MESSAGE = (
    "Narwhals LazyFrame makes no row-order assumption; unique(keep='first'/'last') over a subset "
    "is unsupported. Use keep='any' or 'none'."
)

SEGMENT = CapabilitySegment(
    domain=Domain.RELATION,
    information=(
        CapabilityInformation(
            key=SORT_MIXED_NULLS_KEY,
            layer=InformationLayer.PUBLIC,
            level=CapabilityLevel.UNSUPPORTED,
            message=SORT_MIXED_NULLS_MESSAGE,
            workaround="Use one nulls_last value for all keys, or sort on Polars/Ibis.",
            applicability=unbounded,
        ),
    ),
)
