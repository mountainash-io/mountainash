"""
Helper functions for custom type conversion in ingress modules.

Implements the hybrid strategy for optimal performance:
- Custom converters: Apply at EDGES (Python layer, before DataFrame)
- Native conversions: Apply in CENTER (DataFrame layer, vectorized)

Declarations are unnamed: the conversion tiers are ``{target_name:
FieldDefinition}`` mappings, and a target reads its source column from
``definition.rename_from`` when set, otherwise from its own name. Every target
reads the unchanged input, so swaps and fan-out share one source safely.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Dict, List, Mapping, Optional, Sequence, Tuple
import logging



if TYPE_CHECKING:
    from mountainash.core.types import PolarsFrame
    from mountainash.typespec.spec import TableSchema, FieldDefinition

logger = logging.getLogger(__name__)


def source_column_name(target_name: str, definition: "FieldDefinition") -> str:
    """Source column a declared target reads: ``rename_from`` if set, else the target name."""
    return definition.rename_from if definition.rename_from is not None else target_name


def separate_conversions(
    schema: "TableSchema",
) -> Tuple[Dict[str, "FieldDefinition"], Dict[str, "FieldDefinition"], Dict[str, "FieldDefinition"]]:
    """
    Separate a TableSchema into three conversion tiers.

    Returns:
        (python_only, narwhals, native) — three dicts keyed by TARGET field name:

        - python_only: Fields with a custom_cast that has no Narwhals implementation
          (row-by-row Python conversion required)
        - narwhals: Fields with a custom_cast that has a vectorized Narwhals implementation
        - native: All other fields (no custom cast — handled by Relation.conform())

        The source column of each entry is ``source_column_name(target, definition)``.

    Example:
        >>> schema = TableSchema(fields={
        ...     # custom_cast takes routing precedence over type (here ANY):
        ...     "amount": FieldDefinition(type=UniversalType.ANY, custom_cast="safe_float"),  # → narwhals
        ...     "id": FieldDefinition(type=UniversalType.INTEGER),    # → native
        ... })
        >>> python_only, narwhals, native = separate_conversions(schema)
    """
    from mountainash.typespec.custom_types import CustomTypeRegistry

    python_only: Dict[str, "FieldDefinition"] = {}
    narwhals: Dict[str, "FieldDefinition"] = {}
    native: Dict[str, "FieldDefinition"] = {}

    for name, definition in dict(schema.fields).items():
        cast_type = definition.custom_cast

        if cast_type is None:
            # No custom cast — route to native (Relation.conform() handles type + rename)
            native[name] = definition
            continue

        if CustomTypeRegistry.has_converter(cast_type):
            if CustomTypeRegistry.is_vectorized(cast_type):
                narwhals[name] = definition
            else:
                python_only[name] = definition
        else:
            # Unknown custom_cast — treat as native and let Relation.conform() handle it
            native[name] = definition

    return python_only, narwhals, native


def _apply_narwhals_custom_converters(
    df: "PolarsFrame",
    narwhals_custom: Dict[str, "FieldDefinition"],
    names: Optional[Mapping[str, str]] = None,
) -> "PolarsFrame":
    """
    Apply Narwhals-vectorized custom converters to DataFrame.

    Follows the filter_expressions pattern:
    1. Convert to Narwhals if not already
    2. Apply Narwhals expressions (vectorized!)
    3. Convert back to native format

    Every target expression is built against the unchanged input frame and all
    are applied in one ``with_columns``, so swapped or fanned-out sources are
    read before any target replaces them.

    Args:
        df: DataFrame to transform
        narwhals_custom: Dict of FieldDefinition keyed by target name
                        containing custom_cast.

    Returns:
        DataFrame with Narwhals custom conversions applied
    """
    from mountainash.core.lazy_imports import import_narwhals
    from mountainash.typespec.custom_types import CustomTypeRegistry

    nw = import_narwhals()
    if nw is None:
        raise ImportError("narwhals is required for vectorized custom type conversion")

    from mountainash.core.types import is_narwhals_dataframe, is_narwhals_lazyframe
    was_native = not (is_narwhals_dataframe(df) or is_narwhals_lazyframe(df))
    nw_df = nw.from_native(df) if was_native else df

    exprs = []
    for target_name, definition in narwhals_custom.items():
        cast_type = definition.custom_cast
        source_name = source_column_name(target_name, definition)

        narwhals_converter = CustomTypeRegistry.get_narwhals_converter(cast_type)
        if narwhals_converter is None:
            logger.warning(
                f"Column '{source_name}' marked as Narwhals custom type '{cast_type}' "
                "but no Narwhals converter found - skipping"
            )
            continue

        expr_builder = narwhals_converter(source_name)
        exprs.append(expr_builder(nw_df).alias((names or {}).get(target_name, target_name)))

        logger.debug(
            f"Applied Narwhals custom converter '{cast_type}' to column '{source_name}' "
            f"→ '{target_name}' (vectorized)"
        )

    if exprs:
        nw_df = nw_df.with_columns(*exprs)

    result = nw_df.to_native() if was_native else nw_df
    return result


# ---------------------------------------------------------------- source declarations
def _construction_types() -> tuple:
    """Declared kinds that constrain construction, and the model kinds that only fall back."""
    from mountainash.typespec.universal_types import UniversalType as U

    strict = frozenset({U.STRING, U.INTEGER, U.NUMBER, U.BOOLEAN, U.DATE, U.DATETIME, U.TIME})
    soft_model = frozenset({U.DATETIME, U.TIME})  # an annotation cannot say aware or naive
    return strict, soft_model


def _declarations(
    source_table_schema: Optional["TableSchema"],
    model_table_schema: Optional["TableSchema"],
) -> Tuple[Dict[str, "FieldDefinition"], Dict[str, "FieldDefinition"]]:
    """Source-keyed declarations that constrain construction: ``(strict, soft)``.

    Precedence per column: explicit ``source_table_schema``, then supported model annotations,
    then value inference. A source declaration constrains when its kind is a construction kind
    or it carries an exact ``dtype``/``backend_type`` (unrefined ANY supplies no override). Model
    annotations of kinds whose shared Arrow mapping is not their own value type (DURATION, YEAR,
    YEARMONTH, GEOPOINT, GEOJSON, LIST, OBJECT) do not constrain; DATETIME and TIME annotations
    only type a column that has no value. A target schema never contributes.
    """
    construction, soft_model = _construction_types()
    strict: Dict[str, "FieldDefinition"] = {}
    soft: Dict[str, "FieldDefinition"] = {}
    if model_table_schema is not None:
        for name, definition in model_table_schema.fields.items():
            if definition.type in construction:
                target = soft if definition.type in soft_model else strict
                target[source_column_name(name, definition)] = definition
    if source_table_schema is not None:
        for name, definition in source_table_schema.fields.items():
            if definition.type in construction or definition.dtype is not None or definition.backend_type:
                key = source_column_name(name, definition)
                strict[key] = definition
                soft.pop(key, None)
    return strict, soft


def _microseconds(arrow_type: Any) -> Any:
    """Python values are microsecond; the shared mapping's ``ns`` would fail outside 1677-2262."""
    import pyarrow as pa

    if pa.types.is_timestamp(arrow_type) and arrow_type.unit == "ns":
        return pa.timestamp("us", tz=arrow_type.tz)
    if pa.types.is_time64(arrow_type) and arrow_type.unit == "ns":
        return pa.time64("us")
    return arrow_type


def _encode_arrow(fields: Mapping[str, "FieldDefinition"]) -> Dict[str, Any]:
    if not fields:
        return {}
    from mountainash.typespec.converters import to_arrow_schema
    from mountainash.typespec.spec import TableSchema

    encoded = to_arrow_schema(TableSchema(fields=dict(fields)))
    exact = {name for name, definition in fields.items() if definition.dtype is not None or definition.backend_type}
    return {
        field.name: field.type if field.name in exact else _microseconds(field.type) for field in encoded
    }


def _declared_arrow_types(
    source_table_schema: Optional["TableSchema"] = None,
    *,
    model_table_schema: Optional["TableSchema"] = None,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Arrow types per source column: ``(declared, fallback)``.

    ``declared`` constrains the column exactly; ``fallback`` types a column that holds no value.
    Both come from the shared TableSchema-to-Arrow encoding; no value or target is inspected.
    """
    strict, soft = _declarations(source_table_schema, model_table_schema)
    return _encode_arrow(strict), _encode_arrow(soft)


def _declared_polars_types(source_table_schema: Optional["TableSchema"] = None) -> Dict[str, Any]:
    """Polars dtypes per source column for native Series-dictionary assembly."""
    strict, _ = _declarations(source_table_schema, None)
    if not strict:
        return {}
    from mountainash.typespec.converters import to_polars_schema
    from mountainash.typespec.spec import TableSchema

    return to_polars_schema(TableSchema(fields=dict(strict)))


# ---------------------------------------------------------------- shared inline conformance
_RESERVED_PREFIX = "__ma_pydata_custom_"


def convert_columns(
    columns: Mapping[str, Sequence[Any]], python_only: Mapping[str, "FieldDefinition"],
) -> Dict[str, List[Any]]:
    """Run Python-only custom converters on the original column values, once per target.

    Every target reads its own source column from the unchanged input, so a swap or a
    fan-out shares one source. A converter that raises keeps the original value (logged).
    Targets whose source column is absent produce no output.
    """
    from mountainash.typespec.custom_types import CustomTypeRegistry

    outputs: Dict[str, List[Any]] = {}
    for target, definition in python_only.items():
        source = source_column_name(target, definition)
        if source not in columns:
            continue
        converted = []
        for value in columns[source]:
            try:
                converted.append(CustomTypeRegistry.convert(
                    value, definition.custom_cast, field_name=source, raise_on_error=False,
                ))
            except Exception as error:
                logger.warning(
                    f"Custom conversion failed for field '{source}' with type "
                    f"'{definition.custom_cast}': {error}. Using original value."
                )
                converted.append(value)
        outputs[target] = converted
    return outputs


def _staging_names(targets: Sequence[str], occupied: set) -> Dict[str, str]:
    """A collision-free staging column per custom target."""
    names: Dict[str, str] = {}
    for target in targets:
        name = f"{_RESERVED_PREFIX}{target}"
        while name in occupied:
            name += "_"
        occupied.add(name)
        names[target] = name
    return names


def conform_source(source: Any, schema: "TableSchema", *, to_arrow: Optional[bool] = None) -> Any:
    """Apply ``schema`` with the shared ``Relation.conform``.

    An Arrow table is imported through ``ma.from_arrow`` (Polars location, decimal256 refused);
    a Polars frame is read natively. The result is Arrow when the input was Arrow (override with
    ``to_arrow``), otherwise a Polars frame.
    """
    import pyarrow as pa

    import mountainash as ma

    arrow_in = isinstance(source, pa.Table)
    relation = ma.from_arrow(source) if arrow_in else ma.relation(source)
    conformed = relation.conform(schema)
    return conformed.to_pyarrow() if (arrow_in if to_arrow is None else to_arrow) else conformed.to_polars()


def _project(table_schema: "TableSchema", custom: Mapping[str, "FieldDefinition"],
             staging: Mapping[str, str]) -> "TableSchema":
    """Target schema in which each custom target reads its staged output.

    A custom target keeps only its rename (custom routing takes precedence over its type, as
    before); native targets are untouched so the shared conform owns casts, fills, row filters
    and residue for them.
    """
    from dataclasses import replace

    from mountainash.typespec.spec import FieldDefinition

    def projected(name: str, definition: "FieldDefinition") -> "FieldDefinition":
        if name not in custom:
            return definition
        if name in staging:
            return FieldDefinition(rename_from=staging[name])
        return FieldDefinition(rename_from=definition.rename_from)

    return replace(table_schema, fields={
        name: projected(name, definition) for name, definition in table_schema.fields.items()
    })


def _without(source: Any, names: Sequence[str]) -> Any:
    import pyarrow as pa

    present = [name for name in names if name in (source.column_names if isinstance(source, pa.Table) else source.columns)]
    if not present:
        return source
    return source.drop_columns(present) if isinstance(source, pa.Table) else source.drop(present)


def _ordered(source: Any, order: Sequence[str]) -> Any:
    """``source`` with ``order`` first (names it lacks are skipped), other columns after, in place."""
    import pyarrow as pa

    names = list(source.column_names if isinstance(source, pa.Table) else source.columns)
    known = set(order)
    final = [name for name in order if name in names] + [name for name in names if name not in known]
    return source if final == names else source.select(final)


def _staged_order(raw_names: Sequence[str], staging: Mapping[str, str], sources: Mapping[str, str],
                  consumed: set) -> List[str]:
    """Column order after staging: each target's staged output follows its source's position.

    A source that nothing else reads is replaced in place by its outputs. The caller's column
    order is kept, so ``fields_match="exact"`` still checks the order the caller gave.
    """
    order: List[str] = []
    for name in raw_names:
        if name not in consumed:
            order.append(name)
        order.extend(staging[target] for target in staging if sources[target] == name)
    return order


def _with_series(source: Any, series: Mapping[str, Any], names: Sequence[str]) -> Any:
    """``source`` as a Polars frame with the native Series placed among its columns in ``names`` order."""
    if not series:
        return source
    import pyarrow as pa
    import polars as pl

    from .arrow_construction import polars_frame

    frame = polars_frame(source) if isinstance(source, pa.Table) else source
    placed = [name for name in names if name in series or name in frame.columns]
    columns = [series[name].alias(name) if name in series else frame.get_column(name) for name in placed]
    return pl.DataFrame(columns + [frame.get_column(name) for name in frame.columns if name not in placed])


def ingest_columns(
    columns: Mapping[str, Sequence[Any]],
    num_rows: int,
    table_schema: Optional["TableSchema"] = None,
    *,
    declared: Optional[Mapping[str, Any]] = None,
    fallback: Optional[Mapping[str, Any]] = None,
    inline_conform: bool = True,
    native: Optional[Mapping[str, Any]] = None,
    order: Optional[Sequence[str]] = None,
) -> Any:
    """Construct columns of Python values and apply target conformance.

    ``native`` holds Polars Series that stay native beside the Python columns (``order`` is the
    caller's full column order); the result is then a Polars frame. A Python-only converter may
    read a native Series column, from its values.

    Returns an Arrow table (a Polars frame when a column holds Arrow-unrepresentable objects).
    Without a target schema, or with ``inline_conform=False``, this is plain construction: source
    typing only. Python-only converters run on the raw values first and their sources are not
    constructed when no other target reads them, so a column no declaration can type
    (``[1, "002"]``) is still convertible. Everything else, including row filters, is the shared
    ``Relation.conform``.
    """
    import pyarrow as pa

    from .arrow_construction import build_table, polars_frame

    declared, fallback = dict(declared or {}), dict(fallback or {})
    series = dict(native or {})
    names = list(order) if order else list(columns)
    if table_schema is None or not inline_conform:
        return _with_series(build_table(columns, num_rows, declared, fallback), series, names)
    python_only, narwhals_custom, native_tier = separate_conversions(table_schema)
    if not python_only and not narwhals_custom:
        return conform_source(_with_series(build_table(columns, num_rows, declared, fallback), series, names), table_schema)

    custom = python_only | narwhals_custom
    read_by_native = {source_column_name(name, definition) for name, definition in native_tier.items()}
    read_by_vectorized = {source_column_name(name, definition) for name, definition in narwhals_custom.items()}
    wanted = {source_column_name(name, definition) for name, definition in python_only.items()} & series.keys()
    outputs = convert_columns(
        {**columns, **{name: series[name].to_list() for name in wanted}}, python_only,
    )
    unread = {source_column_name(name, python_only[name]) for name in outputs} - read_by_native - read_by_vectorized
    occupied = set(names) | set(table_schema.fields) | {
        source_column_name(name, definition) for name, definition in table_schema.fields.items()
    }
    staging = _staging_names([*outputs, *narwhals_custom], occupied)
    sources = {target: source_column_name(target, custom[target]) for target in staging}
    consumed = set(sources.values()) - read_by_native
    staged = {name: values for name, values in columns.items() if name not in unread}
    staged.update({staging[target]: values for target, values in outputs.items()})
    source = build_table(
        staged, num_rows,
        {name: kind for name, kind in declared.items() if name in staged},
        {name: kind for name, kind in fallback.items() if name in staged},
    )
    arrow_origin = isinstance(source, pa.Table) and not series
    source = _with_series(source, series, names)
    if narwhals_custom:
        # Vectorized converters run on Polars, as before: their casts are strict and differ on Arrow.
        frame = polars_frame(source) if arrow_origin else source
        source = _apply_narwhals_custom_converters(frame, narwhals_custom, names=staging)
    source = _ordered(_without(source, sorted(consumed)), _staged_order(names, staging, sources, consumed))
    return conform_source(source, _project(table_schema, custom, staging), to_arrow=arrow_origin)


def ingest_frame(frame: Any, table_schema: Optional["TableSchema"] = None, *, inline_conform: bool = True) -> Any:
    """Apply target conformance to a native Polars frame (Series dictionaries, unknown carriers).

    The frame is already constructed natively; Python-only converters read the constructed values
    of their source columns, then everything follows the same shared conform as ``ingest_columns``.
    """
    import pyarrow as pa

    from .arrow_construction import build_table, polars_frame

    if table_schema is None or not inline_conform:
        return frame
    python_only, narwhals_custom, native = separate_conversions(table_schema)
    custom = python_only | narwhals_custom
    if not custom:
        return conform_source(frame, table_schema)

    read_by_native = {source_column_name(name, definition) for name, definition in native.items()}
    present = {
        name: definition for name, definition in python_only.items()
        if frame.height and source_column_name(name, definition) in frame.columns
    }
    occupied = set(frame.columns) | set(table_schema.fields) | {
        source_column_name(name, definition) for name, definition in table_schema.fields.items()
    }
    staging = _staging_names([*present, *narwhals_custom], occupied)
    staged = frame
    if present:
        source_names = dict.fromkeys(source_column_name(name, definition) for name, definition in present.items())
        outputs = convert_columns({name: frame.get_column(name).to_list() for name in source_names}, present)
        built = build_table({staging[target]: values for target, values in outputs.items()}, frame.height)
        staged = frame.hstack(polars_frame(built) if isinstance(built, pa.Table) else built)
    if narwhals_custom:
        staged = _apply_narwhals_custom_converters(staged, narwhals_custom, names=staging)
    sources = {target: source_column_name(target, custom[target]) for target in staging}
    consumed = set(sources.values()) - read_by_native
    staged = _ordered(_without(staged, sorted(consumed)), _staged_order(list(frame.columns), staging, sources, consumed))
    return conform_source(staged, _project(table_schema, custom, staging), to_arrow=False)


__all__ = [
    "source_column_name",
    "separate_conversions",
    "convert_columns",
    "conform_source",
    "ingest_columns",
    "ingest_frame",
]
