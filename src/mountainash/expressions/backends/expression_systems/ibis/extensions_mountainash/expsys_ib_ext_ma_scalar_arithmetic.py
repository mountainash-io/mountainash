"""Ibis ScalarArithmeticExpressionProtocol implementation.

Implements arithmetic operations for the Ibis backend.
"""

from __future__ import annotations

from typing import TYPE_CHECKING


from mountainash.core.types import BackendCapabilityError
from mountainash.expressions.core.expression_system.function_keys.enums import FKEY_MOUNTAINASH_SCALAR_ARITHMETIC

from ..base import IbisBaseExpressionSystem

from mountainash.expressions.core.expression_protocols.expression_systems.extensions_mountainash import MountainAshScalarArithmeticExpressionSystemProtocol

if TYPE_CHECKING:
    from mountainash.core.types import IbisNumericExpr


class _SumOperand:
    """One compiled ``sum_horizontal`` operand plus its metadata-only resolution."""

    __slots__ = ("native", "resolved")

    def __init__(self, native, resolved):
        self.native = native
        self.resolved = resolved


class MountainAshIbisScalarArithmeticExpressionSystem(IbisBaseExpressionSystem, MountainAshScalarArithmeticExpressionSystemProtocol["IbisNumericExpr"]):
    """Ibis implementation of ScalarArithmeticExpressionProtocol.

    Implements 7 arithmetic methods:
    - add: Addition
    - subtract: Subtraction
    - multiply: Multiplication
    - divide: Division
    - modulus: Modulo/remainder
    - power: Exponentiation
    - negate: Negation
    """

    def floor_divide(
        self,
        x: IbisNumericExpr,
        y: IbisNumericExpr,
        /,
    ) -> IbisNumericExpr:
        """Floor division: x // y.

        Divides x by y and returns the floor of the result.

        Args:
            x: Dividend.
            y: Divisor.

        Returns:
            Floor of x / y.
        """
        x, y = self._lift_deferred(x, y)
        return x // y

    def _prepare_call_sum_horizontal(self, operands):
        """Pair each compiled operand with its item-67 metadata (scope-bound, no rows).

        Resolved for BOTH option values: Boolean operands must be cast to integers in
        either mode (a bare Ibis ``bool + bool`` stays Boolean), and a Boolean can only
        be recognised from metadata. Unresolvable metadata is therefore a
        ``BackendCapabilityError`` in either mode — never a silent Boolean ``+``.
        """
        return [
            _SumOperand(operands.native(index), operands.resolved_type(index))
            for index in range(len(operands))
        ]

    def _plus(self, left, right):
        left_lifted, right_lifted = self._lift_deferred(left, right)
        return left_lifted + right_lifted

    def _sum_operand(self, term, resolved):
        """Return ``(term, dtype)`` ready for the fold; ``dtype`` None = literal with no native dtype.

        Boolean operands are cast to int64 (Polars sums Booleans as integers) in BOTH
        modes. Decimal operands are normalised later by ``_widen_decimals``, which needs
        every operand's scale.
        """
        import ibis.expr.datatypes as dt

        native = resolved.native_dtype
        if native is None:
            if resolved.descriptor.logical_kind == "boolean":
                return term.cast("int64"), dt.int64
            return term, None
        native = dt.dtype(native)
        if native.is_boolean():
            return term.cast("int64"), dt.int64
        return term, native

    @staticmethod
    def _widen_decimals(prepared):
        """Cast every decimal operand to ``(38, max scale)`` like Polars (no scale is ever lost).

        Folding decimals of different scales in Ibis rounds to the first operand's scale,
        so the scale is unified from the resolved metadata before any ``+``.
        """
        import ibis.expr.datatypes as dt

        decimals = [d for _, d in prepared if d is not None and d.is_decimal() and d.scale is not None]
        if not decimals:
            return prepared
        wide = dt.Decimal(38, max(d.scale for d in decimals))
        return [
            (term.cast(wide), wide) if d is not None and d.is_decimal() and d.scale is not None else (term, d)
            for term, d in prepared
        ]

    def _sum_zero_dtype(self, dtypes, resolved):
        """Zero dtype from the operands' native dtypes; literal-only calls use the literal kinds."""
        import ibis.expr.datatypes as dt

        known = [d for d in dtypes if d is not None]
        if known:
            return dt.highest_precedence(known)
        kinds = {r.descriptor.logical_kind for r in resolved}
        if kinds <= {"integer"}:
            return dt.int64
        if kinds <= {"integer", "float"}:
            return dt.float64
        raise BackendCapabilityError(
            f"sum_horizontal has no typed zero for operand kinds {sorted(kinds)}",
            backend=self.BACKEND_NAME,
            function_key=FKEY_MOUNTAINASH_SCALAR_ARITHMETIC.SUM_HORIZONTAL,
        )

    def _typed_zero(self, dtype):
        import decimal

        import ibis

        if dtype.is_floating():
            return ibis.literal(0.0, type=dtype)
        if dtype.is_decimal():
            return ibis.literal(decimal.Decimal(0), type=dtype)
        if dtype.is_integer() or dtype.is_interval():
            return ibis.literal(0, type=dtype)
        raise BackendCapabilityError(
            f"sum_horizontal has no typed zero for dtype {dtype}",
            backend=self.BACKEND_NAME,
            function_key=FKEY_MOUNTAINASH_SCALAR_ARITHMETIC.SUM_HORIZONTAL,
        )

    def sum_horizontal(self, *operands, ignore_nulls: bool = True):
        """Row-wise sum with Polars semantics.

        Operand metadata comes ONLY from the scope-bound metadata-only resolver (see
        ``_prepare_call_sum_horizontal``); unresolvable metadata is a
        BackendCapabilityError — there is no untyped ``literal(0)`` fallback.
        ``ignore_nulls=False``: plain ``+`` fold over the prepared operands.
        ``ignore_nulls=True``: ``acc' = coalesce(acc + x, acc, x)`` (a null operand is
        skipped, an all-null row stays NULL) finished by ``coalesce(acc, typed_zero)``.
        """
        import ibis

        if not ignore_nulls:
            if all(o.resolved.descriptor.logical_kind == "null" for o in operands):
                # Only null literals: the row is null (and ``NullScalar + NullScalar`` is not defined in Ibis).
                return operands[0].native
            prepared = self._widen_decimals([
                (None, None) if o.resolved.descriptor.logical_kind == "null" else self._sum_operand(o.native, o.resolved)
                for o in operands
            ])
            if any(term is None for term, _ in prepared):
                # ``column + NullScalar`` is not defined in Ibis: type each null literal from its siblings.
                typed = [(o, p) for o, p in zip(operands, prepared) if p[0] is not None]
                null_dtype = self._sum_zero_dtype([d for _, (_, d) in typed], [o.resolved for o, _ in typed])
                prepared = [
                    (ibis.literal(None, type=null_dtype), null_dtype) if term is None else (term, dtype)
                    for term, dtype in prepared
                ]
            result = prepared[0][0]
            for term, _ in prepared[1:]:
                result = self._plus(result, term)
            return result

        # A literal NULL operand contributes nothing (its kind is "null").
        kept = [(o.native, o.resolved) for o in operands if o.resolved.descriptor.logical_kind != "null"]
        if not kept:
            return operands[0].native
        prepared = self._widen_decimals([self._sum_operand(term, r) for term, r in kept])
        zero_dtype = self._sum_zero_dtype([d for _, d in prepared], [r for _, r in kept])
        result = prepared[0][0]
        for term, _ in prepared[1:]:
            result = ibis.coalesce(self._plus(result, term), result, term)
        return ibis.coalesce(result, self._typed_zero(zero_dtype))
