from __future__ import annotations

from typing import TYPE_CHECKING, Any, Optional
import logging

if TYPE_CHECKING:
    from mountainash.typespec.spec import TableSchema
    import pyarrow as pa
    from mountainash.core.types import PolarsFrame

from .base_pydata_ingress_handler import BasePydataIngressHandler
from mountainash.core.lowering_reuse import REPEATABLE, declare_lowering

logger = logging.getLogger(__name__)

class DataframeFromPylist(BasePydataIngressHandler):
    """Strategy for handling list of dictionaries."""

    @classmethod
    def can_handle(cls, data: Any, /) -> bool:
        return (isinstance(data, list) and
                len(data) > 0 and
                isinstance(data[0], dict))

    @classmethod
    def convert(cls,
                data: Any, /,
                table_schema: Optional['TableSchema'] = None,
                *,
                source_table_schema: Optional['TableSchema'] = None,
                inline_conform: bool = True,
    ) -> "pa.Table | PolarsFrame":
        """
        Convert list of dictionaries to an Arrow table.

        Every key any row carries becomes a column (first-seen order). Python-only custom
        converters run on the raw values; everything else is the shared ``Relation.conform``.

        Args:
            data: List of dictionaries (row format)
                  Example: [{"col1": 1, "col2": "a"}, {"col1": 2, "col2": "b"}]
            table_schema: Optional TableSchema for column type coercion and renaming
            source_table_schema: Optional source dtype declarations.
            inline_conform: Whether to apply target conversions.

        Returns:
            Arrow table; a Polars frame only when a column holds Arrow-unrepresentable objects
        """
        from .arrow_construction import rows_to_columns
        from .custom_type_helpers import _declared_arrow_types, ingest_columns

        columns, count = rows_to_columns(data)
        declared, fallback = _declared_arrow_types(source_table_schema)
        return ingest_columns(
            columns, count, table_schema, declared=declared, fallback=fallback, inline_conform=inline_conform,
        )
declare_lowering(DataframeFromPylist.convert.__func__, REPEATABLE)
