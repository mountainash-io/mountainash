"""Polars implementation of Substrait AggregateRel."""

from __future__ import annotations

from typing import Any

import polars as pl

from mountainash.relations.core.relation_protocols.relation_systems.substrait import (
    SubstraitAggregateRelationSystemProtocol,
)


class SubstraitPolarsAggregateRelationSystem(SubstraitAggregateRelationSystemProtocol[pl.LazyFrame, pl.Expr]):
    """Aggregation operations on Polars LazyFrames."""

    def aggregate(
        self, relation: pl.LazyFrame, keys: list[Any], measures: list[Any], /
    ) -> pl.LazyFrame:
        if not keys:
            # Global aggregate (no group-by keys): use select() to get a
            # single-row scalar result.  group_by([]) raises a ComputeError.
            return relation.select(measures)
        return relation.group_by(keys).agg(measures)

    def distinct(
        self, relation: pl.LazyFrame, columns: list[Any], /, *,
        keep: str = "any", order_by: list[str] | None = None, maintain_order: bool = False,
    ) -> pl.LazyFrame:
        if order_by and (keep in ("first", "last") or maintain_order):
            relation = relation.sort(order_by, nulls_last=False)
        return relation.unique(subset=columns or None, keep=keep, maintain_order=maintain_order)
