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


class BareStringArgumentError(MountainashError, TypeError):
    """A bare ``str`` was passed where Polars reads a column name.

    In these positions (``then``, ``otherwise``, ``coalesce``, the ``*_horizontal`` functions, the
    right operand of ``-``/``*``/``/``..., ``between`` bounds, ...) Polars parses ``"A"`` as the
    column named ``A`` and mountainash would otherwise have read the string ``"A"``, so the same
    spelling meant different things. It is refused at build time: write ``ma.col("A")`` for the
    column or ``ma.lit("A")`` for the string value.

    ``function`` is the called method or entrypoint, ``argument`` the parameter name and ``value``
    the offending text (a ``str`` subclass is reduced to its text).
    """

    def __init__(self, function: str, argument: str, value: str) -> None:
        text = str.__str__(value)
        shown = repr(text if len(text) <= 40 else text[:37] + "...")
        super().__init__(
            f"{function}({argument}=...) received the bare string {shown}. "
            "Polars reads a bare string in this position as a column name, and mountainash will "
            f"not guess which you meant. Write ma.col({shown}) for the column or "
            f"ma.lit({shown}) for the string value."
        )
        self.function = function
        self.argument = argument
        self.value = text

    def __reduce__(self):
        return (type(self), (self.function, self.argument, self.value))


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
