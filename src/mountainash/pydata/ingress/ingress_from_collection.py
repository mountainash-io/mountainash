from __future__ import annotations

from typing import TYPE_CHECKING, Any, Optional
import logging

if TYPE_CHECKING:
    from mountainash.typespec.spec import TableSchema
    import pyarrow as pa
    from mountainash.core.types import PolarsFrame

from mountainash.core.lowering_reuse import REPEATABLE, declare_lowering
from .base_pydata_ingress_handler import BasePydataIngressHandler

logger = logging.getLogger(__name__)

class IngressFromCollection(BasePydataIngressHandler):
    """Strategy for handling basic Python collections (list, set, frozenset).

    Basic collections are single-column data structures containing scalar values.
    Since they have no metadata, a column name must be provided or will default to 'value'.

    Supported collections:
    - list (of scalars, not dicts/tuples/dataclasses)
    - set
    - frozenset

    Examples:
        [1, 2, 3, 4, 5]                    # list of integers
        {'apple', 'banana', 'cherry'}       # set of strings
        frozenset([1.0, 2.5, 3.7])         # frozenset of floats
    """

    @classmethod
    def can_handle(cls, data: Any, /) -> bool:
        """
        Check if data is a basic container (list/set/frozenset of scalars).

        Containers of complex objects (dicts, tuples, dataclasses) are handled
        by other converters.
        """
        # Must be list, set, or frozenset (NOT dict - that's handled by DataframeFromPydict)
        if not isinstance(data, (list, set, frozenset)):
            return False

        # Empty containers are valid
        if len(data) == 0:
            return True

        # Get first item to check if it's a scalar
        first_item = next(iter(data))

        # Exclude if it's a complex type handled by other converters
        # - dict → PYLIST converter
        # - tuple with _fields → NAMEDTUPLE converter
        # - tuple without _fields → TUPLE converter (but only if list of tuples)
        # - dataclass → DATACLASS converter
        # - pydantic → PYDANTIC converter

        if isinstance(first_item, dict):
            return False  # Handled by PYLIST

        if hasattr(first_item, '__dataclass_fields__'):
            return False  # Handled by DATACLASS

        if hasattr(first_item, '__pydantic_core_schema__'):
            return False  # Handled by PYDANTIC

        if hasattr(first_item, '_fields'):
            return False  # Handled by NAMEDTUPLE

        if isinstance(first_item, tuple):
            return False  # Handled by TUPLE

        # If it's a scalar (int, str, float, bool, None, etc.), this converter handles it
        return True

    @classmethod
    def convert(cls,
                data: Any, /,
                table_schema: Optional['TableSchema'] = None,
                column_name: Optional[str] = None, *,
                source_table_schema: Optional['TableSchema'] = None,
                inline_conform: bool = True) -> "pa.Table | PolarsFrame":
        """
        Convert basic container (list/set/frozenset) to a single-column Arrow table.

        Args:
            data: List, set, or frozenset of scalar values
            column_config: Optional column transformation configuration
            column_name: Name for the single column. Defaults to 'value'
            source_table_schema: Optional source schema for constructor dtype overrides.
            inline_conform: Whether to apply table_schema after construction.

        Returns:
            Arrow table; a Polars frame only when a column holds Arrow-unrepresentable objects

        Raises:
            ValueError: If data format is invalid

        Examples:
            >>> # List of integers with default column name
            >>> data = [1, 2, 3, 4, 5]
            >>> df = DataframeFromContainer.convert(data)
            >>> # Columns: ['value']
            >>>
            >>> # Set of strings with custom column name
            >>> data = {'apple', 'banana', 'cherry'}
            >>> df = DataframeFromContainer.convert(data, column_name='fruit')
            >>> # Columns: ['fruit']
        """
        from .arrow_construction import build_table
        from .custom_type_helpers import _declared_arrow_types, ingest_columns

        declared, fallback = _declared_arrow_types(source_table_schema)

        # Validate input type
        if not isinstance(data, (list, set, frozenset)):
            raise ValueError(
                f"Container data must be list, set, or frozenset. Got {type(data)}"
            )

        # Determine column name
        if column_name is None:
            column_name = 'value'

        # Convert set/frozenset to list for Polars
        if isinstance(data, (set, frozenset)):
            data_list = list(data)
        else:
            data_list = data

        # An empty collection carries no column information. Returning a
        # columnless (0, 0) frame is correct for the tabular path; fabricating
        # a 'value' column (right for a *populated* scalar collection) is wrong
        # for an empty one. See specs/2026-06-20-empty-resource-schema-loss-design.md.
        if not data_list:
            return build_table({}, 0, declared, fallback)

        # Validate items are scalars
        for idx, item in enumerate(data_list):
            # Check if item is a complex type that should use other converters
            if isinstance(item, dict):
                raise ValueError(
                    f"Container has dict items at index {idx}. Use list of dicts with PYLIST converter instead."
                )
            if hasattr(item, '__dataclass_fields__'):
                raise ValueError(
                    f"Container has dataclass items at index {idx}. Use DATACLASS converter instead."
                )
            if hasattr(item, '__pydantic_core_schema__'):
                raise ValueError(
                    f"Container has Pydantic items at index {idx}. Use PYDANTIC converter instead."
                )
            if hasattr(item, '_fields'):
                raise ValueError(
                    f"Container has named tuple items at index {idx}. Use NAMEDTUPLE converter instead."
                )
            if isinstance(item, tuple):
                raise ValueError(
                    f"Container has tuple items at index {idx}. Use TUPLE converter instead."
                )

        return ingest_columns(
            {column_name: data_list}, len(data_list), table_schema,
            declared=declared, fallback=fallback, inline_conform=inline_conform,
        )
declare_lowering(IngressFromCollection.convert.__func__, REPEATABLE)
