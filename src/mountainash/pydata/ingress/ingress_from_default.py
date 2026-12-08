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
    """Default strategy: native carriers stay native; every Python value is built as Arrow, exactly."""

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

        Every branch, by input class:

        - any non-``dict`` ``Mapping`` (``UserDict``, ``MappingProxyType``): normalized to a ``dict`` and
          routed again, so it gives the result of the equivalent dict;
        - a ``dict`` of scalars, columns, ranges or arrays: columns built by the shared constructor (a
          ``dict`` holding native Series is a mixed native input: its Python values are built by the
          constructor and the Series stay native);
        - any ``numpy.ndarray`` (masked arrays and subclasses included; masked cells are null): one or
          more columns built by the constructor; 0-d and >2-d arrays are a ``ValueError``;
        - ``None``: no rows and no columns; text, bytes and bytearray, and every other Python iterable
          (generators, iterators, ``range``, ``deque``, ``memoryview``, dictionary views, custom
          iterables): read completely, then built through the handler the items' shape selects;
        - native carriers (Polars, pandas, Arrow, Narwhals, Ibis and other dataframe-protocol objects):
          stay Polars frames;
        - anything else (numbers, Booleans, arbitrary objects): a ``TypeError``.

        Args:
            source_table_schema: Optional source schema for constructor dtype overrides.
            inline_conform: Whether to apply table_schema after construction.
        """
        from collections.abc import Mapping

        from .custom_type_helpers import _declared_arrow_types, _declared_polars_types, ingest_columns, ingest_frame

        options = {"source_table_schema": source_table_schema, "inline_conform": inline_conform}
        if isinstance(data, Mapping) and not isinstance(data, dict):
            from .pydata_ingress_factory import PydataIngressFactory

            return PydataIngressFactory.convert(dict(data), table_schema, **options)
        mixed = _mixed_series(data)
        if mixed is not None:
            python, series, height = mixed
            declared, fallback = _declared_arrow_types(source_table_schema)
            return ingest_columns(
                python, height, table_schema, declared=declared, fallback=fallback, inline_conform=inline_conform,
                native=_native_series(series, _declared_polars_types(source_table_schema)), order=list(data),
            )
        built = _python_columns(data)
        if built is None and data is None:
            built = ({}, 0)
        if built is not None:
            columns, height = built
            declared, fallback = _declared_arrow_types(source_table_schema)
            return ingest_columns(
                columns, height, table_schema, declared=declared, fallback=fallback, inline_conform=inline_conform,
            )
        if _is_python_iterable(data):
            return cls._convert_items(list(data), table_schema, **options)
        if _is_native_carrier(data):
            pl = import_polars()
            if pl is None:
                raise ImportError("polars is required for this operation")
            df = pl.DataFrame(data, strict=False, schema_overrides=_declared_polars_types(source_table_schema))
            return ingest_frame(df, table_schema, inline_conform=inline_conform)
        raise TypeError(f"cannot build a table from {type(data).__qualname__!r}; it is not data")

    @classmethod
    def _convert_items(cls, items: list, table_schema: Any, *, source_table_schema: Any, inline_conform: bool) -> Any:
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


def _is_native_carrier(data: Any) -> bool:
    return type(data).__module__.split(".")[0] in _NATIVE_MODULES or any(hasattr(data, n) for n in _NATIVE_PROTOCOLS)


def _is_python_iterable(data: Any) -> bool:
    """A Python iterable that is not a native carrier, a mapping or an array (text and bytes are iterated)."""
    from collections.abc import Iterable, Mapping

    return isinstance(data, Iterable) and not isinstance(data, Mapping) and not _is_native_carrier(data) \
        and not _is_ndarray(data)


def _is_ndarray(value: Any) -> bool:
    """An ndarray, masked array or subclass; numpy is only inspected when the caller already imported it."""
    import sys

    numpy = sys.modules.get("numpy")
    return numpy is not None and isinstance(value, numpy.ndarray)


def _cells(array: Any) -> list[Any]:
    """The rows of an array along its first axis: NumPy scalars (their dtype is evidence), nested lists for
    further axes, and None for masked cells."""
    import sys

    numpy = sys.modules["numpy"]
    if array.ndim > 1:
        return [_cells(row) for row in array]
    if isinstance(array, numpy.ma.MaskedArray):
        mask = numpy.ma.getmaskarray(array)
        return [None if masked else value for value, masked in zip(array.data, mask)]
    return list(array)


def _python_columns(data: Any) -> "tuple[dict[str, list[Any]], int] | None":
    """Columns and row count of a scalar dictionary or a NumPy array; ``None`` when ``data`` is neither."""
    if isinstance(data, dict):
        if not data:
            return {}, 0
        if any(_is_series(value) for value in data.values()):
            return None
        columnar = {key: _is_columnar(value) for key, value in data.items()}
        read = {key: _column(value) if columnar[key] else value for key, value in data.items()}
        height = max((len(value) for key, value in read.items() if columnar[key]), default=1)
        return {key: value if columnar[key] else [value] * height for key, value in read.items()}, height
    if _is_ndarray(data):
        if data.dtype.names:
            records = data.reshape(1) if data.ndim == 0 else data  # a single record is one row
            return {name: _cells(records[name]) for name in records.dtype.names}, records.shape[0]
        if data.ndim == 1:
            return {"column_0": _cells(data)}, len(data)
        if data.ndim == 2:
            return {f"column_{i}": _cells(data[:, i]) for i in range(data.shape[1])}, data.shape[0]
        raise ValueError(f"cannot build a table from an array with {data.ndim} dimensions")
    return None


def _mixed_series(data: Any) -> "tuple[dict[str, list[Any]], dict[str, Any], int] | None":
    """A dictionary mixing native Series with Python values: Python columns, the Series, their common length."""
    if not isinstance(data, dict) or not any(_is_series(value) for value in data.values()):
        return None
    series = {key: value for key, value in data.items() if _is_series(value)}
    height = len(next(iter(series.values())))
    python = {
        key: _column(value) if _is_columnar(value) else [value] * height
        for key, value in data.items() if key not in series
    }
    return python, series, height


def _native_series(series: dict, polars_types: dict) -> dict:
    """The Series as Polars Series (pandas converted), with any declared native dtype applied."""
    pl = import_polars()
    frame = pl.DataFrame(series, schema_overrides={k: v for k, v in polars_types.items() if k in series})
    return {name: frame.get_column(name) for name in series}


def _column(value: Any) -> list[Any]:
    """The rows of one column value; rows of a multidimensional array are lists of NumPy scalars."""
    return _cells(value) if _is_ndarray(value) else list(value)


def _is_columnar(value: Any) -> bool:
    """A value that supplies a column of rows (not a scalar, text or bytes)."""
    from collections.abc import Iterable

    if _is_ndarray(value) and value.ndim == 0:
        return False
    return isinstance(value, Iterable) and not isinstance(value, (str, bytes, bytearray, dict))


def _is_series(value: Any) -> bool:
    return type(value).__name__ == "Series" and type(value).__module__.split(".")[0] in ("polars", "pandas")


declare_lowering(DataframeFromDefault.convert.__func__, REPEATABLE)
