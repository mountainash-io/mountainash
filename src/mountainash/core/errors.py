"""Root of the mountainash error hierarchy.

`MountainashError` is a deliberately bare marker class: it carries no custom
`__init__`, so subclasses that also inherit a builtin (e.g.
`class MissingResourceSchema(DAGError, ValueError)`) construct exactly as the
builtin did before re-parenting. Structure (codes, context) can be added later
with optional parameters without breaking existing raises.
"""
from __future__ import annotations

from typing import Any


class MountainashError(Exception):
    """Root of all mountainash-raised typed errors."""


class InvalidOptionValueError(MountainashError, ValueError):
    """Raised when a known Substrait option receives an illegal value."""



class CapabilityResidueInvariantError(MountainashError, RuntimeError):
    """A true materialization marker has no declared residue fact."""


class BackendConversionError(MountainashError, TypeError):
    """Raised when a backend conversion cannot preserve its required contract."""

    def __init__(
        self,
        message: str,
        *,
        boundary_key: Any,
        source_family: str | None,
        source_dialect: str | None,
        destination_family: str | None,
        destination_dialect: str | None,
        source_type: str,
        route: str,
        reason: str,
    ) -> None:
        super().__init__(message)
        self.boundary_key = boundary_key
        self.source_family = source_family
        self.source_dialect = source_dialect
        self.destination_family = destination_family
        self.destination_dialect = destination_dialect
        self.source_type = source_type
        self.route = route
        self.reason = reason


class TernaryOperandTypeError(MountainashError, TypeError):
    """A column or native operand that is neither Boolean nor a ternary integer was used as a ternary operand."""


class PydataConstructionError(MountainashError, ValueError):
    """Python values cannot be represented faithfully as Arrow columns.

    ``column`` names the column (nested streams read ``col[]`` and ``col.key``),
    ``python_type`` is the offending value's type and ``row`` its first top-level row
    position. Each is ``None`` when the problem is not tied to one value.
    """

    def __init__(
        self,
        message: str,
        *,
        column: str | None = None,
        python_type: type | None = None,
        row: int | None = None,
    ) -> None:
        super().__init__(message)
        self.column = column
        self.python_type = python_type
        self.row = row


class MissingModelFieldsError(MountainashError, ValueError):
    """A model cannot be built because required fields have no column in the result.

    ``model`` is the dataclass or Pydantic class, ``missing_fields`` the required
    field names with no column (in declaration order) and ``columns`` the result's
    column names. A field with a default is never missing: it keeps its default.
    """

    def __init__(
        self,
        message: str,
        *,
        model: type,
        missing_fields: list[str],
        columns: list[str],
    ) -> None:
        super().__init__(message)
        self.model = model
        self.missing_fields = missing_fields
        self.columns = columns
