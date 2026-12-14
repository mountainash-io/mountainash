"""Shared helpers for cross-backend conform tests."""
from __future__ import annotations

import pyarrow as pa

import mountainash as ma
from fixtures.backend_registry import REGISTRY
from mountainash.typespec import TableSchema

DISCARD_VALUE = {"data_type": "discard_value"}
DISCARD_ROW = {"data_type": "discard_row"}
NAN, INF = float("nan"), float("inf")


def conform_column(
    backend_name, values, field, *, contract=None, typed: pa.DataType | None = None, schema_rounding=None,
):
    """Build one column ``x`` on the route and return the conform relation."""
    if typed is None:
        source = REGISTRY[backend_name].build({"x": values}, "t")
    else:
        source = REGISTRY[backend_name].build_typed(pa.table({"x": pa.array(values, typed)}), "t")
    kwargs = {"contract": contract} if contract else {}
    return ma.relation(source).conform(TableSchema(fields={"x": field}, rounding=schema_rounding), **kwargs)


def conformed(backend_name, values, field, **kw):
    return conform_column(backend_name, values, field, **kw).to_polars()["x"].to_list()
