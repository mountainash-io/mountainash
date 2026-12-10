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

    __slots__ = ("native", "resolved", "literal")

    def __init__(self, native, resolved, literal=None):
        self.native = native
        self.resolved = resolved
        # The raw Python value of an untyped integer literal: its range takes part in result-type selection.
        self.literal = literal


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
        prepared = []
        for index in range(len(operands)):
            resolved = operands.resolved_type(index)
            literal = None
            if resolved.native_dtype is None and resolved.descriptor.logical_kind == "integer":
                value = operands.raw_literal_or_native(index)
                literal = value if isinstance(value, int) and not isinstance(value, bool) else None
            prepared.append(_SumOperand(operands.native(index), resolved, literal))
        return prepared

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

    # Polars widens a signed integer with a UInt64 (or a literal above Int64) to Int128, which Ibis lacks.
    # It is carried through the fold as a sentinel because a later float/decimal operand
    # makes the FINAL type representable (Int64 + UInt64 + Float64 is Float64 in any order).
    _INT128 = "int128"

    def _sum_supertype(self, left, right):
        """Polars' supertype of two numeric dtypes (probe-verified against ``pl.sum_horizontal``).

        Decimals unify to ``(38, max scale)``; a decimal with an integer keeps the decimal
        scale; a float with a decimal is Float64; a float with an integer is Float32 only
        for Float32 with an integer of at most 16 bits, else Float64; same-signedness
        integers take the wider width; a signed and an unsigned integer take the signed
        width when it is strictly wider than the unsigned one, else twice the unsigned width
        (``_INT128`` when that exceeds 64 bits).
        """
        import ibis.expr.datatypes as dt

        i128 = self._INT128
        for operand in (left, right):
            if operand is not i128 and not (operand.is_integer() or operand.is_floating() or operand.is_decimal()):
                if left == right and operand.is_interval():
                    return operand  # durations of one type sum to that type
                raise self._no_typed_zero(f"dtype {operand}")
            if operand is not i128 and operand.is_decimal() and operand.scale is None:
                raise self._no_typed_zero(f"dtype {operand} (no scale)")
        if left is i128 or right is i128:
            other = right if left is i128 else left
            if other is i128 or other.is_integer():
                return i128
            if other.is_floating():
                return dt.float64
            return dt.Decimal(38, other.scale)
        if left == right and not left.is_decimal():
            return left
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
            return i128
        return dt.dtype(f"int{unsigned.nbytes * 16}")

    def _literal_supertype(self, result, kind, value):
        """Fold one untyped literal into the running result, in operand order (as Polars does).

        A float literal makes an integer/decimal result Float64 and leaves a float result
        alone (Float32 stays Float32); an integer literal leaves a float or decimal result
        alone and otherwise takes part by its value (``_literal_int_supertype``).
        """
        import ibis.expr.datatypes as dt

        if result is not self._INT128 and (result.is_floating() or result.is_decimal() and kind != "float"):
            return result
        if kind == "float":
            return dt.float64
        if value is None:  # an integer literal that is not a plain Python int: adopt the column dtype
            return result
        return self._literal_int_supertype(result, value)

    def _literal_int_supertype(self, result, value):
        """Supertype of an integer result and an untyped integer literal, by the literal's value range.

        Polars gives the literal the smallest integer type that holds it: a positive value
        beside an unsigned column keeps the column unsigned (UInt8 + 300 -> UInt16), a
        negative one makes the result signed (UInt8 + -1 -> Int16; UInt64 + -1 -> Int64),
        and a value above Int64 beside a signed column is Int128.
        """
        import ibis.expr.datatypes as dt

        i128 = self._INT128
        if result is i128:
            return i128
        signed_widths = [w for w in (8, 16, 32, 64) if -(1 << (w - 1)) <= value < (1 << (w - 1))]
        unsigned_widths = [w for w in (8, 16, 32, 64) if 0 <= value < (1 << w)]
        if result.is_signed_integer():
            if not signed_widths:
                if unsigned_widths:
                    return i128
                raise self._no_typed_zero(f"an integer literal {value} outside the 64-bit range")
            return self._sum_supertype(result, dt.dtype(f"int{signed_widths[0]}"))
        if value >= 0:
            if not unsigned_widths:
                raise self._no_typed_zero(f"an integer literal {value} outside the 64-bit range")
            return self._sum_supertype(result, dt.dtype(f"uint{unsigned_widths[0]}"))
        if not signed_widths:
            raise self._no_typed_zero(f"an integer literal {value} outside the 64-bit range")
        if result.nbytes == 8:
            return dt.int64
        return self._sum_supertype(result, dt.dtype(f"int{signed_widths[0]}"))

    def _sum_result_dtype(self, dtypes, kinds, literals=None):
        """Result dtype of a horizontal sum, mirroring Polars' supertype rules.

        ``dtypes``, ``kinds`` and ``literals`` are parallel: a ``None`` dtype is a literal whose
        logical kind decides (``float`` makes anything but a float column Float64; an
        ``integer`` literal takes part by its value in ``literals``). Booleans sum as
        integers and adopt the other operands' dtype. Literal/Boolean-only calls fall back to
        int64 / float64 (Polars gives Int32 / UInt32 for a literal-only / Boolean-only
        call; int64 is the documented Ibis result). The supertype is folded over ALL
        operands first; Int128 is refused only if it is the final result.
        """
        import ibis.expr.datatypes as dt

        literals = literals if literals is not None else [None] * len(dtypes)
        for dtype, kind in zip(dtypes, kinds):
            if dtype is None and kind not in ("integer", "float", "boolean"):
                raise self._no_typed_zero(f"operand kinds [{kind!r}]")
        typed = [d for d in dtypes if d is not None and not d.is_boolean()]
        literal_kinds = {
            "boolean" if d is not None else k for d, k in zip(dtypes, kinds) if d is None or d.is_boolean()
        }
        if typed:
            i128 = self._INT128
            result = None
            pending = []  # literals before the first column adopt that column's dtype
            for dtype, kind, value in zip(dtypes, kinds, literals):
                if dtype is not None and dtype.is_boolean() or dtype is None and kind == "boolean":
                    continue  # a Boolean adopts the others' dtype
                if dtype is not None:
                    result = dtype if result is None else self._sum_supertype(result, dtype)
                    if pending:
                        for pending_kind, pending_value in pending:
                            result = self._literal_supertype(result, pending_kind, pending_value)
                        pending = []
                elif result is None:
                    pending.append((kind, value))
                else:
                    result = self._literal_supertype(result, kind, value)
            if result is not i128:
                if not (result.is_integer() or result.is_floating() or result.is_decimal()):
                    if result.is_interval() and not literal_kinds:
                        return result  # durations of one type
                    raise self._no_typed_zero(f"dtype {result}")
                if result.is_decimal():
                    if result.scale is None:
                        raise self._no_typed_zero(f"dtype {result} (no scale)")
                    result = dt.Decimal(38, result.scale)
            if result is i128:
                raise self._no_typed_zero("an Int128 result (Polars widens a signed integer with UInt64 to Int128), which Ibis does not have")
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
        kept = [
            (self._sum_operand(o.native, o.resolved), o.resolved, o.literal)
            for o, is_null in zip(operands, null_kind)
            if not is_null
        ]
        entries = [entry for entry, _, _ in kept]
        result_dtype = self._sum_result_dtype(
            [d for _, d in entries], [r.descriptor.logical_kind for _, r, _ in kept], [lit for _, _, lit in kept]
        )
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
