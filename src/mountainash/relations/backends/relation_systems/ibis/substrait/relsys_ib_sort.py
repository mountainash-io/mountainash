"""Ibis implementation of Substrait SortRel."""

from __future__ import annotations

import ibis
import ibis.expr.types as ir

from mountainash.core.constants import SortField
from mountainash.relations.core.relation_protocols.relation_systems.substrait import (
    SubstraitSortRelationSystemProtocol,
)


class SubstraitIbisSortRelationSystem(SubstraitSortRelationSystemProtocol[ir.Table]):
    """Sort / order-by on Ibis table expressions."""

    def sort(self, relation: ir.Table, sort_fields: list[SortField], /) -> ir.Table:
        keys = []
        for sf in sort_fields:
            order = ibis.desc if sf.descending else ibis.asc
            keys.append(order(sf.column, nulls_first=not sf.nulls_last))
        return relation.order_by(keys)
