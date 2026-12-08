from __future__ import annotations

from typing import TYPE_CHECKING, Any, Optional
import logging

# Runtime imports for actual functionality
from mountainash.core.lazy_imports import import_polars


if TYPE_CHECKING:
    from mountainash.typespec.spec import TableSchema
    import pyarrow as pa
    from mountainash.core.types import PolarsFrame

from mountainash.core.lowering_reuse import REPEATABLE, declare_lowering
from .base_pydata_ingress_handler import BasePydataIngressHandler

logger = logging.getLogger(__name__)


class DataframeFromDefault(BasePydataIngressHandler):
    """Default strategy: native carriers stay native; every other Python value is built as Arrow."""

    @classmethod
    def can_handle(cls, data: Any, /) -> bool:
        return True

    @classmethod
    def convert(cls,
                data: Any, /,
                table_schema: Optional['TableSchema'] = None, *,
                source_table_schema: Optional['TableSchema'] = None,
                inline_conform: bool = True
    ) -> "pa.Table | PolarsFrame":
        """Convert data that no specific handler claims.

        Mappings of scalars, NumPy arrays and any other Python iterable (generators, iterators,
        ``range``, ``deque``, ``memoryview``, dictionary views, custom iterables) are Python
        values: they are read completely and built by the shared constructor, so a late value
        never changes an earlier column's type. Native carriers (Polars, pandas, Arrow, Narwhals
        and Ibis objects, and anything exporting the Arrow C stream or dataframe interchange
        protocol) stay Polars frames; scalars, text and bytes are not data and Polars rejects them.

        Args:
            source_table_schema: Optional source schema for constructor dtype overrides.
            inline_conform: Whether to apply table_schema after construction.
        """
        from .custom_type_helpers import _declared_arrow_types, _declared_polars_types, ingest_columns, ingest_frame

        built = _python_columns(data)
        if built is not None:
            columns, height = built
            declared, fallback = _declared_arrow_types(source_table_schema)
            return ingest_columns(
                columns, height, table_schema,
                declared=declared, fallback=fallback, inline_conform=inline_conform,
            )
        if _is_python_iterable(data):
            return cls._convert_items(list(data), table_schema, source_table_schema, inline_conform)
        pl = import_polars()
        if pl is None:
            raise ImportError("polars is required for this operation")

        df = pl.DataFrame(data, strict=False, schema_overrides=_declared_polars_types(source_table_schema))
        return ingest_frame(df, table_schema, inline_conform=inline_conform)

    @classmethod
    def _convert_items(cls, items: list, table_schema: Any, source_table_schema: Any, inline_conform: bool) -> Any:
        """Items read from an iterable, through the handler their shape selects, with the names Polars gave."""
        from mountainash.pydata.constants import CONST_PYTHON_DATAFORMAT

        from .ingress_from_collection import IngressFromCollection
        from .ingress_from_tuple import DataframeFromTuple
        from .pydata_ingress_factory import PydataIngressFactory

        key = PydataIngressFactory._get_strategy_key(items)
        options = {"source_table_schema": source_table_schema, "inline_conform": inline_conform}
        if key is CONST_PYTHON_DATAFORMAT.COLLECTION:  # a column of bare values
            return IngressFromCollection.convert(items, table_schema, "column_0", **options)
        if key is CONST_PYTHON_DATAFORMAT.TUPLE:
            return DataframeFromTuple.convert(
                items, table_schema, [f"column_{i}" for i in range(len(items[0]))], **options,
            )
        return PydataIngressFactory.convert(items, table_schema, **options)


_NATIVE_MODULES = frozenset({"polars", "pandas", "pyarrow", "narwhals", "ibis", "duckdb", "dask", "modin", "cudf"})
_NATIVE_PROTOCOLS = ("__arrow_c_stream__", "__arrow_c_array__", "__dataframe__")


def _is_python_iterable(data: Any) -> bool:
    """A Python iterable that is not text, bytes or a native carrier."""
    from collections.abc import Iterable

    if not isinstance(data, Iterable) or isinstance(data, (str, bytes, bytearray)):
        return False
    if type(data).__module__.split(".")[0] in _NATIVE_MODULES or any(hasattr(data, name) for name in _NATIVE_PROTOCOLS):
        return False
    return True


def _python_columns(data: Any) -> "tuple[dict[str, list[Any]], int] | None":
    """Columns and row count of a scalar mapping or a NumPy array; ``None`` when ``data`` is neither."""
    if isinstance(data, dict):
        if not data or any(_is_series(value) for value in data.values()):
            return None
        read = {key: _column(value) if _is_columnar(value) else value for key, value in data.items()}
        height = max((len(value) for key, value in read.items() if _is_columnar(data[key])), default=1)
        return {
            key: value if _is_columnar(data[key]) else [value] * height for key, value in read.items()
        }, height
    if type(data).__module__ == "numpy" and hasattr(data, "dtype") and hasattr(data, "ndim"):
        if data.dtype.names:
            return {name: list(data[name]) for name in data.dtype.names}, len(data)
        if data.ndim == 1:
            return {"column_0": list(data)}, len(data)
        if data.ndim == 2:
            return {f"column_{i}": list(data[:, i]) for i in range(data.shape[1])}, data.shape[0]
    return None


def _column(value: Any) -> list[Any]:
    """The rows of one column value; rows of a multidimensional array are nested lists, not array cells."""
    if type(value).__module__ == "numpy" and hasattr(value, "ndim") and value.ndim > 1:
        return value.tolist()
    return list(value)


def _is_columnar(value: Any) -> bool:
    """A value that supplies a column of rows (not a scalar, text or bytes)."""
    from collections.abc import Iterable

    if type(value).__module__ == "numpy" and getattr(value, "ndim", None) == 0:
        return False
    return isinstance(value, Iterable) and not isinstance(value, (str, bytes, bytearray, dict))


def _is_series(value: Any) -> bool:
    return type(value).__name__ == "Series" and type(value).__module__.split(".")[0] in ("polars", "pandas")


declare_lowering(DataframeFromDefault.convert.__func__, REPEATABLE)
