"""Ibis implementation of Substrait AggregateRel."""

from __future__ import annotations

from typing import Any

import ibis
import ibis.expr.types as ir

from mountainash.relations.core.relation_protocols.relation_systems.substrait import (
    SubstraitAggregateRelationSystemProtocol,
)


class SubstraitIbisAggregateRelationSystem(SubstraitAggregateRelationSystemProtocol[ir.Table, ir.Value]):
    """Grouping and aggregation on Ibis table expressions."""

    def aggregate(
        self, relation: ir.Table, keys: list[Any], measures: list[Any], /
    ) -> ir.Table:
        if not keys:
            return relation.aggregate(measures)
        return relation.group_by(keys).aggregate(measures)

    def distinct(
        self, relation: ir.Table, columns: list[Any], /, *,
        keep: str = "any", order_by: list[str] | None = None, maintain_order: bool = False,
    ) -> ir.Table:
        ascending = [ibis.asc(c, nulls_first=True) for c in (order_by or [])]
        reverse = [ibis.desc(c, nulls_first=False) for c in (order_by or [])]
        if not columns and keep == "any":
            kept = relation.distinct()
        else:
            # Never ``distinct(on=)``: it builds mixed rows and skips nulls.
            partition = columns or [relation[name] for name in relation.columns]
            helper = "_ma_unique_helper"
            while helper in relation.columns:
                helper += "_"
            if keep == "none":
                marked = relation.mutate(**{helper: relation.count().over(group_by=partition)})
                kept = marked.filter(marked[helper] == 1).drop(helper)
            else:  # any/first/last: one row per key group; first/last need order_by (gated)
                order = (reverse if keep == "last" else ascending) or None
                marked = relation.mutate(
                    **{helper: ibis.row_number().over(group_by=partition, order_by=order)}
                )
                kept = marked.filter(marked[helper] == 0).drop(helper)
        if maintain_order and ascending:
            kept = kept.order_by(ascending)
        return kept
