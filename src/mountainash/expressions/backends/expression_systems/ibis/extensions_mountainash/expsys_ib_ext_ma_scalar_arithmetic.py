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
        """Return ``(term, dtype)``; ``dtype`` None = a literal with no native dtype (its kind decides)."""
        import ibis.expr.datatypes as dt

        native = resolved.native_dtype
        if native is None:
            return term, (dt.boolean if resolved.descriptor.logical_kind == "boolean" else None)
        return term, dt.dtype(native)

    def _no_typed_zero(self, what):
        return BackendCapabilityError(
            f"sum_horizontal has no typed zero for {what}",
            backend=self.BACKEND_NAME,
            function_key=FKEY_MOUNTAINASH_SCALAR_ARITHMETIC.SUM_HORIZONTAL,
        )

    def _sum_supertype(self, left, right):
        """Polars' supertype of two numeric dtypes (probe-verified against ``pl.sum_horizontal``).

        Decimals unify to ``(38, max scale)``; a decimal with an integer keeps the decimal
        scale; a float with a decimal is Float64; a float with an integer is Float32 only
        for Float32 with an integer of at most 16 bits, else Float64; same-signedness
        integers take the wider width; a signed and an unsigned integer take the signed
        width when it is strictly wider than the unsigned one, else twice the unsigned width.
        """
        import ibis.expr.datatypes as dt

        numeric = [d for d in (left, right) if d.is_integer() or d.is_floating() or d.is_decimal()]
        if len(numeric) != 2:
            if left == right and left.is_interval():
                return left  # durations of one type sum to that type
            raise self._no_typed_zero(f"dtype {next(d for d in (left, right) if d not in numeric)}")
        if left == right and not left.is_decimal():
            return left
        for decimal_operand in (d for d in (left, right) if d.is_decimal()):
            if decimal_operand.scale is None:
                raise self._no_typed_zero(f"dtype {decimal_operand} (no scale)")
        if left.is_decimal() or right.is_decimal():
            other = right if left.is_decimal() else left
            if other.is_floating():
                return dt.float64
            scales = [d.scale for d in (left, right) if d.is_decimal()]
            return dt.Decimal(38, max(scales))
        if left.is_floating() or right.is_floating():
            floating, other = (left, right) if left.is_floating() else (right, left)
            if other.is_floating():
                return max(left, right, key=lambda d: d.nbytes)
            if floating.nbytes == 4 and other.nbytes <= 2:
                return floating
            return dt.float64
        if left.is_signed_integer() == right.is_signed_integer():
            return max(left, right, key=lambda d: d.nbytes)
        signed, unsigned = (left, right) if left.is_signed_integer() else (right, left)
        if signed.nbytes > unsigned.nbytes:
            return signed
        if unsigned.nbytes == 8:
            raise self._no_typed_zero(f"{left} with {right}: Polars widens to Int128, which Ibis does not have")
        return dt.dtype(f"int{unsigned.nbytes * 16}")

    def _sum_result_dtype(self, dtypes, kinds):
        """Result dtype of a horizontal sum, mirroring Polars' supertype rules.

        ``dtypes`` and ``kinds`` are parallel: a ``None`` dtype is a literal whose logical
        kind decides (``integer`` adopts the columns' dtype, ``float`` makes anything but a
        float column Float64). Booleans sum as integers and adopt the other operands' dtype.
        Literal/Boolean-only calls fall back to int64 / float64 (Polars gives Int32 / UInt32
        for a literal-only / Boolean-only call; int64 is the documented Ibis result).
        """
        import ibis.expr.datatypes as dt

        typed = [d for d in dtypes if d is not None and not d.is_boolean()]
        literal_kinds = {
            "boolean" if d is not None else k for d, k in zip(dtypes, kinds) if d is None or d.is_boolean()
        }
        if typed:
            result = typed[0]
            for other in typed[1:]:
                result = self._sum_supertype(result, other)
            if not (result.is_integer() or result.is_floating() or result.is_decimal()):
                if result.is_interval() and not literal_kinds:
                    return result  # durations of one type
                raise self._no_typed_zero(f"dtype {result}")
            if result.is_decimal():
                if result.scale is None:
                    raise self._no_typed_zero(f"dtype {result} (no scale)")
                result = dt.Decimal(38, result.scale)
            if "float" in literal_kinds and not result.is_floating():
                return dt.float64
            return result
        if literal_kinds <= {"integer", "boolean"}:
            return dt.int64
        if literal_kinds <= {"integer", "float", "boolean"}:
            return dt.float64
        raise self._no_typed_zero(f"operand kinds {sorted(literal_kinds)}")

    @staticmethod
    def _sum_cast(entries, result):
        """Cast each ``(term, dtype)`` entry to the result dtype where Polars would."""
        casts_everything = result.is_floating() or result.is_decimal()
        terms = []
        for term, dtype in entries:
            if result.is_integer() or casts_everything:
                needs = dtype is None and casts_everything or dtype is not None and dtype != result
                if dtype is not None and dtype.is_boolean():
                    needs = True
                term = term.cast(result) if needs else term
            terms.append(term)
        return terms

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

        null_kind = [o.resolved.descriptor.logical_kind == "null" for o in operands]
        if all(null_kind):
            # Only null literals: the row is null (``NullScalar + NullScalar`` is not defined in Ibis).
            return operands[0].native
        kept = [(self._sum_operand(o.native, o.resolved), o.resolved) for o, is_null in zip(operands, null_kind) if not is_null]
        entries = [entry for entry, _ in kept]
        result_dtype = self._sum_result_dtype([d for _, d in entries], [r.descriptor.logical_kind for _, r in kept])
        casted = iter(self._sum_cast(entries, result_dtype))

        if not ignore_nulls:
            # ``column + NullScalar`` is not defined in Ibis: a null literal takes the result dtype.
            terms = [
                ibis.literal(None, type=result_dtype) if is_null else next(casted)
                for is_null in null_kind
            ]
            result = terms[0]
            for term in terms[1:]:
                result = self._plus(result, term)
            return result

        # A literal NULL operand contributes nothing (its kind is "null").
        terms = list(casted)
        result = terms[0]
        for term in terms[1:]:
            result = ibis.coalesce(self._plus(result, term), result, term)
        return ibis.coalesce(result, self._typed_zero(result_dtype))
