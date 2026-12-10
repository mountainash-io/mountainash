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
        self, relation: ir.Table, columns: list[Any], /, *, keep: str = "any",
    ) -> ir.Table:
        if not columns and keep == "any":
            return relation.distinct()
        # Never ``distinct(on=)``: it builds mixed rows and skips nulls.
        partition = columns or [relation[name] for name in relation.columns]
        helper = "_ma_unique_helper"
        while helper in relation.columns:
            helper += "_"
        if keep == "none":
            marked = relation.mutate(**{helper: relation.count().over(group_by=partition)})
            kept = marked.filter(marked[helper] == 1)
        else:  # any: one row per key group
            marked = relation.mutate(**{helper: ibis.row_number().over(group_by=partition)})
            kept = marked.filter(marked[helper] == 0)
        return kept.drop(helper)
