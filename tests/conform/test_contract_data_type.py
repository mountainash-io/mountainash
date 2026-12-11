"""Unit tests for data_type dimension drift detection + policy (item 48 Task 6).

Canonical-space evaluator tests: build a TableSchema + actual_dtypes evidence
(a plain ``{column_name: MountainashDtype}`` mapping) and assert against
``resolve_conform_output``'s returned ``ConformOutputContract`` — no frames,
no backend compilation. See conform/expressions.py's ``resolve_conform_output``
Task 6 block and ``_build_field_expr`` stage 5d for the implementation.
"""
from __future__ import annotations

import dataclasses

import pytest

from mountainash.conform.contract import resolve_contract
from mountainash.conform.drift import TypeDrift
from mountainash.conform.errors import SchemaDriftError
from mountainash.conform.expressions import resolve_conform_output
from mountainash.conform.errors import DecimalConversionRequiredError
from mountainash.core.dtypes import CastSafety, DecimalDtype, MountainashDtype
from mountainash.core.dtypes.canonical import SchemaTypeStatus
from mountainash.typespec.spec import FieldDefinition, ForeignKey, ForeignKeyReference, TableSchema
from mountainash.typespec.universal_types import UniversalType


def _spec(fields, fields_match="open"):
    return TableSchema(fields=fields, fields_match=fields_match)


def _resolve(spec, cols, dtypes, contract):
    return resolve_conform_output(
        spec, available_columns=cols, actual_dtypes=dtypes, contract=contract
    )


def _contract(data_type):
    """A non-preset "open" contract with only data_type overridden."""
    return dataclasses.replace(
        resolve_contract("open"), from_preset=False, data_type=data_type,
    )


def test_safe_cast_is_not_drift():
    """actual I32 -> declared I64 is a safe widening cast: never drift."""
    spec = _spec({"v": FieldDefinition(type=UniversalType.INTEGER)})
    out = _resolve(spec, ["v"], {"v": MountainashDtype.I32}, _contract("coerce"))

    assert out.drift.type_mismatches == []
    em = out.emitted[0]
    assert em.type_action == "coerce"


def test_unsafe_cast_coerce_reports_and_casts():
    """actual STRING -> declared I64 is unsafe; data_type="coerce" reports
    it but keeps casting as today (type_action stays "coerce")."""
    spec = _spec({"v": FieldDefinition(type=UniversalType.INTEGER)})
    out = _resolve(spec, ["v"], {"v": MountainashDtype.STRING}, _contract("coerce"))

    assert out.drift.type_mismatches[0].reason == "cast_safety"
    assert out.drift.type_mismatches[0].action == "coerce"
    assert out.drift.type_mismatches[0].applied is True
    em = out.emitted[0]
    assert em.type_action == "coerce"


def test_unsafe_cast_evolve_keeps_source_type():
    """data_type="evolve": type_action == "evolve", effective_type == actual."""
    spec = _spec({"v": FieldDefinition(type=UniversalType.INTEGER)})
    out = _resolve(spec, ["v"], {"v": MountainashDtype.STRING}, _contract("evolve"))

    em = out.emitted[0]
    assert em.type_action == "evolve"
    assert em.effective_type == MountainashDtype.STRING
    assert out.drift.type_mismatches[0].action == "evolve"


def test_unsafe_cast_freeze_raises_schema_drift_error():
    spec = _spec({"v": FieldDefinition(type=UniversalType.INTEGER)})
    with pytest.raises(SchemaDriftError) as exc_info:
        _resolve(spec, ["v"], {"v": MountainashDtype.STRING}, _contract("freeze"))
    mismatch = exc_info.value.drift.type_mismatches[0]
    assert mismatch.reason == "cast_safety"
    assert mismatch.action == "freeze"


def test_discard_value_marks_null_cast():
    spec = _spec({"v": FieldDefinition(type=UniversalType.INTEGER)})
    out = _resolve(spec, ["v"], {"v": MountainashDtype.STRING}, _contract("discard_value"))
    assert out.emitted[0].type_action == "discard_value"


def test_discard_row_registers_row_filter():
    spec = _spec({"v": FieldDefinition(type=UniversalType.INTEGER)})
    out = _resolve(spec, ["v"], {"v": MountainashDtype.STRING}, _contract("discard_row"))
    assert out.emitted[0].type_action == "discard_row"

def test_dotted_source_excluded_from_type_detection():
    """finding 10: the struct ROOT's actual dtype is never compared to the
    nested field's declared type — no TypeDrift for dotted sources, even
    when the root's actual dtype would otherwise be an unsafe mismatch."""
    spec = _spec({
        "city": FieldDefinition(type=UniversalType.STRING, rename_from="address.city"),
    })
    out = _resolve(
        spec, ["address"], {"address": MountainashDtype.I64}, _contract("freeze"),
    )

    assert out.drift.type_mismatches == []
    em = out.emitted[0]
    assert em.source_name == "address.city"
    assert em.type_action == "coerce"


def test_missing_dtype_evidence_reports_unknown_drift():
    spec = _spec({"v": FieldDefinition(type=UniversalType.INTEGER)})
    out_missing = _resolve(spec, ["v"], {}, _contract("freeze"))
    out_unknown = _resolve(spec, ["v"], {"v": SchemaTypeStatus.UNKNOWN}, _contract("freeze"))
    for out in (out_missing, out_unknown):
        assert out.drift.type_mismatches[0].reason == "unknown"
        assert out.drift.type_mismatches[0].applied is False
# --- Parity: no actual_dtypes evidence at all -> no assessment, drift stays None ---


def test_no_actual_dtypes_and_no_columns_drift_stays_none():
    """With no contract configured and no actual_dtypes evidence, behaviour
    reduces exactly to today's: no drift assessment at all (drift is None,
    not an empty ConformDrift), coerce as always."""
    spec = _spec({"v": FieldDefinition(type=UniversalType.INTEGER)})
    out = resolve_conform_output(spec)

    assert out.drift is None
    assert out.emitted[0].type_action == "coerce"


# --- four-way cast safety (backlog 281) -------------------------------------


def _decimal_field(declared, rounding=None):
    return FieldDefinition(type=UniversalType.NUMBER, dtype=declared, rounding=rounding)


@pytest.mark.parametrize("policy", ["coerce", "evolve", "discard_value", "discard_row", "freeze"])
def test_lossy_reported_never_enforced(policy):
    spec = _spec({"v": FieldDefinition(type=UniversalType.NUMBER)})
    out = _resolve(spec, ["v"], {"v": MountainashDtype.I64}, _contract(policy))  # must not raise for freeze
    m = out.drift.type_mismatches[0]
    assert m.safety == "lossy" and m.reason == "cast_safety"
    assert m.action == "coerce"
    em = out.emitted[0]
    assert em.type_action == "coerce" and em.effective_type == MountainashDtype.FP64  # cast proceeds


def test_narrowing_decimal_is_unsafe_equivalent():
    spec = _spec({"v": _decimal_field(DecimalDtype(4, 2))})
    actual = {"v": DecimalDtype(5, 2)}
    with pytest.raises(SchemaDriftError) as exc_info:
        _resolve(spec, ["v"], actual, _contract("freeze"))
    assert exc_info.value.drift.type_mismatches[0].safety == "narrowing"
    out = _resolve(spec, ["v"], actual, _contract("evolve"))
    assert out.emitted[0].effective_type == DecimalDtype(5, 2)


def test_lossy_decimal_uses_the_effective_rounding_policy():
    actual = {"v": DecimalDtype(5, 3)}
    # Default policy rounds: LOSSY is reported and the cast proceeds.
    out = _resolve(_spec({"v": _decimal_field(DecimalDtype(5, 2))}), ["v"], actual, _contract("coerce"))
    assert out.drift.type_mismatches[0].safety == "lossy"
    # Policy "error" refuses a conversion that is not already the declared decimal.
    with pytest.raises(DecimalConversionRequiredError):
        _resolve(_spec({"v": _decimal_field(DecimalDtype(5, 2), rounding="error")}), ["v"], actual, _contract("coerce"))
    spec = _spec({"v": _decimal_field(DecimalDtype(5, 2), rounding="half_to_even")})
    for policy in ("coerce", "evolve", "freeze"):
        out = _resolve(spec, ["v"], actual, _contract(policy))
        assert out.drift.type_mismatches[0].safety == "lossy"
        assert out.emitted[0].type_action == "coerce"


@pytest.mark.parametrize("policy", ["coerce", "evolve", "freeze"])
def test_decimal_widening_is_not_drift(policy):
    spec = _spec({"v": _decimal_field(DecimalDtype(6, 3))})
    out = _resolve(spec, ["v"], {"v": DecimalDtype(5, 2)}, _contract(policy))
    assert out.drift.type_mismatches == []
    same = _resolve(
        _spec({"v": _decimal_field(DecimalDtype(5, 2))}), ["v"], {"v": DecimalDtype(5, 2)}, _contract(policy),
    )
    assert same.drift.type_mismatches == []


def test_decimal_narrowing_follows_rounding_policy_and_freezes():
    spec = _spec({"v": _decimal_field(DecimalDtype(3, 1))})
    actual = {"v": DecimalDtype(5, 2)}
    out = _resolve(spec, ["v"], actual, _contract("coerce"))  # default policy rounds
    assert out.drift.type_mismatches[0].safety == "narrowing"
    with pytest.raises(DecimalConversionRequiredError):
        _resolve(
            _spec({"v": _decimal_field(DecimalDtype(3, 1), rounding="error")}), ["v"], actual, _contract("coerce"),
        )
    with pytest.raises(SchemaDriftError) as exc_info:
        _resolve(spec, ["v"], actual, _contract("freeze"))
    assert exc_info.value.drift.type_mismatches[0].safety == "narrowing"
    out = _resolve(spec, ["v"], actual, _contract("evolve"))
    assert out.emitted[0].type_action == "evolve"
    assert out.emitted[0].effective_type == DecimalDtype(5, 2)


def _fk_changes(child_declared, parent_type):
    spec = _spec({"c": FieldDefinition(type=UniversalType.ANY, dtype=child_declared)})
    fk = ForeignKey(fields=["c"], reference=ForeignKeyReference(resource="parent", fields=["id"]))
    out = resolve_conform_output(
        spec, available_columns=["c"], actual_dtypes=None, contract=_contract("coerce"),
        key_fks=[fk], key_resource_name="child", schema_of=lambda name: {"id": parent_type},
    )
    return out.drift.key_changes


def test_fk_flags_narrowing_not_lossy():
    narrowing = _fk_changes(DecimalDtype(5, 2), DecimalDtype(4, 2))
    assert [k.kind for k in narrowing] == ["fk_type_mismatch"]
    assert _fk_changes(MountainashDtype.I64, MountainashDtype.FP64) == []          # LOSSY: not flagged
    assert [k.kind for k in _fk_changes(MountainashDtype.I64, MountainashDtype.I32)] == ["fk_type_mismatch"]
    assert _fk_changes(DecimalDtype(5, 2), MountainashDtype.I64) == []             # mixed pairs stay unchecked
