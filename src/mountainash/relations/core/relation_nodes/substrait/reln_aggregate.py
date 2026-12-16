"""Aggregate relation node for group-by aggregation.

Corresponds to Substrait's AggregateRel message.
"""

from __future__ import annotations
from typing import Any, Optional

from mountainash.relations.core.relation_system.relation_keys.enums import (
    RKEY_SUBSTRAIT_REL,
)

from ..reln_base import RelationNode


class AggregateRelNode(RelationNode):
    """Group-by aggregation with keys and measures.

    Corresponds to Substrait's AggregateRel.

    Attributes:
        input: The child relation node
        keys: Grouping key expressions
        measures: Aggregate measure expressions
        keep: Which duplicate rows DISTINCT keeps (any/first/last/none)
        order_by: Ascending (nulls first) order defining first/last and kept-row order
        maintain_order: Return kept rows in (ordered) input position order
    """

    input: RelationNode
    keys: list[Any]
    measures: list[Any]
    keep: str = "any"
    order_by: Optional[list[str]] = None
    maintain_order: bool = False

    @property
    def needs_row_number(self) -> bool:
        """DISTINCT that must pick rows (keyed or non-default keep), not a plain whole-row DISTINCT."""
        return bool(self.keys) or self.keep != "any"

    @property
    def operation_key(self):
        if not self.measures:
            return RKEY_SUBSTRAIT_REL.DISTINCT
        return RKEY_SUBSTRAIT_REL.AGGREGATE
