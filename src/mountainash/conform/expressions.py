"""Backend-neutral conformance contract evaluation and AST lowering."""
from __future__ import annotations

import dataclasses
import enum
import warnings
from dataclasses import dataclass, field as dataclass_field
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Callable, Mapping, Optional, Sequence, Union

from mountainash.conform.contract import ConformContract, resolve_contract
from mountainash.conform.errors import (
    ConformError,
    DecimalConversionRequiredError,
    ExactFieldsMismatchError,
    ExtraFieldsError,
    FractionalIntegerConversionError,
    IntegerOverflowConversionError,
    InvalidTextConversionError,
    IncompatibleSourceTypeError,
    MissingFieldsError,
    NoMatchingFieldsError,
    SchemaDriftError,
    UnresolvedSourceTypeError,
)
from mountainash.conform.structured_transport import (
    StructuredCarrier,
    StructuredFieldPlan,
    StructuredFieldPlanMap,
    StructuredRoot,
    emits_native_container,
    freeze_structured_field_plans,
    freeze_structured_value,
)
from mountainash.core.constants import DEFAULT_CONFORM_ROUNDING, ROUNDING_POLICY_ERROR
from mountainash.core.dtypes import INTEGER_BOUNDS, INTEGER_DTYPES
from mountainash.typespec.spec import declared_conversion_target
from mountainash.typespec._fingerprint import declaration_fingerprint, freeze_table_schema
from mountainash.typespec.source_shape import SourceShape

if TYPE_CHECKING:
    from mountainash.conform.drift import ConformDrift, KeyDrift
    from mountainash.core.dtypes import MountainashDtype
    from mountainash.typespec.spec import FieldDefinition, ForeignKey, TableSchema

_VALID_FIELDS_MATCH = frozenset({"open", "exact", "equal", "subset", "superset", "partial"})


class _DeclaredTypeSentinel(enum.Enum):
    PASSTHROUGH = "PASSTHROUGH"
    UNDETERMINED = "UNDETERMINED"


PASSTHROUGH = _DeclaredTypeSentinel.PASSTHROUGH
UNDETERMINED = _DeclaredTypeSentinel.UNDETERMINED
DeclaredType = Union["MountainashDtype", _DeclaredTypeSentinel]


@dataclass(frozen=True)
class EmittedField:
    field: "FieldDefinition"
    output_name: str
    source_name: str
    declared_type: DeclaredType
    renamed: bool
    type_action: str = "coerce"
    effective_type: Optional[Any] = None
    source_shape: SourceShape = SourceShape(None)


@dataclass(frozen=True)
class MaterializationResidueCheck:
    function_key: Any
    field_name: str
    marker: Any
    error: Callable[[], ConformError] | None = None


@dataclass(frozen=True)
class FieldBuildResult:
    output: Any
    discard_row_filter: Any | None = None
    residue_checks: tuple[MaterializationResidueCheck, ...] = ()


@dataclass(frozen=True)
class ConformOutputContract:
    fields_match: str
    emitted: list[EmittedField]
    renamed_sources: set[str]
    output_schema: dict[str, Any]
    drift: Optional["ConformDrift"] = None

    @property
    def keeps_unmapped(self) -> bool:
        return self.fields_match == "open"


@dataclass
class ConformResult:
    exprs: list[Any]
    fields_match: str
    renamed_sources: set[str] = dataclass_field(default_factory=set)
    drift: "ConformDrift | None" = None
    row_filters: list[Any] = dataclass_field(default_factory=list)
    residue_checks: list[MaterializationResidueCheck] = dataclass_field(default_factory=list)
    structured_field_plans: StructuredFieldPlanMap = dataclass_field(
        default_factory=lambda: MappingProxyType({})
    )
    output_schema: dict[str, Any] = dataclass_field(default_factory=dict)


def _is_null_shape(shape: SourceShape | None) -> bool:
    from mountainash.core.dtypes import registry

    if shape is None or shape.canonical_type is not None or shape.native_dtype is None:
        return False
    native = shape.native_dtype
    for name in ("Null", "null"):
        null = registry.parse_type_string(name, native.target)
        if null is not None and registry.types_equal(native.value, null, native.target):
            return True
    return False


def _structured_carrier(
    field: "FieldDefinition", source_shape: SourceShape | None
) -> StructuredCarrier | None:
    """Classify a declared structured field from schema evidence only."""
    from mountainash.core.dtypes import MountainashDtype
    from mountainash.typespec.universal_types import UniversalType

    if field.type not in {UniversalType.ARRAY, UniversalType.OBJECT}:
        return None
    canonical = source_shape.canonical_type if source_shape is not None else None
    native = (
        MountainashDtype.LIST
        if field.type is UniversalType.ARRAY
        else MountainashDtype.STRUCT
    )
    if canonical is native:
        return StructuredCarrier.NATIVE
    if _is_null_shape(source_shape) and (
        field.dtype is not None or field.backend_type or field.fields is not None or field.element is not None
    ):
        return StructuredCarrier.NATIVE
    if canonical in {MountainashDtype.STRING, MountainashDtype.JSON}:
        return StructuredCarrier.JSON_TEXT
    if canonical is None:
        return StructuredCarrier.OPAQUE
    return None


def _build_structured_field_plans(
    emitted: Sequence[EmittedField],
    *,
    schema_missing_values: Sequence[Any],
    data_type_action: str,
    apply_value_transforms: bool,
    declaration_fingerprint: str,
    node_identity: tuple | None,
) -> StructuredFieldPlanMap:
    """Freeze one transport plan for every declared ARRAY and OBJECT output field."""
    from mountainash.typespec._categorical import categorical_values
    from mountainash.typespec.universal_types import UniversalType

    plans: dict[str, StructuredFieldPlan] = {}
    origin_node_id = str(node_identity[0]) if node_identity else "standalone"
    for item in emitted:
        if item.field.type not in {UniversalType.ARRAY, UniversalType.OBJECT}:
            continue
        values = (
            item.field.missing_values
            if item.field.missing_values is not None
            else schema_missing_values
        )
        missing_values = tuple(
            value for value in categorical_values(list(values)) if isinstance(value, str)
        )
        carrier = _structured_carrier(item.field, item.source_shape)
        if carrier is None:
            continue
        plans[item.output_name] = StructuredFieldPlan(
            field_name=item.output_name,
            root=(
                StructuredRoot.ARRAY
                if item.field.type is UniversalType.ARRAY
                else StructuredRoot.OBJECT
            ),
            carrier=carrier,
            configured_action=data_type_action,  # type: ignore[arg-type]
            apply_value_transforms=apply_value_transforms,
            missing_values=missing_values,
            null_fill=freeze_structured_value(item.field.null_fill),
            declaration_fingerprint=declaration_fingerprint,
            origin_node_id=origin_node_id,
            target_dtype=item.effective_type,
            declaration=item.field,
        )
    return freeze_structured_field_plans(plans)


def _source_root(source_name: str) -> str:
    return source_name.split(".", 1)[0] if "." in source_name else source_name


def _raise_drift(
    *,
    missing_columns: Optional[Sequence[str]] = None,
    extra_columns: Optional[Sequence[str]] = None,
    type_mismatches: Optional[Sequence[Any]] = None,
    key_changes: Optional[Sequence[Any]] = None,
    node_identity: Optional[tuple] = None,
) -> None:
    from mountainash.conform.drift import ColumnDrift, ConformDrift

    node_id, resource_name, spec_name = node_identity or (None, None, None)
    drift = ConformDrift(
        node_id=node_id,
        resource_name=resource_name,
        spec_name=spec_name,
        extra_columns=[ColumnDrift(name=n, action="freeze") for n in (extra_columns or ())],
        missing_columns=[ColumnDrift(name=n, action="freeze") for n in (missing_columns or ())],
        type_mismatches=list(type_mismatches or ()),
        key_changes=list(key_changes) if key_changes is not None else None,
    )
    if extra_columns:
        dimension = "extra_columns"
    elif missing_columns:
        dimension = "missing_columns"
    elif key_changes:
        dimension = "keys"
    else:
        dimension = "data_type"
    raise SchemaDriftError(f"{dimension} drift under freeze policy", drift=drift)


def _resolve_declared_type(fld: "FieldDefinition", source_name: str) -> DeclaredType:
    from mountainash.typespec.converters import resolve_field_canonical
    from mountainash.typespec.universal_types import UniversalType, to_canonical

    if fld.dtype is not None:
        return resolve_field_canonical(fld) or UNDETERMINED
    if fld.type == UniversalType.LIST:
        return to_canonical(UniversalType.LIST)  # type: ignore[return-value]
    if fld.categories is not None:
        return resolve_field_canonical(fld) or UNDETERMINED
    if fld.type in {UniversalType.DATE, UniversalType.DATETIME, UniversalType.TIME} and fld.format not in ("default", None, "any"):
        return to_canonical(fld.type) or UNDETERMINED
    if fld.type == UniversalType.GEOPOINT:
        return resolve_field_canonical(fld) or UNDETERMINED
    if fld.type == UniversalType.BOOLEAN:
        return to_canonical(UniversalType.BOOLEAN) or UNDETERMINED
    if fld.type and fld.type is not UniversalType.ANY:
        return resolve_field_canonical(fld) or PASSTHROUGH
    if fld.null_fill is not None or "." in source_name:
        return UNDETERMINED
    return PASSTHROUGH


def _declared_canonical(fld: "FieldDefinition") -> Optional["MountainashDtype"]:
    from mountainash.core.dtypes import MountainashDtype

    value = _resolve_declared_type(fld, fld.rename_from or "")
    return value if isinstance(value, MountainashDtype) else None


def _shape_for(
    actual_shapes: Mapping[str, SourceShape] | None,
    source_name: str,
) -> SourceShape | None:
    if actual_shapes is None:
        return None
    shape = actual_shapes.get(source_name)
    if shape is not None:
        return shape
    if "." not in source_name:
        return SourceShape(None)
    root, *parts = source_name.split(".")
    shape = actual_shapes.get(root)
    for part in parts:
        if shape is None or shape.canonical_type is None:
            return SourceShape(None)
        shape = dict(shape.struct_fields).get(part)
    return shape if shape is not None else SourceShape(None)


def _shape_detail(shape: SourceShape | None) -> str | None:
    if shape is None:
        return None
    if shape.native_dtype is not None:
        return str(shape.native_dtype.value)
    if shape.decimal is not None:
        return str(shape.decimal)
    if shape.detailed_dtype is not None:
        return str(shape.detailed_dtype)
    if shape.canonical_type is None:
        return None
    if shape.canonical_type.name == "LIST" and shape.item_shape is not None:
        return f"LIST[{_shape_detail(shape.item_shape) or 'unknown'}]"
    if shape.canonical_type.name == "STRUCT":
        return "STRUCT{" + ",".join(
            f"{name}:{_shape_detail(child) or 'unknown'}"
            for name, child in shape.struct_fields
        ) + "}"
    return str(shape.canonical_type)


def _shape_diff(
    expected: SourceShape | None,
    actual: SourceShape | None,
    *,
    numeric_children: bool = False,
) -> bool:
    if expected is None or actual is None:
        return False
    if expected.native_dtype is not None and actual.native_dtype is not None:
        from mountainash.core.dtypes import registry
        if expected.native_dtype.target is actual.native_dtype.target:
            return not registry.types_equal(
                expected.native_dtype.value, actual.native_dtype.value, expected.native_dtype.target,
            )
    if expected.decimal is not None:
        return expected.decimal != actual.decimal
    if expected.canonical_type is None:
        return False
    if actual.canonical_type is None:
        return True
    if numeric_children and expected.canonical_type.name.startswith(("I", "U", "FP")):
        return not actual.canonical_type.name.startswith(("I", "U", "FP"))
    if expected.canonical_type != actual.canonical_type:
        return True
    if expected.canonical_type.name == "LIST":
        if expected.item_shape is None:
            return False
        if actual.item_shape is None:
            return True
        return _shape_diff(
            expected.item_shape,
            actual.item_shape,
            numeric_children=numeric_children,
        )
    if expected.canonical_type.name == "STRUCT":
        if not expected.struct_fields:
            return False
        actual_fields = dict(actual.struct_fields)
        expected_names = tuple(name for name, _ in expected.struct_fields)
        actual_names = tuple(actual_fields)
        if numeric_children and set(expected_names) == {"lon", "lat"}:
            if set(actual_names) != {"lon", "lat"}:
                return True
        elif expected_names != actual_names:
            return True
        return any(
            _shape_diff(
                child,
                actual_fields.get(name),
                numeric_children=numeric_children,
            )
            for name, child in expected.struct_fields
        )
    return False


def _parameterized_target(value: Any) -> bool:
    from mountainash.core.dtypes import (
        ArrayDtype, DurationDtype, ListDtype, StructDtype, TimeDtype,
        TimestampDtype,
    )

    return isinstance(value, (
        TimestampDtype, TimeDtype, DurationDtype, ListDtype, ArrayDtype,
        StructDtype,
    ))


def _expected_shape(effective_type: Any) -> SourceShape:
    from mountainash.typespec.source_shape import shape_from_dtype

    return shape_from_dtype(effective_type)


def _logical_output_schema(
    emitted: Sequence[EmittedField],
    available_columns: Sequence[str],
    actual_dtypes: Mapping[str, Any],
    *,
    keeps_unmapped: bool,
    apply_value_transforms: bool,
) -> dict[str, Any]:
    """Project reconciled output types and order once for execution and inference."""
    from mountainash.core.dtypes import NativeDtype, SchemaTypeStatus, registry

    projected = {}
    by_source: dict[str, list[str]] = {}
    for item in emitted:
        source_type = actual_dtypes.get(item.source_name, SchemaTypeStatus.UNKNOWN)
        if not apply_value_transforms and item.type_action != "null_fill":
            output_type = source_type
        elif item.type_action == "evolve":
            output_type = actual_dtypes.get(item.source_name, item.effective_type)
        elif isinstance(item.effective_type, NativeDtype):
            output_type = registry.from_native(
                item.effective_type.value, target=item.effective_type.target,
            )
        elif item.field.backend_type and item.effective_type is None:
            output_type = SchemaTypeStatus.UNKNOWN
        elif item.effective_type is not None and not isinstance(item.effective_type, SchemaTypeStatus):
            output_type = item.effective_type
        elif item.declared_type is PASSTHROUGH:
            output_type = source_type
        elif item.declared_type is UNDETERMINED:
            output_type = SchemaTypeStatus.UNKNOWN
        else:
            output_type = item.declared_type
        projected[item.output_name] = output_type if output_type is not None else SchemaTypeStatus.UNKNOWN
        by_source.setdefault(item.source_name, []).append(item.output_name)
    if not keeps_unmapped:
        return projected
    ordered = {}
    for source in available_columns:
        for name in by_source.get(source, ()):
            ordered[name] = projected[name]
        if source not in by_source and source not in projected:
            ordered[source] = actual_dtypes.get(source, SchemaTypeStatus.UNKNOWN)
    for name, dtype in projected.items():
        if name not in ordered:
            ordered[name] = dtype
    return ordered


def resolve_conform_output(
    spec: "TableSchema",
    available_columns: Sequence[str] | None = None,
    *,
    actual_dtypes: Mapping[str, Any] | None = None,
    actual_shapes: Mapping[str, SourceShape] | None = None,
    contract: ConformContract | None = None,
    node_identity: tuple | None = None,
    raise_on_freeze: bool = True,
    key_fks: Sequence["ForeignKey"] | None = None,
    key_resource_name: str | None = None,
    schema_of: Callable[[str], Mapping[str, Any]] | None = None,
    apply_value_transforms: bool = True,
    type_target: Any = None,
) -> ConformOutputContract:
    """Resolve structure, source evidence, drift, and per-field action policy."""
    from mountainash.conform.drift import ColumnDrift, ConformDrift, KeyDrift, TypeDrift
    from mountainash.core.dtypes import CastSafety, DecimalDtype, MountainashDtype, classify_cast
    from mountainash.core.dtypes.canonical import SchemaTypeStatus, resolve_dtype_parameters
    from mountainash.typespec.universal_types import UniversalType
    from mountainash.core.dtypes import NativeDtype
    from mountainash.typespec.converters import compare_resolved_type, resolve_field_type, resolve_field_canonical
    from mountainash.core.dtypes import registry

    fields_match = spec.fields_match
    if fields_match not in _VALID_FIELDS_MATCH:
        raise ConformError(f"Invalid fields_match={fields_match!r}. Must be one of: {sorted(_VALID_FIELDS_MATCH)}")
    if fields_match != "open" and available_columns is None:
        raise ConformError(f"fieldsMatch={fields_match!r} requires available_columns to be provided")
    contract = contract or resolve_contract(fields_match)

    available_set: set[str] | None = set(available_columns) if available_columns is not None else None
    spec_sources = tuple(
        definition.rename_from if definition.rename_from is not None else name
        for name, definition in spec.fields.items()
    )
    missing: list[str] = []
    extra: list[str] = []
    if available_columns is not None:
        if fields_match == "exact":
            if any("." in source for source in spec_sources):
                raise ExactFieldsMismatchError(expected=spec_sources, actual=tuple(available_columns), reason="nested_source")
            if len(available_columns) != len(spec_sources):
                raise ExactFieldsMismatchError(expected=spec_sources, actual=tuple(available_columns), reason="count")
            if set(available_columns) != set(spec_sources):
                raise ExactFieldsMismatchError(expected=spec_sources, actual=tuple(available_columns), reason="name")
            if tuple(available_columns) != spec_sources:
                raise ExactFieldsMismatchError(expected=spec_sources, actual=tuple(available_columns), reason="order")
        roots = {_source_root(source) for source in spec_sources}
        if contract.mapping == "by_name":
            if contract.minimum_overlap and len(roots & available_set) < contract.minimum_overlap:
                raise NoMatchingFieldsError(spec_fields=sorted(spec_sources), available_columns=sorted(available_set))
            missing = sorted(roots - available_set)
            extra = sorted(available_set - roots)
            if contract.missing_columns == "freeze" and missing:
                if contract.from_preset:
                    raise MissingFieldsError(missing_fields=missing, fields_match=fields_match)
                if raise_on_freeze:
                    _raise_drift(missing_columns=missing, node_identity=node_identity)
            if contract.extra_columns == "freeze" and extra:
                if contract.from_preset:
                    raise ExtraFieldsError(extra_fields=extra, fields_match=fields_match)
                if raise_on_freeze:
                    _raise_drift(extra_columns=extra, node_identity=node_identity)

    emitted: list[EmittedField] = []
    renamed_sources: set[str] = set()
    for output_name, field in spec.fields.items():
        source_name = field.rename_from if field.rename_from is not None else output_name
        source_shape = _shape_for(actual_shapes, source_name)
        effective = (
            resolve_field_type(
                field, target=type_target, source=source_shape, path=(output_name,),
            )
            if type_target is not None
            else resolve_dtype_parameters(
                resolve_field_canonical(field),
                source_shape.detailed_dtype if source_shape is not None else SchemaTypeStatus.UNKNOWN,
            )
            if not field.backend_type
            else None
        )
        if available_set is not None and _source_root(source_name) not in available_set:
            if contract.missing_columns == "null_fill":
                declared = _declared_canonical(field)
                emitted.append(EmittedField(field, output_name, source_name, declared or UNDETERMINED, False, "null_fill", effective_type=effective, source_shape=SourceShape(None)))
            continue
        renamed = "." not in source_name and source_name != output_name
        if renamed:
            renamed_sources.add(source_name)
        emitted.append(EmittedField(field, output_name, source_name, _resolve_declared_type(field, source_name), renamed, effective_type=effective, source_shape=source_shape or SourceShape(None)))

    type_mismatches: list[TypeDrift] = []
    resolved: list[EmittedField] = []
    has_non_native_structured_representation = False
    for em in emitted:
        if em.type_action == "null_fill":
            resolved.append(em)
            continue
        actual_shape = _shape_for(actual_shapes, em.source_name)
        if (
            apply_value_transforms
            and actual_shapes is not None
            and "." in em.source_name
            and em.field.type in {UniversalType.ARRAY, UniversalType.OBJECT}
            and actual_shape is not None
            and actual_shape.canonical_type is None
        ):
            parent_shape = actual_shapes.get(_source_root(em.source_name))
            if (
                parent_shape is not None
                and parent_shape.canonical_type is MountainashDtype.STRUCT
            ):
                raise UnresolvedSourceTypeError(
                    field_name=em.output_name,
                    requirement="source shape for typed operation",
                )
        if (
            actual_shapes is not None
            and actual_shape is not None
            and actual_shape.canonical_type is not None
            and em.field.type in {UniversalType.ARRAY, UniversalType.OBJECT}
            and _structured_carrier(em.field, actual_shape) is None
        ):
            raise IncompatibleSourceTypeError(
                field_name=em.output_name,
                source_detail=_shape_detail(actual_shape) or "unknown",
                requirement=f"{em.field.type.value} source",
            )
        if (
            actual_shapes is not None
            and em.field.type in {UniversalType.ARRAY, UniversalType.OBJECT}
            and _structured_carrier(em.field, actual_shape) is not StructuredCarrier.NATIVE
        ):
            has_non_native_structured_representation = True
        if "." in em.source_name and actual_shape is None:
            resolved.append(em)
            continue
        declared = em.effective_type if isinstance(em.effective_type, MountainashDtype) else None
        actual_dtype = (actual_dtypes or {}).get(em.source_name)
        mismatch: TypeDrift | None = None
        if (
            em.field.type is UniversalType.LIST
            and actual_shape is not None
            and actual_shape.canonical_type is MountainashDtype.LIST
            and not isinstance(em.effective_type, NativeDtype)
        ):
            mismatch = TypeDrift(
                em.output_name, em.effective_type, actual_shape.canonical_type,
                "unsafe", None, "representation", _shape_detail(actual_shape),
                _shape_detail(_expected_shape(em.effective_type)), apply_value_transforms,
            )
        elif _parameterized_target(em.effective_type):
            actual_detail = (
                actual_shape.detailed_dtype if actual_shape is not None
                and actual_shape.detailed_dtype is not None
                else actual_shape.canonical_type if actual_shape is not None
                else actual_dtype
            )
            expected_shape = _expected_shape(em.effective_type)
            if compare_resolved_type(
                em.effective_type, actual_shape or _expected_shape(actual_detail),
            ) is False or (
                actual_shape is not None
                and (actual_shape.struct_fields or actual_shape.item_shape is not None)
                and _shape_diff(expected_shape, actual_shape)
            ):
                mismatch = TypeDrift(
                    em.output_name, em.effective_type, actual_detail,
                    "unsafe", None, "shape",
                    _shape_detail(actual_shape),
                    _shape_detail(expected_shape) or str(em.effective_type),
                    apply_value_transforms,
                )
        elif isinstance(em.effective_type, NativeDtype):
            actual_native = actual_shape.native_dtype if actual_shape is not None else None
            comparable = actual_native is not None and actual_native.target is em.effective_type.target
            if not comparable or not registry.types_equal(
                actual_native.value, em.effective_type.value, em.effective_type.target,
            ):
                mismatch = TypeDrift(
                    em.output_name, em.effective_type, actual_dtype,
                    "unsafe" if comparable else "unknown", None,
                    "representation" if comparable else "unknown",
                    str(actual_native.value) if actual_native is not None else None,
                    str(em.effective_type.value), apply_value_transforms,
                )
        elif isinstance(em.effective_type, DecimalDtype):
            # Equal precision/scale and lossless (SAFE) widenings are not drift. Every other
            # source type is a mismatch classified below; LOSSY is reported but coerces,
            # NARROWING and UNSAFE are resolved by the data_type policy.
            if actual_shapes is not None or actual_dtypes is not None:
                actual_decimal = (
                    actual_shape.decimal if actual_shape is not None
                    else actual_dtype if isinstance(actual_dtype, DecimalDtype)
                    else None
                )
                if actual_decimal != em.effective_type:
                    if actual_decimal is not None:
                        actual_report: Any = actual_decimal
                    elif actual_shape is not None and actual_shape.canonical_type is not None:
                        actual_report = actual_shape.canonical_type
                    elif actual_shape is None and actual_dtype is not None and not isinstance(actual_dtype, SchemaTypeStatus):
                        actual_report = actual_dtype
                    else:
                        actual_report = None
                    if actual_report is None:
                        decimal_safety = None
                    elif isinstance(actual_report, (MountainashDtype, DecimalDtype)):
                        decimal_safety = classify_cast(actual_report, em.effective_type)
                    else:
                        decimal_safety = CastSafety.UNSAFE
                    # A lossless widening needs no rounding and no policy action.
                    if decimal_safety is not CastSafety.SAFE:
                        mismatch = TypeDrift(
                            em.output_name,
                            em.effective_type,
                            actual_report,
                            "unknown" if decimal_safety is None else decimal_safety.value,
                            None,
                            "unknown" if actual_report is None else "representation",
                            None if actual_report is None else str(actual_report),
                            str(em.effective_type),
                            apply_value_transforms,
                        )
            declared = None  # skip the canonical comparisons below
        if declared is not None and actual_shapes is not None:
            expected_shape = _expected_shape(em.effective_type)
            requirement = _shape_detail(expected_shape) or str(declared)
            if actual_shape is None or actual_shape.canonical_type is None:
                mismatch = TypeDrift(
                    em.output_name,
                    declared,
                    None,
                    "unknown",
                    None,
                    "unknown",
                    requirement=requirement,
                    applied=apply_value_transforms,
                )
            elif actual_shape.canonical_type != declared:
                safety = classify_cast(actual_shape.canonical_type, declared)
                numeric = {
                    MountainashDtype.I8, MountainashDtype.I16, MountainashDtype.I32, MountainashDtype.I64,
                    MountainashDtype.U8, MountainashDtype.U16, MountainashDtype.U32, MountainashDtype.U64,
                    MountainashDtype.FP32, MountainashDtype.FP64,
                }
                if safety is not CastSafety.SAFE or actual_shape.canonical_type not in numeric or declared not in numeric:
                    reason = "cast_safety" if safety is not CastSafety.SAFE else "representation"
                    mismatch = TypeDrift(
                        em.output_name,
                        declared,
                        actual_shape.canonical_type,
                        safety.value,
                        None,
                        reason,
                        _shape_detail(actual_shape),
                        requirement,
                        apply_value_transforms,
                    )
            elif _shape_diff(
                expected_shape,
                actual_shape,
                numeric_children=em.field.type is UniversalType.GEOPOINT,
            ):
                mismatch = TypeDrift(
                    em.output_name,
                    declared,
                    actual_shape.canonical_type,
                    "unsafe",
                    None,
                    "shape",
                    _shape_detail(actual_shape),
                    requirement,
                    apply_value_transforms,
                )
        elif declared is not None and actual_dtypes is not None:
            requirement = _shape_detail(_expected_shape(em.effective_type)) or str(declared)
            if actual_dtype is None or isinstance(actual_dtype, SchemaTypeStatus):
                mismatch = TypeDrift(
                    em.output_name,
                    declared,
                    actual_dtype,
                    "unknown",
                    None,
                    "unknown",
                    None,
                    requirement,
                    apply_value_transforms,
                )
            elif (safety := classify_cast(actual_dtype, declared)) is not CastSafety.SAFE:
                mismatch = TypeDrift(
                    em.output_name,
                    declared,
                    actual_dtype,
                    safety.value,
                    None,
                    "cast_safety",
                    str(actual_dtype),
                    requirement,
                    apply_value_transforms,
                )
        if mismatch is None:
            resolved.append(em)
            continue
        reported_action = contract.data_type
        if mismatch.safety == "lossy":
            # LOSSY is reported and never enforced: the cast proceeds whatever
            # the contract's data_type says, so the report must not claim
            # evolve/discard/freeze enforcement.
            reported_action = "coerce"
        action = reported_action if apply_value_transforms else None
        applied = bool(
            apply_value_transforms
            and action in {"coerce", "discard_value", "discard_row"}
        )
        mismatch = dataclasses.replace(mismatch, action=reported_action, applied=applied)
        type_mismatches.append(mismatch)
        if (
            isinstance(_decoded(em.effective_type), DecimalDtype)
            and (em.field.rounding or spec.rounding or DEFAULT_CONFORM_ROUNDING) == ROUNDING_POLICY_ERROR
            and apply_value_transforms
            and action in {"coerce", "discard_value", "discard_row"}
            and (raise_on_freeze or mismatch.reason != "unknown")
        ):
            # Unknown inference evidence does not prove conversion is required.
            # Concrete mismatches and terminal resolution still require rounding.
            raise DecimalConversionRequiredError(
                em.output_name, _decoded(em.effective_type), mismatch.actual or "an unknown type"
            )
        if action == "evolve":
            em = dataclasses.replace(em, type_action="evolve", effective_type=mismatch.actual)
        elif action in {"discard_value", "discard_row"}:
            em = dataclasses.replace(em, type_action=action)
        resolved.append(em)
    emitted = resolved

    if (
        apply_value_transforms
        and contract.data_type == "freeze"
        and (
            has_non_native_structured_representation
            or any(item.reason != "unknown" and item.safety != "lossy" for item in type_mismatches)
        )
        and raise_on_freeze
    ):
        _raise_drift(type_mismatches=type_mismatches, node_identity=node_identity)

    key_changes: list["KeyDrift"] | None = None
    if key_fks is not None:
        key_changes = []
        emitted_by_name = {em.output_name: em for em in emitted}
        for fk in key_fks:
            target = fk.reference.resource or key_resource_name
            dropped = [name for name in fk.fields if name not in emitted_by_name]
            if dropped:
                key_changes.append(KeyDrift("fk_field_dropped", dropped, target, action=contract.keys))
                continue
            if target is None:
                key_changes.append(KeyDrift("dangling_reference", list(fk.fields), target, action=contract.keys))
                continue
            try:
                parent = schema_of(target) if schema_of else {}
            except KeyError:
                key_changes.append(KeyDrift("dangling_reference", list(fk.fields), target, action=contract.keys))
                continue
            if any(name not in parent for name in fk.reference.fields):
                key_changes.append(KeyDrift("dangling_reference", list(fk.fields), target, action=contract.keys))
                continue
            for local, remote in zip(fk.fields, fk.reference.fields):
                child = emitted_by_name.get(local)
                child_type = child.effective_type if child and child.effective_type is not None else (child.declared_type if child else None)
                parent_type = parent.get(remote)
                comparable = (
                    isinstance(child_type, MountainashDtype) and isinstance(parent_type, MountainashDtype)
                ) or (
                    isinstance(child_type, DecimalDtype) and isinstance(parent_type, DecimalDtype)
                )
                if comparable and classify_cast(child_type, parent_type) in (CastSafety.UNSAFE, CastSafety.NARROWING):
                    key_changes.append(KeyDrift("fk_type_mismatch", [local], target, declared=parent_type, actual=child_type, action=contract.keys))
        if contract.keys == "freeze" and key_changes and raise_on_freeze:
            _raise_drift(key_changes=key_changes, node_identity=node_identity)

    drift = None
    if available_set is not None or actual_dtypes is not None or actual_shapes is not None or key_changes is not None:
        node_id, resource_name, spec_name = node_identity or (None, None, None)
        drift = ConformDrift(
            node_id=node_id,
            resource_name=resource_name,
            spec_name=spec_name,
            extra_columns=[ColumnDrift(name=n, action=contract.extra_columns) for n in extra],
            missing_columns=[ColumnDrift(name=n, action=contract.missing_columns) for n in missing],
            type_mismatches=type_mismatches,
            key_changes=key_changes,
        )
    output_schema = _logical_output_schema(
        emitted, available_columns or (), actual_dtypes or {},
        keeps_unmapped=contract.extra_columns != "discard" and contract.mapping == "by_name",
        apply_value_transforms=apply_value_transforms,
    )
    return ConformOutputContract(fields_match, emitted, renamed_sources, output_schema, drift)


def _build_field_expr(
    definition: "FieldDefinition",
    *,
    output_name: str,
    source_expr: Any,
    path: tuple[str | None, ...],
    source_shape: SourceShape | None,
    effective_type: Any,
    type_action: str,
    schema_missing_values: Sequence[Any],
    data_type_action: str | None = None,
    nested_float_check: bool = True,
    default_rounding: str = DEFAULT_CONFORM_ROUNDING,
) -> FieldBuildResult:
    """Convert source and fill independently, selecting by original missingness."""
    import mountainash as ma
    from mountainash.core.dtypes import DecimalDtype, MountainashDtype, TypeTarget, registry
    from mountainash.typespec._categorical import categorical_values
    from mountainash.typespec.source_shape import shape_from_dtype
    from mountainash.typespec.universal_types import UniversalType

    if isinstance(effective_type, DecimalDtype) and (
        source_shape is None
        or source_shape.decimal == effective_type
        or type_action == "evolve"
    ):
        # Matching decimals and metadata-free ingress retain their existing
        # passthrough, including nulls; no conversion or fill is requested here.
        return FieldBuildResult(source_expr.name.alias(output_name))

    result = _lower_field_value(
        definition, output_name=output_name, source_expr=source_expr, path=path,
        source_shape=source_shape, effective_type=effective_type,
        type_action=type_action, schema_missing_values=schema_missing_values,
        data_type_action=data_type_action,
        nested_float_check=nested_float_check,
        default_rounding=default_rounding,
    )
    if (
        definition.null_fill is None or type_action == "null_fill"
        or _structured_carrier(definition, source_shape) in {
            StructuredCarrier.JSON_TEXT, StructuredCarrier.OPAQUE,
        }
    ):
        return result
    missing = source_expr.is_null()
    if source_shape is None or (
        source_shape.decimal is None
        and source_shape.canonical_type in {None, MountainashDtype.STRING}
    ):
        sentinels = (
            definition.missing_values if definition.missing_values is not None
            else schema_missing_values
        )
        values = categorical_values(list(sentinels))
        if values:
            missing = missing | source_expr.is_in(*values)
    fill = definition.null_fill
    if (
        isinstance(fill, str)
        and definition.type in {UniversalType.ARRAY, UniversalType.OBJECT}
        and emits_native_container(effective_type)
    ):
        # A string fill for a native structured column is JSON text. Decode
        # it once here; an invalid fill fills nothing.
        from mountainash.conform.structured_transport import (
            INVALID_STRUCTURED_VALUE,
            decode_structured_value,
        )

        fill = decode_structured_value(
            fill,
            expected_root=(
                StructuredRoot.ARRAY if definition.type is UniversalType.ARRAY
                else StructuredRoot.OBJECT
            ),
        )
        if fill is INVALID_STRUCTURED_VALUE or fill is None:
            return result
    # Guard before conversion so an invalid unused fill never reaches a cast.
    fill_expr = ma.when(missing).then(ma.lit(fill)).otherwise(ma.lit(None))
    fill_shape = source_shape if (
        _is_null_shape(source_shape)
        and definition.type in {UniversalType.ARRAY, UniversalType.OBJECT}
    ) else shape_from_dtype(
        registry.from_native(type(fill), target=TypeTarget.PYTHON),
    )
    fill_action = data_type_action or type_action
    if fill_action not in {"discard_value", "discard_row"}:
        fill_action = "coerce"
    fill_result = _lower_field_value(
        definition, output_name=output_name, source_expr=fill_expr, path=path,
        source_shape=fill_shape, effective_type=effective_type,
        type_action=fill_action, schema_missing_values=(),
        data_type_action=data_type_action,
        nested_float_check=nested_float_check,
        default_rounding=default_rounding,
    )
    output = ma.when(missing).then(fill_result.output).otherwise(result.output)
    return FieldBuildResult(
        output.name.alias(output_name),
        result.discard_row_filter,
        result.residue_checks + fill_result.residue_checks,
    )


def _integer_target(target: Any) -> "MountainashDtype | None":
    """The canonical integer dtype of a conversion target (decoding a native one), else None."""
    from mountainash.core.dtypes import NativeDtype, registry

    if isinstance(target, NativeDtype):
        target = registry.from_native(target.value, target=target.target)
    return target if target in INTEGER_DTYPES else None


def _decoded(target: Any) -> Any:
    from mountainash.core.dtypes import NativeDtype, registry

    return registry.from_native(target.value, target=target.target) if isinstance(target, NativeDtype) else target


def _lossy_reaches(target: Any, shape: SourceShape | None, *, integers: bool = True) -> bool:
    """Whether a conversion that can lose fractional digits sits in a (possibly nested) dtype target.

    A float source under an integer member, or a float/other-scale decimal source under a decimal member.
    """
    from mountainash.core.dtypes import ArrayDtype, DecimalDtype, ListDtype, MountainashDtype, StructDtype

    if shape is None:
        return False
    target = _decoded(target)
    if _integer_target(target) is not None:
        return integers and shape.canonical_type in {MountainashDtype.FP32, MountainashDtype.FP64}
    if isinstance(target, DecimalDtype):
        return shape.decimal != target and (
            shape.decimal is not None or shape.canonical_type in {MountainashDtype.FP32, MountainashDtype.FP64}
        )
    if isinstance(target, (ListDtype, ArrayDtype)):
        leaf = shape.item_shape
        if isinstance(target, ArrayDtype) and isinstance(target.dimensions, tuple):
            for _ in target.dimensions[1:]:
                leaf = leaf.item_shape if leaf is not None else None
        return _lossy_reaches(target.element, leaf, integers=integers)
    if isinstance(target, StructDtype) and isinstance(target.fields, tuple):
        members = dict(shape.struct_fields)
        return any(_lossy_reaches(member, members.get(name), integers=integers) for name, member in target.fields)
    return False


def _derived_integer_children(
    fld: "FieldDefinition", target: Any, shape: SourceShape, *, integers: bool,
) -> tuple[Any, Any, bool]:
    """``(element, fields, derived)``: the child declarations, completed from a dtype-only target.

    ``FieldDefinition(dtype=ListDtype(I64))`` declares integer elements without a child field; the
    float members are still a scale-0 rescale, so they take the same child conversion (and check).
    A container member is derived as a dtype-only child, which derives its own children when lowered.
    """
    from mountainash.core.dtypes import ArrayDtype, ListDtype, StructDtype
    from mountainash.typespec.spec import FieldDefinition
    from mountainash.typespec.universal_types import UniversalType

    target = _decoded(target)
    if fld.type is UniversalType.ARRAY and fld.element is None and isinstance(target, (ListDtype, ArrayDtype)):
        if _lossy_reaches(target, shape, integers=integers):
            return FieldDefinition(dtype=target.element), fld.fields, True
    if fld.type is UniversalType.OBJECT and fld.fields is None and isinstance(target, StructDtype) and isinstance(target.fields, tuple):
        members = dict(shape.struct_fields)
        derived = {
            name: FieldDefinition(dtype=member)
            for name, member in target.fields
            if _lossy_reaches(member, members.get(name), integers=integers)
        }
        if derived:
            return fld.element, derived, True
    return fld.element, fld.fields, False


def _lower_float_to_integer(
    expr: Any,
    fld: "FieldDefinition",
    *,
    output_name: str,
    effective_type: Any,
    integer_type: "MountainashDtype",
    rounding: str,
    type_action: str,
    failure: Any,
    residue: list[MaterializationResidueCheck],
) -> Any:
    """Float to integer is a scale-0 rescale: declared rounding, else a fractional value fails.

    The fractional test ``(x - x == 0) & (x != x.round(0))`` is route-neutral and
    excludes NaN/inf (which keep the engine cast behaviour) and nulls. ``effective_type`` is the
    cast target (possibly native); ``integer_type`` its canonical integer dtype (for bounds).
    """
    import mountainash as ma

    error_policy = rounding == ROUNDING_POLICY_ERROR
    base = expr if error_policy else expr.round(0, mode=rounding)
    fractional = None
    if error_policy:
        fractional = ma.when(((expr - expr) == 0) & (expr != expr.round(0))).then(ma.lit(True)).otherwise(ma.lit(False))
    from mountainash.conform.integer_checks import integer_range_violation

    out_of_range = integer_range_violation(base, integer_type)
    if type_action in {"discard_value", "discard_row"}:
        # Narwhals has no null-on-failure cast: null every failing value first,
        # so the strict cast below cannot fail.
        # Not ``~out_of_range``: NaN is neither above nor below the bounds, so it must fail ``valid`` here.
        lo, hi = INTEGER_BOUNDS[integer_type]
        valid = base.ge(ma.lit(lo)) & base.lt(ma.lit(hi))
        if fractional is not None:
            valid = valid & ~fractional
        return ma.when(valid).then(base).otherwise(ma.lit(None)).cast(effective_type)
    if type_action != "coerce":
        return base.cast(effective_type, failure_behavior=failure)
    # The marker reports the failing value; an in-range stand-in keeps a strict engine cast (Arrow-backed pandas
    # raises on truncation, saturating engines would hide the overflow) from failing first, and keeps the row
    # visible to a later filter so the terminal marker still sees it.
    standin = base
    if fractional is not None:
        standin = ma.when(fractional).then(expr.round(0)).otherwise(base)
    converted = ma.when(out_of_range).then(ma.lit(0.0)).otherwise(standin).cast(effective_type, failure_behavior=failure)
    key = converted.node.function_key
    if fractional is not None:
        residue.append(MaterializationResidueCheck(
            key, output_name, fractional,
            error=lambda: FractionalIntegerConversionError(output_name, integer_type.value),
        ))
    residue.append(MaterializationResidueCheck(
        key, output_name, out_of_range,
        error=lambda: IntegerOverflowConversionError(output_name, integer_type.value),
    ))
    return converted


def _lower_integer_to_integer(
    expr: Any,
    *,
    output_name: str,
    effective_type: Any,
    integer_type: "MountainashDtype",
    source_type: "MountainashDtype",
    type_action: str,
    failure: Any,
    residue: list[MaterializationResidueCheck],
) -> Any:
    """Integer to a narrower (or sign-changing) integer width: out-of-range values fail typed, never wrap."""
    import mountainash as ma

    from mountainash.conform.integer_checks import integer_range_violation

    out_of_range = integer_range_violation(expr, integer_type, source_type=source_type)
    if out_of_range is None:
        return expr.cast(effective_type, failure_behavior=failure)
    if type_action in {"discard_value", "discard_row"}:
        return ma.when(~out_of_range).then(expr).otherwise(ma.lit(None)).cast(effective_type)
    if type_action != "coerce":
        return expr.cast(effective_type, failure_behavior=failure)
    # The stand-in is typed as the source for the same reason as the bounds in ``integer_range_violation``.
    standin = ma.lit(0).cast(source_type)
    converted = ma.when(out_of_range).then(standin).otherwise(expr).cast(effective_type, failure_behavior=failure)
    residue.append(MaterializationResidueCheck(
        converted.node.function_key, output_name, out_of_range,
        error=lambda: IntegerOverflowConversionError(output_name, integer_type.value),
    ))
    return converted


def _lower_text_to_integer(
    expr: Any,
    *,
    source: Any,
    output_name: str,
    effective_type: Any,
    integer_type: "MountainashDtype",
    type_action: str,
    failure: Any,
    residue: list[MaterializationResidueCheck],
) -> Any:
    """Text to integer is a lexical integer within the target range, checked before the cast (guard-first).

    ``source`` is the text the guards read: ``expr`` without the missing-value wrapper, which is much smaller and is
    repeated dozens of times by the guards. For every row that is not a sentinel the two are equal, and the sentinel
    rows are nulls in ``expr``, so ``expr.is_not_null()`` is the only place the wrapper is read.

    ``rounding`` does not apply to text. Under ``coerce`` a failing value gets an in-range stand-in plus typed
    residue checks; under the discard policies it is nulled before the cast, so routes without a null-on-failure
    cast behave like those with one.
    """
    import mountainash as ma

    from mountainash.conform.integer_checks import text_integer_checks, text_integer_numeral

    lexical, in_range = text_integer_checks(source, integer_type)
    present = expr.is_not_null()
    valid = present & lexical & in_range
    numeral = text_integer_numeral(source, integer_type)
    if type_action in {"discard_value", "discard_row"}:
        return ma.when(valid).then(numeral).otherwise(ma.lit(None)).cast(effective_type)
    if type_action != "coerce":
        return expr.cast(effective_type, failure_behavior=failure)
    standin = ma.when(valid).then(numeral).otherwise(ma.when(present).then(ma.lit("0")).otherwise(ma.lit(None)))
    converted = standin.cast(effective_type, failure_behavior=failure)
    key = converted.node.function_key
    residue.append(MaterializationResidueCheck(
        key, output_name, present & ~lexical,
        error=lambda: InvalidTextConversionError(output_name, integer_type.value),
    ))
    residue.append(MaterializationResidueCheck(
        key, output_name, present & ~in_range,  # the invalid-text check above fires first for non-lexical text
        error=lambda: IntegerOverflowConversionError(output_name, integer_type.value),
    ))
    return converted


def _lower_text_to_number(
    expr: Any,
    *,
    output_name: str,
    effective_type: Any,
    type_action: str,
    failure: Any,
    residue: list[MaterializationResidueCheck],
) -> Any:
    """Text to a float rejects text with surrounding ASCII whitespace before the cast.

    The cast keeps ``failure_behavior=failure`` exactly as before, so engine handling of other invalid numerals
    (and which routes support null-on-failure) is unchanged.
    """
    import mountainash as ma

    from mountainash.conform.integer_checks import has_whitespace

    bad = expr.is_not_null() & has_whitespace(expr)
    if type_action in {"discard_value", "discard_row"}:
        return ma.when(bad).then(ma.lit(None)).otherwise(expr).cast(effective_type, failure_behavior=failure)
    if type_action != "coerce":
        return expr.cast(effective_type, failure_behavior=failure)
    converted = ma.when(bad).then(ma.lit("0")).otherwise(expr).cast(effective_type, failure_behavior=failure)
    residue.append(MaterializationResidueCheck(
        converted.node.function_key, output_name, bad,
        error=lambda: InvalidTextConversionError(output_name, "number"),
    ))
    return converted


def _lower_text_to_date(
    expr: Any,
    *,
    source: Any,
    output_name: str,
    effective_type: Any,
    type_action: str,
    failure: Any,
    residue: list[MaterializationResidueCheck],
) -> Any:
    """Default-format text to date: strict ``YYYY-MM-DD``, calendar-valid, checked before the cast.

    ``source`` is ``expr`` without the missing-value wrapper (see ``_lower_text_to_integer``).
    """
    import mountainash as ma

    from mountainash.conform.integer_checks import iso_date_valid

    present = expr.is_not_null()
    format_valid = iso_date_valid(source)
    valid = present & format_valid
    if type_action in {"discard_value", "discard_row"}:
        return ma.when(valid).then(source).otherwise(ma.lit(None)).cast(effective_type)
    if type_action != "coerce":
        return expr.cast(effective_type, failure_behavior=failure)
    standin = ma.when(valid).then(source).otherwise(
        ma.when(present).then(ma.lit("1970-01-01")).otherwise(ma.lit(None))
    )
    converted = standin.cast(effective_type, failure_behavior=failure)
    residue.append(MaterializationResidueCheck(
        converted.node.function_key, output_name, present & ~format_valid,
        error=lambda: InvalidTextConversionError(output_name, "date"),
    ))
    return converted


def _rescale_round(value: Any, scale: int, mode: str) -> Any:
    """Round a Decimal operand for a conform rescale; the carry cannot overflow (widened or guarded operand).

    Built on the internal ``DECIMAL_RESCALE_ROUND`` rather than the public ``round``, which is refused for a
    direct Decimal operand on the Arrow routes (item 441); the Narwhals rounding-mode refusals still apply.
    """
    from mountainash.expressions.core.expression_nodes import ScalarFunctionNode
    from mountainash.expressions.core.expression_system.function_keys.enums import FKEY_MOUNTAINASH_SCALAR_VALUE

    return value.create(ScalarFunctionNode(
        function_key=FKEY_MOUNTAINASH_SCALAR_VALUE.DECIMAL_RESCALE_ROUND,
        arguments=[value._node], options={"s": scale, "rounding": mode},
    ))


def _rescale_decimal(expr: Any, source: Any, target: Any, rounding: str, failure: Any) -> Any:
    """Native decimal rescale ``source -> target`` by ``rounding``, exact up to precision 38.

    Rounding carries one digit past the source's integer width, so a source below precision 38 is widened
    by one digit first. A 38-digit source has no wider type: the values within half a target unit of its
    maximum (the only ones whose carry would overflow) take their exact result directly instead.
    """
    import mountainash as ma

    from mountainash.core.dtypes import DecimalDtype
    from mountainash.expressions.core.expression_nodes import CastNode

    def cast(value, dtype):
        return value.create(CastNode(input=value._node, target_type=dtype, failure_behavior=failure.value))

    source_type = DecimalDtype(source.precision, source.scale)

    def literal_text(text: str, dtype: Any) -> Any:
        # Through text: a large Decimal literal can compile as a float on some engines.
        return cast(ma.lit(text), dtype)

    if target.scale >= source.scale:
        return cast(expr, target)
    if source.precision < 38:
        return cast(_rescale_round(cast(expr, DecimalDtype(source.precision + 1, source.scale)), target.scale, rounding), target)
    digits = 38 - source.scale  # integer digits of the source's range
    scale = target.scale
    capacity = target.precision - scale  # integer digits of the target's range
    # The boundary result is 10**digits (one more integer digit) for the half modes, 10**digits - 1 ulp for to_zero.
    # If the target cannot represent it, no value that takes the branch fits either: the ordinary path then raises
    # natively. An out-of-range literal is never cast into the target type.
    carries = rounding != "to_zero"
    if digits + (1 if carries else 0) > capacity:
        return cast(_rescale_round(expr, scale, rounding), target)
    if digits == 0 and scale == 0:
        # |x| < 1 and a whole-number target: the result is 0 or +-1 by comparison alone (PyArrow cannot round a
        # (38, 38) decimal to 0 digits). The tie at 0.5 stays 0 under half_to_even, where 0 is the even neighbour.
        half = literal_text("0.5", source_type)
        one, zero = literal_text("1", target), literal_text("0", target)
        if rounding == "to_zero":
            carried_up = carried_down = None
        else:
            carried_up = expr.gt(half) if rounding == "half_to_even" else expr.ge(half)
            carried_down = expr.lt(literal_text("-0.5", source_type)) if rounding == "half_to_even" else expr.le(
                literal_text("-0.5", source_type)
            )
        ordinary = ma.when(expr.is_null()).then(ma.lit(None)).otherwise(zero)
        if carried_up is None:
            return ordinary
        return ma.when(carried_up).then(one).otherwise(
            ma.when(carried_down).then(literal_text("-1", target)).otherwise(ordinary)
        )
    fraction = "9" * scale
    threshold = f"{10 ** digits - 1}.{fraction}5"
    if carries:
        carried = str(10 ** digits)
    else:
        carried = f"{10 ** digits - 1}.{fraction}" if scale else str(10 ** digits - 1)

    literal = literal_text

    upper = expr.ge(literal(threshold, source_type))
    lower = expr.le(literal(f"-{threshold}", source_type))
    guarded = ma.when(upper | lower).then(literal("0", source_type)).otherwise(expr)
    ordinary = cast(_rescale_round(guarded, scale, rounding), target)
    near_maximum = ma.when(upper).then(literal(carried, target)).otherwise(
        ma.when(lower).then(literal(f"-{carried}", target)).otherwise(ordinary)
    )
    return near_maximum


def _lower_decimal(
    expr: Any, *, output_name: str, target: Any, shape: SourceShape, rounding: str, failure: Any,
) -> Any:
    """Convert to a Decimal by the effective rounding policy.

    A decimal source is rescaled natively (``round(scale, mode)`` then a plain cast), which holds up to
    precision 38; any other source goes through the exact text-parsing ``DECIMAL_CAST`` (precision <= 16).
    Policy ``"error"`` refuses a conversion that is not already the declared decimal.
    """
    from mountainash.core.dtypes import CastSafety, classify_cast

    if rounding == ROUNDING_POLICY_ERROR:
        if shape.decimal == target:
            return expr
        if shape.decimal is not None and classify_cast(shape.decimal, target) is CastSafety.SAFE:
            # Lossless widening drops no digit: a plain cast, no rounding policy involved.
            return _rescale_decimal(expr, shape.decimal, target, rounding, failure)
        raise DecimalConversionRequiredError(
            output_name, target, shape.detailed_dtype or shape.canonical_type or "an unknown type"
        )
    if shape.decimal is not None:
        return _rescale_decimal(expr, shape.decimal, target, rounding, failure)
    return expr.cast(target, rounding=rounding, failure_behavior=failure)


def _lower_field_value(
    field: "FieldDefinition",
    *,
    output_name: str,
    path: tuple[str | None, ...],
    source_expr: Any,
    schema_missing_values: Sequence[str] = (),
    type_action: str = "coerce",
    source_shape: SourceShape | None = None,
    effective_type: Any,
    data_type_action: str | None = None,
    nested_float_check: bool = True,
    default_rounding: str = DEFAULT_CONFORM_ROUNDING,
) -> FieldBuildResult:
    """Lower conversion without filling; missingness selects fill separately."""

    import mountainash as ma
    from mountainash.core.dtypes import (
        ArrayDtype, DecimalDtype, ListDtype, MountainashDtype, NativeDtype, StructDtype,
    )
    from mountainash.expressions.core.expression_protocols.api_builders.substrait.prtcl_api_bldr_cast import CaseFailureBehaviour
    from mountainash.typespec.spec import FieldDefinition
    from mountainash.typespec.universal_types import UniversalType, to_canonical

    fld = field
    if type_action == "null_fill":
        output = ma.lit(None)
        target = effective_type
        if isinstance(target, DecimalDtype):
            output = ma.lit(None, dtype=target)
        elif isinstance(target, (MountainashDtype, NativeDtype)) or _parameterized_target(target):
            output = output.cast(target)
        return FieldBuildResult(output.name.alias(output_name))

    child_shape_type = effective_type
    if isinstance(effective_type, NativeDtype):
        from mountainash.core.dtypes import registry
        decoded_target = registry.from_native(
            effective_type.value,
            target=effective_type.target,
        )
        child_shape_type = decoded_target
    expr = source_expr

    shape_known = source_shape is not None
    shape = source_shape or SourceShape(None)
    canonical = shape.canonical_type
    element_decl, fields_decl, derived_children = (
        _derived_integer_children(fld, effective_type, shape, integers=nested_float_check)
        if type_action != "evolve"
        else (fld.element, fld.fields, False)
    )
    null_container_target = None
    if (
        fld.type in {UniversalType.ARRAY, UniversalType.OBJECT}
        and (fld.dtype is not None or fld.backend_type or fld.fields is not None or fld.element is not None)
        and _is_null_shape(shape) and type_action != "evolve"
    ):
        null_container_target = effective_type
    if _structured_carrier(fld, shape) in {
        StructuredCarrier.JSON_TEXT,
        StructuredCarrier.OPAQUE,
    }:
        return FieldBuildResult(expr.name.alias(output_name))
    typed_shapes = {
        UniversalType.LIST,
        UniversalType.ARRAY,
        UniversalType.OBJECT,
        UniversalType.GEOPOINT,
        UniversalType.GEOJSON,
    }
    unknown_lexical = (
        fld.type == UniversalType.LIST
        or (fld.type == UniversalType.GEOPOINT and fld.format == "default")
    )
    unknown_temporal = (
        fld.type is UniversalType.YEAR
        or (
            fld.type in {
                UniversalType.DATE,
                UniversalType.TIME,
                UniversalType.DATETIME,
            }
            and fld.format not in ("default", None)
        )
    )
    if (
        shape_known
        and canonical is None
        and null_container_target is None
        and (
            (fld.type in typed_shapes and not unknown_lexical)
            or unknown_temporal
        )
        and type_action != "evolve"
    ):
        raise UnresolvedSourceTypeError(
            field_name=output_name,
            requirement="source shape for typed operation",
        )
    incompatible_source = False
    if shape_known and null_container_target is None:
        allowed = {
            UniversalType.LIST: {MountainashDtype.STRING},
            UniversalType.ARRAY: {MountainashDtype.LIST},
            UniversalType.OBJECT: {MountainashDtype.STRUCT},
            UniversalType.GEOPOINT: {
                MountainashDtype.STRING,
                MountainashDtype.LIST,
                MountainashDtype.STRUCT,
            },
            UniversalType.GEOJSON: {
                MountainashDtype.STRING,
                MountainashDtype.JSON,
                MountainashDtype.STRUCT,
            },
        }
        if canonical is not None and fld.type in allowed and canonical not in allowed[fld.type]:
            incompatible_source = True
        if canonical in {MountainashDtype.LIST, MountainashDtype.STRUCT} and fld.type not in {
            UniversalType.ARRAY,
            UniversalType.OBJECT,
            UniversalType.GEOPOINT,
            UniversalType.GEOJSON,
            UniversalType.ANY,
        }:
            incompatible_source = True
        temporal_canonicals = {
            MountainashDtype.DATE,
            MountainashDtype.TIME,
            MountainashDtype.TIMESTAMP,
            MountainashDtype.DURATION,
            MountainashDtype.XSD_DURATION,
            MountainashDtype.XSD_YEAR,
            MountainashDtype.XSD_YEARMONTH,
        }
        numeric = {
            MountainashDtype.I8, MountainashDtype.I16, MountainashDtype.I32, MountainashDtype.I64,
            MountainashDtype.U8, MountainashDtype.U16, MountainashDtype.U32, MountainashDtype.U64,
            MountainashDtype.FP32, MountainashDtype.FP64,
        }
        integer = numeric - {MountainashDtype.FP32, MountainashDtype.FP64}
        temporal_fields = {
            UniversalType.DATE: {MountainashDtype.DATE, MountainashDtype.TIMESTAMP, MountainashDtype.STRING},
            UniversalType.TIME: {MountainashDtype.TIME, MountainashDtype.STRING},
            UniversalType.DATETIME: {MountainashDtype.TIMESTAMP, MountainashDtype.STRING},
            UniversalType.DURATION: {
                MountainashDtype.XSD_DURATION,
                MountainashDtype.STRING,
            },
            UniversalType.YEAR: {
                MountainashDtype.XSD_YEAR,
                MountainashDtype.STRING,
                *integer,
            },
            UniversalType.YEARMONTH: {
                MountainashDtype.XSD_YEARMONTH,
                MountainashDtype.STRING,
            },
        }
        if fld.type in temporal_fields and canonical is not None:
            if canonical not in temporal_fields[fld.type]:
                incompatible_source = True
        elif (
            fld.type is UniversalType.STRING
            and canonical in {
                MountainashDtype.DATE,
                MountainashDtype.TIME,
                MountainashDtype.TIMESTAMP,
            }
        ):
            # Native temporal values have a defined lexical cast to STRING.
            incompatible_source = False
        elif canonical in temporal_canonicals and fld.type is not UniversalType.ANY:
            # No other target has a defined reverse temporal representation.
            incompatible_source = True
        if canonical is MountainashDtype.JSON and fld.type not in {
            UniversalType.GEOJSON,
            UniversalType.ANY,
        }:
            incompatible_source = True
        if fld.type == UniversalType.GEOPOINT:
            numeric = {
                MountainashDtype.I8, MountainashDtype.I16, MountainashDtype.I32, MountainashDtype.I64,
                MountainashDtype.U8, MountainashDtype.U16, MountainashDtype.U32, MountainashDtype.U64,
                MountainashDtype.FP32, MountainashDtype.FP64,
            }
            if canonical is MountainashDtype.STRING:
                incompatible_source |= fld.format == "object"
            elif canonical is MountainashDtype.LIST:
                incompatible_source |= (
                    fld.format != "array"
                    or shape.item_shape is None
                    or shape.item_shape.canonical_type not in numeric
                )
            elif canonical is MountainashDtype.STRUCT:
                names = {name for name, _ in shape.struct_fields}
                incompatible_source |= (
                    fld.format != "object"
                    or names != {"lon", "lat"}
                    or any(child.canonical_type not in numeric for _, child in shape.struct_fields)
                )
    scalar_types = {
        UniversalType.STRING,
        UniversalType.NUMBER,
        UniversalType.INTEGER,
        UniversalType.BOOLEAN,
        UniversalType.DATE,
        UniversalType.DATETIME,
        UniversalType.TIME,
        UniversalType.YEAR,
        UniversalType.YEARMONTH,
        UniversalType.DURATION,
        UniversalType.LIST,
        UniversalType.GEOPOINT,
        UniversalType.GEOJSON,
    }
    lexical = null_container_target is None and (
        not shape_known
        or canonical is None
        or canonical is MountainashDtype.STRING
        or (fld.type is UniversalType.GEOJSON and canonical is MountainashDtype.JSON)
    )
    if shape.decimal is not None:
        lexical = False
    if _parameterized_target(effective_type) and canonical is not MountainashDtype.STRING:
        lexical = False
    sentinels = fld.missing_values if fld.missing_values is not None else schema_missing_values
    from mountainash.typespec._categorical import categorical_values
    sentinel_values = categorical_values(list(sentinels))
    unmarked = expr
    if sentinel_values and (fld.type in scalar_types or canonical is MountainashDtype.STRING) and lexical:
        if fld.type == UniversalType.BOOLEAN:
            true_values = fld.true_values or ["true", "True", "TRUE", "1"]
            false_values = fld.false_values or ["false", "False", "FALSE", "0"]
            overlap = set(sentinel_values) & (set(true_values) | set(false_values))
            if overlap:
                warnings.warn(f"Field {output_name!r}: missingValues overlap boolean values", UserWarning, stacklevel=3)
        # An OR of equalities, not ``is_in``: ``is_in`` compiles to a null-guarding CASE that repeats its operand, and
        # the text guards below repeat this expression dozens of times.
        is_sentinel = expr == ma.lit(sentinel_values[0])
        for sentinel in sentinel_values[1:]:
            is_sentinel = is_sentinel | (expr == ma.lit(sentinel))
        expr = ma.when(is_sentinel).then(ma.lit(None)).otherwise(expr)

    post_sentinel = expr
    if lexical and fld.type in (UniversalType.NUMBER, UniversalType.INTEGER):
        if fld.bare_number is False:
            expr = expr.str.regexp_replace(r"^[^\d\-+.]+", "").str.regexp_replace(r"[^\d.]+$", "")
        if fld.group_char is not None:
            expr = expr.str.replace(fld.group_char, "")
        if fld.decimal_char is not None and fld.decimal_char != ".":
            expr = expr.str.replace(fld.decimal_char, ".")
    post_missing = expr
    transform_input = expr
    # The text the guards read: the field's own column unless a text transform rewrote it.
    text_source = unmarked if expr is post_sentinel else expr
    failure = CaseFailureBehaviour.THROW if type_action == "coerce" else CaseFailureBehaviour.NULL
    if incompatible_source:
        if type_action == "coerce":
            raise IncompatibleSourceTypeError(
                field_name=output_name,
                source_detail=_shape_detail(shape) or "unknown",
                requirement=f"{fld.type.value} source",
            )
        if type_action in {"discard_value", "discard_row"}:
            output = ma.lit(None)
            if (
                isinstance(effective_type, (MountainashDtype, NativeDtype))
                or _parameterized_target(effective_type)
            ):
                output = ma.lit(None, dtype=effective_type)
            discard = None
            if type_action == "discard_row":
                discard = ~(post_missing.is_not_null() & output.is_null())
            return FieldBuildResult(output.name.alias(output_name), discard)
    def _converted_child_fields(
        children: Mapping[str, "FieldDefinition"],
        parent_expr: Any,
        parent_shape: SourceShape,
        target_shape: Any,
        child_path: tuple[str | None, ...],
    ) -> tuple[tuple[tuple[str, Any], ...], Any]:
        from mountainash.core.dtypes import StructDtype

        source_children = dict(parent_shape.struct_fields)
        child_targets = target_shape.fields if (
            isinstance(target_shape, StructDtype) and isinstance(target_shape.fields, tuple)
        ) else ()
        converted = []
        validity = None
        for name, target in child_targets:
            child = children.get(name)
            source_name = child.rename_from if child is not None and child.rename_from is not None else name
            child_source = (
                ma.lit(None, dtype=target)
                if child is None and parent_shape.struct_fields and source_name not in source_children
                else parent_expr.struct.field(source_name)
            )
            if child is None:
                converted.append((name, child_source))
                continue
            child_result = _build_field_expr(
                child, output_name=name, path=child_path + (name,),
                source_expr=child_source,
                schema_missing_values=schema_missing_values,
                type_action="discard_row" if type_action in {"discard_value", "discard_row"} else type_action,
                data_type_action=data_type_action,
                nested_float_check=nested_float_check,
                default_rounding=default_rounding,
                source_shape=source_children.get(source_name),
                effective_type=target,
            )
            residue.extend(child_result.residue_checks)
            converted.append((name, child_result.output))
            if child_result.discard_row_filter is not None:
                validity = child_result.discard_row_filter if validity is None else validity & child_result.discard_row_filter
        return tuple(converted), validity

    def _needs_child_conversion(child: "FieldDefinition", source: SourceShape | None) -> bool:
        source_children = dict(source.struct_fields) if source else {}
        semantic_text = child.type in {
            UniversalType.BOOLEAN, UniversalType.LIST, UniversalType.DURATION,
            UniversalType.YEAR, UniversalType.YEARMONTH,
        } and (source is None or source.canonical_type in {None, MountainashDtype.STRING})
        semantic_text = semantic_text or (
            child.type is UniversalType.GEOJSON
            and (
                source is None
                or source.canonical_type in {None, MountainashDtype.STRING, MountainashDtype.STRUCT}
            )
        )
        target = declared_conversion_target(child)
        float_source = source is not None and source.canonical_type in {MountainashDtype.FP32, MountainashDtype.FP64}
        # The Narwhals container-cast divergence covers float -> integer only: Decimal children always follow the policy.
        float_to_integer = nested_float_check and float_source and (
            child.type is UniversalType.INTEGER or target in INTEGER_DTYPES
        )
        lossy_dtype = (
            target is not None and child.element is None and child.fields is None
            and _lossy_reaches(target, source, integers=nested_float_check)
        )
        return bool(
            semantic_text
            or float_to_integer
            or lossy_dtype
            or child.format not in (None, "default")
            or child.null_fill is not None
            or child.missing_values is not None
            or child.group_char is not None
            or child.decimal_char is not None
            or child.bare_number is False
            or child.true_values is not None
            or child.false_values is not None
            or child.rounding not in (None, ROUNDING_POLICY_ERROR)
            or child.categories is not None
            or child.rename_from is not None
            or (
                isinstance(child.fields, Mapping)
                and any(_needs_child_conversion(nested, source_children.get(name)) for name, nested in child.fields.items())
            )
            or (
                isinstance(child.element, FieldDefinition)
                and _needs_child_conversion(child.element, source.item_shape if source else None)
            )
        )


    residue: list[MaterializationResidueCheck] = []
    target_applied = False
    if type_action == "evolve":
        return FieldBuildResult(transform_input.name.alias(output_name))
    if (
        _parameterized_target(effective_type)
        and effective_type == shape.detailed_dtype
        and not _needs_child_conversion(fld, shape)
    ):
        return FieldBuildResult(expr.name.alias(output_name))
    if null_container_target is not None:
        expr = expr.cast(null_container_target, failure_behavior=failure)
    elif isinstance(_decoded(effective_type), DecimalDtype):
        expr = _lower_decimal(
            expr, output_name=output_name, target=_decoded(effective_type), shape=shape,
            rounding=fld.rounding or default_rounding, failure=failure,
        )
        target_applied = True
    elif (
        canonical in {MountainashDtype.FP32, MountainashDtype.FP64}
        and _integer_target(effective_type) is not None
    ):
        expr = _lower_float_to_integer(
            expr, fld, output_name=output_name, effective_type=effective_type,
            integer_type=_integer_target(effective_type),
            rounding=fld.rounding or default_rounding,
            type_action=type_action, failure=failure, residue=residue,
        )
        target_applied = True
    elif (
        canonical in INTEGER_DTYPES
        and _integer_target(effective_type) is not None
    ):
        expr = _lower_integer_to_integer(
            expr, output_name=output_name, effective_type=effective_type,
            integer_type=_integer_target(effective_type), source_type=canonical,
            type_action=type_action, failure=failure, residue=residue,
        )
        target_applied = True
    elif (
        canonical is MountainashDtype.STRING
        and lexical
        and _integer_target(effective_type) is not None
    ):
        expr = _lower_text_to_integer(
            expr, source=text_source, output_name=output_name, effective_type=effective_type,
            integer_type=_integer_target(effective_type),
            type_action=type_action, failure=failure, residue=residue,
        )
        target_applied = True
    elif (
        canonical is MountainashDtype.BOOL
        and fld.type is UniversalType.STRING
        and effective_type is MountainashDtype.STRING
    ):
        # Canonical lowercase text on every route (engines spell it True/False or 1/0 otherwise).
        text = ma.when(expr).then(ma.lit("true")).otherwise(ma.lit("false"))
        expr = ma.when(expr.is_null()).then(ma.lit(None)).otherwise(text).cast(MountainashDtype.STRING)
        target_applied = True
    elif fld.type == UniversalType.LIST and lexical:
        expr = expr.str.parse_list(
            item_type=fld.item_type or "string",
            delimiter=fld.delimiter or ",",
            field_name=output_name,
            failure_behavior=failure,
        )
        if isinstance(child_shape_type, ListDtype):
            expr = expr.list.cast_items(
                dtype=effective_type, field_name=output_name, failure_behavior=failure,
            )
            target_applied = True
    elif (
        fld.type == UniversalType.ARRAY
        and canonical is MountainashDtype.LIST
        and isinstance(child_shape_type, (ListDtype, ArrayDtype))
        and not lexical
    ):
        leaf_shape = shape.item_shape
        dimensions = child_shape_type.dimensions if isinstance(child_shape_type, ArrayDtype) else ()
        if isinstance(dimensions, tuple):
            for _ in dimensions[1:]:
                leaf_shape = leaf_shape.item_shape if leaf_shape is not None else None
        if isinstance(element_decl, FieldDefinition) and _needs_child_conversion(element_decl, leaf_shape):
            def convert_items(collection, target, source, item_path):
                remaining = target.dimensions[1:] if (
                    isinstance(target, ArrayDtype) and isinstance(target.dimensions, tuple)
                ) else ()
                item_target = ArrayDtype(target.element, remaining) if remaining else target.element
                item_shape = source.item_shape if source is not None else None
                if source is not None and isinstance(source.detailed_dtype, ArrayDtype):
                    collection = collection.cast(ListDtype(item_shape.detailed_dtype))
                if remaining:
                    first_new = len(residue)
                    nested_output, nested_valid = convert_items(
                        collection.list.element(), item_target, item_shape, item_path + (None,),
                    )
                    # The inner checks are per inner list: lift them through this dimension too.
                    inner = residue[first_new:]
                    del residue[first_new:]
                    residue.extend(
                        MaterializationResidueCheck(
                            check.function_key, check.field_name,
                            collection.list.agg(check.marker).list.any(), check.error,
                        )
                        for check in inner
                    )
                    output = collection.list.agg(nested_output)
                    valid = collection.list.agg(nested_valid).list.all() if nested_valid is not None else None
                else:
                    built = _build_field_expr(
                        element_decl, output_name=output_name, source_expr=collection.list.element(),
                        path=item_path + (None,), source_shape=item_shape,
                        effective_type=item_target,
                        type_action="discard_row" if type_action in {"discard_value", "discard_row"} else type_action,
                        schema_missing_values=schema_missing_values,
                        data_type_action=data_type_action,
                        nested_float_check=nested_float_check,
                        default_rounding=default_rounding,
                    )
                    output = collection.list.agg(built.output)
                    valid = (
                        collection.list.agg(built.discard_row_filter).list.all()
                        if built.discard_row_filter is not None else None
                    )
                    for check in built.residue_checks:
                        residue.append(MaterializationResidueCheck(
                            check.function_key, check.field_name,
                            collection.list.agg(check.marker).list.any(),
                            check.error,
                        ))
                if valid is not None:
                    output = ma.when(valid).then(output).otherwise(ma.lit(None))
                return output, valid

            expr, _ = convert_items(expr, child_shape_type, shape, path)
        elif isinstance(child_shape_type, ListDtype):
            expr = expr.list.cast_items(
                dtype=effective_type, field_name=output_name, failure_behavior=failure,
            )
            target_applied = True
    elif fld.type == UniversalType.BOOLEAN:
        true_values = tuple(fld.true_values or ["true", "True", "TRUE", "1"])
        false_values = tuple(fld.false_values or ["false", "False", "FALSE", "0"])
        expr = expr.parse_boolean(
            true_values=true_values,
            false_values=false_values,
            field_name=output_name,
            failure_behavior=failure,
        )
    elif fld.type == UniversalType.OBJECT and isinstance(child_shape_type, StructDtype) and not lexical:
        converted_fields, converted_validity = (
            _converted_child_fields(fields_decl, expr, shape, child_shape_type, path)
            if isinstance(fields_decl, Mapping) and (derived_children or _needs_child_conversion(fld, shape))
            else ((), None)
        )
        expr = expr.struct.cast(
            dtype=effective_type,
            converted_fields=converted_fields,
            converted_validity=converted_validity,
            field_name=output_name,
            failure_behavior=failure,
        )
        target_applied = True
    elif fld.type in {UniversalType.ARRAY, UniversalType.OBJECT}:
        # Plain native containers have no child schema to apply.  The source
        # already has the required physical representation; preserve it.
        pass
    elif fld.categories is not None and fld.dtype is None and not isinstance(effective_type, NativeDtype):
        from mountainash.typespec._categorical import categorical_values
        expr = expr.cat.cast(
            value_type=(fld.type.value if fld.type and fld.type is not UniversalType.ANY else "string"),
            categories=tuple(categorical_values(fld.categories)),
            ordered=bool(fld.categories_ordered),
            field_name=output_name,
            failure_behavior=failure,
        )
    elif fld.type == UniversalType.GEOPOINT:
        fmt = fld.format
        representation = "lexical" if lexical else "native"
        expr = expr.geo.parse_geopoint(
            format=fmt,
            source_representation=representation,
            field_name=output_name,
            failure_behavior=failure,
        )
    elif fld.type == UniversalType.GEOJSON and canonical is MountainashDtype.STRUCT and not lexical:
        fmt = fld.format if fld.format in {"default", "topojson"} else "default"
        expr = expr.geo.serialize_geojson(format=fmt, field_name=output_name)
    elif fld.type == UniversalType.GEOJSON and lexical:
        # JSON text passes through unchanged, as ARRAY/OBJECT text does; the
        # type_format and geojson checks decode it, so invalid text fails row-level.
        pass
    elif fld.type == UniversalType.YEAR and canonical in {
        MountainashDtype.I8, MountainashDtype.I16, MountainashDtype.I32, MountainashDtype.I64,
        MountainashDtype.U8, MountainashDtype.U16, MountainashDtype.U32, MountainashDtype.U64,
    }:
        text = expr.cast(MountainashDtype.STRING)
        absolute = text.str.regexp_replace(r"^-", "").str.lpad(4, "0")
        expr = ma.when(text.str.starts_with("-")).then(
            ma.lit("-").str.concat(absolute)
        ).otherwise(absolute)
        expr = expr.dt.parse_xsd_partial_date(
            kind="year",
            field_name=output_name,
            failure_behavior=failure,
        )
        if type_action == "coerce":
            residue.append(MaterializationResidueCheck(expr.node.function_key, output_name, transform_input.is_not_null() & expr.is_null()))
    elif fld.type == UniversalType.DURATION and lexical:
        expr = expr.dt.parse_xsd_duration(field_name=output_name, failure_behavior=failure)
        if type_action == "coerce":
            residue.append(MaterializationResidueCheck(expr.node.function_key, output_name, transform_input.is_not_null() & expr.is_null()))
    elif fld.type in {UniversalType.YEAR, UniversalType.YEARMONTH} and lexical:
        expr = expr.dt.parse_xsd_partial_date(kind=fld.type.value, field_name=output_name, failure_behavior=failure)
        if type_action == "coerce":
            residue.append(MaterializationResidueCheck(expr.node.function_key, output_name, transform_input.is_not_null() & expr.is_null()))
    elif fld.type in {UniversalType.DATE, UniversalType.TIME} and fld.format == "any" and lexical:
        expr = expr.dt.parse_temporal_any(fld.type.value, field_name=output_name, failure_behavior=failure)
    elif fld.type == UniversalType.DATETIME and fld.format == "any" and lexical:
        expr = expr.dt.parse_temporal_any("datetime", field_name=output_name, failure_behavior=failure)
    elif fld.type in {UniversalType.DATE, UniversalType.DATETIME, UniversalType.TIME} and fld.format not in ("default", None, "any") and lexical:
        method = {UniversalType.DATE: expr.str.to_date, UniversalType.DATETIME: expr.str.to_datetime, UniversalType.TIME: expr.str.to_time}[fld.type]
        expr = method(fld.format, field_name=output_name, failure_behavior=failure)
    elif fld.type == UniversalType.DATETIME and fld.format == "default" and lexical:
        from mountainash.core.dtypes import TimestampDtype

        nanoseconds = isinstance(effective_type, TimestampDtype) and effective_type.precision == 9
        expr = expr.dt.parse_default(
            field_name=output_name, failure_behavior=failure, time_unit="ns" if nanoseconds else "us",
        )
    elif (
        canonical is MountainashDtype.STRING
        and lexical
        and effective_type in {MountainashDtype.FP32, MountainashDtype.FP64}
    ):
        expr = _lower_text_to_number(
            expr, output_name=output_name, effective_type=effective_type,
            type_action=type_action, failure=failure, residue=residue,
        )
        target_applied = True
    elif (
        fld.type is UniversalType.DATE
        and fld.format in ("default", None)
        and canonical is MountainashDtype.STRING
        and lexical
        and effective_type is MountainashDtype.DATE
    ):
        expr = _lower_text_to_date(
            expr, source=text_source, output_name=output_name, effective_type=effective_type,
            type_action=type_action, failure=failure, residue=residue,
        )
        target_applied = True
    elif fld.type and fld.type is not UniversalType.ANY and fld.dtype is None and not isinstance(effective_type, NativeDtype):
        target = to_canonical(fld.type)
        if target is not None:
            expr = expr.cast(target, failure_behavior=failure)
    if not target_applied and null_container_target is None and (
        isinstance(effective_type, NativeDtype)
        or _parameterized_target(effective_type)
        or (
            fld.dtype is not None and isinstance(effective_type, MountainashDtype)
            and effective_type not in {MountainashDtype.LIST, MountainashDtype.STRUCT}
        )
    ):
        expr = expr.cast(effective_type, failure_behavior=failure)

    output = expr.name.alias(output_name)
    discard = None
    if type_action == "discard_row":
        discard = ~(post_missing.is_not_null() & expr.is_null())
    return FieldBuildResult(output, discard, tuple(residue))


def _build_conform_exprs(
    spec: "TableSchema",
    *,
    available_columns: Sequence[str] | None = None,
    actual_dtypes: Mapping[str, Any] | None = None,
    actual_shapes: Mapping[str, SourceShape] | None = None,
    contract: ConformContract | None = None,
    node_identity: tuple | None = None,
    key_fks: Sequence["ForeignKey"] | None = None,
    key_resource_name: str | None = None,
    schema_of: Callable[[str], Mapping[str, Any]] | None = None,
    apply_value_transforms: bool = True,
    type_target: Any = None,
    raise_on_freeze: bool = True,
    nested_float_check: bool = True,
) -> ConformResult:
    schema_missing_values = spec.missing_values or []
    default_rounding = spec.rounding or DEFAULT_CONFORM_ROUNDING
    resolved_contract = contract or resolve_contract(spec.fields_match)
    output_contract = resolve_conform_output(
        spec,
        available_columns,
        actual_dtypes=actual_dtypes,
        actual_shapes=actual_shapes,
        contract=resolved_contract,
        node_identity=node_identity,
        key_fks=key_fks,
        key_resource_name=key_resource_name,
        schema_of=schema_of,
        apply_value_transforms=apply_value_transforms,
        type_target=type_target,
        raise_on_freeze=raise_on_freeze,
    )
    structured_field_plans = _build_structured_field_plans(
        output_contract.emitted,
        schema_missing_values=schema_missing_values,
        data_type_action=resolved_contract.data_type,
        apply_value_transforms=apply_value_transforms,
        declaration_fingerprint=declaration_fingerprint(freeze_table_schema(spec)),
        node_identity=node_identity,
    )
    exprs: list[Any] = []
    row_filters: list[Any] = []
    residue_checks: list[MaterializationResidueCheck] = []
    from mountainash.core.dtypes import DecimalDtype, MountainashDtype, NativeDtype
    for emitted in output_contract.emitted:
        if not apply_value_transforms:
            import mountainash as ma
            if emitted.type_action == "null_fill":
                source = ma.lit(None)
                if isinstance(emitted.effective_type, DecimalDtype):
                    source = ma.lit(None, dtype=emitted.effective_type)
                elif isinstance(emitted.effective_type, (MountainashDtype, NativeDtype)) or _parameterized_target(emitted.effective_type):
                    source = source.cast(emitted.effective_type)
                exprs.append(source.name.alias(emitted.output_name))
                continue
            source = ma.col(emitted.source_name.split(".", 1)[0])
            for part in emitted.source_name.split(".")[1:]:
                source = source.struct.field(part)
            shape = emitted.source_shape
            lexical_source = shape is None or (
                shape.decimal is None
                and shape.canonical_type in {None, MountainashDtype.STRING}
            )
            sentinels = emitted.field.missing_values if emitted.field.missing_values is not None else schema_missing_values
            from mountainash.typespec._categorical import categorical_values
            values = categorical_values(list(sentinels))
            if lexical_source and values and emitted.field.dtype is None:
                source = ma.when(source.is_in(*values)).then(ma.lit(None)).otherwise(source)
            exprs.append(source.name.alias(emitted.output_name))
            continue
        import mountainash as ma
        source = ma.col(emitted.source_name.split(".", 1)[0])
        for part in emitted.source_name.split(".")[1:]:
            source = source.struct.field(part)
        built = _build_field_expr(
            emitted.field,
            output_name=emitted.output_name,
            path=(emitted.output_name,),
            source_expr=source,
            schema_missing_values=schema_missing_values,
            type_action=emitted.type_action,
            data_type_action=resolved_contract.data_type,
            nested_float_check=nested_float_check,
            default_rounding=default_rounding,
            source_shape=emitted.source_shape,
            effective_type=emitted.effective_type,
        )
        exprs.append(built.output)
        if built.discard_row_filter is not None:
            row_filters.append(built.discard_row_filter)
        residue_checks.extend(built.residue_checks)
    import mountainash as ma
    by_name = {
        emitted.output_name: expr
        for emitted, expr in zip(output_contract.emitted, exprs)
    }
    exprs = [
        by_name[name] if name in by_name else ma.col(name)
        for name in output_contract.output_schema
    ]
    return ConformResult(
        exprs,
        output_contract.fields_match,
        output_contract.renamed_sources,
        output_contract.drift,
        row_filters,
        residue_checks,
        structured_field_plans,
        output_contract.output_schema,
    )
