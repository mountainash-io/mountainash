"""Narwhals implementation of Substrait AggregateRel."""

from __future__ import annotations

from typing import Any

import narwhals as nw

from mountainash.relations.core.relation_protocols.relation_systems.substrait import (
    SubstraitAggregateRelationSystemProtocol,
)


class SubstraitNarwhalsAggregateRelationSystem(
    SubstraitAggregateRelationSystemProtocol[nw.DataFrame | nw.LazyFrame, nw.Expr]
):
    """Aggregation operations on Narwhals DataFrames."""

    def aggregate(self, relation: Any, keys: list[Any], measures: list[Any], /) -> Any:
        if not keys:
            # Global aggregate (no group-by keys): use select() to get a
            # single-row scalar result.  group_by([]) is not portable across
            # Narwhals-backed libraries.
            return relation.select(measures)
        return relation.group_by(keys).agg(measures)

    def distinct(
        self, relation: Any, columns: list[Any], /, *,
        keep: str = "any", order_by: list[str] | None = None, maintain_order: bool = False,
    ) -> Any:
        # ``maintain_order`` is never forwarded: PyArrow ignores it, so every eager frame
        # uses one lowering. A LazyFrame never reaches the row-index branch: the declared
        # policy refuses ``maintain_order`` without ``order_by``.
        kwargs: dict[str, Any] = {"keep": keep}
        if order_by and keep in ("first", "last"):
            kwargs["order_by"] = order_by
        if maintain_order and not order_by:
            index = "_ma_unique_position"
            while index in relation.columns:
                index += "_"
            subset = columns or list(relation.columns)
            deduped = relation.with_row_index(index).unique(subset=subset, **kwargs)
            return deduped.sort(index).drop(index)
        result = relation.unique(subset=columns or None, **kwargs)
        if maintain_order and order_by:
            result = result.sort(order_by, nulls_last=False)
        return result
