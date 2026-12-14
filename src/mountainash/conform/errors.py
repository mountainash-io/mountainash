"""Conform error hierarchy.

All errors raised during TableSchema conformance — fieldsMatch violations,
field count mismatches, and transform compilation failures.

See: https://datapackage.org/standard/table-schema/#fieldsMatch
"""
from typing import TYPE_CHECKING, Any, List

from mountainash.core.errors import MountainashError

if TYPE_CHECKING:
    from mountainash.conform.diagnostics import OperationDiagnostic


class ConformError(MountainashError):
    """Base error for conformance failures."""


class MissingFieldsError(ConformError):
    """Spec declares fields not present in the data source."""

    def __init__(self, *, missing_fields: List[str], fields_match: str) -> None:
        self.missing_fields = missing_fields
        self.fields_match = fields_match
        super().__init__(
            f"fieldsMatch={fields_match!r}: spec fields not found in data: "
            f"{missing_fields}. Set fields_match='open' or 'partial' to skip "
            f"missing fields."
        )


class ExtraFieldsError(ConformError):
    """Data source has fields not declared in the spec."""

    def __init__(self, *, extra_fields: List[str], fields_match: str) -> None:
        self.extra_fields = extra_fields
        self.fields_match = fields_match
        super().__init__(
            f"fieldsMatch={fields_match!r}: data has undeclared fields: "
            f"{extra_fields}. Set fields_match='open' or 'partial' to allow "
            f"extra fields."
        )


class ExactFieldsMismatchError(ConformError):
    """Ordered exact-field mismatch with a stable machine-readable reason."""

    def __init__(
        self,
        *,
        expected: list[str] | tuple[str, ...],
        actual: list[str] | tuple[str, ...],
        reason: str,
    ) -> None:
        self.expected = tuple(expected)
        self.actual = tuple(actual)
        self.reason = reason
        super().__init__(
            f"fieldsMatch='exact': {reason} mismatch; expected "
            f"{self.expected!r}, actual {self.actual!r}"
        )


class UnresolvedSourceTypeError(ConformError):
    """The source representation is required but schema evidence is unknown."""

    def __init__(self, *, field_name: str, requirement: str) -> None:
        self.field_name = field_name
        self.requirement = requirement
        super().__init__(
            f"field {field_name!r} requires resolved source type evidence: "
            f"{requirement}"
        )


class IncompatibleSourceTypeError(ConformError):
    """The source representation cannot satisfy a field operation."""

    def __init__(
        self,
        *,
        field_name: str,
        source_detail: str,
        requirement: str,
    ) -> None:
        self.field_name = field_name
        self.source_detail = source_detail
        self.requirement = requirement
        super().__init__(
            f"field {field_name!r} has incompatible source type "
            f"{source_detail!r}; requires {requirement}"
        )


class UnsupportedStructuredTransportUse(ConformError):
    """A transported structured physical carrier reached an unsafe relation use."""

    def __init__(
        self, *, field_name: str, root: str, node_type: str, consumer: str
    ) -> None:
        self.field_name = field_name
        self.root = root
        self.node_type = node_type
        self.consumer = consumer
        super().__init__(
            f"Transported {root} field {field_name!r} cannot be used by "
            f"{consumer} in {node_type} before logical decoding"
        )

class NoMatchingFieldsError(ConformError):
    """No overlap between spec fields and data source columns."""

    def __init__(
        self, *, spec_fields: List[str], available_columns: List[str]
    ) -> None:
        self.spec_fields = spec_fields
        self.available_columns = available_columns
        super().__init__(
            f"fieldsMatch='partial': no spec fields found in data. "
            f"Spec fields: {spec_fields}, data columns: {available_columns}."
        )


class ConformTransformError(ConformError):
    """The conform pipeline failed due to incompatible source data types."""

    def __init__(
        self,
        *,
        original_error: Exception,
        candidates: tuple["OperationDiagnostic", ...] = (),
        spec_summary: str | None = None,
    ) -> None:
        self.original_error = original_error
        self.candidates = tuple(
            sorted(candidates, key=lambda item: (item.field_name, item.logical_type, item.format))
        )
        # Kept while older callers migrate to the diagnostic trace contract.
        self.spec_summary = spec_summary
        if len(self.candidates) == 1:
            candidate = self.candidates[0]
            detail = (
                f"field {candidate.field_name!r}, logical type "
                f"{candidate.logical_type!r}, format {candidate.format!r}"
            )
        elif self.candidates:
            fields = sorted({candidate.field_name for candidate in self.candidates})
            detail = f"candidate fields {fields!r}"
        elif spec_summary is not None:
            detail = f"Check TableSchema parsing properties: {spec_summary}"
        else:
            detail = "no matching conform operation diagnostic"
        super().__init__(f"Conform transform failed: {original_error}; {detail}")

    @classmethod
    def structured(
        cls, *, field_name: str, expected_root: str, row_ordinal: int
    ) -> "ConformTransformError":
        """Create a value-safe logical structured transport error."""
        error = ValueError(
            f"invalid {expected_root} value in field {field_name!r} "
            f"at row ordinal {row_ordinal}"
        )
        return cls(original_error=error, candidates=())


class DecimalConversionRequiredError(ConformError):
    """A Decimal conversion lost digits while the effective rounding policy is 'error'."""

    def __init__(self, field_name: str, declared: Any, actual: Any) -> None:
        self.field_name = field_name
        self.declared = declared
        self.actual = actual
        super().__init__(
            f"field {field_name!r} is declared {declared} but actual column is {actual}; "
            f"its rounding policy is 'error'; declare a rounding mode (FieldDefinition.rounding or TableSchema.rounding) or convert first with "
            f".cast(DecimalDtype(precision={declared.precision}, "
            f"scale={declared.scale}), rounding=...)"
        )


class FractionalIntegerConversionError(ConformError):
    """A float value with a fractional part was converted to an integer field whose rounding policy is "error"."""

    def __init__(self, field_name: str, target: Any) -> None:
        from mountainash.core.constants import DECIMAL_ROUNDING_MODES

        self.field_name = field_name
        self.target = target
        super().__init__(
            f"field {field_name!r} is declared {target} but a value has a fractional part and its rounding "
            f"policy is 'error'; use a rounding mode (one of {', '.join(DECIMAL_ROUNDING_MODES)}) to convert"
        )


class IntegerOverflowConversionError(ConformError):
    """A value is outside the range of its declared integer width (float, text or wider integer source)."""

    def __init__(self, field_name: str, target: Any) -> None:
        self.field_name = field_name
        self.target = target
        super().__init__(
            f"field {field_name!r} is declared {target} but a value is outside that integer range; "
            f"widen the declared width or clean the value"
        )


class InvalidTextConversionError(ConformError):
    """A text value is not a valid value of its declared integer, number or date field."""

    def __init__(self, field_name: str, target: Any) -> None:
        self.field_name = field_name
        self.target = target
        super().__init__(
            f"field {field_name!r} is declared {target} but a text value is not a valid {target} "
            f"(no surrounding whitespace, no fractions, exponents or prefixes for integers)"
        )


class InvalidBooleanValueError(ConformError):
    """A value is not one of the field's declared true/false values.

    The engine reports the failure without the column, so when several Boolean fields are converted
    ``field_names`` lists every candidate and ``field_name`` is ``None`` (ambiguous).
    """

    def __init__(self, field_names: Any) -> None:
        names = (field_names,) if isinstance(field_names, str) else tuple(field_names)
        self.field_names = names
        self.field_name = names[0] if len(names) == 1 else None
        subject = f"field {names[0]!r}" if len(names) == 1 else f"one of the fields {', '.join(map(repr, names))}"
        super().__init__(f"{subject} has a value that is not one of its declared true_values/false_values")


class SchemaDriftError(ConformError):
    """A freeze policy detected declared-vs-actual schema drift.

    Carries the tripping node's `ConformDrift` (see conform/drift.py) so
    callers can inspect exactly which columns/types/keys diverged.
    """

    def __init__(self, message: str, *, drift: Any) -> None:
        self.drift = drift
        super().__init__(message)
