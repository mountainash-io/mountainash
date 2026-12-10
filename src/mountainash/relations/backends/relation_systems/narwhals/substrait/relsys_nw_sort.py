"""Narwhals implementation of Substrait SortRel."""

from __future__ import annotations

import narwhals as nw

from mountainash.core.constants import SortField
from mountainash.relations.core.relation_protocols.relation_systems.substrait import (
    SubstraitSortRelationSystemProtocol,
)


class SubstraitNarwhalsSortRelationSystem(
    SubstraitSortRelationSystemProtocol[nw.DataFrame | nw.LazyFrame]
):
    """Sort operations on Narwhals DataFrames."""

    def sort(self, relation: object, sort_fields: list[SortField], /) -> object:
        # Narwhals ``sort(nulls_last=)`` is one bool for every key. Mixed per-column
        # values are refused by the declared GATE policy (capabilities/narwhals) before this runs.
        return relation.sort(  # type: ignore[union-attr]
            by=[sf.column for sf in sort_fields],
            descending=[sf.descending for sf in sort_fields],
            nulls_last=sort_fields[0].nulls_last if sort_fields else False,
        )
