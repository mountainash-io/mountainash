from __future__ import annotations

from typing import TYPE_CHECKING, Any, Callable, Literal, Mapping, Optional, Sequence, TypeVar, Union


if TYPE_CHECKING:
    import polars as pl
    from mountainash.conform.drift import ConformCollection, ConformDrift
    from mountainash.core.capabilities.identity import BackendIdentity

from mountainash.core.constants import (
    CONST_BACKEND,
    ExecutionTarget,
    JoinType,
    SetType,
    SortField,
)

from mountainash.relations.core.relation_system.relation_keys.enums import (
    RKEY_MOUNTAINASH_REL,
)
from ..relation_nodes import (
    AggregateRelNode,
    ExtensionRelNode,
    FetchRelNode,
    FilterRelNode,
    JoinRelNode,
    ReadRelNode,
    RelationNode,
    SetRelNode,
    SortRelNode,
)
from .relation_base import RelationBase
from .grouped_relation import GroupedRelation
from .api_builders import RelationProjectionBuilder

_T = TypeVar("_T")

"""Relation fluent API, factory functions, and helpers.

This module provides the user-facing Relation class whose chainable methods
build relational AST nodes.  No backend execution happens here -- only AST
construction.  Terminal operations (collect, to_polars, ...) delegate to the
compilation machinery in RelationBase.
"""
# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _normalize_columns(cols: Any) -> Optional[list[str]]:
    """Normalize column arguments to a list of strings or None.

    - str -> [str]
    - list/tuple -> list
    - None -> None
    """
    if cols is None:
        return None
    if isinstance(cols, str):
        return [cols]
    return list(cols)


def _normalize_execution_target(value: Any) -> ExecutionTarget | None:
    """Validate and normalize a public join target before building its node."""
    if value is None or isinstance(value, ExecutionTarget):
        return value
    if isinstance(value, str):
        if value == "left":
            return ExecutionTarget.LEFT
        if value == "right":
            return ExecutionTarget.RIGHT
    raise ValueError("execute_on must be None, 'left', 'right', or ExecutionTarget")


def _broadcast_sort_flags(name: str, value: Union[bool, Sequence[bool]], count: int) -> list[bool]:
    if isinstance(value, bool):
        return [value] * count
    flags = list(value)
    if len(flags) != count:
        raise ValueError(
            f"Length of {name} ({len(flags)}) does not match "
            f"number of sort columns ({count})"
        )
    return flags


def _normalize_sort_fields(
    columns: tuple[Any, ...],
    descending: Union[bool, Sequence[bool]],
    nulls_last: Union[bool, Sequence[bool]] = False,
) -> list[SortField]:
    """Convert column names and flags to SortField objects.

    Null placement is decided here (default nulls first, as Polars), NOT in
    SortField's own default, which window ``order_by`` shares.
    """
    cols = list(columns)
    desc_list = _broadcast_sort_flags("descending", descending, len(cols))
    nulls_list = _broadcast_sort_flags("nulls_last", nulls_last, len(cols))
    return [
        SortField(column=c, descending=d, nulls_last=n)
        for c, d, n in zip(cols, desc_list, nulls_list)
    ]


_UNIQUE_KEEP = ("any", "first", "last", "none")


def _effective_keep(
    keys: list[Any], keep: str, maintain_order: bool, order_by: Optional[list[str]],
) -> str:
    """Whole-row ``first``/``last`` pick between identical rows: plain DISTINCT, unless the
    caller asks for kept-row positions (``maintain_order``) with no ``order_by`` to define them."""
    if not keys and keep in ("first", "last") and (not maintain_order or order_by):
        return "any"
    return keep


def _normalize_order_by(order_by: Union[str, Sequence[str], None]) -> Optional[list[str]]:
    if order_by is None:
        return None
    cols = [order_by] if isinstance(order_by, str) else list(order_by)
    if not cols or not all(isinstance(c, str) and c for c in cols):
        raise ValueError("order_by must be a column name or a non-empty sequence of column names")
    return cols


def _to_relation_node(other: Any) -> RelationNode:
    """Coerce *other* to a RelationNode.

    - If *other* is a Relation, return its underlying node.
    - Otherwise wrap it in a ReadRelNode (assumes raw data).
    """
    if isinstance(other, Relation):
        return other._node
    return ReadRelNode(dataframe=other)


def _combine_result(node: "RelationNode", operands: "Sequence[Any]") -> "Relation":
    """Build a combined relation, propagating DAG ownership across ALL operands.

    If any operand is a DAGRelation, all DAG-bound operands must share one DAG
    (else ValueError) and the result is a DAGRelation bound to it; otherwise a
    plain Relation. Handles both operand orders and raw-data operands.
    """
    from mountainash.relations.dag.dag_relation import (
        DAGRelation,
        _resolve_shared_dag,
    )

    shared = _resolve_shared_dag(list(operands))
    if shared is not None:
        return DAGRelation(node, shared)
    return Relation(node)


def _compiler_identity(visitor: "Any") -> "BackendIdentity":
    """The backend identity the visitor compiled against (spec 7.1)."""
    from mountainash.core.capabilities.identity import BackendIdentity

    return BackendIdentity(visitor.backend.backend_type, visitor.backend.dialect)


def _record_fetch(result: Any, compiler_identity: Any, *, ibis_stays_deferred: bool = False) -> None:
    """Record a terminal's ``result_fetch`` (item 375). With
    ``ibis_stays_deferred`` an Ibis *result* is handed back unexecuted and
    records nothing. Structured terminals go through ``_resolve_logical_egress``,
    whose ``LOGICAL_TERMINAL`` materialization records instead."""
    from mountainash.core.types import is_ibis_table
    from mountainash.relations.core.execution.observation import record

    if not (ibis_stays_deferred and is_ibis_table(result)):
        record("result_fetch", compiler_identity.family, compiler_identity.dialect)


def _finish_terminal(visitor: Any, thunk: Callable[[], Any], *, release_owned_on_success: bool = False) -> Any:
    """Keep transfer dependencies alive through egress, then hand off or roll back.

    Every session the terminal opened is closed: the retained execution scope
    and the compilation session that carries the root envelope. An eager
    result (``release_owned_on_success``) releases everything it owned; a
    returned deferred graph keeps what it references.
    """
    scopes = [getattr(visitor, "_execution_session", None)]
    egress = getattr(visitor, "_egress_session", None)
    if egress is not None and all(egress is not scope for scope in scopes):
        scopes.append(egress)
    scopes = [scope for scope in scopes if scope is not None]

    def close_all(release_owned: bool) -> None:
        failure: BaseException | None = None
        for scope in scopes:
            try:
                scope.close(release_owned=release_owned)
            except BaseException as cleanup:
                if failure is None:
                    failure = cleanup
        if failure is not None:
            raise failure

    try:
        result = thunk()
    except BaseException as primary:
        try:
            close_all(True)
        except BaseException as cleanup:
            if hasattr(primary, "add_note"):
                primary.add_note(f"Owned-resource cleanup also failed: {type(cleanup).__name__}")
        raise
    close_all(release_owned_on_success)
    return result


_OWN_LOCATION_COLLECT_FAMILIES = frozenset({
    CONST_BACKEND.POLARS, CONST_BACKEND.IBIS, CONST_BACKEND.PANDAS, CONST_BACKEND.PYARROW,
})
_OWN_LOCATION_COLLECT_DIALECTS = frozenset({
    "narwhals-polars", "narwhals-lazy", "narwhals-pandas", "narwhals-pyarrow",
})


def _family_export(native: Any) -> Any:
    """The native value's own family ``export`` to Arrow, collected at its own location."""
    from mountainash.relations.core.execution.location import ExecutionLocation
    from mountainash.relations.core.materialization import ExecutionForm
    from mountainash.relations.core.relation_protocols.relsys_base import get_relation_system

    identity = native.value_identity
    source = ExecutionLocation(identity.family, identity.dialect, ExecutionForm.EAGER, "bound")
    return get_relation_system(identity.family)().export(native.value, source=source)


def _unwrap_native(value: Any, *, unwrap: bool) -> Any:
    """Unwrap a Narwhals frame to its native value when requested.

    Shared by :meth:`Relation.collect` and :meth:`Relation.collect_with_drift`
    after :func:`materialize_native` has already forced any lazy value
    eager. The selected native representation, including pandas, is preserved.
    """
    from mountainash.core.types import is_narwhals_dataframe

    if not (unwrap and is_narwhals_dataframe(value)):
        return value
    return value.to_native()


def _blocking_structured_plans(plans: Any) -> Any:
    """The subset of *plans* that requires a logical terminal snapshot."""
    from types import MappingProxyType
    return MappingProxyType(
        {name: plan for name, plan in plans.items() if plan.requires_logical_terminal}
    )


def _guard_native_terminal(plans: Any) -> None:
    """Raise before any native materialization if a field needs logical
    resolution first (spec Task 5 step 7). ``collect()`` and
    ``collect_with_drift()`` call this before ``materialize_native()`` --
    no native terminal attempt occurs for a structured field that still
    needs decoding.
    """
    from mountainash.relations.core.errors import LogicalTerminalRequired

    blocking = _blocking_structured_plans(plans)
    if blocking:
        raise LogicalTerminalRequired(blocking)


def _resolve_logical_egress(
    result: Any,
    visitor: Any,
    compiler_identity: "BackendIdentity",
    *,
    execution_context: Any,
    to_native: Callable[[Any], Any],
) -> Any:
    """One logical-terminal snapshot, resolved once, handed to the
    requested output adapter (spec Task 5 step 6): compile already
    happened in the caller; this materializes with ``LOGICAL_TERMINAL``
    inside one scope, snapshots once, resolves transported cells once,
    and closes the scope after ``to_native`` finishes building output.
    """
    from mountainash.relations.core.logical_snapshot import (
        logical_terminal_snapshot,
        resolve_logical_snapshot,
    )
    from mountainash.relations.core.materialization import (
        MaterializationPurpose,
        MaterializationScope,
        materialize_native,
    )

    with MaterializationScope() as scope:
        native = materialize_native(
            result, compiler_identity, MaterializationPurpose.LOGICAL_TERMINAL,
            execution_context=execution_context, scope=scope,
        )
        snapshot = logical_terminal_snapshot(native)
        resolved = resolve_logical_snapshot(snapshot, visitor.structured_field_plans)
        return to_native(resolved)


# ---------------------------------------------------------------------------
# Relation
# ---------------------------------------------------------------------------

class Relation(RelationBase):
    """Fluent builder for relational query plans.

    Every chainable method returns a new Relation wrapping a new AST node
    whose ``input`` is the current node.  No execution occurs until a
    terminal operation is called.
    """

    _FLAT_NAMESPACES: tuple[type, ...] = (
        RelationProjectionBuilder,
    )

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(f"'{type(self).__name__}' has no attribute '{name}'")
        for ns_cls in self._FLAT_NAMESPACES:
            if name in ns_cls.__dict__:
                ns = ns_cls(self)
                return getattr(ns, name)
        raise AttributeError(f"'{type(self).__name__}' has no attribute '{name}'")

    def _make(self, node: RelationNode) -> "Relation":
        """Construct a same-typed relation around ``node``.

        The single construction hook for all chaining and internal terminal
        compositions. Subclasses (``DAGRelation``) override this so a chained
        call preserves the subclass and its DAG binding. Never call
        ``Relation(...)`` directly inside an instance method — always
        ``self._make(...)``.
        """
        return Relation(node)

    def _without_resource_schema_conform(self) -> Relation:
        """Copy resource-read leaves for validation before validator conform."""
        from ..relation_nodes.extensions_mountainash import ResourceReadRelNode

        return self._make(
            self._walk_and_push(
                self._node,
                lambda node: node.model_copy(update={"apply_schema_conform": False}),
                ResourceReadRelNode,
            )
        )

    # --- Filtering ---

    def filter(self, *predicates: Any) -> Relation:
        """Filter rows.  Multiple predicates produce chained FilterRelNodes.

        A non-terminal ternary predicate (``t_gt``, ``t_and``, ...) is booleanized
        with ``t_is_true``: only TRUE rows pass. Write a terminal booleanizer
        (``t_maybe_true()`` ...) to choose another policy.
        """
        result = self
        for pred in predicates:
            result = result._make(
                FilterRelNode(input=result._node, predicate=pred)
            )
        return result

    # --- Conformance ---

    def conform(
        self,
        spec: Any,
        *,
        contract: Optional[Union[str, Mapping[str, str]]] = None,
        apply_value_transforms: bool = True,
    ) -> Relation:
        """Conform the relation to a TableSchema.

        Stores the TableSchema as a ConformRelNode in the plan tree. The actual
        transformation (missingValues, type casting, fieldsMatch enforcement)
        happens at compile time when column information is available.

        Args:
            spec: A TableSchema describing the target schema. Set
                ``fields_match`` to control overflow/underflow behavior:
                ``"exact"`` (the default when unset) requires the output
                columns to match the spec exactly; ``"open"`` keeps unmapped
                columns; ``"partial"`` drops them; stricter modes enforce
                column presence.
            contract: Optional reconciliation-contract override, layered on
                top of any ``TableSchema.contract`` and the ``fields_match``
                preset (highest precedence). A scalar string (e.g.
                ``"freeze"``) applies to the extension dimensions
                (``data_type``, ``keys``) only; a dict maps dimension name ->
                mode explicitly (``extra_columns``, ``missing_columns``,
                ``data_type``, ``keys``). Validated eagerly here so malformed
                input fails at build time, not at collect().

        Returns:
            A new Relation wrapping a ConformRelNode.
        """
        if contract is not None:
            from mountainash.conform.contract import (
                EXTENSION_DIMENSIONS,
                validate_contract_dict,
            )
            if isinstance(contract, str):
                validate_contract_dict({dim: contract for dim in EXTENSION_DIMENSIONS})
            else:
                validate_contract_dict(contract)
        from ..relation_nodes.extensions_mountainash.reln_ext_conform import ConformRelNode
        from copy import deepcopy

        # Own the declarations: later edits to the caller's spec/override must
        # not change this relation. Mapping proxies reject deepcopy, so a
        # supplied override is normalised to a dict first.
        contract_value = (
            contract if contract is None or isinstance(contract, str) else dict(contract)
        )
        owned_spec, owned_contract = deepcopy((spec, contract_value))
        return self._make(
            ConformRelNode(
                input=self._node,
                spec=owned_spec,
                contract=owned_contract,
                apply_value_transforms=apply_value_transforms,
            )
        )

    # --- Sorting ---

    def sort(
        self,
        *by: Any,
        descending: Union[bool, list[bool]] = False,
        nulls_last: Union[bool, Sequence[bool]] = False,
    ) -> Relation:
        """Sort rows. Nulls come first unless ``nulls_last`` (Polars semantics)."""
        sort_fields = _normalize_sort_fields(by, descending, nulls_last)
        return self._make(
            SortRelNode(input=self._node, sort_fields=sort_fields)
        )

    # --- Fetch (head / tail / slice) ---

    def head(self, n: int = 5) -> Relation:
        """Return the first *n* rows."""
        return self._make(
            FetchRelNode(input=self._node, count=n, from_end=False)
        )

    def tail(self, n: int = 5) -> Relation:
        """Return the last *n* rows."""
        return self._make(
            FetchRelNode(input=self._node, count=n, from_end=True)
        )

    def slice(self, offset: int, length: Optional[int] = None) -> Relation:
        """Return a slice starting at *offset*."""
        return self._make(
            FetchRelNode(input=self._node, offset=offset, count=length)
        )

    # --- Joins ---

    def join(
        self,
        other: Any,
        *,
        on: Optional[Union[str, list[str]]] = None,
        left_on: Optional[Union[str, list[str]]] = None,
        right_on: Optional[Union[str, list[str]]] = None,
        how: str = "inner",
        suffix: str = "_right",
        coalesce: Optional[bool] = None,
        execute_on: ExecutionTarget | Literal["left", "right"] | None = None,
    ) -> Relation:
        """Join with another relation or raw data.

        Output is all left columns, then all right columns. A right column
        whose name exists on the left gets ``suffix``; if that name is also
        taken, ``_1``, ``_2``, ... is appended (with a ``UserWarning``).

        Args:
            coalesce: Merge each key pair into the left key column (for
                right/outer joins its value is ``coalesce(left, right)``) and
                drop the right key. ``None`` merges keys declared with ``on``
                and keeps both keys for ``left_on``/``right_on``.
        """
        return _combine_result(
            JoinRelNode(
                left=self._node,
                right=_to_relation_node(other),
                join_type=JoinType(how),
                on=_normalize_columns(on),
                left_on=_normalize_columns(left_on),
                right_on=_normalize_columns(right_on),
                suffix=suffix,
                coalesce=coalesce,
                execute_on=_normalize_execution_target(execute_on),
            ),
            [self, other],
        )

    def join_asof(
        self,
        other: Any,
        *,
        on: Optional[Union[str, list[str]]] = None,
        by: Optional[Union[str, list[str]]] = None,
        strategy: str = "backward",
        tolerance: Any = None,
        execute_on: ExecutionTarget | Literal["left", "right"] | None = None,
    ) -> Relation:
        """Asof join with another relation or raw data.

        Output retains all left columns in their original order, followed by
        right payload columns. Shared ``on`` and ``by`` keys appear only on
        the left; colliding right payload names receive ``_right``.

        On Ibis-DuckDB, backward joins may select any right row tied at the
        nearest eligible key; input order does not guarantee a last-row winner.
        Deduplicate right-side keys explicitly when the choice matters.
        """
        return _combine_result(
            JoinRelNode(
                left=self._node,
                right=_to_relation_node(other),
                join_type=JoinType.ASOF,
                on=_normalize_columns(on),
                by=_normalize_columns(by),
                strategy=strategy,
                tolerance=tolerance,
                execute_on=_normalize_execution_target(execute_on),
            ),
            [self, other],
        )

    # --- Aggregation ---

    def group_by(self, *keys: Any) -> GroupedRelation:
        """Group rows by *keys*, returning a GroupedRelation."""
        return GroupedRelation(self._node, list(keys), _origin=self)

    def unique(
        self,
        *columns: Any,
        subset: Optional[list[str]] = None,
        keep: str = "any",
        maintain_order: bool = False,
        order_by: Union[str, Sequence[str], None] = None,
    ) -> Relation:
        """Return distinct rows (whole rows), as Polars ``unique``.

        ``first``/``last``/``maintain_order`` follow the input row order where the backend
        has one, or ``order_by`` (ascending, nulls first) when given.
        """
        if keep not in _UNIQUE_KEEP:
            raise ValueError(f"keep must be one of {_UNIQUE_KEEP}, got {keep!r}")
        order_cols = _normalize_order_by(order_by)
        keys = list(columns) if columns else (subset or [])
        return self._make(
            AggregateRelNode(
                input=self._node, keys=keys, measures=[],
                keep=_effective_keep(keys, keep, maintain_order, order_cols),
                order_by=order_cols, maintain_order=bool(maintain_order),
            )
        )

    # --- Extension operations ---

    def drop_nulls(self, *, subset: Optional[list[str]] = None) -> Relation:
        """Drop rows containing null values."""
        options: dict[str, Any] = {}
        if subset is not None:
            options["subset"] = subset
        return self._make(
            ExtensionRelNode(
                input=self._node,
                operation=RKEY_MOUNTAINASH_REL.DROP_NULLS,
                options=options,
            )
        )

    def drop_nans(self, *, subset: Optional[list[str]] = None) -> Relation:
        """Drop rows containing NaN values.

        When subset is None, only float columns are checked.
        """
        options: dict[str, Any] = {}
        if subset is not None:
            options["subset"] = subset
        return self._make(
            ExtensionRelNode(
                input=self._node,
                operation=RKEY_MOUNTAINASH_REL.DROP_NANS,
                options=options,
            )
        )

    def with_row_index(self, *, name: str = "index") -> Relation:
        """Add a native zero-based ordinal, not a persistent row identity.

        Dtype, column placement and name collisions follow the native backend.
        There is no portable guarantee of output row order or repeatable
        row-to-ordinal assignment across executions. In particular, sorting
        before this operation does not order the SQL row-number window.
        Ordered native frames retain their documented position semantics.
        """
        return self._make(
            ExtensionRelNode(
                input=self._node,
                operation=RKEY_MOUNTAINASH_REL.WITH_ROW_INDEX,
                options={"name": name},
            )
        )

    def explode(self, *columns: Any) -> Relation:
        """Explode list columns into rows."""
        return self._make(
            ExtensionRelNode(
                input=self._node,
                operation=RKEY_MOUNTAINASH_REL.EXPLODE,
                options={"columns": list(columns)},
            )
        )

    def unnest(self, *columns: str, separator: str) -> Relation:
        """Expand struct columns into top-level columns.

        Each field in the struct becomes a new column named
        ``{struct_col}{separator}{field_name}``.
        """
        if not columns:
            raise ValueError("unnest requires at least one column")
        return self._make(
            ExtensionRelNode(
                input=self._node,
                operation=RKEY_MOUNTAINASH_REL.UNNEST,
                options={"columns": list(columns), "separator": separator},
            )
        )

    def sample(
        self,
        *,
        n: Optional[int] = None,
        fraction: Optional[float] = None,
        seed: Optional[int] = None,
    ) -> Relation:
        """Sample rows using a validated common argument contract."""
        from mountainash.relations.core.errors import InvalidSampleArgumentsError

        if (n is None) == (fraction is None):
            raise InvalidSampleArgumentsError(
                "sample() requires exactly one of n or fraction "
                f"(got n={n!r}, fraction={fraction!r})"
            )
        if n is not None and n < 0:
            raise InvalidSampleArgumentsError(f"sample(n=...) must be >= 0, got {n}")
        if fraction is not None and not (0.0 <= fraction <= 1.0):
            raise InvalidSampleArgumentsError(
                f"sample(fraction=...) must be in [0, 1], got {fraction}"
            )
        options: dict[str, Any] = {}
        if n is not None:
            options["n"] = n
        if fraction is not None:
            options["fraction"] = fraction
        if seed is not None:
            options["seed"] = seed
        return self._make(
            ExtensionRelNode(
                input=self._node,
                operation=RKEY_MOUNTAINASH_REL.SAMPLE,
                options=options,
            )
        )

    def unpivot(
        self,
        *,
        on: Union[str, list[str]],
        index: Optional[Union[str, list[str]]] = None,
        variable_name: str = "variable",
        value_name: str = "value",
    ) -> Relation:
        """Unpivot (melt) from wide to long format."""
        return self._make(
            ExtensionRelNode(
                input=self._node,
                operation=RKEY_MOUNTAINASH_REL.UNPIVOT,
                options={
                    "on": _normalize_columns(on),
                    "index": _normalize_columns(index),
                    "variable_name": variable_name,
                    "value_name": value_name,
                },
            )
        )

    def pivot(
        self,
        *,
        on: Union[str, list[str]],
        index: Optional[Union[str, list[str]]] = None,
        values: Optional[Union[str, list[str]]] = None,
        aggregate_function: str = "first",
    ) -> Relation:
        """Pivot from long to wide format."""
        return self._make(
            ExtensionRelNode(
                input=self._node,
                operation=RKEY_MOUNTAINASH_REL.PIVOT,
                options={
                    "on": _normalize_columns(on),
                    "index": _normalize_columns(index),
                    "values": _normalize_columns(values),
                    "aggregate_function": aggregate_function,
                },
            )
        )

    def top_k(
        self,
        k: int,
        *,
        by: Union[str, list[str]],
        descending: bool = True,
    ) -> Relation:
        """Return the top *k* rows ordered by *by*."""
        return self._make(
            ExtensionRelNode(
                input=self._node,
                operation=RKEY_MOUNTAINASH_REL.TOP_K,
                options={
                    "k": k,
                    "by": _normalize_columns(by),
                    "descending": descending,
                },
            )
        )

    # --- Polars-compatible aliases ---

    def limit(self, n: int = 5) -> Relation:
        """Return the first *n* rows. Polars-compatible alias for head()."""
        return self.head(n)

    def melt(
        self,
        *,
        on: Union[str, list[str]],
        index: Optional[Union[str, list[str]]] = None,
        variable_name: str = "variable",
        value_name: str = "value",
    ) -> Relation:
        """Unpivot from wide to long format. Polars-compatible alias for unpivot()."""
        return self.unpivot(
            on=on, index=index, variable_name=variable_name, value_name=value_name,
        )

    def bottom_k(
        self,
        k: int,
        *,
        by: Union[str, list[str]],
    ) -> Relation:
        """Return the bottom *k* rows. Polars-compatible alias for top_k(descending=False)."""
        return self.top_k(k, by=by, descending=False)

    def cross_join(
        self,
        other: Any,
        *,
        execute_on: ExecutionTarget | Literal["left", "right"] | None = None,
    ) -> Relation:
        """Cartesian product. Polars-compatible alias for join(how='cross')."""
        return self.join(other, how="cross", execute_on=_normalize_execution_target(execute_on))

    def first(self) -> Relation:
        """Return the first row. Polars-compatible alias for head(1)."""
        return self.head(1)

    def last(self) -> Relation:
        """Return the last row. Polars-compatible alias for tail(1)."""
        return self.tail(1)

    def remove(self, predicate: Any) -> Relation:
        """Remove rows matching predicate. Polars-compatible complement of filter().

        Rows whose predicate is NULL are kept: ``filter`` keeps only TRUE rows and
        ``remove`` drops only TRUE rows, so together they partition the relation.
        A ternary predicate drops only its TRUE rows.
        """
        return self.filter(predicate.not_().or_(predicate.is_null()))

    # --- Pipe ---

    def pipe(self, func: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        """Apply an arbitrary function to this Relation."""
        return func(self, *args, **kwargs)

    # --- Terminal operations ---

    def snapshot(self) -> Relation:
        """Return an independent, native snapshot, held by the current scope if any.

        Outside a scope its storage follows result/derived-plan reachability.
        SQL snapshots require one idle connection; deferred cleanup runs on the
        owning thread at a later admitted copy or explicit scope release.
        """
        from .materialization_scope import snapshot
        return snapshot(self)

    def compile(self) -> Any:
        """Compile to a native backend plan without materializing.

        For lazy backends (Polars ``LazyFrame``, Ibis) this returns the
        unexecuted plan — use it as an escape hatch to interleave native
        ops before calling :meth:`collect`. For eager backends the result
        is already materialized and :meth:`collect` is a no-op over it.

        Symmetric with the expressions-side ``expr.compile(df)``.
        """
        from mountainash.relations.core.execution.preparation import ExecutionPhase

        result, _visitor = self._compile_and_execute_with_visitor(phase=ExecutionPhase.COMPILE)
        return _finish_terminal(_visitor, lambda: result)

    def explain(self) -> str:
        """Return the backend's query plan as a string, without executing data.

        For Polars, returns the optimized LazyFrame plan. For Ibis, returns
        the SQL string. For other backends, returns repr() of the compiled plan.
        """
        from mountainash.relations.core.execution.preparation import (
            ExecutionPhase, prepare_execution, render_execution,
        )

        prepared = prepare_execution(
            self._apply_optimisations(self._node), phase=ExecutionPhase.EXPLAIN,
        )
        from mountainash.relations.core.owned_copy import assert_prepared_owned_open
        assert_prepared_owned_open(prepared)
        from mountainash.relations.core.relation_nodes.extensions_mountainash import ResourceReadRelNode

        if (any(isinstance(node, ResourceReadRelNode) for node in prepared.nodes.values())
                or prepared.transfers
                or any(loc.binding in ("unbound", "unresolved", "memory")
                       for loc in prepared.locations.values())):
            return render_execution(prepared)
        result, _visitor = self._compile_and_execute_with_visitor(phase=ExecutionPhase.COMPILE)
        _finish_terminal(_visitor, lambda: result)
        from mountainash.core.types import is_polars_lazyframe
        if is_polars_lazyframe(result):
            return result.explain()
        if hasattr(result, "compile") and callable(result.compile):
            try:
                import ibis
                return ibis.to_sql(result)
            except (ImportError, Exception):
                pass
        return render_execution(prepared)

    def collect(self, *, unwrap: bool = True, target: Any = None) -> Any:
        """Execute the plan and return a fully materialized native result.

        A Polars ``LazyFrame`` source returns a ``DataFrame``; Ibis returns a
        deferred, dialect-intact ``Table``; Narwhals returns its native frame.
        Use :meth:`snapshot` for independently owned values fixed at this time.

        Args:
            unwrap: When *True* (default), narwhals wrappers are stripped so
                the caller receives the underlying native value (pandas only
                when the caller's own source was pandas-selected; Polars,
                PyArrow, or Ibis otherwise). Pass *False* to keep the
                narwhals wrapper (useful for internal code that needs
                narwhals-level operations on the result).
            target: Optional execution target -- backend family, dialect
                identifier or Ibis connection -- see
                :meth:`_compile_and_execute_with_visitor`.
        """
        from mountainash.core.limitations import enrich_materialization
        from mountainash.relations.core.materialization import (
            MaterializationPurpose,
            materialize_native,
        )

        result, visitor = self._compile_and_execute_with_visitor(target=target)
        compiler_identity = _compiler_identity(visitor)

        def _materialize_thunk() -> Any:
            _guard_native_terminal(visitor.structured_field_plans)
            _record_fetch(result, compiler_identity, ibis_stays_deferred=True)
            native = materialize_native(
                result, compiler_identity, MaterializationPurpose.NATIVE_COLLECT,
                execution_context=visitor.execution_context,
            )
            return _unwrap_native(native.value, unwrap=unwrap)

        return _finish_terminal(visitor, lambda: enrich_materialization(
            visitor.backend, _materialize_thunk,
            diagnostic_trace=visitor._active_diagnostic_trace(),
            residue_checks=visitor.terminal_residue_checks(),
            execution_context=visitor.execution_context,
        ))

    def collect_with_drift(self, *, target: Any = None) -> "ConformCollection":
        """Collect and return the frame plus per-conform-node drift reports.

        Terminals stay single-typed: this is the ONE report terminal; every
        other terminal keeps returning a bare frame. A ``freeze`` policy
        still raises ``SchemaDriftError`` before this returns (fail-fast --
        the first tripping conform node in traversal order; the exception's
        ``.drift`` carries that node's identity).

        Args:
            target: Optional execution target -- see
                :meth:`_compile_and_execute_with_visitor`.

        Returns:
            A :class:`~mountainash.conform.drift.ConformCollection` with the
            materialized ``frame``, the ordered list of ``drifts`` collected
            during compilation (one per conform node that assessed anything;
            AST-traversal order), and ``effective_schema`` derived from the
            ACTUAL output frame (not the declared spec).
        """
        from mountainash.conform.drift import ConformCollection
        from mountainash.core.limitations import enrich_materialization
        from mountainash.relations.core.materialization import (
            MaterializationPurpose,
            materialize_native,
        )
        from mountainash.relations.schema_inference import _schema_from_dataframe

        result, visitor = self._compile_and_execute_with_visitor(target=target)
        compiler_identity = _compiler_identity(visitor)

        def _materialize_thunk() -> Any:
            _guard_native_terminal(visitor.structured_field_plans)
            _record_fetch(result, compiler_identity, ibis_stays_deferred=True)
            native = materialize_native(
                result, compiler_identity, MaterializationPurpose.NATIVE_COLLECT,
                execution_context=visitor.execution_context,
            )
            return _unwrap_native(native.value, unwrap=True)

        frame = _finish_terminal(visitor, lambda: enrich_materialization(
            visitor.backend, _materialize_thunk,
            diagnostic_trace=visitor._active_diagnostic_trace(),
            residue_checks=visitor.terminal_residue_checks(),
            execution_context=visitor.execution_context,
        ))
        return ConformCollection(
            frame=frame,
            drifts=list(visitor.drift_reports),
            effective_schema=_schema_from_dataframe(frame),
        )

    def item(self, column: str, row: int = 0) -> Any:
        """Extract a single cell value as a Python scalar with strict semantics.

        The relation is materialised via the existing ``to_polars()`` terminal,
        and the cell is extracted via Polars' ``Series`` scalar accessor
        (which handles native → Python conversion for datetime, decimal, etc.).

        Args:
            column: Column name to extract. Must exist in the result.
            row: Row index; must satisfy ``0 <= row < number_of_rows``.
                Defaults to ``0``. Negative indexing is **not** supported.

        Returns:
            The cell value as a Python scalar.

        Raises:
            KeyError: if ``column`` is not present in the result.
            IndexError: if ``row < 0``, if ``row >= number_of_rows``, or if
                the relation is empty.
            RelationDAGRequired: if the relation contains a ``RefRelNode`` and
                is compiled standalone.
        """
        df = self.to_polars()

        if column not in df.columns:
            raise KeyError(column)

        n = len(df)
        if row < 0 or row >= n:
            raise IndexError(
                f"row {row} out of range for relation with {n} row(s) "
                f"in column {column!r}"
            )

        return df[column][row]

    def count_rows(self) -> int:
        """Execute the relation and return the number of rows as a Python int.

        Implemented as a thin composition: wraps ``self._node`` in an
        ``AggregateRelNode`` with a single ``count_records()`` measure, compiles
        via the standard visitor pipeline, and extracts the single scalar
        from the single-row result. No per-backend dispatch — all backend
        variance lives inside the ``count_records`` aggregate implementations.

        Returns:
            Row count as a Python ``int``. Returns ``0`` for an empty relation.

        Raises:
            RelationDAGRequired: if the relation contains a ``RefRelNode`` and
                is compiled standalone instead of inside
                ``RelationDAG.collect()``.
        """
        import mountainash as ma

        counted = self._make(
            AggregateRelNode(
                input=self._node,
                keys=[],
                measures=[ma.count_records().alias("__count_rows__")],
            )
        )
        return int(counted.item("__count_rows__"))

    def _count_rows(self, *, execution_context) -> int:
        import mountainash as ma

        counted = self._make(
            AggregateRelNode(
                input=self._node,
                keys=[],
                measures=[ma.count_records().alias("__count_rows__")],
            )
        )
        return int(counted._to_polars(execution_context=execution_context).item(0, "__count_rows__"))

    # ------------------------------------------------------------------
    # Scalar aggregate terminals
    #
    # Each method is a thin composition over the corresponding aggregate
    # expression function. The pattern is identical to ``count_rows()``:
    # wrap ``self._node`` in an AggregateRelNode with empty keys, compile
    # via the existing visitor pipeline, extract via ``.item(...)``.
    # ------------------------------------------------------------------

    def _scalar_aggregate(self, agg_expr: Any, *, execution_context=None) -> Any:
        """Internal helper: aggregate the relation to one row, extract scalar."""
        aggregated = self._make(
            AggregateRelNode(
                input=self._node,
                keys=[],
                measures=[agg_expr.alias("__value__")],
            )
        )
        if execution_context is None:
            return aggregated.item("__value__")
        return aggregated._to_polars(execution_context=execution_context).item(0, "__value__")

    def sum(self, col: str) -> Any:
        """Return the sum of ``col`` as a Python scalar."""
        import mountainash as ma
        return self._scalar_aggregate(ma.col(col).sum())

    def avg(self, col: str) -> Any:
        """Return the arithmetic mean of ``col`` as a Python scalar."""
        import mountainash as ma
        return self._scalar_aggregate(ma.col(col).avg())

    def mean(self, col: str) -> Any:
        """Short alias for :meth:`avg`."""
        return self.avg(col)

    def min(self, col: str) -> Any:
        """Return the minimum value in ``col`` as a Python scalar."""
        import mountainash as ma
        return self._scalar_aggregate(ma.col(col).min())

    def max(self, col: str) -> Any:
        """Return the maximum value in ``col`` as a Python scalar."""
        import mountainash as ma
        return self._scalar_aggregate(ma.col(col).max())

    def product(self, col: str) -> Any:
        """Return the product of values in ``col`` as a Python scalar."""
        import mountainash as ma
        return self._scalar_aggregate(ma.col(col).product())

    def std_dev(self, col: str) -> Any:
        """Return the standard deviation of ``col`` as a Python scalar."""
        import mountainash as ma
        return self._scalar_aggregate(ma.col(col).std_dev())

    def variance(self, col: str) -> Any:
        """Return the variance of ``col`` as a Python scalar."""
        import mountainash as ma
        return self._scalar_aggregate(ma.col(col).variance())

    def any_value(self, col: str) -> Any:
        """Return one representative value from ``col`` as a Python scalar.

        Note: nondeterministic — different backends may return different
        representatives across runs.
        """
        import mountainash as ma
        return self._scalar_aggregate(ma.col(col).any_value())

    # --- Egress delegation ---

    @staticmethod
    def _egress_strategy():
        from mountainash.pydata.egress.egress_pydata import EgressPydata
        return EgressPydata

    def fingerprint(self, *, keys: Sequence[str], columns: Sequence[str], batch_size: int = 5_000) -> pl.DataFrame:
        """Calculate version-tagged, per-column fingerprints of this relation.

        Filter the relation first to select rows. ``keys`` is the complete ordered
        logical key; ``columns`` names the value fields to check. Every selected
        row contributes, including duplicates. The small Polars result includes
        counts and schema/profile descriptors: compare only compatible domains.

        Supports bounded native Polars and Ibis DuckDB ingestion.
        Hash equality is probabilistic, not proof of identity or key uniqueness.
        """
        from .fingerprint import fingerprint_relation

        return fingerprint_relation(self, keys=keys, columns=columns, batch_size=batch_size)

    def to_polars(self) -> Any:
        """Execute and return an eager Polars DataFrame.

        A Polars-native result (including a Narwhals-over-Polars carrier,
        unwrapped) is collected at its own location and returned. Every other
        result moves through the transport envelope path to an eager Polars
        location -- never through pandas.
        """
        result, visitor = self._compile_and_execute_with_visitor(retain_execution_scope=True)
        return self._polars_from_compiled(result, visitor)

    def _to_polars(self, *, execution_context) -> Any:
        result, visitor = self._compile_and_execute_with_visitor(
            execution_context=execution_context, retain_execution_scope=True,
        )
        return self._polars_from_compiled(result, visitor)

    def _polars_from_compiled(self, result: Any, visitor: Any) -> Any:
        from mountainash.core.limitations import enrich_materialization
        from mountainash.relations.core.execution.location import ExecutionLocation
        from mountainash.relations.core.materialization import (
            ExecutionForm,
            MaterializationPurpose,
            materialize_native,
        )

        compiler_identity = _compiler_identity(visitor)
        polars_native = compiler_identity.family is CONST_BACKEND.POLARS or (
            compiler_identity.family is CONST_BACKEND.NARWHALS
            and compiler_identity.dialect in ("narwhals-polars", "narwhals-lazy")
        )

        def _egress_thunk() -> Any:
            if _blocking_structured_plans(visitor.structured_field_plans):
                from mountainash.relations.core.logical_snapshot import (
                    resolved_snapshot_to_polars,
                )

                return _resolve_logical_egress(
                    result, visitor, compiler_identity,
                    execution_context=visitor.execution_context,
                    to_native=resolved_snapshot_to_polars,
                )
            _record_fetch(result, compiler_identity)
            # Collect at the result's own location; an eager carrier is a pass-through.
            if compiler_identity.family in _OWN_LOCATION_COLLECT_FAMILIES or (
                compiler_identity.family is CONST_BACKEND.NARWHALS
                and compiler_identity.dialect in _OWN_LOCATION_COLLECT_DIALECTS
            ):
                native = materialize_native(
                    result, compiler_identity, MaterializationPurpose.EXPLICIT_EGRESS,
                    execution_context=visitor.execution_context,
                )
                if polars_native:
                    return _unwrap_native(native.value, unwrap=True)
            return visitor._egress_session.egress(
                ExecutionLocation(CONST_BACKEND.POLARS, "polars", ExecutionForm.EAGER, "bound"),
            )

        # The envelope egress discharges the root's residue checks at its source
        # (transport); only a native or logical branch is checked here.
        via_transport = not polars_native and not _blocking_structured_plans(
            visitor.structured_field_plans
        )
        return _finish_terminal(visitor, lambda: enrich_materialization(
            visitor.backend, _egress_thunk,
            diagnostic_trace=visitor._active_diagnostic_trace(),
            residue_checks=() if via_transport else visitor.terminal_residue_checks(),
            execution_context=visitor.execution_context,
        ), release_owned_on_success=True)

    def to_pandas(self) -> Any:
        """Execute and return a Pandas DataFrame.

        A pandas-selected result (pandas or Narwhals-over-pandas) is an
        approved native endpoint and is returned or unwrapped as is. Any
        other native result goes through its family ``export`` to Arrow and
        then ``to_pandas()``.
        """
        from mountainash.core.limitations import enrich_materialization
        from mountainash.core.types import is_narwhals_dataframe, is_pandas_dataframe
        from mountainash.relations.core.materialization import (
            MaterializationPurpose,
            materialize_native,
        )

        result, visitor = self._compile_and_execute_with_visitor(retain_execution_scope=True)
        compiler_identity = _compiler_identity(visitor)

        def _egress_thunk() -> Any:
            if _blocking_structured_plans(visitor.structured_field_plans):
                from mountainash.relations.core.logical_snapshot import (
                    resolved_snapshot_to_pandas,
                )

                return _resolve_logical_egress(
                    result, visitor, compiler_identity,
                    execution_context=visitor.execution_context,
                    to_native=resolved_snapshot_to_pandas,
                )
            _record_fetch(result, compiler_identity)
            native = materialize_native(
                result, compiler_identity, MaterializationPurpose.EXPLICIT_EGRESS,
                execution_context=visitor.execution_context,
            )
            value = native.value
            if is_pandas_dataframe(value):
                return value
            if is_narwhals_dataframe(value) and native.value_identity.dialect == "narwhals-pandas":
                return value.to_native()
            # Polars' own pandas conversion kept dates as datetime64.
            return _family_export(native).to_pandas(date_as_object=False)

        return _finish_terminal(visitor, lambda: enrich_materialization(
            visitor.backend, _egress_thunk,
            diagnostic_trace=visitor._active_diagnostic_trace(),
            residue_checks=visitor.terminal_residue_checks(),
            execution_context=visitor.execution_context,
        ), release_owned_on_success=True)

    def to_dict(self) -> dict[str, list[Any]]:
        """Execute and return a dict of column name -> list of values."""
        return self._egress_strategy()._to_dictionary_of_lists(self._python_source())

    def to_dicts(self) -> list[dict[str, Any]]:
        """Execute and return a list of row dicts."""
        return self._egress_strategy()._to_list_of_dictionaries(self._python_source())

    def to_tuples(self) -> list[tuple]:
        """Execute the plan and return rows as a list of tuples."""
        return self._egress_strategy()._to_list_of_tuples(self._python_source())

    def to_dataclasses(
        self,
        cls: type[_T],
        *,
        spec: Optional[Any] = None,
        auto_derive_schema: bool = True,
        apply_defaults: bool = False,
    ) -> list[_T]:
        """Execute the plan and return rows as dataclass instances.

        Args:
            cls: The dataclass type to instantiate for each row.
            spec: Optional TableSchema for schema-aware transformations.
            auto_derive_schema: Auto-derive TableSchema from the dataclass if
                no *spec* is provided (default ``True``).
            apply_defaults: Whether to apply dataclass field defaults.

        Returns:
            List of dataclass instances.
        """
        return self._egress_strategy()._to_list_of_dataclasses(
            self._python_source(),
            cls,
            spec=spec,
            auto_derive_schema=auto_derive_schema,
            apply_defaults=apply_defaults,
        )

    def to_pydantic(
        self,
        cls: type[_T],
        *,
        spec: Optional[Any] = None,
        auto_derive_schema: bool = True,
    ) -> list[_T]:
        """Execute the plan and return rows as Pydantic model instances.

        Args:
            cls: The Pydantic model class to instantiate for each row.
            spec: Optional TableSchema for schema-aware transformations.
            auto_derive_schema: Auto-derive TableSchema from the model if
                no *spec* is provided (default ``True``).

        Returns:
            List of Pydantic model instances.
        """
        return self._egress_strategy()._to_list_of_pydantic(
            self._python_source(),
            cls,
            spec=spec,
            auto_derive_schema=auto_derive_schema,
        )

    # --- Egress: collection terminals ---

    def to_named_tuples(self) -> Sequence[tuple]:
        """Execute and return rows as a list of named tuples."""
        return self._egress_strategy()._to_list_of_named_tuples(self._python_source())

    def to_typed_named_tuples(self) -> Sequence[tuple]:
        """Execute and return rows as typed named tuples.

        ``__annotations__`` names, for every column, the Python type of its values from the
        canonical dtype mapping (``date`` is ``datetime.date``, a list column ``list[int]``,
        a struct ``dict``); a column with no scalar type is ``Any``.
        """
        return self._egress_strategy()._to_list_of_typed_named_tuples(self._python_source())

    def to_pyarrow(self) -> Any:
        """Execute and return a PyArrow Table.

        A result with structured fields awaiting logical resolution goes
        through the logical terminal snapshot; every other result is its
        own family's Arrow ``export``. A Polars ``Object`` column has no Arrow
        form and raises ``BackendConversionError``.
        """
        return self._export_terminal(polars_native=False)

    def _python_source(self) -> Any:
        """Execute and return what the Python collection terminals read.

        A Polars-native result (or a logical snapshot, whose transported columns are Polars
        ``Object`` columns) is returned as a Polars frame so Object columns keep their original
        values; every other result is its own family's Arrow export, with no Polars hop.
        """
        return self._export_terminal(polars_native=True)

    def _export_terminal(self, *, polars_native: bool) -> Any:
        from mountainash.core.limitations import enrich_materialization
        from mountainash.relations.core.logical_snapshot import (
            logical_to_arrow,
            resolved_snapshot_to_polars,
        )
        from mountainash.relations.core.materialization import (
            MaterializationPurpose,
            materialize_native,
        )

        result, visitor = self._compile_and_execute_with_visitor(retain_execution_scope=True)
        compiler_identity = _compiler_identity(visitor)
        keep_polars = polars_native and (
            compiler_identity.family is CONST_BACKEND.POLARS
            or (compiler_identity.family is CONST_BACKEND.NARWHALS
                and compiler_identity.dialect in ("narwhals-polars", "narwhals-lazy"))
        )

        def _egress_thunk() -> Any:
            if _blocking_structured_plans(visitor.structured_field_plans):
                return _resolve_logical_egress(
                    result, visitor, compiler_identity,
                    execution_context=visitor.execution_context,
                    to_native=resolved_snapshot_to_polars if polars_native else logical_to_arrow,
                )
            _record_fetch(result, compiler_identity)
            native = materialize_native(
                result, compiler_identity, MaterializationPurpose.EXPLICIT_EGRESS,
                execution_context=visitor.execution_context,
            )
            if keep_polars:
                return _unwrap_native(native.value, unwrap=True)
            return _family_export(native)

        return _finish_terminal(visitor, lambda: enrich_materialization(
            visitor.backend, _egress_thunk,
            diagnostic_trace=visitor._active_diagnostic_trace(),
            residue_checks=visitor.terminal_residue_checks(),
            execution_context=visitor.execution_context,
        ), release_owned_on_success=True)

    def to_narwhals(self, *, as_lazy: Optional[bool] = None) -> Any:
        """Execute and return a narwhals DataFrame (``as_lazy=True``: LazyFrame).

        A Narwhals-, Polars-, pandas- or Arrow-native result is wrapped in place, keeping its
        implementation (a pandas result stays pandas-backed). Any other result is carried through
        its family ``export`` into a Polars-backed Narwhals frame, with no Polars hop at the source.
        """
        import narwhals as nw

        from mountainash.core.limitations import enrich_materialization
        from mountainash.core.types import (
            is_narwhals_dataframe,
            is_pandas_dataframe,
            is_polars_dataframe,
            is_pyarrow_table,
        )
        from mountainash.relations.core.execution.location import ExecutionLocation
        from mountainash.relations.core.logical_snapshot import resolved_snapshot_to_polars
        from mountainash.relations.core.materialization import (
            ExecutionForm,
            MaterializationPurpose,
            materialize_native,
        )

        result, visitor = self._compile_and_execute_with_visitor(retain_execution_scope=True)
        compiler_identity = _compiler_identity(visitor)
        form = ExecutionForm.LAZY if as_lazy else ExecutionForm.EAGER
        destination = ExecutionLocation(CONST_BACKEND.NARWHALS, "narwhals-polars", form, "bound")
        structured = bool(_blocking_structured_plans(visitor.structured_field_plans))
        via_transport = compiler_identity.family is CONST_BACKEND.IBIS and not structured

        def _egress_thunk() -> Any:
            if structured:
                frame = nw.from_native(_resolve_logical_egress(
                    result, visitor, compiler_identity,
                    execution_context=visitor.execution_context,
                    to_native=resolved_snapshot_to_polars,
                ))
            else:
                _record_fetch(result, compiler_identity)
                value = materialize_native(
                    result, compiler_identity, MaterializationPurpose.EXPLICIT_EGRESS,
                    execution_context=visitor.execution_context,
                ).value
                if is_narwhals_dataframe(value):
                    frame = value
                elif is_polars_dataframe(value) or is_pandas_dataframe(value) or is_pyarrow_table(value):
                    frame = nw.from_native(value)
                else:
                    return visitor._egress_session.egress(destination)
            return frame.lazy() if as_lazy else frame

        # Envelope egress discharges the root's residue checks at its source.
        return _finish_terminal(visitor, lambda: enrich_materialization(
            visitor.backend, _egress_thunk,
            diagnostic_trace=visitor._active_diagnostic_trace(),
            residue_checks=() if via_transport else visitor.terminal_residue_checks(),
            execution_context=visitor.execution_context,
        ), release_owned_on_success=True)

    def to_ibis(self) -> Any:
        """Return an Ibis table.

        An Ibis-native result is returned unchanged, keeping its connection.
        Any other result is carried through the transport envelope path into
        an in-memory (memtable) Ibis location. A result with structured fields
        is first resolved to its logical Arrow table, which is imported the
        same way; a value Arrow cannot represent raises ``BackendConversionError``.
        """
        from mountainash.core.constants import CONST_BACKEND
        from mountainash.core.limitations import enrich_materialization
        from mountainash.relations.core.execution.location import ExecutionLocation
        from mountainash.relations.core.logical_snapshot import logical_to_arrow
        from mountainash.relations.core.materialization import ExecutionForm

        result, visitor = self._compile_and_execute_with_visitor(retain_execution_scope=True)
        compiler_identity = _compiler_identity(visitor)
        memory = ExecutionLocation(CONST_BACKEND.IBIS, None, ExecutionForm.DEFERRED, "memory")
        structured = bool(_blocking_structured_plans(visitor.structured_field_plans))
        native = not structured and compiler_identity.family is CONST_BACKEND.IBIS

        def _egress_thunk() -> Any:
            if structured:
                arrow = _resolve_logical_egress(
                    result, visitor, compiler_identity,
                    execution_context=visitor.execution_context,
                    to_native=logical_to_arrow,
                )
                return visitor._egress_session.egress(memory, arrow=arrow)
            if native:
                return result
            _record_fetch(result, compiler_identity)
            return visitor._egress_session.egress(memory)

        # Envelope egress discharges the root's residue checks at its source.
        checked = native or structured
        return _finish_terminal(visitor, lambda: enrich_materialization(
            visitor.backend, _egress_thunk,
            diagnostic_trace=visitor._active_diagnostic_trace(),
            residue_checks=visitor.terminal_residue_checks() if checked else (),
            execution_context=visitor.execution_context,
        ), release_owned_on_success=structured)

    def to_dict_of_series_polars(self) -> dict[str, Any]:
        """Execute and return a dict of column name -> Polars Series."""
        return self.to_polars().to_dict(as_series=True)  # native endpoint

    def to_dict_of_series_pandas(self) -> dict[str, Any]:
        """Execute and return a dict of column name -> Pandas Series."""
        return self.to_pandas().to_dict(orient="series")  # native endpoint: keeps the index

    # --- Egress: indexed terminals ---

    def to_index_of_dicts(self, index_fields: Union[str, list[str]]) -> dict[Any, list]:
        """Execute and return rows grouped by index_fields as dicts."""
        return self._egress_strategy()._to_index_of_dictionaries(
            self._python_source(), index_fields=index_fields,
        )

    def to_index_of_tuples(self, index_fields: Union[str, list[str]]) -> dict[Any, list]:
        """Execute and return rows grouped by index_fields as tuples."""
        return self._egress_strategy()._to_index_of_tuples(
            self._python_source(), index_fields=index_fields,
        )

    def to_index_of_named_tuples(self, index_fields: Union[str, list[str]]) -> dict[Any, list]:
        """Execute and return rows grouped by index_fields as named tuples."""
        return self._egress_strategy()._to_index_of_named_tuples(
            self._python_source(), index_fields=index_fields,
        )

    def to_index_of_typed_named_tuples(
        self,
        index_fields: Union[str, list[str]],
    ) -> dict[Any, list]:
        """Execute and return rows grouped by index_fields as typed named tuples."""
        return self._egress_strategy()._to_index_of_typed_named_tuples(
            self._python_source(), index_fields=index_fields,
        )

    # --- Introspection ---

    @property
    def columns(self) -> list[str]:
        """Return proven output names, using native inference only when needed."""
        from mountainash.relations.schema_inference import _aggregate_input_names
        from mountainash.relations.core.projection_names import IncompleteProjectionSchemaError
        identity_resolver = None
        if getattr(self, "_dag", None) is not None:
            from mountainash.relations.dag.introspection import _name_identity_resolver

            identity_resolver = _name_identity_resolver(self._dag, self._node)
        try:
            names = _aggregate_input_names(self._node, identity_resolver=identity_resolver)
        except IncompleteProjectionSchemaError:
            names = None
        return list(names) if names is not None else list(self.schema)

    @property
    def schema(self) -> dict[str, Any]:
        """Best available output schema, including native dtype parameters.

        Uses structural evidence and native schema inference, which may probe
        sources or invoke documented inference callbacks. Does not deliberately
        evaluate the result or transfer source rows. Unresolved types remain
        explicit; use ``collect_schema()`` to require a complete schema.
        """
        from mountainash.relations.schema_resolution import resolve_schema
        return resolve_schema(self)

    def collect_schema(self, *, allow_execution: bool = False) -> dict[str, Any]:
        """Resolve every output name and dtype or raise IncompleteSchemaError.

        Native metadata is always tried first. ``allow_execution=True`` permits
        ordinary execution only when metadata cannot establish the schema;
        native inference errors are not retried through execution.
        """
        from mountainash.relations.schema_resolution import resolve_schema
        return resolve_schema(self, require_complete=True, allow_execution=allow_execution)

    @property
    def dtypes(self) -> list:
        """List of column data types in the output schema."""
        return list(self.schema.values())

    @property
    def width(self) -> int:
        """Number of columns in the output schema."""
        return len(self.columns)

    @property
    def output_schema(self) -> Optional[dict]:
        """Best-effort Frictionless schema dict for this relation, or None if no
        columns are determinable.

        Derived from ``self.schema`` using broad Frictionless type families.
        DAG-bound relations resolve refs through their owning DAG; an unbound
        ref has no source schema. Use ``dag.to_package()`` for package export.
        """
        from mountainash.relations.dag.packaging import _frictionless_from_inferred
        return _frictionless_from_inferred(self.schema)

    def assess_drift(self) -> "list[ConformDrift]":
        """Schema-only pre-flight: assess drift at every conform node in the plan.

        Walks the structural plan tree and evaluates
        each ``ConformRelNode`` in infer mode with drift assembly enabled but
        policy enforcement (raising/filtering) disabled -- folds item 17-P8
        into a build-time pre-flight. Never raises ``SchemaDriftError``
        (even for a ``freeze``-configured node -- that node is still
        reported, not raised), never compiles, never touches a backend, and
        never executes a frame.

        Returns:
            A list of :class:`~mountainash.conform.drift.ConformDrift`, one
            per conform node that had assessable evidence, in AST-traversal
            order. A node with no available columns and no actual-dtype
            evidence contributes nothing (honest non-assessment -- mirrors
            ``UnifiedRelationVisitor.drift_reports``).
        """
        from mountainash.relations.schema_inference import assess_drift as _assess_drift
        return _assess_drift(self._node)

    def describe(self) -> Any:
        """Compute summary statistics (count, null_count, mean, std, min, max).

        Returns a materialised DataFrame. Polars backend only.
        """
        collected = self.collect()
        if hasattr(collected, "describe"):
            return collected.describe()
        raise NotImplementedError(
            "describe() is currently only supported for the Polars backend."
        )


# ---------------------------------------------------------------------------
# Module-level factory functions
# ---------------------------------------------------------------------------

def _is_python_data(data: Any) -> bool:
    """Check if data is a Python data structure suitable for PydataIngress.

    Returns True for list, dict, dataclass instances, and Pydantic model
    instances — the primary types that PydataIngressFactory can detect and
    convert.  Returns False for everything else (DataFrames, strings,
    tuples, sets, opaque objects) which should go through ReadRelNode.
    """
    if isinstance(data, (list, dict)):
        return True
    # Dataclass and Pydantic model instances
    if hasattr(data, "__dataclass_fields__") or hasattr(data, "__pydantic_core_schema__"):
        return True
    return False


def relation(data: Any) -> Relation:
    """Create a Relation from a DataFrame or Python data.

    - DataFrames (Polars, Pandas, Ibis, etc.) and other opaque objects
      produce a ReadRelNode.
    - Python data structures (list, dict, dataclass, Pydantic model, etc.)
      produce a SourceRelNode for deferred ingress via PydataIngress.
    """
    if _is_python_data(data):
        from mountainash.pydata.ingress.pydata_ingress_factory import PydataIngressFactory
        from mountainash.pydata.constants import CONST_PYTHON_DATAFORMAT
        from ..relation_nodes import SourceRelNode

        detected = PydataIngressFactory._get_strategy_key(data)
        if detected is None:
            detected = CONST_PYTHON_DATAFORMAT.UNKNOWN

        return Relation(SourceRelNode(data=data, detected_format=detected))

    return Relation(ReadRelNode(dataframe=data))


def concat(
    relations: Sequence[Relation], *, distinct: bool = False, timezone: str | None = None,
) -> Relation:
    """Concatenate multiple Relations via UNION ALL (or UNION DISTINCT).

    Timestamp precision widens without timezone conversion by default. An
    explicit IANA ``timezone`` converts top-level aware timestamp columns,
    preserving instants; naive and mixed-awareness columns are not localized.
    SQLite retains native default behavior but does not support this explicit
    aware normalization. Nested timestamp columns are not reconciled.

    If any input is a ``DAGRelation``, all DAG-bound inputs must share one DAG
    (else ``ValueError``) and the result is a ``DAGRelation`` bound to it;
    plain-``Relation`` inputs mix in freely.
    """
    if timezone is not None:
        from mountainash.core.capabilities.schema import ValueClass
        from mountainash.expressions.core.expression_api.api_builders.api_builder_base import (
            _reject_expression,
        )
        from mountainash.expressions.core.expression_api.api_builders.extensions_mountainash._ma_option_domains import (
            validate_open_value,
        )

        _reject_expression("timezone", timezone, "concat")
        timezone = validate_open_value(ValueClass.IANA_TIMEZONE, "timezone", timezone, "concat")
    nodes = [r._node for r in relations]
    set_type = SetType.UNION_DISTINCT if distinct else SetType.UNION_ALL
    return _combine_result(
        SetRelNode(inputs=nodes, set_type=set_type, timezone=timezone), list(relations)
    )
