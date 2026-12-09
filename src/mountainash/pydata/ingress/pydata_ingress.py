from __future__ import annotations

from datetime import date, datetime, time, timedelta
from decimal import Decimal
from uuid import UUID

from mountainash.core.lowering_reuse import OCCURRENCE, ReuseCase, selected_lowering
from typing import TYPE_CHECKING, Any, Optional
import logging
# from enum import Enum

# from mountainash.core.factories import BaseStrategyFactory
# from mountainash.pydata.constants import CONST_PYTHON_DATAFORMAT

from.pydata_ingress_factory import PydataIngressFactory
# from .base_pydata_converter import BasePydataConverter

if TYPE_CHECKING:
    import pyarrow as pa
    from mountainash.core.types import PolarsFrame
    from mountainash.typespec.spec import TableSchema

logger = logging.getLogger(__name__)


def repeatable_ingress_value(value: Any) -> bool:
    """Qualify exact builtin values and stable native Series; callbacks stay conservative."""
    if type(value) in {str, bytes, int, float, bool, type(None), date, datetime,
                       time, timedelta, Decimal, UUID}:
        return True
    if type(value).__module__.startswith("numpy"):
        import numpy as np
        if isinstance(value, (np.ndarray, np.generic)):
            return not value.dtype.hasobject
    if type(value).__module__.startswith("polars") and type(value).__name__ == "Series":
        from mountainash.core.lazy_imports import import_polars
        pl = import_polars()
        if pl is not None and type(value) is pl.Series:
            return value.dtype != pl.Object
    if type(value).__module__.startswith("pandas") and type(value).__name__ == "Series":
        try:
            import pandas as pd
        except ImportError:
            return False
        if type(value) is pd.Series:
            import numpy as np

            # Extension arrays can supply their own conversion behavior.
            return isinstance(value.dtype, np.dtype) and not value.dtype.hasobject
    if type(value) in {list, tuple, set, frozenset}:
        return all(repeatable_ingress_value(item) for item in value)
    if type(value) is dict:
        return all(repeatable_ingress_value(key) and repeatable_ingress_value(item)
                   for key, item in value.items())
    return False


def schema_literal_ingress_safe(value: Any) -> bool:
    """Whether schema inspection may safely convert this held literal value."""
    from datetime import date, datetime, time, timedelta
    from decimal import Decimal
    from uuid import UUID

    if type(value) in {str, bytes, int, float, bool, type(None)}:
        return True
    if isinstance(value, (date, datetime, time, timedelta, Decimal, UUID)):
        return True
    if type(value).__module__.startswith("numpy"):
        import numpy as np

        if isinstance(value, (np.ndarray, np.generic)):
            return not value.dtype.hasobject
    named_tuple = isinstance(value, tuple) and isinstance(getattr(value, "_fields", None), tuple)
    if type(value) in {list, tuple, set, frozenset} or named_tuple:
        return all(schema_literal_ingress_safe(item) for item in value)
    if type(value) is dict:
        return all(
            schema_literal_ingress_safe(key) and schema_literal_ingress_safe(item)
            for key, item in value.items()
        )
    return False

class PydataIngress():
    """Factory for creating appropriate Python data conversion strategies with lazy loading."""
    @classmethod
    def _convert_for_compilation(cls, data: Any, /):
        """Convert selected ingress data and report its compilation reuse permission."""
        strategy = PydataIngressFactory.get_strategy(data)
        native = strategy.convert(data)
        descriptor = selected_lowering(strategy.convert)
        if descriptor.reuse is not ReuseCase.OCCURRENCE and not repeatable_ingress_value(data):
            descriptor = OCCURRENCE
        return native, descriptor

    @classmethod
    def convert(cls,
                data: Any, /,
                table_schema: Optional['TableSchema'] = None,
                *,
                source_table_schema: Optional['TableSchema'] = None,
                inline_conform: bool = True,
    ) -> "pa.Table | PolarsFrame":
        """
        Convert Python data structure to Arrow (or a native frame).

        Source dtypes resolve per column: explicit source_table_schema, then supported model
        annotations, then full-scan value inference. Unrefined ANY is no override.
        table_schema is a conversion target, never source-type evidence.

        Args:
            data: Input data (dataclass, Pydantic model, dict of lists, or list of dicts)
            table_schema: Optional TableSchema for column type coercion and renaming
            source_table_schema: Optional input dtype declarations, not transformations.
            inline_conform: Run target conversions (default True). False still
                applies source typing during construction.

        Returns:
            Arrow table for Python values; a Polars frame for native Series dictionaries,
            native frames and any column holding Arrow-unrepresentable objects.

        Raises:
            PydataConstructionError: If a column cannot be held exactly (a ``ValueError``).
            ValueError: If no suitable strategy is found or conversion fails

        Example:
            >>> table = PydataIngress.convert([{"id": 1, "name": "Alice"}])
            >>> table.column_names
            ['id', 'name']
        """
        strategy = PydataIngressFactory.get_strategy(data)
        return strategy.convert(
            data, table_schema=table_schema, source_table_schema=source_table_schema,
            inline_conform=inline_conform,
        )
