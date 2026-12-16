from __future__ import annotations

from typing import TYPE_CHECKING, Any, Optional
import logging

# Runtime imports for actual functionality
from mountainash.core.lazy_imports import import_pydantic

if TYPE_CHECKING:
    from mountainash.typespec.spec import TableSchema
    import pyarrow as pa
    from mountainash.core.types import PolarsFrame

from .base_pydata_ingress_handler import BasePydataIngressHandler
from mountainash.core.lowering_reuse import OCCURRENCE, declare_lowering

logger = logging.getLogger(__name__)

class DataframeFromPydantic(BasePydataIngressHandler):
    """Strategy for handling Pydantic models."""

    @classmethod
    def can_handle(cls, data: Any, /) -> bool:
        """Check if data is a Pydantic model."""
        pydantic = import_pydantic()
        if pydantic is None:
            return False

        # Check if data has Pydantic model characteristics
        if hasattr(data, '__pydantic_core_schema__'):
            return True

        # Check for list of Pydantic models
        if isinstance(data, list) and data and hasattr(data[0], '__pydantic_core_schema__'):
            return True

        return False

    @classmethod
    def convert(cls,
                data: Any, /,
                table_schema: Optional['TableSchema'] = None,
                *,
                source_table_schema: Optional['TableSchema'] = None,
                inline_conform: bool = True,
    ) -> "pa.Table | PolarsFrame":
        """
        Convert Pydantic model(s) to an Arrow table.

        Python-only custom converters run on the raw values; everything else is the
        shared ``Relation.conform``.

        Args:
            data: Single Pydantic model or list of Pydantic models
            table_schema: Optional TableSchema for column type coercion and renaming
            source_table_schema: Explicit source dtypes, overriding scalar model declarations.
            inline_conform: Apply table_schema conversions after source extraction.

        Returns:
            Arrow table; a Polars frame only when a column holds Arrow-unrepresentable objects
        """
        pydantic = import_pydantic()
        if pydantic is None:
            raise ImportError("pydantic is required for this operation")

        # Convert to list of dicts
        if isinstance(data, list):
            data_dicts = []
            for item in data:
                # Use model_dump if available (Pydantic v2), otherwise dict (Pydantic v1)
                if hasattr(item, 'model_dump'):
                    data_dicts.append(item.model_dump())
                elif hasattr(item, 'dict'):
                    data_dicts.append(item.dict())
                else:
                    raise ValueError(f"Unknown Pydantic model type: {type(item)}")
        else:
            # Use model_dump if available (Pydantic v2), otherwise dict (Pydantic v1)
            if hasattr(data, 'model_dump'):
                data_dicts = [data.model_dump()]
            elif hasattr(data, 'dict'):
                data_dicts = [data.dict()]
            else:
                raise ValueError(f"Unknown Pydantic model type: {type(data)}")

        from mountainash.typespec.extraction import extract_from_pydantic
        from .arrow_construction import rows_to_columns
        from .custom_type_helpers import _declared_arrow_types, ingest_columns

        model_type = type(data[0]) if isinstance(data, list) and data else type(data)
        model_schema = extract_from_pydantic(model_type) if data_dicts else None
        declared, fallback = _declared_arrow_types(source_table_schema, model_table_schema=model_schema)
        columns, count = rows_to_columns(data_dicts)
        return ingest_columns(
            columns, count, table_schema, declared=declared, fallback=fallback, inline_conform=inline_conform,
        )
declare_lowering(DataframeFromPydantic.convert.__func__, OCCURRENCE)
