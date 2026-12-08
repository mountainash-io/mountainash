from __future__ import annotations

from typing import TYPE_CHECKING, Any, Optional
import logging

# Runtime imports for actual functionality
from mountainash.core.lazy_imports import import_polars


if TYPE_CHECKING:
    from mountainash.typespec.spec import TableSchema
    from mountainash.core.types import PolarsFrame

from mountainash.core.lowering_reuse import REPEATABLE, declare_lowering
from .base_pydata_ingress_handler import BasePydataIngressHandler

logger = logging.getLogger(__name__)


class DataframeFromDefault(BasePydataIngressHandler):
    """Default strategy for handling any data that can be passed to polars.DataFrame."""

    @classmethod
    def can_handle(cls, data: Any, /) -> bool:
        return True

    @classmethod
    def convert(cls,
                data: Any, /,
                table_schema: Optional['TableSchema'] = None, *,
                source_table_schema: Optional['TableSchema'] = None,
                inline_conform: bool = True
    ) -> PolarsFrame:
        """Convert data to Polars DataFrame using default behavior.

        Args:
            source_table_schema: Optional source schema for constructor dtype overrides.
            inline_conform: Whether to apply table_schema after construction.
        """
        from .custom_type_helpers import _declared_polars_types, ingest_frame

        schema_overrides = _declared_polars_types(source_table_schema)
        pl = import_polars()
        if pl is None:
            raise ImportError("polars is required for this operation")

        # Create DataFrame
        df = pl.DataFrame(data, strict=False, schema_overrides=schema_overrides)

        return ingest_frame(df, table_schema, inline_conform=inline_conform)
declare_lowering(DataframeFromDefault.convert.__func__, REPEATABLE)
