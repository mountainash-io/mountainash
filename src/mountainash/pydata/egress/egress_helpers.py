"""
Helper functions for hybrid conversion strategy in egress (DataFrame → Python data).

Implements the THREE-TIER HYBRID ARCHITECTURE for egress:
- TIER 1 (DataFrame layer): Apply NATIVE conversions (vectorized, FAST!)
- TIER 2 (Extraction): Efficient bulk extraction to Python data
- TIER 3 (Python layer): Apply CUSTOM converters after extraction

This is the reverse of ingress:
- Ingress: Python → (custom) → DataFrame → (native) → Final DataFrame
- Egress: DataFrame → (native) → Temp DataFrame → (extract) → Python → (custom) → Final Python

Performance: ~10x faster than applying custom conversions in DataFrame!
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Dict, List, Optional
import logging

if TYPE_CHECKING:
    from mountainash.core.types import SupportedDataFrames
    from mountainash.typespec.spec import TableSchema, FieldDefinition



from mountainash.typespec.spec import TableSchema, FieldDefinition
from mountainash.pydata.ingress.custom_type_helpers import separate_conversions

logger = logging.getLogger(__name__)


def _python_source_of(source: Any) -> Any:
    """An Arrow table or Polars frame as is; any other frame through its relation terminal."""
    import polars as pl
    import pyarrow as pa

    if isinstance(source, (pa.Table, pl.DataFrame)):
        return source
    import mountainash as ma

    return ma.relation(source)._python_source()


def apply_native_conversions_for_egress(
    source: 'SupportedDataFrames',
    spec: Optional['TableSchema'] = None
) -> tuple:
    """
    Apply NATIVE conversions with the shared ``Relation.conform`` before extraction (TIER 1).

    Custom converters are skipped here and run after extraction. The result is what the Python
    collection terminals read: an Arrow table, or a Polars frame when the result is Polars-native.

    Args:
        source: Input frame (any backend)
        spec: TableSchema configuration with field definitions

    Returns:
        Tuple of (python source, python_only_custom) where python_only_custom is a
        dict[str, FieldDefinition], keyed by target name, of fields that need
        Python-layer conversion (Python-only and Narwhals-vectorized converters both).
    """
    if spec is None:
        return _python_source_of(source), {}

    python_only, narwhals_custom, native = separate_conversions(spec)
    python_only_custom = {**python_only, **narwhals_custom}

    logger.info(
        f"Egress hybrid: {len(native)} native conversions through conform, "
        f"{len(python_only_custom)} custom conversions deferred to Python layer "
        f"(Python-only: {len(python_only)}, Narwhals: {len(narwhals_custom)})"
    )

    # Custom targets participate in the same original-source projection, without
    # applying native casts/fills before their Python converter sees the value.
    conform_fields = {
        name: (
            FieldDefinition(rename_from=definition.rename_from)
            if name in python_only_custom else definition
        )
        for name, definition in spec.fields.items()
    }
    if not conform_fields:
        return _python_source_of(source), python_only_custom

    # Egress conform casts/renames the native fields and keeps any unmapped
    # columns: the permissive "open" mode (the model default is the strict "exact").
    import mountainash as ma

    conform_spec = TableSchema(fields=conform_fields, fields_match="open")
    return ma.relation(source).conform(conform_spec)._python_source(), python_only_custom


def apply_custom_converters_to_python_data(
    data: List[Any],
    python_only_custom: Dict[str, 'FieldDefinition'],
    data_format: str = "dict"
) -> List[Any]:
    """
    Apply CUSTOM converters to extracted Python data (TIER 3).

    This applies custom type converters after data has been extracted from
    the DataFrame. Works with both dictionaries and named tuples.

    IMPORTANT: After native conversions (which includes renames), the extracted
    data uses TARGET column names, which is how ``python_only_custom`` is keyed.

    Args:
        data: List of dicts or named tuples extracted from DataFrame
        python_only_custom: Dict of FieldDefinition keyed by target name (already separated)
        data_format: Format of data - "dict" or "namedtuple"

    Returns:
        List with custom conversions applied

    Example:
        >>> # custom_cast takes routing precedence over type (here ANY):
        >>> definition = FieldDefinition(type=UniversalType.ANY, custom_cast="safe_float")
        >>> data = [{"amount": "42.5"}, {"amount": "99.9"}]
        >>> result = apply_custom_converters_to_python_data(data, {"amount": definition}, "dict")
        >>> result
        [{'amount': 42.5}, {'amount': 99.9}]
    """
    logger.debug("EGRESS TRACE: apply_custom_converters_to_python_data called")
    logger.debug(f"  python_only_custom: {python_only_custom}")
    logger.debug(f"  data_format: {data_format}")
    logger.debug(f"  data length: {len(data) if data else 0}")

    if not python_only_custom or not data:
        logger.debug(f"  Returning early: python_only_custom={python_only_custom}, data={data}")
        return data

    logger.info(f"Applying {len(python_only_custom)} custom converters to {len(data)} records")

    target_custom_convs = python_only_custom

    # Apply conversions based on data format
    if data_format == "dict":
        return _apply_custom_to_dicts(data, target_custom_convs)
    elif data_format == "namedtuple":
        return _apply_custom_to_namedtuples(data, target_custom_convs)
    else:
        logger.warning(f"Unknown data format '{data_format}', returning data unchanged")
        return data


def _apply_custom_to_dicts(
    data_dicts: List[Dict[str, Any]],
    custom_conversions: Dict[str, 'FieldDefinition']
) -> List[Dict[str, Any]]:
    """
    Apply custom converters to list of dictionaries.

    Args:
        data_dicts: List of dictionaries
        custom_conversions: Dict of FieldDefinition keyed by TARGET column name

    Returns:
        List of dictionaries with custom conversions applied
    """
    from mountainash.typespec.custom_types import CustomTypeRegistry

    converted_data = []

    for row_dict in data_dicts:
        converted_row = {}

        for field_name, value in row_dict.items():
            # Check if this field needs custom conversion
            if field_name in custom_conversions:
                field_spec = custom_conversions[field_name]
                cast_type = field_spec.custom_cast

                if cast_type is not None:
                    try:
                        value = CustomTypeRegistry.convert(
                            value,
                            cast_type,
                            field_name=field_name,
                            raise_on_error=False
                        )
                    except Exception as e:
                        logger.warning(
                            f"Custom conversion failed for field '{field_name}' "
                            f"with type '{cast_type}': {e}. Using original value."
                        )

            converted_row[field_name] = value

        converted_data.append(converted_row)

    return converted_data


def _apply_custom_to_namedtuples(
    named_tuples: List[Any],
    custom_conversions: Dict[str, 'FieldDefinition']
) -> List[Any]:
    """
    Apply custom converters to list of named tuples.

    Args:
        named_tuples: List of named tuples
        custom_conversions: Dict of FieldDefinition keyed by TARGET column name

    Returns:
        List of named tuples with custom conversions applied
    """
    from mountainash.typespec.custom_types import CustomTypeRegistry

    if not named_tuples:
        return named_tuples

    # Get field names from first named tuple
    first_tuple = named_tuples[0]
    if not hasattr(first_tuple, '_fields'):
        logger.warning("Data does not appear to be named tuples, returning unchanged")
        return named_tuples

    field_names = first_tuple._fields
    TupleClass = type(first_tuple)

    # Determine which fields need custom conversion
    fields_to_convert = {
        idx: (field_name, custom_conversions[field_name])
        for idx, field_name in enumerate(field_names)
        if field_name in custom_conversions and custom_conversions[field_name].custom_cast is not None
    }

    if not fields_to_convert:
        return named_tuples

    # Apply conversions
    converted_data = []

    for nt in named_tuples:
        # Convert to list for modification
        values = list(nt)

        # Apply custom converters to specific fields
        for idx, (field_name, field_spec) in fields_to_convert.items():
            cast_type = field_spec.custom_cast
            try:
                values[idx] = CustomTypeRegistry.convert(
                    values[idx],
                    cast_type,
                    field_name=field_name,
                    raise_on_error=False
                )
            except Exception as e:
                logger.warning(
                    f"Custom conversion failed for field '{field_name}' "
                    f"with type '{cast_type}': {e}. Using original value."
                )

        # Reconstruct named tuple
        converted_data.append(TupleClass(*values))

    return converted_data


__all__ = [
    "apply_native_conversions_for_egress",
    "apply_custom_converters_to_python_data",
]
