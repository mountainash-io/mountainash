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
    """Default strategy: native frames stay native; other Python values are built as Arrow like every handler."""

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

        Mappings of scalars, NumPy arrays and one-shot iterables (generators, iterators) are
        Python values: they are read completely and built by the shared constructor, so a late
        value never changes an earlier column's type. Anything else (Polars, pandas, Arrow
        frames) is a native carrier and stays a Polars frame.

        Args:
            source_table_schema: Optional source schema for constructor dtype overrides.
            inline_conform: Whether to apply table_schema after construction.
        """
        from .custom_type_helpers import _declared_arrow_types, _declared_polars_types, ingest_columns, ingest_frame

        columns = _python_columns(data)
        if columns is not None:
            declared, fallback = _declared_arrow_types(source_table_schema)
            return ingest_columns(
                columns, len(next(iter(columns.values()), ())), table_schema,
                declared=declared, fallback=fallback, inline_conform=inline_conform,
            )
        if _is_one_shot(data):
            from mountainash.pydata.constants import CONST_PYTHON_DATAFORMAT

            from .pydata_ingress_factory import PydataIngressFactory

            items = list(data)
            if PydataIngressFactory._get_strategy_key(items) is CONST_PYTHON_DATAFORMAT.COLLECTION:
                from .ingress_from_collection import IngressFromCollection

                return IngressFromCollection.convert(  # the name Polars gave a column of bare values
                    items, table_schema, "column_0",
                    source_table_schema=source_table_schema, inline_conform=inline_conform,
                )
            return PydataIngressFactory.convert(
                items, table_schema, source_table_schema=source_table_schema, inline_conform=inline_conform,
            )
        pl = import_polars()
        if pl is None:
            raise ImportError("polars is required for this operation")

        df = pl.DataFrame(data, strict=False, schema_overrides=_declared_polars_types(source_table_schema))
        return ingest_frame(df, table_schema, inline_conform=inline_conform)


def _is_one_shot(data: Any) -> bool:
    """A generator or iterator: it can be read once, so it must be read completely before building."""
    from collections.abc import Iterator

    return isinstance(data, Iterator)


def _python_columns(data: Any) -> "dict[str, list[Any]] | None":
    """Columns of a scalar mapping or a NumPy array; ``None`` when ``data`` is neither."""
    if isinstance(data, dict):
        if not data or any(_is_series(value) for value in data.values()):
            return None
        read = {key: list(value) if _is_columnar(value) else value for key, value in data.items()}
        height = max((len(value) for key, value in read.items() if _is_columnar(data[key])), default=1)
        return {key: value if _is_columnar(data[key]) else [value] * height for key, value in read.items()}
    if type(data).__module__ == "numpy" and hasattr(data, "dtype") and hasattr(data, "ndim"):
        if data.dtype.names:
            return {name: list(data[name]) for name in data.dtype.names}
        if data.ndim == 1:
            return {"column_0": list(data)}
        if data.ndim == 2:
            return {f"column_{i}": list(data[:, i]) for i in range(data.shape[1])}
    return None


def _is_columnar(value: Any) -> bool:
    """A value that supplies a column of rows (not a scalar, text or bytes)."""
    from collections.abc import Iterable

    return isinstance(value, Iterable) and not isinstance(value, (str, bytes, bytearray, dict))


def _is_series(value: Any) -> bool:
    return type(value).__name__ == "Series" and type(value).__module__.split(".")[0] in ("polars", "pandas")


declare_lowering(DataframeFromDefault.convert.__func__, REPEATABLE)
