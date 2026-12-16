"""Scope-owned capability declarations; import-safe data only."""

from __future__ import annotations

from mountainash.core.capabilities.applicability import unbounded
from mountainash.core.capabilities.declarations import (
    CapabilityInformation,
    CapabilityKey,
    CapabilitySegment,
    Domain,
)
from mountainash.core.capabilities.schema import CapabilityIssueClass, CapabilityLevel, InformationLayer
from mountainash.expressions.core.expression_system.function_keys.enums import (
    FKEY_MOUNTAINASH_SCALAR_ARITHMETIC,
)

SEGMENT = CapabilitySegment(
    domain=Domain.ARITHMETIC,
    information=(
        CapabilityInformation(
            key=CapabilityKey(FKEY_MOUNTAINASH_SCALAR_ARITHMETIC.SUM_HORIZONTAL, "operands", variant="boolean-int64"),
            layer=InformationLayer.PUBLIC,
            level=CapabilityLevel.EXPR_CAPABLE,
            message=(
                "Boolean operands are cast to int64 before summing, so the result dtype is int64 where Polars returns uint32; values match."
            ),
            kinds=frozenset({CapabilityIssueClass.TYPE_INFERENCE}),
            applicability=unbounded,
        ),
        CapabilityInformation(
            key=CapabilityKey(FKEY_MOUNTAINASH_SCALAR_ARITHMETIC.SUM_HORIZONTAL, "operands", variant="metadata-resolution"),
            layer=InformationLayer.PUBLIC,
            level=CapabilityLevel.EXPR_CAPABLE,
            message=(
                "Operand dtypes come from the metadata-only resolver in both modes (Boolean operands are cast to int64 in strict mode too): text operands, ma.native operands and compilation without an input scope raise BackendCapabilityError instead of an untyped zero or a Boolean +."
            ),
            kinds=frozenset({CapabilityIssueClass.TYPE_INFERENCE}),
            applicability=unbounded,
        ),
        CapabilityInformation(
            key=CapabilityKey(FKEY_MOUNTAINASH_SCALAR_ARITHMETIC.SUM_HORIZONTAL, "operands", variant="literal-only-broadcast"),
            layer=InformationLayer.PUBLIC,
            level=CapabilityLevel.EXPR_CAPABLE,
            message=(
                "A call with only literal operands, compiled natively (expr.compile(df) then a table select), broadcasts across every table row where Polars and Narwhals return one row."
            ),
            kinds=frozenset({CapabilityIssueClass.SEMANTICS}),
            applicability=unbounded,
        ),
        CapabilityInformation(
            key=CapabilityKey(FKEY_MOUNTAINASH_SCALAR_ARITHMETIC.SUM_HORIZONTAL, "operands", variant="integer-widening"),
            layer=InformationLayer.NATIVE,
            level=CapabilityLevel.EXPR_CAPABLE,
            message=(
                "Ibis widens the sum of two same-width integer operands (DuckDB: Int8 to Int16, Int16 to Int32, Int32 to Int64, unsigned likewise; SQLite: always Int64), so narrow-integer sums return a wider dtype where Polars preserves the operand dtype; the typed zero cannot narrow the result back."
            ),
            kinds=frozenset({CapabilityIssueClass.TYPE_INFERENCE}),
            applicability=unbounded,
        ),
    ),
)
