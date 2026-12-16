"""Ibis implementation of Mountainash extension relation operations."""

from __future__ import annotations

import functools
import operator
from typing import TYPE_CHECKING, Any, Optional

import ibis
import ibis.expr.types as ir

if TYPE_CHECKING:
    from mountainash.relations.core.execution.location import ExecutionLocation


from mountainash.core.types import BackendCapabilityError
from mountainash.relations.core.relation_system.relation_keys.enums import RKEY_MOUNTAINASH_REL
from mountainash.relations.core.relation_protocols.relation_systems.extensions_mountainash import (
    MountainashExtensionRelationSystemProtocol,
)
from mountainash.relations.backends.relation_systems.ibis._sqlite_compat import (
    ensure_sqlite_nat_adapter,
)


@ibis.udf.scalar.builtin(name="error")
def _duckdb_error(message: str) -> bool:
    """DuckDB's ``error(msg)``: aborts the query when evaluated."""


def _duckdb_explode_shape_guard(cols: list[ir.ArrayValue]) -> ir.BooleanValue:
    """Polars' multi-column explode contract: every list null, or none null with
    equal lengths; any other row raises (Polars ``ShapeError``)."""
    all_null = functools.reduce(operator.and_, [c.isnull() for c in cols])
    none_null = functools.reduce(operator.and_, [c.notnull() for c in cols])
    same_len = functools.reduce(
        operator.and_, [c.length() == cols[0].length() for c in cols[1:]]
    )
    ok = all_null | (none_null & same_len)
    return ibis.ifelse(
        ok, True, _duckdb_error("explode: exploded columns must have matching element counts")
    )


class MountainashIbisExtensionRelationSystem(MountainashExtensionRelationSystemProtocol[ir.Table]):
    """Mountainash-specific relation operations for the Ibis backend."""

    dialect: str | None

    def drop_nulls(self, relation: ir.Table, /, *, subset: Optional[list[str]] = None) -> ir.Table:
        return relation.drop_null(subset)

    def drop_nans(
        self, relation: ir.Table, /, *, subset: Optional[list[str]] = None
    ) -> ir.Table:
        if subset is None:
            schema = relation.schema()
            subset = [
                name for name, dtype in schema.items()
                if dtype.is_floating()
            ]
        if not subset:
            return relation
        import functools
        import operator
        predicates = [~relation[c].isnan() for c in subset]
        combined = functools.reduce(operator.and_, predicates)
        return relation.filter(combined)

    def with_row_index(self, relation: ir.Table, /, *, name: str = "index") -> ir.Table:
        if self.dialect == "ibis-polars":
            raise BackendCapabilityError(
                "Ibis Polars cannot compile the window function needed for row indices.",
                backend="ibis",
                function_key=RKEY_MOUNTAINASH_REL.WITH_ROW_INDEX,
            )
        return relation.mutate(**{name: ibis.row_number()})

    def explode(self, relation: ir.Table, /, *, columns: list[str]) -> ir.Table:
        # Polars defaults (empty_as_null=False, keep_nulls=True): a row whose
        # lists are all empty yields no row; a null list yields one null row.
        relation = relation.filter(
            ~functools.reduce(
                operator.and_,
                [(relation[c].length() == 0).fill_null(False) for c in columns],
            )
        )
        if len(columns) == 1:
            return relation.unnest(columns[0], keep_empty=True)
        # Sequential unnests would form a per-row Cartesian product; zip the
        # arrays into one array of structs so elements pair positionally.
        cols = [relation[c] for c in columns]
        if self.dialect == "ibis-duckdb":
            relation = relation.filter(_duckdb_explode_shape_guard(cols))
            cols = [relation[c] for c in columns]
        zipped = "__mountainash_explode_zip"
        first, *rest = cols
        result = relation.mutate(**{zipped: first.zip(*rest)}).unnest(
            zipped, keep_empty=True
        )
        fields = result[zipped].type().names
        result = result.mutate(
            **{c: result[zipped][f] for c, f in zip(columns, fields)}
        )
        return result.select(*relation.columns)

    def sample(
        self,
        relation: ir.Table,
        /,
        *,
        n: Optional[int] = None,
        fraction: Optional[float] = None,
        seed: Optional[int] = None,
    ) -> ir.Table:
        if fraction is not None:
            return relation.sample(fraction, method="row", seed=seed)
        if n is not None:
            # Native SQL/Arrow row counts are signed 64-bit; larger Python
            # requests still mean all available rows, not an overflowing LIMIT.
            return relation.order_by(ibis.random()).limit(min(n, 2**63 - 1))
        raise ValueError("Either n or fraction must be specified for sample().")

    def unpivot(
        self,
        relation: ir.Table,
        /,
        *,
        on: list[str],
        index: Optional[list[str]] = None,
        variable_name: str = "variable",
        value_name: str = "value",
    ) -> ir.Table:
        from ibis import selectors as s

        return relation.pivot_longer(
            s.cols(*on),
            names_to=variable_name,
            values_to=value_name,
        )

    def pivot(
        self,
        relation: ir.Table,
        /,
        *,
        on: str,
        index: Optional[list[str]] = None,
        values: Optional[str] = None,
        aggregate_function: str = "first",
    ) -> ir.Table:
        kwargs: dict[str, Any] = {
            "on": on,
            "names_from": on,
            "values_agg": aggregate_function,
        }
        if index is not None:
            kwargs["index"] = index
        if values is not None:
            kwargs["values_from"] = values
        return relation.pivot_wider(**kwargs)

    def top_k(
        self, relation: ir.Table, /, *, k: int, by: list[str], descending: bool = True
    ) -> ir.Table:
        # Null placement is nulls-last by contract; it must not follow sort's nulls-first default.
        order = ibis.desc if descending else ibis.asc
        order_keys = [order(col, nulls_first=False) for col in by]
        return relation.order_by(order_keys).limit(k)

    def unnest(
        self, relation: ir.Table, /, *, columns: list[str], separator: str
    ) -> ir.Table:
        result = relation
        for col in columns:
            struct_col = result[col]
            field_names = struct_col.type().names
            prefix = f"{col}{separator}" if separator else ""
            result = result.mutate(
                **{f"{prefix}{field}": struct_col[field] for field in field_names}
            )
            result = result.drop(col)
        return result

    def _native_scan_for(
        self, resource: Any, dialect: Any, *, location: ExecutionLocation | None = None,
    ) -> bool:
        return self._native_scan_paths(resource, dialect, location=location) is not None

    def _native_scan_paths(
        self, resource: Any, dialect: Any, *, location: ExecutionLocation | None = None,
    ) -> list[str] | None:
        """The one native-scan decision (predicate and reader), yielding the
        effective paths. Routing classifies the descriptor-resolved location; under
        an active policy only DuckDB reads natively, and a directory whose path
        has glob characters falls back (its confinement is then refused there)."""
        import os

        import ibis

        from mountainash.core.io import is_remote
        from mountainash.core.location import resolve_resource_location, resource_policy
        from mountainash.relations.backends.relation_systems import resource_files as rf

        if resource.data is not None or resource.path is None:
            return None
        fmt = self._detect_format_name(resource)
        raw_path = resource.path
        paths = raw_path if isinstance(raw_path, list) else [raw_path]
        all_local = all(not is_remote(resolve_resource_location(resource, p)) for p in paths)
        no_glob = all("*" not in p and "?" not in p and "[" not in p for p in paths)
        no_archive = all(not p.lower().endswith((".gz", ".zip")) for p in paths)
        con = location.connection if location is not None and location.connection is not None else ibis.get_backend()
        native = {"csv": "read_csv", "parquet": "read_parquet"}.get(fmt)
        if not (
            all_local and no_glob and no_archive and native
            and hasattr(con, native)
            and (fmt != "csv" or rf.dialect_is_default(dialect))
        ):
            return None
        policy = resource_policy(resource)
        if policy is not None:
            key = location.dialect if location is not None and location.dialect else f"ibis-{con.name}"
            if key != "ibis-duckdb":
                return None
        effective = rf.confined_local_paths(resource, tree=policy is not None)
        if effective is None:
            return None
        if policy is not None and any(
            os.path.isdir(p) and any(c in p for c in "[*?") for p in effective
        ):
            return None
        return effective

    def read_resource(self, resource: Any, *, location: ExecutionLocation | None = None) -> ir.Table:
        """Load a DataResource into an Ibis table. Native engine reads for local
        plain CSV/Parquet (default dialect); Arrow-coerced fallback (no pandas)
        for JSON, glob, archive, remote, and non-default-dialect CSV -- uniform
        with the other backends (spec §A.6)."""
        from mountainash.core.lowering_reuse import OCCURRENCE

        self._resource_lowering = OCCURRENCE
        dialect = resource.to_dialect()
        if resource.data is not None:
            from mountainash.relations.backends.relation_systems.polars.extensions_mountainash.relsys_pl_ext_ma_util import (
                MountainashPolarsExtensionRelationSystem,
            )
            reader = MountainashPolarsExtensionRelationSystem()
            arrow = reader._read_inline_arrow(resource)
            self._resource_lowering = reader._resource_lowering
            if location is None:
                ensure_sqlite_nat_adapter()
                return ibis.memtable(arrow)
            return self._import_resource(arrow, location)

        fmt = self._detect_format_name(resource)
        assert resource.path is not None, f"DataResource '{resource.name}' has no path"

        import os

        from mountainash.core.location import resource_policy
        from mountainash.relations.backends.relation_systems import resource_files as rf

        if fmt == "csv":
            rf.ensure_dialect_supported(dialect)
        paths = self._native_scan_paths(resource, dialect, location=location)
        if paths is not None:
            if resource_policy(resource) is not None:  # files are literal; directories unchanged
                paths = [p if os.path.isdir(p) else rf.escape_duckdb_glob(p) for p in paths]
            native = {"csv": "read_csv", "parquet": "read_parquet"}[fmt]
            con = location.connection if location is not None and location.connection is not None else ibis.get_backend()
            return getattr(con, native)(paths if len(paths) > 1 else paths[0])

        # Fallback: mountainash-files -> Arrow -> memtable (no pandas). The files
        # reader honours the full CSV dialect via CsvSpec (>=26.7.1).
        arrow = rf.parse_resource_to_arrow(resource, dialect=dialect)
        if location is None:
            ensure_sqlite_nat_adapter()
            return ibis.memtable(arrow)
        return self._import_resource(arrow, location)

    @staticmethod
    def _detect_format_name(resource: Any) -> str:
        from mountainash.relations.backends.relation_systems.polars.extensions_mountainash.relsys_pl_ext_ma_util import (
            MountainashPolarsExtensionRelationSystem,
        )
        return MountainashPolarsExtensionRelationSystem._detect_format(resource)

    def empty_frame(self, spec: Any) -> ir.Table:
        """Typed-empty Ibis table via Arrow (no pandas)."""
        from mountainash.relations.backends.relation_systems.polars.extensions_mountainash.relsys_pl_ext_ma_util import (
            MountainashPolarsExtensionRelationSystem,
        )
        lf = MountainashPolarsExtensionRelationSystem().empty_frame(spec)
        arrow = lf.collect().to_arrow()
        return ibis.memtable(arrow)

    def fetch_from_end(self, relation: ir.Table, count: int, /) -> ir.Table:
        offset = ibis.greatest(relation.count() - count, 0)
        return relation.limit(count, offset=offset)

    def join_asof(
        self,
        left: ir.Table,
        right: ir.Table,
        *,
        on: str,
        by: Optional[list[str]],
        strategy: str,
        tolerance: Any,
    ) -> ir.Table:
        if self.dialect == "ibis-polars" and strategy in ("forward", "nearest"):
            raise BackendCapabilityError(
                "Ibis Polars cannot compile forward or nearest asof join emulation; backward is supported.",
                backend="ibis",
                function_key=RKEY_MOUNTAINASH_REL.JOIN_ASOF,
            )
        # backward has a native ASOF JOIN translation on duckdb and polars;
        # sqlite has none, and forward/nearest have no native direction
        # control anywhere -- those route through the emulation.
        if strategy == "backward" and self.dialect in ("ibis-duckdb", "ibis-polars"):
            return self._native_asof(left, right, on=on, by=by, tolerance=tolerance)
        return self._emulate_asof(
            left, right, on=on, by=by, strategy=strategy, tolerance=tolerance
        )

    def _native_asof(
        self,
        left: ir.Table,
        right: ir.Table,
        *,
        on: str,
        by: Optional[list[str]],
        tolerance: Any,
    ) -> ir.Table:
        """Native asof_join for `backward` on ibis-duckdb/ibis-polars, with `by`
        translated to predicates (ibis 12 has no `by` parameter) and
        Polars-parity schema (the `{on}_right` column ibis 12.0.0's asof_join
        always emits is dropped -- a pre-existing leak in the current
        codebase, only caught because this plan's tests do full-row Polars-
        oracle equality).

        One DECLARED (not fixed) divergence from Polars on ibis-duckdb:
        IB-REL-17 (row order for interleaved `by` groups is grouped-by-value,
        not left-input-preserving). Polars documents backward ASOF as selecting
        the last right row whose key is less than or equal to the left key; this
        native path matches that duplicate-right tie rule.

        One genuine bug IS fixed here, not declared: without an explicit
        secondary sort key, duplicate-LEFT-row order on ibis-duckdb is
        NONDETERMINISTIC (probe-confirmed: varied across 20 fresh-connection
        reps) -- the `_ma_left_id` tiebreak pins this deterministically (and,
        as a side effect, correctly, since duplicate-left-row cases have no
        by-group-interleaving ambiguity). `ibis.row_number()` has no
        translation on ibis-polars (IB-REL-01), and isn't needed there: it
        delegates directly to real Polars' own `join_asof`, which already
        preserves left input order natively and stably with no `order_by` at
        all (probe-confirmed: 20/20 identical reps, including interleaved
        groups) -- adding one there would only break that.
        """
        by_cols = list(by) if by else []
        if self.dialect == "ibis-duckdb":
            left_id = left.mutate(_ma_left_id=ibis.row_number())
            predicates = [left_id[c] == right[c] for c in by_cols]
            result = left_id.asof_join(right, on=on, predicates=predicates, tolerance=tolerance)
            on_right = f"{on}_right"
            drop = [c for c in ([on_right] + [f"{c}_right" for c in by_cols]) if c in result.columns]
            if drop:
                result = result.drop(*drop)
            return result.order_by([*by_cols, on, "_ma_left_id"]).drop("_ma_left_id")

        predicates = [left[c] == right[c] for c in by_cols]
        result = left.asof_join(right, on=on, predicates=predicates, tolerance=tolerance)
        on_right = f"{on}_right"
        drop = [c for c in ([on_right] + [f"{c}_right" for c in by_cols]) if c in result.columns]
        if drop:
            result = result.drop(*drop)
        return result

    def _emulate_asof(
        self,
        left: ir.Table,
        right: ir.Table,
        *,
        on: str,
        by: Optional[list[str]],
        strategy: str,
        tolerance: Any,
    ) -> ir.Table:
        """Emulate an asof join as an Ibis relational expression (spec §5.2)
        for forward/nearest (any SQL dialect) and every strategy on
        ibis-sqlite. Probe-verified (scripts/probes/probe_asof_emulation.py)
        against the Polars oracle for VALUE correctness on every case.

        Composition: presort both inputs by `[by, on]`, assign a row_number
        identity to each, inner-join on the strategy's directional predicate
        (none for `nearest`, ranked purely by distance), rank per left row
        (forward: smallest qualifying key, ties broken by smallest id;
        backward: largest qualifying key, ties broken by largest id; nearest:
        distance then right id descending -- reproduces both "forward wins a
        genuine cross-side tie" and "last wins a same-value duplicate tie"),
        filter rank 0 (0-based), left-keep join, drop internal/collision
        columns.

        DECLARED (not fixed): IB-REL-17 -- the final `order_by([by, on, id])`
        groups rows by `by` value, diverging from Polars' left-input-order
        preservation when groups interleave. Values are always correct.

        Temporal keys: a `datetime.timedelta` tolerance is converted to
        seconds before comparison. Raises BackendCapabilityError for temporal
        on-columns combined with nearest/tolerance on ibis-sqlite (IB-REL-14):
        `IntervalColumn` has no `.abs()`, and `.delta(unit="second")` has no
        sqlite translation (OperationNotDefinedError). Plain forward/backward
        over temporal keys need no distance and work fine on both dialects.
        """
        from datetime import timedelta


        left_cols = list(left.columns)
        right_cols = list(right.columns)
        by_cols = list(by) if by else []

        is_temporal = left[on].type().is_temporal()
        if self.dialect == "ibis-sqlite" and is_temporal and (
            strategy == "nearest" or tolerance is not None
        ):
            raise BackendCapabilityError(
                "ibis-sqlite has no TimestampDelta translation "
                "(OperationNotDefinedError); temporal join_asof nearest/tolerance "
                "distance cannot be computed on this dialect. Use ibis-duckdb, "
                "polars, or narwhals for temporal nearest/tolerance asof joins.",
                backend="ibis",
                function_key=RKEY_MOUNTAINASH_REL.JOIN_ASOF,
            )

        if is_temporal and isinstance(tolerance, timedelta):
            tolerance = tolerance.total_seconds()

        def _distance(a, b):
            if is_temporal:
                return a.delta(b, unit="second").abs()
            return (a - b).abs()

        left_sorted = left.order_by([*by_cols, on])
        right_sorted = right.order_by([*by_cols, on])
        left_id = left_sorted.mutate(_ma_left_id=ibis.row_number())
        right_id = right_sorted.mutate(_ma_right_id=ibis.row_number())

        if strategy == "forward":
            pred = right_id[on] >= left_id[on]
        elif strategy == "backward":
            pred = right_id[on] <= left_id[on]
        else:  # nearest: no directional filter, ranked purely by distance below
            pred = ibis.literal(True)
        for col in by_cols:
            pred = pred & (right_id[col] == left_id[col])
        if tolerance is not None:
            pred = pred & (_distance(right_id[on], left_id[on]) <= tolerance)

        cand = left_id.join(right_id, pred)
        on_right = f"{on}_right" if on in left_cols else on

        if strategy == "forward":
            rank_order = [cand[on_right], cand["_ma_right_id"]]
        elif strategy == "backward":
            rank_order = [ibis.desc(cand[on_right]), ibis.desc(cand["_ma_right_id"])]
        else:
            rank_order = [_distance(cand[on_right], cand[on]), ibis.desc(cand["_ma_right_id"])]

        ranked = cand.mutate(
            _ma_rank=ibis.row_number().over(
                ibis.window(group_by="_ma_left_id", order_by=rank_order)
            )
        )
        right_out_cols = [c if c not in left_cols else f"{c}_right" for c in right_cols]
        best = ranked.filter(ranked["_ma_rank"] == 0).select("_ma_left_id", *right_out_cols)

        result = left_id.left_join(best, "_ma_left_id")
        drop_cols = {"_ma_left_id_right", on_right} | {f"{c}_right" for c in by_cols}
        result = result.drop(*[c for c in drop_cols if c in result.columns])
        result = result.order_by([*by_cols, on, "_ma_left_id"])
        public = [c for c in result.columns if c != "_ma_left_id"]
        return result.select(*public)
