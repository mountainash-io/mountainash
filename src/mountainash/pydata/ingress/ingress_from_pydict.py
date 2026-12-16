from __future__ import annotations

from typing import TYPE_CHECKING, Any, Optional, Sequence
import logging

if TYPE_CHECKING:
    from mountainash.typespec.spec import TableSchema
    import pyarrow as pa
    from mountainash.core.types import PolarsFrame

from mountainash.core.lowering_reuse import REPEATABLE, declare_lowering
from .base_pydata_ingress_handler import BasePydataIngressHandler

logger = logging.getLogger(__name__)


class DataframeFromPydict(BasePydataIngressHandler):
    """Strategy for handling dictionary of lists."""

    @classmethod
    def can_handle(cls, data: Any, /) -> bool:
        return (isinstance(data, dict) and
                all(isinstance(v, (list, tuple, Sequence))
                    for v in data.values()))

    @classmethod
    def convert(cls,
                data: Any, /,
                table_schema: Optional['TableSchema'] = None,
                *,
                source_table_schema: Optional['TableSchema'] = None,
                inline_conform: bool = True,
    ) -> "pa.Table | PolarsFrame":
        """
        Convert dictionary of lists to an Arrow table.

        Python-only custom converters run on the raw values; everything else is the
        shared ``Relation.conform``.

        Args:
            data: Dictionary of lists (columnar format)
                  Example: {"col1": [1, 2, 3], "col2": ["a", "b", "c"]}
            table_schema: Optional TableSchema for column type coercion and renaming
            source_table_schema: Optional source dtype declarations.
            inline_conform: Whether to apply target conversions.

        Returns:
            Arrow table; a Polars frame only when a column holds Arrow-unrepresentable objects
        """
        from .custom_type_helpers import _declared_arrow_types, ingest_columns

        columns = {name: list(values) for name, values in data.items()}
        declared, fallback = _declared_arrow_types(source_table_schema)
        return ingest_columns(
            columns, len(next(iter(columns.values()), ())), table_schema,
            declared=declared, fallback=fallback, inline_conform=inline_conform,
        )
declare_lowering(DataframeFromPydict.convert.__func__, REPEATABLE)
