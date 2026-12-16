"""Ibis WindowArithmeticExpressionProtocol implementation.

Implements window operations for the Ibis backend.

Note: Window functions in Ibis require window context using .over().
These implementations return expressions that can be used with window specifications.
"""

from __future__ import annotations

from typing import Any, List, Optional, Sequence, Tuple, TYPE_CHECKING

import ibis
from ibis.common.deferred import Deferred, Just

from ..base import IbisBaseExpressionSystem
from mountainash.expressions.core.expression_protocols.expression_systems.substrait import SubstraitWindowArithmeticExpressionSystemProtocol
from mountainash.core.constants import WindowBoundType
from mountainash.expressions.core.expression_nodes.substrait.exn_window_spec import WindowBound

if TYPE_CHECKING:
    from mountainash.core.types import IbisNumericExpr


class SubstraitIbisWindowArithmeticExpressionSystem(IbisBaseExpressionSystem, SubstraitWindowArithmeticExpressionSystemProtocol["IbisNumericExpr"]):
    """Ibis implementation of WindowArithmeticExpressionProtocol.

    Implements window functions:
    - Ranking: row_number, rank, dense_rank, percent_rank, cume_dist
    - Distribution: ntile
    - Value access: first_value, last_value, nth_value, lead, lag

    Note: These functions require window context via .over().
    """

    # =========================================================================
    # Ranking Functions
    # =========================================================================

    @staticmethod
    def _deferred(window_function: Any) -> Any:
        """Defer a context-free window function so it composes with deferred sort keys (``_['col']``)."""
        return Deferred(Just(window_function))

    @staticmethod
    def _ranked_mask(order_by: Sequence[Tuple[IbisNumericExpr, bool]]) -> Any:
        """True unless every sort key is null (the row belongs to the ranked set)."""
        keys = [key for key, _ in order_by]
        mask = keys[0].notnull()
        for key in keys[1:]:
            mask = mask | key.notnull()
        return mask

    @staticmethod
    def _partition_window(partition_by: Sequence[Any]) -> Any:
        return ibis.window(group_by=list(partition_by)) if partition_by else ibis.window()

    def _ranked_count(self, mask: Any, partition_by: Sequence[Any]) -> Any:
        """Ranked rows in the partition; its own partition-only window keeps it frame- and order-free."""
        return mask.cast("int64").sum().over(self._partition_window(partition_by))

    def _masked(self, order_by: Sequence[Tuple[IbisNumericExpr, bool]], ranked: Any) -> Any:
        """Null rank for rows whose sort keys are all null."""
        if not order_by:
            return ranked
        return ibis.ifelse(self._ranked_mask(order_by), ranked, ibis.null())

    def row_number(self, *, order_by: Sequence[Tuple[IbisNumericExpr, bool]] = ()) -> IbisNumericExpr:
        """The number of the current row within its partition, starting at 1.

        Args:
            order_by: Ignored — Ibis ranking gets ordering from apply_window.

        Returns:
            Row number expression (requires .over() for partition context).

        Ibis numbers from 0; ``+ 1`` gives the 1-based Substrait result.
        """
        return self._masked(order_by, ibis.row_number() + 1)

    def rank(self, *, order_by: Sequence[Tuple[IbisNumericExpr, bool]] = (), rank_method: str = "min", **kwargs: Any) -> IbisNumericExpr:
        """The rank of the current row, with gaps.

        Args:
            order_by: Ignored — Ibis ranking gets ordering from apply_window.
            rank_method: Rank method — only 'min' is supported (SQL RANK).
                'average' and 'max' have no SQL equivalent.

        Returns:
            Rank expression (requires .over() for partition context).

        Raises:
            BackendCapabilityError: For rank methods without SQL equivalents.

        Ibis numbers from 0; ``+ 1`` gives the 1-based Substrait result.
        """
        from mountainash.core.types import BackendCapabilityError
        from mountainash.expressions.core.expression_system.function_keys.enums import FKEY_MOUNTAINASH_WINDOW

        if rank_method in ("average", "max"):
            raise BackendCapabilityError(
                backend=self.BACKEND_NAME,
                function_key=FKEY_MOUNTAINASH_WINDOW.RANK_AVERAGE if rank_method == "average" else FKEY_MOUNTAINASH_WINDOW.RANK_MAX,
                message=f"Ibis has no SQL equivalent for rank(method='{rank_method}'). "
                f"SQL only supports RANK (method='min'), DENSE_RANK (method='dense'), "
                f"and ROW_NUMBER (method='ordinal').",
            )
        return self._masked(order_by, ibis.rank() + 1)

    def dense_rank(self, *, order_by: Sequence[Tuple[IbisNumericExpr, bool]] = ()) -> IbisNumericExpr:
        """The rank of the current row, without gaps.

        Args:
            order_by: Ignored — Ibis ranking gets ordering from apply_window.

        Returns:
            Dense rank expression (requires .over() for partition context).

        Ibis numbers from 0; ``+ 1`` gives the 1-based Substrait result.
        """
        return self._masked(order_by, ibis.dense_rank() + 1)

    def percent_rank(
        self,
        *,
        order_by: Sequence[Tuple[IbisNumericExpr, bool]] = (),
        partition_by: Sequence[Any] = (),
    ) -> IbisNumericExpr:
        """The relative rank of the current row, over the ranked (non-null key) rows.

        Without a sort key the native positional function is used.
        """
        if not order_by:
            return ibis.percent_rank()
        mask = self._ranked_mask(order_by)
        n = self._ranked_count(mask, partition_by)
        return ibis.ifelse(mask, ibis.ifelse(n > 1, self._deferred(ibis.rank()) / (n - 1), 0.0), ibis.null())

    def cume_dist(
        self,
        *,
        order_by: Sequence[Tuple[IbisNumericExpr, bool]] = (),
        partition_by: Sequence[Any] = (),
    ) -> IbisNumericExpr:
        """The cumulative distribution, over the ranked (non-null key) rows."""
        if not order_by:
            return ibis.cume_dist()
        mask = self._ranked_mask(order_by)
        total = mask.count().over(self._partition_window(partition_by))
        # Native cume_dist counts every partition row; unranked rows sort last, so rescale by the ranked count.
        return ibis.ifelse(mask, self._deferred(ibis.cume_dist()) * total / self._ranked_count(mask, partition_by), ibis.null())

    # =========================================================================
    # Distribution Functions
    # =========================================================================

    def ntile(
        self,
        x: IbisNumericExpr,
        /,
        *,
        order_by: Sequence[Tuple[IbisNumericExpr, bool]] = (),
        partition_by: Sequence[Any] = (),
    ) -> IbisNumericExpr:
        """Return an integer ranging from 1 to the argument value (SQL bucket sizes).

        The first ``N mod x`` buckets hold one extra row; ``N`` counts the ranked
        (non-null key) rows.

        Args:
            x: Number of buckets (must be positive integer).
        """
        if not order_by:
            # Keyless: Ibis rejects ntile without an order key (SignatureValidationError).
            return ibis.ntile(x) + 1
        mask = self._ranked_mask(order_by)
        rows = self._ranked_count(mask, partition_by)
        q, r = rows // x, rows % x
        big = r * (q + 1)
        rn0 = self._deferred(ibis.row_number())
        bucket = ibis.ifelse(rn0 < big, rn0 // (q + 1) + 1, r + (rn0 - big) // q + 1)
        return ibis.ifelse(mask, bucket, ibis.null())

    # =========================================================================
    # Value Access Functions
    # =========================================================================

    def first_value(self, x: IbisNumericExpr, /) -> IbisNumericExpr:
        """Returns the first value in the window.

        Args:
            x: Expression to get first value from.

        Returns:
            First value expression.
        """
        return x.first()

    def last_value(self, x: IbisNumericExpr, /) -> IbisNumericExpr:
        """Returns the last value in the window.

        Args:
            x: Expression to get last value from.

        Returns:
            Last value expression.
        """
        return x.last()

    def nth_value(
        self,
        x: IbisNumericExpr,
        /,
        window_offset: Any = 1,
    ) -> IbisNumericExpr:
        """Returns a value from the nth row based on the window_offset.

        Args:
            x: Expression to evaluate.
            window_offset: Position in window (1-indexed), as a visited expression.

        Returns:
            Value at specified position, or null if out of range.
        """
        return x.nth(window_offset - 1)

    def lead(
        self,
        x: IbisNumericExpr,
        /,
        row_offset: Any = 1,
        default: Any = None,
    ) -> IbisNumericExpr:
        """Return a value from a following row based on physical offset.

        Args:
            x: Expression to evaluate.
            row_offset: Number of rows to look ahead (default 1).
                Accepts Ibis expressions or int.
            default: Default value if offset is out of range.

        Returns:
            Value from following row.
        """
        if default is not None:
            return x.lead(row_offset, default=default)
        return x.lead(row_offset)

    def lag(
        self,
        x: IbisNumericExpr,
        /,
        row_offset: Any = 1,
        default: Any = None,
    ) -> IbisNumericExpr:
        """Return a value from a previous row based on physical offset.

        Args:
            x: Expression to evaluate.
            row_offset: Number of rows to look back (default 1).
                Accepts Ibis expressions or int.
            default: Default value if offset is out of range.

        Returns:
            Value from previous row.
        """
        if default is not None:
            return x.lag(row_offset, default=default)
        return x.lag(row_offset)

    # =========================================================================
    # Window Application
    # =========================================================================

    def apply_window(
        self,
        expr: IbisNumericExpr,
        partition_by: List[Any],
        order_by: List[Tuple[Any, bool]],
        lower_bound: Optional[WindowBound] = None,
        upper_bound: Optional[WindowBound] = None,
        nulls_last: bool = False,
        order_nulls_last: Sequence[bool] = (),
    ) -> IbisNumericExpr:
        """Apply window context to an Ibis expression.

        Args:
            expr: The native Ibis expression to apply windowing to.
            partition_by: List of native partition expressions.
            order_by: List of (expression, descending) tuples.
            lower_bound: Optional frame lower bound.
            upper_bound: Optional frame upper bound.
            nulls_last: The expression holds a rank-family function: order explicitly so rows whose
                sort keys are all null rank last (masked to NULL), and drop any row frame.
            order_nulls_last: Per sort key, whether null keys sort after the others (``SortField.nulls_last``,
                default ``True``); empty means every key sorts nulls last. Ignored for rank-family windows.

        Returns:
            Expression with window context applied via .over().
        """
        ibis_order = []
        if nulls_last:
            keys = [col_expr for col_expr, _ in order_by]
            if len(keys) > 1:  # rows whose keys are all null sort after every ranked row
                ibis_order.append(self._ranked_mask([(k, False) for k in keys]).cast("int8").negate() + 1)
            # One key: NULLS LAST (null rows are masked anyway). Several keys: NULLS FIRST, as Polars sorts a
            # partially-null struct, so partially-null rows rank identically on every backend.
            first = len(keys) > 1
            for col_expr, descending in order_by:
                ibis_order.append(
                    ibis.desc(col_expr, nulls_first=first) if descending else ibis.asc(col_expr, nulls_first=first)
                )
        else:
            null_flags = tuple(order_nulls_last) or (True,) * len(order_by)
            for (col_expr, descending), nulls_after in zip(order_by, null_flags):
                sort = ibis.desc if descending else ibis.asc
                ibis_order.append(sort(col_expr, nulls_first=not nulls_after))

        window_kwargs: dict[str, Any] = {}
        if partition_by:
            window_kwargs["group_by"] = partition_by
        if ibis_order:
            window_kwargs["order_by"] = ibis_order
        if (lower_bound is not None or upper_bound is not None) and not nulls_last:
            # SQL ignores a frame for rank functions; a frame would also leak into the denominators.
            lower = self._bound_to_rows(lower_bound)
            upper = self._bound_to_rows(upper_bound)
            window_kwargs["rows"] = (lower, upper)

        window = ibis.window(**window_kwargs)
        return expr.over(window)

    @staticmethod
    def _bound_to_rows(bound: Optional[WindowBound]) -> Any:
        """Convert a WindowBound to an Ibis ``rows=(lower, upper)`` value.

        Signed offsets, as Ibis expects: ``None`` unbounded, ``0`` current row,
        ``-n`` n rows preceding, ``+n`` n rows following. ``WindowBound.offset``
        is the absolute distance, so PRECEDING negates it.
        """
        if bound is None:
            return None
        if bound.bound_type == WindowBoundType.CURRENT_ROW:
            return 0
        if bound.bound_type == WindowBoundType.PRECEDING:
            return -bound.offset
        if bound.bound_type == WindowBoundType.FOLLOWING:
            return bound.offset
        return None  # UNBOUNDED_PRECEDING or UNBOUNDED_FOLLOWING
