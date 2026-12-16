"""Polars WindowArithmeticExpressionProtocol implementation.

Implements window operations for the Polars backend.

Note: Window functions in Polars typically require a window context using .over().
These implementations return expressions that can be used with window specifications.
"""

from __future__ import annotations

from typing import Any, List, Optional, Sequence, Tuple, TYPE_CHECKING

import polars as pl

from ..base import PolarsBaseExpressionSystem
from mountainash.expressions.core.expression_protocols.expression_systems.substrait import SubstraitWindowArithmeticExpressionSystemProtocol
from mountainash.core.constants import WindowBoundType
from mountainash.expressions.core.expression_nodes.substrait.exn_window_spec import WindowBound

if TYPE_CHECKING:
    from mountainash.expressions.types import PolarsExpr


class SubstraitPolarsWindowArithmeticExpressionSystem(PolarsBaseExpressionSystem, SubstraitWindowArithmeticExpressionSystemProtocol[pl.Expr]):
    """Polars implementation of WindowArithmeticExpressionProtocol.

    Implements window functions:
    - Ranking: row_number, rank, dense_rank, percent_rank, cume_dist
    - Distribution: ntile
    - Value access: first_value, last_value, nth_value, lead, lag

    Note: These functions typically require window context via .over().
    """

    # =========================================================================
    # Ranking Functions
    # =========================================================================

    @staticmethod
    def _rank_key(order_by: Sequence[Tuple[PolarsExpr, bool]]) -> Tuple[PolarsExpr, bool]:
        """One rankable key for several sort keys, with its direction.

        One key ranks natively with its direction (Polars rank skips null keys).
        Several keys rank as a struct; a descending key is replaced by its
        descending dense rank, which sorts ascending in that key's descending
        order for any dtype. A row whose keys are all null is masked to a null
        struct (unranked); a partially-null row is ranked with its null fields first.
        """
        if len(order_by) == 1:
            return order_by[0]
        present = pl.any_horizontal(*(key.is_not_null() for key, _ in order_by))
        fields = [
            (key.rank("dense", descending=True) if desc else key).alias(f"_k{i}")
            for i, (key, desc) in enumerate(order_by)
        ]
        return pl.when(present).then(pl.struct(fields)).otherwise(None), False

    def row_number(self, *, order_by: Sequence[Tuple[PolarsExpr, bool]] = (), **kwargs: Any) -> PolarsExpr:
        """The number of the current row within its partition, starting at 1.

        Args:
            order_by: (key, descending) pairs in priority order.

        Returns:
            Row number expression (requires .over() for partition context).
        """
        if order_by:
            key, descending = self._rank_key(order_by)
            return key.rank(method="ordinal", descending=descending)
        return pl.int_range(1, pl.len() + 1)

    def rank(self, *, order_by: Sequence[Tuple[PolarsExpr, bool]] = (), rank_method: str = "min", **kwargs: Any) -> PolarsExpr:
        """The rank of the current row.

        Args:
            order_by: (key, descending) pairs in priority order.
            rank_method: Polars rank method — 'average', 'min', 'max',
                        'dense', 'ordinal'.

        Returns:
            Rank expression (requires .over() for partition context).
        """
        if order_by:
            key, descending = self._rank_key(order_by)
            return key.rank(method=rank_method, descending=descending)
        return pl.int_range(1, pl.len() + 1)

    def dense_rank(self, *, order_by: Sequence[Tuple[PolarsExpr, bool]] = (), **kwargs: Any) -> PolarsExpr:
        """The rank of the current row, without gaps.

        Args:
            order_by: (key, descending) pairs in priority order.

        Returns:
            Dense rank expression (requires .over() for partition context).
        """
        if order_by:
            key, descending = self._rank_key(order_by)
            return key.rank(method="dense", descending=descending)
        return pl.int_range(1, pl.len() + 1)

    def percent_rank(
        self,
        *,
        order_by: Sequence[Tuple[PolarsExpr, bool]] = (),
        partition_by: Sequence[PolarsExpr] = (),
    ) -> PolarsExpr:
        """The relative rank of the current row, over the ranked (non-null key) rows.

        Without a sort key the rank is positional.
        """
        if not order_by:
            n = pl.len()
            return pl.int_range(0, n).cast(pl.Float64) / (n - 1).cast(pl.Float64)
        key, descending = self._rank_key(order_by)
        r = key.rank(method="min", descending=descending)
        n = key.count()
        ranked = (r - 1).cast(pl.Float64) / (n - 1).cast(pl.Float64)
        return pl.when(r.is_null()).then(pl.lit(None, dtype=pl.Float64)).when(n > 1).then(ranked).otherwise(0.0)

    def cume_dist(
        self,
        *,
        order_by: Sequence[Tuple[PolarsExpr, bool]] = (),
        partition_by: Sequence[PolarsExpr] = (),
    ) -> PolarsExpr:
        """The cumulative distribution, over the ranked (non-null key) rows.

        Without a sort key it is positional (row_number / total_rows).
        """
        if not order_by:
            n = pl.len()
            return pl.int_range(1, n + 1).cast(pl.Float64) / n.cast(pl.Float64)
        key, descending = self._rank_key(order_by)
        return key.rank(method="max", descending=descending).cast(pl.Float64) / key.count().cast(pl.Float64)

    # =========================================================================
    # Distribution Functions
    # =========================================================================

    def ntile(
        self,
        x: PolarsExpr,
        /,
        *,
        order_by: Sequence[Tuple[PolarsExpr, bool]] = (),
        partition_by: Sequence[PolarsExpr] = (),
    ) -> PolarsExpr:
        """Return an integer ranging from 1 to the argument value (SQL bucket sizes).

        The first ``N mod x`` buckets hold one extra row. ``N`` counts the ranked
        (non-null key) rows; without a sort key it is the positional row count.

        Args:
            x: Number of buckets (must be positive integer).
        """
        if not order_by:
            n = pl.len().cast(pl.Int64)
            rn0 = pl.int_range(0, pl.len()).cast(pl.Int64)
        else:
            key, descending = self._rank_key(order_by)
            n = key.count().cast(pl.Int64)
            rn0 = key.rank(method="ordinal", descending=descending).cast(pl.Int64) - 1
        q, r = n // x, n % x
        big = r * (q + 1)  # rows held by the r buckets that get one extra row
        bucket = pl.when(rn0 < big).then(rn0 // (q + 1) + 1).otherwise(r + (rn0 - big) // q + 1)
        return pl.when(rn0.is_null()).then(None).otherwise(bucket)

    # =========================================================================
    # Value Access Functions
    # =========================================================================

    def first_value(self, x: PolarsExpr, /) -> PolarsExpr:
        """Returns the first value in the window.

        Args:
            expression: x to get first value from.

        Returns:
            First value expression.
        """
        return x.first()

    def last_value(self, x: PolarsExpr, /) -> PolarsExpr:
        """Returns the last value in the window.

        Args:
            x: Expression to get last value from.

        Returns:
            Last value expression.
        """
        return x.last()

    def nth_value(
        self,
        x: PolarsExpr,
        /,
        window_offset: Any = 1,
    ) -> PolarsExpr:
        """Returns a value from the nth row based on the window_offset.

        Args:
            x: Expression to evaluate.
            window_offset: Position in window (1-indexed), as a visited expression.

        Returns:
            Value at specified position, or null if out of range.
        """
        return x.get(window_offset - 1, null_on_oob=True)

    def lead(
        self,
        x: PolarsExpr,
        /,
        row_offset: Any = 1,
        default: Any = None,
    ) -> PolarsExpr:
        """Return a value from a following row based on physical offset.

        Args:
            x: Expression to evaluate.
            row_offset: Number of rows to look ahead (default 1).
                Accepts pl.Expr (literal) or int.
            default: Default value if offset is out of range.

        Returns:
            Value from following row.
        """
        if default is not None:
            return x.shift(-row_offset).fill_null(default)
        return x.shift(-row_offset)

    def lag(
        self,
        x: PolarsExpr,
        /,
        row_offset: Any = 1,
        default: Any = None,
    ) -> PolarsExpr:
        """Return a value from a previous row based on physical offset.

        Args:
            x: Expression to evaluate.
            row_offset: Number of rows to look back (default 1).
                Accepts pl.Expr (literal) or int.
            default: Default value if offset is out of range.

        Returns:
            Value from previous row.
        """
        if default is not None:
            return x.shift(row_offset).fill_null(default)
        return x.shift(row_offset)

    # =========================================================================
    # Window Application
    # =========================================================================

    lowers_row_frames_at_leaf = True

    # Frame bounds are clamped to this many rows. Polars rolling offsets are i64 and no partition approaches it.
    _FRAME_LIMIT = 2**40

    @staticmethod
    def _frame_offset(bound: Optional[WindowBound]) -> Optional[int]:
        """Signed row offset of a frame bound: ``None`` unbounded, 0 current row, negative preceding, positive following."""
        if bound is None or bound.bound_type in (
            WindowBoundType.UNBOUNDED_PRECEDING,
            WindowBoundType.UNBOUNDED_FOLLOWING,
        ):
            return None
        if bound.bound_type == WindowBoundType.CURRENT_ROW:
            return 0
        return bound.offset if bound.bound_type == WindowBoundType.FOLLOWING else -bound.offset

    def apply_row_frame(
        self,
        expression: PolarsExpr,
        *,
        lower_bound: Optional[WindowBound],
        upper_bound: Optional[WindowBound],
        empty_frame_null: bool,
    ) -> PolarsExpr:
        """Evaluate one aggregate (or first/last/nth value) over each row's frame of the partition.

        The frame ``[i + lower, i + upper]`` around row position ``i`` is the Polars rolling window
        ``(i + lower - 1, i + upper]`` over the row positions ``pl.int_range(pl.len())``; the finished
        expression's ``.over(partition, order_by)`` supplies the partition and its order, so the positions
        are per-partition. ``closed="right"`` keeps the period at least 1 (a one-row frame has period 1; a
        ``closed="both"`` period of 0 is rejected outside ``.over``). An unbounded side is clamped to
        ``_FRAME_LIMIT`` rows; both sides unbounded is the whole partition, which needs no rolling.

        An empty frame (a window running off the partition) is NULL, as in SQL: the call is masked with
        the rolling row count. ``empty_frame_null`` is False for the counting aggregates, which give 0.
        """
        lower, upper = self._frame_offset(lower_bound), self._frame_offset(upper_bound)
        if lower is None and upper is None:
            return expression
        limit = self._FRAME_LIMIT
        lower = -limit if lower is None else max(-limit, min(limit, lower))
        upper = limit if upper is None else max(-limit, min(limit, upper))
        if empty_frame_null:
            expression = pl.when(pl.len() > 0).then(expression)
        return expression.rolling(
            pl.int_range(pl.len()), period=f"{upper - lower + 1}i", offset=f"{lower - 1}i", closed="right",
        )

    def apply_window(
        self,
        expr: PolarsExpr,
        partition_by: List[Any],
        order_by: List[Tuple[Any, bool]],
        lower_bound: Optional[WindowBound] = None,
        upper_bound: Optional[WindowBound] = None,
        nulls_last: bool = False,
        order_nulls_last: Sequence[bool] = (),
    ) -> PolarsExpr:
        """Apply window context to a Polars expression.

        Args:
            expr: The native Polars expression to apply windowing to.
            partition_by: List of native partition expressions.
            order_by: List of (expression, descending) tuples.
            lower_bound: Ignored here: a row frame is applied to each frame-sensitive call by ``apply_row_frame``.
            upper_bound: Ignored here (see ``lower_bound``).
            nulls_last: The window holds a rank-family function: with several sort keys the rows are ordered by the
                rank ordering (all-null keys last, a partially-null row's null key first, either direction) and
                ``order_nulls_last`` is ignored, as on Ibis.
            order_nulls_last: Per sort key, whether null keys sort after the others (``SortField.nulls_last``,
                default ``True``); empty means every key sorts nulls last.

        Returns:
            Expression with window context applied via .over().
        """
        if not partition_by and not order_by:
            return expr
        over_kwargs: dict[str, Any] = {}
        if order_by and nulls_last and len(order_by) > 1:
            # The window holds a rank-family function (backlog 376): rows whose keys are all null sort after every
            # other row, and a partially-null row puts its null key before the present values in either direction,
            # as the Ibis rank ordering does, so every call in the composite sees one row order.
            all_null = pl.all_horizontal([col.is_null() for col, _ in order_by]).cast(pl.Int8)
            cols = [all_null]
            for col, desc in order_by:
                cols.append(-col.is_null().cast(pl.Int8))
                cols.append(col.rank("dense", descending=True) if desc else col)
            over_kwargs["order_by"] = cols
        elif order_by:
            null_flags = tuple(order_nulls_last) or (True,) * len(order_by)
            desc_flags = {desc for _, desc in order_by}
            if len(desc_flags) == 1 and len(set(null_flags)) == 1:
                # Polars .over() takes one descending flag and one nulls_last flag for every key.
                cols = [col for col, _ in order_by]
                if desc_flags.pop():
                    over_kwargs["descending"] = True
                over_kwargs["nulls_last"] = null_flags[0]
            else:
                # Mixed directions or null placements: every key becomes an ascending "is null" flag (null keys
                # last, or first when negated) followed by the key itself, or by its descending dense rank for a
                # descending key (backlog 364). Null keys of a descending key rank null, so the flag decides them.
                cols = []
                for (col, desc), nulls_after in zip(order_by, null_flags):
                    is_null = col.is_null().cast(pl.Int8)
                    cols.append(is_null if nulls_after else -is_null)
                    cols.append(col.rank("dense", descending=True) if desc else col)
            over_kwargs["order_by"] = cols if len(cols) > 1 else cols[0]
        if partition_by:
            return expr.over(*partition_by, **over_kwargs)
        return expr.over(**over_kwargs)
