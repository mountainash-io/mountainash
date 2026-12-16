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
            key=CapabilityKey(FKEY_MOUNTAINASH_SCALAR_ARITHMETIC.SUM_HORIZONTAL, "operands", variant="arrow-boolean-duration"),
            layer=InformationLayer.NATIVE,
            level=CapabilityLevel.UNSUPPORTED,
            message=(
                "Arrow-backed Boolean operands fail natively: nw.sum_horizontal raises ArrowInvalid and the + fold used for ignore_nulls=False raises TypeError (no add for bool); Arrow-backed duration operands fail with a TypeError on the integer zero."
            ),
            kinds=frozenset({CapabilityIssueClass.AVAILABILITY}),
            applicability=unbounded,
        ),
        CapabilityInformation(
            key=CapabilityKey(FKEY_MOUNTAINASH_SCALAR_ARITHMETIC.SUM_HORIZONTAL, "operands", variant="nan-missing"),
            layer=InformationLayer.NATIVE,
            level=CapabilityLevel.EXPR_CAPABLE,
            message=(
                "pandas treats NaN as the missing-value marker, so an Arrow float NaN operand makes the sum null (even beside a non-null value) where Polars propagates NaN."
            ),
            kinds=frozenset({CapabilityIssueClass.SEMANTICS}),
            applicability=unbounded,
        ),
        CapabilityInformation(
            key=CapabilityKey(FKEY_MOUNTAINASH_SCALAR_ARITHMETIC.SUM_HORIZONTAL, "operands", variant="decimal-precision"),
            layer=InformationLayer.NATIVE,
            level=CapabilityLevel.EXPR_CAPABLE,
            message=(
                "Arrow-backed decimals sum to decimal(p+1, s) rather than Polars' decimal(38, s)."
            ),
            kinds=frozenset({CapabilityIssueClass.PRECISION}),
            applicability=unbounded,
        ),
        CapabilityInformation(
            key=CapabilityKey(FKEY_MOUNTAINASH_SCALAR_ARITHMETIC.SUM_HORIZONTAL, "operands", variant="null-literal"),
            layer=InformationLayer.NATIVE,
            level=CapabilityLevel.EXPR_CAPABLE,
            message=(
                "All-null untyped literal operands sum to integer 0 (Int64) where Polars returns a null of dtype Null; a typed null literal (ma.lit(None).cast('int64')) cannot be materialised at all (pre-existing cast gap)."
            ),
            kinds=frozenset({CapabilityIssueClass.SEMANTICS}),
            applicability=unbounded,
        ),
    ),
)
