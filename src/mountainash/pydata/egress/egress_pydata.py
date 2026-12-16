"""Python data egress: every collection and model output from one Arrow-to-Python implementation.

``PythonColumns`` holds a result's Python values column by column, converted once from Arrow
(``Table.column(...).to_pylist()`` after microsecond normalisation). Polars ``Object`` and
``Int128``/``UInt128`` columns have no Arrow form and are read natively, so their original objects
survive. ``EgressPydata`` builds dictionaries, tuples, named tuples, indexed collections,
dataclasses and Pydantic models from those columns; nothing here knows which engine produced them.
"""
from __future__ import annotations

import dataclasses
import decimal
import keyword as _keyword
import logging
import re as _re
from collections import namedtuple
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Sequence, Tuple, Type

if TYPE_CHECKING:
    import polars as pl
    import pyarrow as pa

    from mountainash.typespec.spec import TableSchema

logger = logging.getLogger(__name__)


def _sanitize_namedtuple_fields(columns: list[str]) -> tuple[list[str], dict[str, str]]:
    seen: set[str] = set()
    sanitized: list[str] = []
    mapping: dict[str, str] = {}

    for col in columns:
        original = col
        name = col.replace(".", "__")
        name = _re.sub(r"[^a-zA-Z0-9_]", "_", name)
        if name and name[0].isdigit():
            name = f"f{name}"
        if _keyword.iskeyword(name):
            name = f"{name}_"
        if not name:
            name = "empty"
        base = name
        counter = 2
        while name in seen:
            name = f"{base}_{counter}"
            counter += 1

        seen.add(name)
        sanitized.append(name)
        if name != original:
            mapping[name] = original

    return sanitized, mapping


def _microseconds(arrow_type: "pa.DataType") -> "pa.DataType":
    """The type with nanosecond timestamp/duration/time (also nested) narrowed to microseconds.

    Python ``datetime``/``timedelta``/``time`` hold microseconds; narrowing here keeps
    ``pandas.Timestamp`` out of the output.
    """
    import pyarrow as pa

    kinds = pa.types
    if kinds.is_timestamp(arrow_type) and arrow_type.unit == "ns":
        return pa.timestamp("us", tz=arrow_type.tz)
    if kinds.is_duration(arrow_type) and arrow_type.unit == "ns":
        return pa.duration("us")
    if kinds.is_time64(arrow_type) and arrow_type.unit == "ns":
        return pa.time64("us")
    if kinds.is_list(arrow_type):
        return pa.list_(arrow_type.value_field.with_type(_microseconds(arrow_type.value_type)))
    if kinds.is_large_list(arrow_type):
        return pa.large_list(arrow_type.value_field.with_type(_microseconds(arrow_type.value_type)))
    if kinds.is_fixed_size_list(arrow_type):
        return pa.list_(arrow_type.value_field.with_type(_microseconds(arrow_type.value_type)), arrow_type.list_size)
    if kinds.is_struct(arrow_type):
        return pa.struct([
            arrow_type.field(i).with_type(_microseconds(arrow_type.field(i).type)) for i in range(arrow_type.num_fields)
        ])
    if kinds.is_map(arrow_type):
        return pa.map_(_microseconds(arrow_type.key_type), _microseconds(arrow_type.item_type))
    if kinds.is_dictionary(arrow_type):
        return pa.dictionary(arrow_type.index_type, _microseconds(arrow_type.value_type), arrow_type.ordered)
    return arrow_type


def _narrow(array: Any) -> Any:
    """``array`` with nanosecond temporal values (also nested) in microseconds, the way Polars extracts them.

    Timestamps round down (a negative nanosecond is the previous microsecond); durations and times truncate.
    """
    import pyarrow as pa
    import pyarrow.compute as pc

    kinds = pa.types
    target = _microseconds(array.type)
    if target == array.type:
        return array
    if kinds.is_timestamp(array.type) or kinds.is_duration(array.type) or kinds.is_time64(array.type):
        nanos = array.cast(pa.int64())
        micros = pc.divide(nanos, pa.scalar(1000, pa.int64()))  # truncates toward zero
        if kinds.is_timestamp(array.type):
            remainder = pc.subtract(nanos, pc.multiply(micros, pa.scalar(1000, pa.int64())))
            micros = pc.subtract(micros, pc.cast(pc.less(remainder, 0), pa.int64()))
        return micros.cast(target)
    mask = array.is_null()
    if kinds.is_map(array.type) or kinds.is_list(array.type) or kinds.is_large_list(array.type):
        offsets = pc.add(array.offsets, pa.scalar(0, array.offsets.type))  # a fresh array: Arrow refuses a sliced one with a mask
    if kinds.is_struct(array.type):
        children = [_narrow(array.field(i)) for i in range(array.type.num_fields)]
        return pa.StructArray.from_arrays(children, fields=list(target), mask=mask)
    if kinds.is_map(array.type):
        return pa.MapArray.from_arrays(offsets, _narrow(array.keys), _narrow(array.items), mask=mask)
    if kinds.is_fixed_size_list(array.type):
        size = array.type.list_size
        values = array.values.slice(array.offset * size, len(array) * size)
        return pa.FixedSizeListArray.from_arrays(_narrow(values), type=target, mask=mask)
    if kinds.is_dictionary(array.type):
        return pa.DictionaryArray.from_arrays(array.indices, _narrow(array.dictionary), ordered=array.type.ordered)
    build = pa.LargeListArray if kinds.is_large_list(array.type) else pa.ListArray
    return build.from_arrays(offsets, _narrow(array.values), type=target, mask=mask)


def _arrow_values(column: Any) -> list[Any]:
    target = _microseconds(column.type)
    if target != column.type:
        import pyarrow as pa

        column = pa.chunked_array([_narrow(chunk) for chunk in column.chunks], type=target)
    return column.to_pylist(maps_as_pydicts="lossy")


class PythonColumns:
    """A result's Python values, column by column, in column order."""

    __slots__ = ("names", "values", "types", "height")

    def __init__(self, names: Sequence[str], values: Sequence[list], types: Sequence[Any], height: int) -> None:
        self.names = tuple(names)
        self.values = tuple(values)
        self.types = tuple(types)  # Arrow type per column; None for a natively read column
        self.height = height

    @classmethod
    def from_arrow(cls, table: "pa.Table") -> "PythonColumns":
        return cls(
            table.column_names, [_arrow_values(column) for column in table.columns],
            [field.type for field in table.schema], table.num_rows,
        )

    @classmethod
    def from_polars(cls, frame: "pl.DataFrame") -> "PythonColumns":
        """Polars columns with an Arrow form go through Arrow; Object and Int128 are read natively."""
        import polars as pl

        unexportable = (pl.Object, getattr(pl, "Int128", None), getattr(pl, "UInt128", None))
        native = {name for name, dtype in frame.schema.items() if dtype in unexportable}
        table = frame.select([name for name in frame.columns if name not in native]).to_arrow()
        exported = {
            name: (column, field.type)
            for name, column, field in zip(table.column_names, table.columns, table.schema)
        }
        values: list[list] = []
        types: list[Any] = []
        for name in frame.columns:
            if name in native:
                values.append(frame.get_column(name).to_list())
                types.append(None)
            else:
                column, arrow_type = exported[name]
                values.append(_arrow_values(column))
                types.append(arrow_type)
        return cls(frame.columns, values, types, frame.height)

    @classmethod
    def of(cls, source: Any) -> "PythonColumns":
        """Columns of an Arrow table or Polars frame; any other frame through its relation terminal.

        Pandas, Ibis, Narwhals and lazy Polars sources are exported by their own family
        (``Relation._python_source``), never hopped through Polars first.
        """
        import polars as pl
        import pyarrow as pa

        if isinstance(source, cls):
            return source
        if isinstance(source, pa.Table):
            return cls.from_arrow(source)
        if isinstance(source, pl.DataFrame):
            return cls.from_polars(source)
        import mountainash as ma

        return cls.of(ma.relation(source)._python_source())

    def rows(self) -> List[Tuple]:
        return list(zip(*self.values)) if self.values else [()] * self.height

    def dicts(self) -> List[Dict[Any, Any]]:
        return [dict(zip(self.names, row)) for row in self.rows()]


def _annotation(arrow_type: Any) -> Any:
    """Typed-named-tuple annotation of one column: the Python type its values have.

    Scalars come from the canonical dtype mapping (``SCHEMA_TYPES`` of the Python target);
    lists nest their element annotation and structs/maps are ``dict``. ``Any`` where no Python
    type is stated (a natively read column, a null type, an interval or any unrecognised type).
    """
    import pyarrow as pa

    from mountainash.core.dtypes.canonical import dtype_family
    from mountainash.core.dtypes.errors import UnknownDtypeError
    from mountainash.core.dtypes.registry import registry
    from mountainash.core.dtypes.target_python import SCHEMA_TYPES
    from mountainash.core.dtypes.targets import TypeTarget

    if arrow_type is None:
        return Any
    kinds = pa.types
    if kinds.is_dictionary(arrow_type):
        return _annotation(arrow_type.value_type)
    if kinds.is_list(arrow_type) or kinds.is_large_list(arrow_type) or kinds.is_fixed_size_list(arrow_type):
        return list[_annotation(arrow_type.value_type)]
    if kinds.is_struct(arrow_type) or kinds.is_map(arrow_type):
        return dict
    if kinds.is_decimal(arrow_type):
        return decimal.Decimal
    if kinds.is_null(arrow_type) or kinds.is_interval(arrow_type):
        return Any
    try:
        family = dtype_family(registry.from_native(arrow_type, TypeTarget.PYARROW))
    except UnknownDtypeError:
        return Any
    return SCHEMA_TYPES.get(family, Any)


class EgressPydata:
    """Python collections and models from a result held as Arrow or Polars (see ``PythonColumns.of``)."""

    # ======================
    # Collections
    # ======================

    @classmethod
    def _to_dictionary_of_lists(cls, source: Any, /) -> Dict[Any, List[Any]]:
        columns = PythonColumns.of(source)
        return dict(zip(columns.names, columns.values))

    @classmethod
    def _to_list_of_dictionaries(cls, source: Any, /) -> List[Dict[Any, Any]]:
        return PythonColumns.of(source).dicts()

    @classmethod
    def _to_list_of_tuples(cls, source: Any, /) -> List[Tuple]:
        return PythonColumns.of(source).rows()

    @classmethod
    def _record_class(cls, columns: PythonColumns, *, typed: bool = False):
        sanitized, _ = _sanitize_namedtuple_fields(list(columns.names))
        record = namedtuple("Row", sanitized)
        if typed:
            record.__annotations__ = {
                name: _annotation(arrow_type) for name, arrow_type in zip(sanitized, columns.types)
            }
        return record

    @classmethod
    def _to_list_of_named_tuples(cls, source: Any, /) -> Sequence[Tuple]:
        columns = PythonColumns.of(source)
        record = cls._record_class(columns)
        return [record(*row) for row in columns.rows()]

    @classmethod
    def _to_list_of_typed_named_tuples(cls, source: Any, /) -> Sequence[Tuple]:
        columns = PythonColumns.of(source)
        record = cls._record_class(columns, typed=True)
        return [record(*row) for row in columns.rows()]

    # ======================
    # Indexed collections: rows grouped by the key column(s), key columns included
    # ======================

    @classmethod
    def _grouped(cls, columns: PythonColumns, index_fields: "str | List[str] | None", make_row) -> Dict[Any, List]:
        names = list(columns.names)
        keys = [names[0]] if index_fields is None else [index_fields] if isinstance(index_fields, str) else list(index_fields)
        positions = [names.index(key) for key in keys]
        groups: Dict[Any, List] = {}
        for row in columns.rows():
            key = row[positions[0]] if len(positions) == 1 else tuple(row[position] for position in positions)
            groups.setdefault(key, []).append(make_row(row))
        return groups

    @classmethod
    def _to_index_of_dictionaries(cls, source: Any, /, index_fields: "str | List[str]") -> Dict[str, List]:
        columns = PythonColumns.of(source)
        return cls._grouped(columns, index_fields, lambda row: dict(zip(columns.names, row)))

    @classmethod
    def _to_index_of_tuples(cls, source: Any, /, index_fields: "str | List[str]") -> Dict[str, List]:
        return cls._grouped(PythonColumns.of(source), index_fields, lambda row: row)

    @classmethod
    def _to_index_of_named_tuples(cls, source: Any, /, index_fields: "str | List[str]") -> Dict[str, List]:
        columns = PythonColumns.of(source)
        record = cls._record_class(columns)
        return cls._grouped(columns, index_fields, lambda row: record(*row))

    @classmethod
    def _to_index_of_typed_named_tuples(
        cls, source: Any, /, index_fields: "str | List[str]",
    ) -> Dict[str, List]:
        columns = PythonColumns.of(source)
        record = cls._record_class(columns, typed=True)
        return cls._grouped(columns, index_fields, lambda row: record(*row))

    # ======================
    # Models: schema-aware conversion, then the shared reconstruction
    # ======================

    @classmethod
    def _to_list_of_dataclasses(
        cls,
        source: Any,
        /,
        dataclass_type: Type,
        spec: Optional["TableSchema"] = None,
        auto_derive_schema: bool = True,
        apply_defaults: bool = False,
    ) -> List[Any]:
        """Dataclass instances with schema-aware transformations.

        ``spec`` (or, with ``auto_derive_schema``, the dataclass's own declarations) is applied by the
        shared ``Relation.conform`` first; custom converters run on the extracted values.
        A required field (no default, no default factory) without a column raises
        ``MissingModelFieldsError``; a defaulted field without a column keeps its default.
        ``apply_defaults`` additionally replaces a null value by the field's default.
        """
        from mountainash.pydata.mappers.dataclass_mapping import _apply_field_defaults
        from mountainash.typespec.extraction import extract_schema_from_dataclass

        if spec is None and auto_derive_schema:
            spec = extract_schema_from_dataclass(dataclass_type, use_cache=True)
        init_fields = [f for f in dataclasses.fields(dataclass_type) if f.init]
        required = [
            f.name for f in init_fields
            if f.default is dataclasses.MISSING and f.default_factory is dataclasses.MISSING
        ]
        names, rows = cls._conformed_named_tuples(source, spec, dataclass_type, required)
        present = [f.name for f in init_fields if f.name in names]
        instances = []
        for row in rows:
            values = {name: getattr(row, name) for name in present}
            if apply_defaults:
                values = _apply_field_defaults(dataclass_type, values)
            instances.append(dataclass_type(**values))
        return instances

    @classmethod
    def _to_list_of_pydantic(
        cls,
        source: Any,
        /,
        model_class: Type,
        spec: Optional["TableSchema"] = None,
        auto_derive_schema: bool = True,
    ) -> List[Any]:
        """Pydantic model instances with schema-aware transformations (see ``_to_list_of_dataclasses``)."""
        from mountainash.pydata.mappers.pydantic_mapping import map_list_of_namedtuples_to_pydantic
        from mountainash.typespec.extraction import extract_schema_from_pydantic

        if spec is None and auto_derive_schema:
            spec = extract_schema_from_pydantic(model_class, use_cache=True)
        required = [
            name for name, model_field in getattr(model_class, "model_fields", {}).items()
            if model_field.is_required()
        ]
        _, rows = cls._conformed_named_tuples(source, spec, model_class, required)
        return map_list_of_namedtuples_to_pydantic(rows, model_class, mapping=None)

    @classmethod
    def _conformed_named_tuples(
        cls, source: Any, spec: Optional["TableSchema"], model: Type, required: Sequence[str],
    ) -> Tuple[List[str], Sequence[Tuple]]:
        """The conformed result's (named-tuple field names, rows) for rebuilding ``model``.

        Raises ``MissingModelFieldsError`` before any row is built when a ``required`` model
        field has no column, so the outcome does not depend on the row count.
        """
        from mountainash.core.errors import MissingModelFieldsError

        from .egress_helpers import apply_custom_converters_to_python_data, apply_native_conversions_for_egress

        custom: Dict[str, Any] = {}
        if spec is not None:
            source, custom = apply_native_conversions_for_egress(source, spec)
        columns = PythonColumns.of(source)
        names, _ = _sanitize_namedtuple_fields(list(columns.names))
        missing = [name for name in required if name not in names]
        if missing:
            raise MissingModelFieldsError(
                f"{model.__qualname__} requires field(s) {', '.join(repr(name) for name in missing)} "
                f"but the result has no such column (columns: {list(columns.names)}); "
                "give the field a default or select/rename the column",
                model=model, missing_fields=missing, columns=list(columns.names),
            )
        rows = apply_custom_converters_to_python_data(
            cls._to_list_of_named_tuples(columns), custom, data_format="namedtuple",
        )
        return names, rows
