"""Representation limits of the Arrow interchange boundary."""
from __future__ import annotations

from typing import Any


def _decimal256_columns(table) -> list[str]:
    import pyarrow as pa

    def has(dtype) -> bool:
        if pa.types.is_decimal256(dtype):
            return True
        if pa.types.is_map(dtype):
            return has(dtype.key_type) or has(dtype.item_type)
        if pa.types.is_struct(dtype) or pa.types.is_union(dtype):
            return any(has(dtype.field(i).type) for i in range(dtype.num_fields))
        value_type = getattr(dtype, "value_type", None)  # list, large/fixed-size list, list view, dictionary
        return value_type is not None and has(value_type)

    return [field.name for field in table.schema if has(field.type)]


def refuse_decimal256_import(table, *, destination_family: str, destination_dialect: str | None) -> None:
    from mountainash.core.errors import BackendConversionError

    names = _decimal256_columns(table)
    if names:
        raise BackendConversionError(
            f"Polars cannot import decimal256 columns {names}; its importer panics on 256-bit decimals",
            boundary_key=None, source_family="pyarrow", source_dialect=None,
            destination_family=destination_family, destination_dialect=destination_dialect,
            source_type="decimal256", route="import_into", reason="decimal256 is not importable by Polars",
        )


def refuse_object_export(frame: Any, *, source_family: str, source_dialect: str | None, route: str) -> None:
    """Arrow export of a Polars Object column would emit pointer bytes; raise instead.

    ``frame`` is an eager Polars frame or a Narwhals frame (checked only when Polars-backed).
    """
    import narwhals as nw
    import polars as pl

    from mountainash.core.errors import BackendConversionError

    if isinstance(frame, nw.DataFrame):
        if not frame.implementation.is_polars():
            return
        frame = frame.to_native()

    names = [name for name, dtype in frame.schema.items() if dtype == pl.Object]
    if names:
        raise BackendConversionError(
            f"Polars Object columns {names} cannot be exported to Arrow; their Python objects have no Arrow form",
            boundary_key=None, source_family=source_family, source_dialect=source_dialect,
            destination_family="pyarrow", destination_dialect="pyarrow",
            source_type="Object", route=route, reason="Polars Object column is not Arrow-representable",
        )
