"""Keys of the framed-window refusal (backlog 398); import-safe data only."""

from __future__ import annotations

from dataclasses import replace

from mountainash.core.capabilities.applicability import unbounded
from mountainash.core.capabilities.declarations import (
    CapabilityInformation,
    CapabilityKey,
    CapabilityPolicyRule,
    CapabilitySegment,
    QualifiedInformationKey,
    Selector,
)
from mountainash.core.capabilities.predicates import WINDOW_ROOT
from mountainash.core.capabilities.schema import (
    CapabilityIssueClass,
    CapabilityLevel,
    Clause,
    ClauseOp,
    InformationLayer,
    PolicyAction,
    PolicyConsumer,
    Predicate,
)
from mountainash.expressions.core.expression_system.function_keys.enums import (
    FKEY_MOUNTAINASH_SCALAR_AGGREGATE,
    FKEY_MOUNTAINASH_WINDOW,
    FKEY_SUBSTRAIT_SCALAR_AGGREGATE,
    SUBSTRAIT_ARITHMETIC_WINDOW,
)

FRAMED_MESSAGE_POLARS_UNSUPPORTED = (
    "Polars cannot apply .over(rows_between=...) to a correlation, median or quantile aggregate: the Polars "
    "backend has no executable lowering for them, framed or not. Omit rows_between, or use another aggregate."
)
NESTED_MESSAGE_POLARS = (
    "An aggregate or window function nested inside the arguments of a frame-sensitive call under "
    ".over(rows_between=...) is unsupported: SQL rejects nested window calls and Polars rolling cannot "
    "evaluate them. Compute the inner call in a separate expression."
)
FRAMED_MESSAGE_NARWHALS = (
    "Narwhals has no row-frame window: .over(rows_between=...) is unsupported. "
    "Use a Polars or Ibis backend, or omit rows_between."
)


def _window_fact_keys(operations, fact: str) -> tuple[CapabilityKey, ...]:
    return tuple(
        CapabilityKey(
            operation=operation,
            subject=WINDOW_ROOT,
            selector=Selector(kind="predicate", value=Predicate(clauses=(
                Clause(path=f"{WINDOW_ROOT}.{fact}", op=ClauseOp.EQ, operand=True),
            ))),
        )
        for operation in operations
    )


def framed_keys(operations) -> tuple[CapabilityKey, ...]:
    return _window_fact_keys(operations, "framed")


# Frame-sensitive: every aggregate under .over(), and the SQL value-access functions that honour a frame.
# Excluded on purpose: cum_* (frame intrinsic, native on every backend), ranks, lag/lead (frame ignored by SQL).
# SUM0 and STRING_AGG have no expression-registry definition (no expression can reach them), so are excluded.
FRAMED_SUBSTRAIT_AGGREGATE_KEYS = framed_keys(tuple(
    member for member in FKEY_SUBSTRAIT_SCALAR_AGGREGATE
    if member not in (FKEY_SUBSTRAIT_SCALAR_AGGREGATE.SUM0, FKEY_SUBSTRAIT_SCALAR_AGGREGATE.STRING_AGG)
))
FRAMED_MOUNTAINASH_AGGREGATE_KEYS = framed_keys(tuple(FKEY_MOUNTAINASH_SCALAR_AGGREGATE))
FRAMED_SUBSTRAIT_WINDOW_KEYS = framed_keys((
    SUBSTRAIT_ARITHMETIC_WINDOW.FIRST_VALUE,
    SUBSTRAIT_ARITHMETIC_WINDOW.LAST_VALUE,
    SUBSTRAIT_ARITHMETIC_WINDOW.NTH_VALUE,
))


# Aggregates Polars cannot lower: no reachable implementation (corr needs struct context in Polars; the
# median and quantile entry points do not dispatch), so a frame on them stays a declared refusal.
POLARS_UNSUPPORTED_FRAME_AGGREGATES = (
    FKEY_SUBSTRAIT_SCALAR_AGGREGATE.CORR,
    FKEY_SUBSTRAIT_SCALAR_AGGREGATE.MEDIAN,
    FKEY_SUBSTRAIT_SCALAR_AGGREGATE.QUANTILE,
)
FRAMED_POLARS_UNSUPPORTED_KEYS = framed_keys(POLARS_UNSUPPORTED_FRAME_AGGREGATES)


def with_refusals(
    segment: CapabilitySegment, scope, keys: tuple[CapabilityKey, ...], message: str,
) -> CapabilitySegment:
    """Return ``segment`` plus a GATE/BLOCK policy (and its information) for every key, owned by ``scope``."""
    information = tuple(
        CapabilityInformation(
            key=key,
            layer=InformationLayer.NATIVE,
            level=CapabilityLevel.UNSUPPORTED,
            message=message,
            applicability=unbounded,
        )
        for key in keys
    )
    policies = tuple(
        CapabilityPolicyRule(
            key=key,
            level=CapabilityLevel.UNSUPPORTED,
            message=message,
            consumer=PolicyConsumer.GATE,
            action=PolicyAction.BLOCK,
            information=QualifiedInformationKey(scope, key, InformationLayer.NATIVE),
            applicability=unbounded,
            issue_classes=frozenset({CapabilityIssueClass.AVAILABILITY}),
        )
        for key in keys
    )
    return replace(
        segment,
        information=(*segment.information, *information),
        policies=(*segment.policies, *policies),
    )


DISTRIBUTION_MESSAGE_NARWHALS = (
    "Narwhals has no percent_rank, cume_dist or ntile window function; use a Polars or Ibis backend."
)
NARWHALS_DISTRIBUTION_KEYS = tuple(
    CapabilityKey(operation, "*")
    for operation in (
        SUBSTRAIT_ARITHMETIC_WINDOW.PERCENT_RANK,
        SUBSTRAIT_ARITHMETIC_WINDOW.CUME_DIST,
        SUBSTRAIT_ARITHMETIC_WINDOW.NTILE,
    )
)

IBIS_MIXED_MESSAGE = (
    "Ibis cannot apply a row frame to a window expression that also contains a rank function: rank functions "
    "ignore frames, so the aggregate's rows_between would be lost. Split it into two expressions."
)


def nested_framed_keys(operations) -> tuple[CapabilityKey, ...]:
    return _window_fact_keys(operations, "nested_framed")


NESTED_SUBSTRAIT_AGGREGATE_KEYS = nested_framed_keys(tuple(
    key.operation for key in FRAMED_SUBSTRAIT_AGGREGATE_KEYS
    if key.operation not in POLARS_UNSUPPORTED_FRAME_AGGREGATES
))
NESTED_MOUNTAINASH_AGGREGATE_KEYS = nested_framed_keys(tuple(key.operation for key in FRAMED_MOUNTAINASH_AGGREGATE_KEYS))
# Every window function, frame-sensitive or not: lag/lead, ranks, cum_*, diff and fills nested in a framed
# aggregate would be evaluated inside each rolling window instead of over the partition.
NESTED_SUBSTRAIT_WINDOW_KEYS = nested_framed_keys(tuple(SUBSTRAIT_ARITHMETIC_WINDOW))
NESTED_MOUNTAINASH_WINDOW_KEYS = nested_framed_keys(tuple(FKEY_MOUNTAINASH_WINDOW))


def rank_framed_mix_keys(operations) -> tuple[CapabilityKey, ...]:
    return _window_fact_keys(operations, "rank_framed_mix")


MIXED_SUBSTRAIT_AGGREGATE_KEYS = rank_framed_mix_keys(tuple(
    key.operation for key in FRAMED_SUBSTRAIT_AGGREGATE_KEYS
))
MIXED_MOUNTAINASH_AGGREGATE_KEYS = rank_framed_mix_keys(tuple(
    key.operation for key in FRAMED_MOUNTAINASH_AGGREGATE_KEYS
))
MIXED_SUBSTRAIT_WINDOW_KEYS = rank_framed_mix_keys(tuple(key.operation for key in FRAMED_SUBSTRAIT_WINDOW_KEYS))
