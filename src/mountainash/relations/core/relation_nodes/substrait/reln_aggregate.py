"""Aggregate relation node for group-by aggregation.

Corresponds to Substrait's AggregateRel message.
"""

from __future__ import annotations
from typing import Any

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
    """

    input: RelationNode
    keys: list[Any]
    measures: list[Any]
    keep: str = "any"

    @property
    def needs_row_number(self) -> bool:
        """DISTINCT that must pick rows (keyed or non-default keep), not a plain whole-row DISTINCT."""
        return bool(self.keys) or self.keep != "any"

    @property
    def operation_key(self):
        if not self.measures:
            return RKEY_SUBSTRAIT_REL.DISTINCT
        return RKEY_SUBSTRAIT_REL.AGGREGATE
