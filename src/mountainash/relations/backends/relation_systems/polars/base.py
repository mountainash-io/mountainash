"""Polars relation system — base class with backend type."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from mountainash.core.constants import CONST_BACKEND
from mountainash.relations.backends.relation_systems.base import BaseRelationSystem

if TYPE_CHECKING:
    from collections.abc import Callable

    import pyarrow as pa

    from mountainash.relations.core.execution.metadata import Imported
    from mountainash.relations.core.execution.location import ExecutionLocation


class PolarsBaseRelationSystem(BaseRelationSystem):
    """Base mixin that identifies this relation system as Polars."""

    BACKEND_NAME = "polars"

    @property
    def backend_type(self) -> CONST_BACKEND:
        return CONST_BACKEND.POLARS

    def infer_row_index_names(
        self, input_names: tuple[str, ...], *, name: str,
        location: ExecutionLocation,
    ) -> tuple[str, ...] | None:
        """Polars prepends the ordinal; an existing name is a native duplicate."""
        return None if name in input_names else (name, *input_names)

    def infer_cross_join_names(
        self, left_names: tuple[str, ...], right_names: tuple[str, ...], *,
        suffix: str, location: ExecutionLocation,
    ) -> tuple[str, ...] | None:
        return self._cross_join_names(left_names, right_names, suffix)

    def export(self, native: Any, *, source: ExecutionLocation) -> pa.Table:
        if hasattr(native, "collect"):
            native = native.collect()
        from mountainash.relations.core.arrow_limits import refuse_object_export

        refuse_object_export(native, source_family="polars", source_dialect="polars", route="export")
        return native.to_arrow()

    def check_import(
        self, arrow: pa.Table | Callable[[], pa.Table], *, location: ExecutionLocation,
    ) -> None:
        from mountainash.relations.core.arrow_limits import refuse_decimal256_import

        if not callable(arrow):  # preparation passes a deferred payload; the import checks the real table
            refuse_decimal256_import(arrow, destination_family="polars", destination_dialect="polars")

    def import_into(
        self, arrow: pa.Table, *, location: ExecutionLocation, owned: bool = False,
    ) -> Imported:
        import polars as pl

        self.check_import(arrow, location=location)
        from mountainash.relations.core.execution.metadata import Imported
        from mountainash.relations.core.materialization import ExecutionForm

        frame = pl.from_arrow(arrow)
        return Imported(frame.lazy() if location.form is ExecutionForm.LAZY else frame)

    def native_scan_eligible(self, resource: Any, *, location: ExecutionLocation | None = None) -> bool:
        if resource.data is not None or resource.path is None:
            return False
        return self._native_scan_for(resource, resource.to_dialect())
