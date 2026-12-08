from __future__ import annotations

from dataclasses import is_dataclass, fields
from typing import TYPE_CHECKING, Any, Optional
import logging

if TYPE_CHECKING:
    from mountainash.typespec.spec import TableSchema
    import pyarrow as pa
    from mountainash.core.types import PolarsFrame

from mountainash.core.lowering_reuse import OCCURRENCE, declare_lowering
from .base_pydata_ingress_handler import BasePydataIngressHandler

logger = logging.getLogger(__name__)


class DataframeFromDataclass(BasePydataIngressHandler):
    """Strategy for handling dataclass instances."""

    @classmethod
    def can_handle(cls, data: Any) -> bool:
        return (is_dataclass(data) or
                (isinstance(data, list) and
                 len(data) > 0 and
                 is_dataclass(data[0])))

    @classmethod
    def convert(cls,
                data: Any,
                table_schema: Optional['TableSchema'] = None,
                *,
                source_table_schema: Optional['TableSchema'] = None,
                inline_conform: bool = True,
    ) -> "pa.Table | PolarsFrame":
        """
        Convert dataclass instance(s) to an Arrow table.

        Python-only custom converters run on the raw values; everything else is the
        shared ``Relation.conform``.

        Args:
            data: Single dataclass instance or list of dataclass instances
            table_schema: Optional TableSchema for column type coercion and renaming
            source_table_schema: Explicit source dtypes, overriding scalar model declarations.
            inline_conform: Apply table_schema conversions after source extraction.

        Returns:
            Arrow table; a Polars frame only when a column holds Arrow-unrepresentable objects
        """
        # Convert to list of dicts
        if isinstance(data, list):
            data_dicts = [
                {field.name: getattr(item, field.name) for field in fields(item)}
                for item in data
            ]
        else:
            data_dicts = [{
                field.name: getattr(data, field.name) for field in fields(data)
            }]

        from mountainash.typespec.extraction import extract_from_dataclass
        from .arrow_construction import rows_to_columns
        from .custom_type_helpers import _declared_arrow_types, ingest_columns

        model_type = type(data[0]) if isinstance(data, list) and data else type(data)
        model_schema = extract_from_dataclass(model_type) if data_dicts else None
        declared, fallback = _declared_arrow_types(source_table_schema, model_table_schema=model_schema)
        columns, count = rows_to_columns(data_dicts)
        return ingest_columns(
            columns, count, table_schema, declared=declared, fallback=fallback, inline_conform=inline_conform,
        )
declare_lowering(DataframeFromDataclass.convert.__func__, OCCURRENCE)
