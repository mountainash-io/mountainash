"""Tests for Validator — unified validation orchestrator."""
from __future__ import annotations

import pytest
import polars as pl
import mountainash as ma

from mountainash.datacontracts.validator import Validator
from mountainash.datacontracts.contract import BaseDataContract
from mountainash.typespec import FieldDefinition, UniversalType
from mountainash.datacontracts.rule import Rule
from mountainash.datacontracts.registry import RuleRegistry
from mountainash.datacontracts.result import ValidationResult


class TestValidatorContractOnly:
    """Validator with contract but no rules — column-level validation only."""

    def test_valid_data_passes(self, person_contract, valid_person_df):
        v = Validator(name="person", contract=person_contract)
        result = v.validate(valid_person_df)
        assert isinstance(result, ValidationResult)
        assert result.passes is True

    def test_invalid_data_fails(self, person_contract):
        df = pl.DataFrame({"name": ["a"], "age": [-1], "email": [None]})
        v = Validator(name="person", contract=person_contract)
        result = v.validate(df)
        assert result.passes is False
        assert result.processor is not None
        assert result.processor.failure_count() > 0

    def test_validator_name_in_result(self, person_contract, valid_person_df):
        v = Validator(name="my_validator", contract=person_contract)
        result = v.validate(valid_person_df)
        assert result.validator_name == "my_validator"


def test_coerce_false_still_applies_structural_conform():
    from mountainash.typespec import FieldDefinition, TableSchema
    from mountainash.typespec.universal_types import UniversalType

    class Contract(BaseDataContract):
        value: str = FieldDefinition(type=UniversalType.STRING, pattern="^.+$")

        class Config(BaseDataContract.Config):
            coerce = False

    Contract.__table_schema__ = TableSchema(
        fields={
            "value": FieldDefinition(
                type=UniversalType.INTEGER,
                rename_from="raw_value",
            )
        },
        fields_match="open",
    )

    result = Validator(
        name="contract",
        contract=Contract,
    ).validate(pl.DataFrame({"raw_value": ["1"]}))

    assert result.passes is False
    assert result._materialized_source.to_dict(as_series=False) == {"value": ["1"]}
    assert result.check_summaries["check_id"].to_list() == ["value_type_format"]


@pytest.mark.parametrize(
    "fields_match",
    ["open", "exact", "equal", "subset", "superset", "partial"],
)
@pytest.mark.parametrize("coerce", [True, False])
def test_validator_conforms_all_fields_match_modes(fields_match, coerce):
    from mountainash.typespec import FieldDefinition, TableSchema
    from mountainash.typespec.universal_types import UniversalType

    class Contract(BaseDataContract):
        value: object = FieldDefinition(type=UniversalType.ANY)

        class Config(BaseDataContract.Config):
            pass

    Contract.Config.coerce = coerce
    Contract.__table_schema__ = TableSchema(
        fields={"value": FieldDefinition(type=UniversalType.INTEGER)},
        fields_match=fields_match,
    )
    source = {"value": ["1"]}
    if fields_match in {"open", "subset", "partial"}:
        source["extra"] = [1]

    result = Validator(name="contract", contract=Contract).validate(
        pl.DataFrame(source),
    )

    assert result.passes is coerce
    if coerce:
        # Only a coerced integer column passes the plan's integer type-format check.
        assert result.check_summaries.filter(
            pl.col("check_id") == "value_type_format"
        )["status"].item() == "passed"
    else:
        # A failed run keeps its source for the processor.
        assert result._materialized_source["value"].to_list() == ["1"]




class TestValidatorWithRules:
    """Validator with contract + expression-based rules."""

    def test_rules_applied_and_checked(self, person_contract, person_rules):
        df = pl.DataFrame({"name": ["alice"], "age": [200], "email": [None]})
        v = Validator(name="person", contract=person_contract, rules=person_rules)
        result = v.validate(df)
        assert result.passes is False
        assert result.processor.passed_for_rule("age_under_150") is False

    def test_all_rules_pass(self, person_contract, person_rules, valid_person_df):
        v = Validator(name="person", contract=person_contract, rules=person_rules)
        result = v.validate(valid_person_df)
        assert result.passes is True

    def test_contract_not_mutated_by_rules(self, person_contract, person_rules, valid_person_df):
        v = Validator(name="person", contract=person_contract, rules=person_rules)
        v.validate(valid_person_df)
        # The original contract class should have no _check_ methods
        check_methods = [m for m in dir(person_contract) if m.startswith("_check_")]
        assert len(check_methods) == 0


class TestValidatorContextExclusions:
    """Rules excluded by context are not applied."""

    def test_excluded_rule_not_checked(self, person_contract):
        rules = RuleRegistry([
            Rule("strict_age", expr=ma.col("age").lt(50)),
        ])
        rules.exclude("strict_age", when={"mode": "lenient"})
        v = Validator(name="person", contract=person_contract, rules=rules)
        df = pl.DataFrame({"name": ["a"], "age": [100], "email": [None]})

        # Without exclusion context — rule applies, fails
        result = v.validate(df)
        assert result.passes is False

        # With exclusion context — rule excluded, passes
        result = v.validate(df, context={"mode": "lenient"})
        assert result.passes is True


class TestValidatorPrepare:
    """Validator with prepare callable for multi-source data."""

    def test_prepare_called_with_data(self, person_contract):
        called_with = []

        def my_prepare(data):
            called_with.append(data)
            return data["people"]

        v = Validator(name="person", contract=person_contract, prepare=my_prepare)
        data = {"people": pl.DataFrame({"name": ["a"], "age": [30], "email": [None]})}
        result = v.validate(data)
        assert result.passes is True
        assert len(called_with) == 1

    def test_prepare_not_called_when_none(self, person_contract, valid_person_df):
        v = Validator(name="person", contract=person_contract)
        result = v.validate(valid_person_df)
        assert result.passes is True


class TestValidatorQuick:
    """validate_quick fails on first error."""

    def test_quick_validation_passes(self, person_contract, valid_person_df):
        v = Validator(name="person", contract=person_contract)
        result = v.validate_quick(valid_person_df)
        assert result.passes is True

    def test_quick_validation_fails(self, person_contract):
        df = pl.DataFrame({"name": ["a"], "age": [-1], "email": [None]})
        v = Validator(name="person", contract=person_contract)
        result = v.validate_quick(df)
        assert result.passes is False


class TestValidatorPandasInput:
    """Validator accepts pandas DataFrames."""

    def test_pandas_input(self, person_contract):
        import pandas as pd
        pdf = pd.DataFrame({"name": ["a", "b"], "age": [10, 20], "email": ["x", None]})
        v = Validator(name="person", contract=person_contract)
        result = v.validate(pdf)
        assert result.passes is True


class TestValidatorProcessorWiring:

    def test_processor_receives_validator_name(self):

        class SimpleContract(BaseDataContract):
            age: int = FieldDefinition(type=UniversalType.INTEGER, minimum=0)

        validator = Validator(name="test_v", contract=SimpleContract)
        df = pl.DataFrame({"age": [-1, 5, 10]})
        result = validator.validate(df)
        assert result.passes is False
        assert result.processor is not None
        assert result.processor._validator_name == "test_v"

    def test_processor_receives_natural_key(self):

        class SimpleContract(BaseDataContract):
            age: int = FieldDefinition(type=UniversalType.INTEGER, minimum=0)

        validator = Validator(
            name="test_v", contract=SimpleContract, natural_key=["age"],
        )
        df = pl.DataFrame({"age": [-1, 5, 10]})
        result = validator.validate(df)
        assert result.processor is not None
        assert result.processor._natural_key == ["age"]

    def test_processor_receives_source_data(self):

        class SimpleContract(BaseDataContract):
            age: int = FieldDefinition(type=UniversalType.INTEGER, minimum=0)

        validator = Validator(name="test_v", contract=SimpleContract)
        df = pl.DataFrame({"age": [-1, 5, 10]})
        result = validator.validate(df)
        assert result.processor is not None
        assert result.processor._source_data is not None
        assert len(result.processor._source_data) == 3

    def test_processor_source_data_reflects_head_slice(self):

        class SimpleContract(BaseDataContract):
            age: int = FieldDefinition(type=UniversalType.INTEGER, minimum=0)

        validator = Validator(name="test_v", contract=SimpleContract)
        df = pl.DataFrame({"age": [-1, -2, -3, -4, -5]})
        result = validator.validate(df, head=2)
        assert result.processor is not None
        assert len(result.processor._source_data) == 2

class TestSeededSlice:
    """Seeded validation slices stay on backend and avoid vacuous passes."""

    def _contract(self):
        from mountainash.typespec import FieldDefinition, TableSchema
        from mountainash.typespec.universal_types import parse_universal

        spec = TableSchema(fields={
            "a": FieldDefinition(type=parse_universal("integer"), minimum=0),
        })
        return spec.to_contract(name="seeded_slice")

    @pytest.mark.parametrize("backend", ["polars", "pandas"])
    def test_seeded_validate_is_deterministic(self, backend):
        df = pl.DataFrame({"a": [i - 10 for i in range(100)]})
        if backend == "pandas":
            data = df.to_pandas()
        else:
            data = df
        contract = self._contract()
        first = contract.validate_datacontract(data, sample=20, random_seed=7)
        second = contract.validate_datacontract(data, sample=20, random_seed=7)
        assert first.passes == second.passes
        assert first.check_summaries.drop("elapsed").to_dicts() == second.check_summaries.drop("elapsed").to_dicts()
        assert first.failure_cases.to_dicts() == second.failure_cases.to_dicts()

    @pytest.mark.parametrize("method", ["validate_datacontract", "validate_datacontract_quick"])
    @pytest.mark.parametrize("backend_name", ["polars", "pandas", "ibis-duckdb", "ibis-sqlite"])
    def test_unseeded_sample_validates_exact_nonempty_slice(self, method, backend_name, backend_factory):
        data = backend_factory.create({"a": list(range(-30, 0))}, backend_name)
        result = getattr(self._contract(), method)(data, sample=1)
        assert result.passes is False
        assert {
            summary["total_rows"]
            for summary in result.check_summaries.to_dicts()
            if summary["total_rows"] is not None
        } == {1}
        assert result.failure_cases.height == 1

    @pytest.mark.parametrize("method", ["validate_datacontract", "validate_datacontract_quick"])
    @pytest.mark.parametrize("backend_name", ["ibis-duckdb", "ibis-sqlite"])
    def test_explicit_ibis_sample_seed_is_refused(self, method, backend_name, backend_factory):
        from mountainash.exceptions import BackendCapabilityError

        data = backend_factory.create({"a": [1, 2, 3]}, backend_name)
        with pytest.raises(BackendCapabilityError):
            getattr(self._contract(), method)(data, sample=1, random_seed=7)

    @pytest.mark.parametrize("method", ["validate_datacontract", "validate_datacontract_quick"])
    def test_unseeded_sample_and_processor_share_one_source_read(self, method):
        import ibis
        from mountainash.typespec import FieldDefinition, TableSchema
        from mountainash.typespec.universal_types import parse_universal

        reads = []

        def next_a():
            reads.append(len(reads) + 1)
            return -reads[-1]

        contract = TableSchema(
            fields={"a": FieldDefinition(type=parse_universal("integer"), minimum=0)},
            primary_key=["a"],
        ).to_contract(name="sample_source")
        con = ibis.duckdb.connect()
        try:
            con.con.create_function("next_a", next_a, [], "BIGINT", side_effects=True)
            source = con.sql("SELECT next_a() AS a FROM range(3)")
            before = con.list_tables()
            result = getattr(contract, method)(source, sample=3)
            assert result.passes is False
            assert reads == [1, 2, 3]
            assert result.failure_cases["a"].sort().to_list() == [-3, -2, -1]
            assert result.processor.pivot_all_fields()["a"].sort().to_list() == [-3, -2, -1]
            assert con.list_tables() == before
        finally:
            con.disconnect()


# --- Declaration ownership (item 137) ---------------------------------------

from fixtures.backend_registry import ALL_BACKENDS  # noqa: E402
from mountainash.typespec import FieldDefinition, TableSchema, UniversalType  # noqa: E402
from mountainash.validation.checks import RowRule  # noqa: E402


def _int_spec(type_=UniversalType.INTEGER):
    return TableSchema(fields={"value": FieldDefinition(type=type_)})


@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_validator_owns_custom_check_sequence(backend_name, backend_factory):
    spec = _int_spec()
    declared = [
        RowRule(id="under_five", expr=ma.col("value").lt(5)),
        RowRule(id="positive", expr=ma.col("value").gt(0)),
    ]

    class Contract(BaseDataContract):
        @classmethod
        def to_table_schema(cls):
            return spec

        @classmethod
        def to_checks(cls):
            return list(declared)

    old = Validator(name="old", contract=Contract)
    declared[:] = [declared[1]]
    new = Validator(name="new", contract=Contract)
    data = backend_factory.create({"value": [7]}, backend_name)
    for _ in range(2):
        result = old.validate(data, row_identity="none")
        assert result.check_summaries["check_id"].to_list() == ["under_five", "positive"]
        assert result.check_summaries["status"].to_list() == ["failed", "passed"]
        assert not result.passes
    assert new.validate(data, row_identity="none").passes


@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_validator_honours_hook_that_removes_reorders_and_appends(
    backend_name, backend_factory
):
    class Contract(BaseDataContract):
        value: int = FieldDefinition(type=UniversalType.INTEGER, minimum=0)

        @classmethod
        def to_checks(cls):
            native = super().to_checks()
            kept = [c for c in native if not c.id.endswith("_type_format")]
            return [
                RowRule(id="custom_fail", expr=ma.col("value").lt(5)),
                *reversed(kept),
            ]

    validator = Validator(name="hook", contract=Contract)
    data = backend_factory.create({"value": [7]}, backend_name)
    full = validator.validate(data, row_identity="none")
    ids = full.check_summaries["check_id"].to_list()
    assert ids[0] == "custom_fail"
    assert "value_type_format" not in ids
    quick = validator.validate_quick(data, row_identity="none")
    statuses = dict(
        zip(quick.check_summaries["check_id"], quick.check_summaries["status"])
    )
    assert statuses["custom_fail"] == "failed"
    assert not quick.passes


@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_prepare_cannot_change_acquired_schema(backend_name, backend_factory):
    spec = _int_spec()

    class Contract(BaseDataContract):
        @classmethod
        def to_table_schema(cls):
            return spec

        @classmethod
        def to_checks(cls):
            return [RowRule(id="is_seven", expr=ma.col("value").eq(7))]

    def prepare(data):
        object.__setattr__(spec.fields["value"], "type", UniversalType.STRING)
        return data

    data = backend_factory.create({"value": ["7"]}, backend_name)
    old = Validator(name="old", contract=Contract, prepare=prepare)
    assert old.validate(data, row_identity="none").passes
    # the edit made during prepare reaches only a newly built consumer
    assert spec.fields["value"].type == UniversalType.STRING
    assert old.validate(data, row_identity="none").passes


@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_config_coerce_edit_does_not_reach_existing_validator(
    backend_name, backend_factory
):
    spec = _int_spec()

    class Contract(BaseDataContract):
        class Config(BaseDataContract.Config):
            coerce = True

        @classmethod
        def to_table_schema(cls):
            return spec

    old = Validator(name="old", contract=Contract)
    Contract.Config.coerce = False
    new = Validator(name="new", contract=Contract)
    data = backend_factory.create({"value": ["7"]}, backend_name)
    assert old.validate(data, row_identity="none").passes
    assert not new.validate(data, row_identity="none").passes


def test_config_name_edit_reaches_only_new_validator():
    class Contract(BaseDataContract):
        value: int = FieldDefinition(type=UniversalType.INTEGER)

        class Config(BaseDataContract.Config):
            name = "first"

    old = Validator(name="v", contract=Contract)
    Contract.Config.name = "second"
    new = Validator(name="v", contract=Contract)
    frame = pl.DataFrame({"value": [1]})
    assert old.validate(frame).datacontract_name == "first"
    assert new.validate(frame).datacontract_name == "second"


def test_natural_key_edits_reach_only_new_validators():
    class Contract(BaseDataContract):
        id: int = FieldDefinition(type=UniversalType.INTEGER)
        other: int = FieldDefinition(type=UniversalType.INTEGER)

        class Config(BaseDataContract.Config):
            natural_key = ["id"]

    explicit = ["other"]
    old_config = Validator(name="c", contract=Contract)
    old_explicit = Validator(name="e", contract=Contract, natural_key=explicit)
    Contract.Config.natural_key.append("other")
    explicit[:] = ["id"]
    new_config = Validator(name="c2", contract=Contract)
    frame = pl.DataFrame({"id": [1, 2], "other": [5, 6]})
    assert old_config.validate(frame).identity.key_fields == ("id",)
    assert old_explicit.validate(frame).identity.key_fields == ("other",)
    assert new_config.validate(frame).identity.key_fields == ("id", "other")
    empty = Validator(name="empty", contract=Contract, natural_key=[])
    assert empty.validate(frame).identity.key_fields == ("id", "other")


def test_contextual_threshold_stays_per_call():
    class NoCopy:
        def __deepcopy__(self, memo):
            raise AssertionError("callbacks must not be copied")

        def __call__(self, data, context=None):
            return data

    class Contract(BaseDataContract):
        value: int = FieldDefinition(type=UniversalType.INTEGER)

    validator = Validator(name="ctx", contract=Contract, prepare=NoCopy())
    assert validator.validate(pl.DataFrame({"value": [1]}), context={"t": 10}).passes
    assert validator.validate(pl.DataFrame({"value": [1]}), context={"t": 5}).passes


def test_duplicate_check_id_surfaces_before_prepare_runs():
    from mountainash.validation.errors import CheckDeclarationError

    calls: list[str] = []

    class Contract(BaseDataContract):
        value: int = FieldDefinition(type=UniversalType.INTEGER)

        @classmethod
        def to_checks(cls):
            return [RowRule(id="dup", expr=ma.col("value").gt(0))]

    registry = RuleRegistry([Rule("dup", expr=ma.col("value").gt(0))])
    validator = Validator(
        name="d",
        contract=Contract,
        rules=registry,
        prepare=lambda data: calls.append("prepared") or data,
    )
    with pytest.raises(CheckDeclarationError):
        validator.validate(pl.DataFrame({"value": [1]}))
    assert calls == []


@pytest.mark.parametrize("method", ["validate", "validate_quick"])
def test_shared_conform_failure_returns_error_summaries(
    method, backend_name, backend_factory, person_contract,
):
    """An undeclared column under exact field matching fails the shared
    conform. The validator reports it as per-check error summaries instead
    of raising while building the diagnostic processor (backlog 249)."""
    data = backend_factory.create(
        {"name": ["alice"], "age": [30], "email": ["a@b.com"], "undeclared": [1]},
        backend_name,
    )
    result = getattr(Validator(name="person", contract=person_contract), method)(data)

    assert result.passes is False
    summaries = result.check_summaries.to_dicts()
    assert summaries
    assert {summary["status"] for summary in summaries} == {"error"}
    assert all("ExactFieldsMismatchError" in summary["error"] for summary in summaries)
    assert result.processor is not None
    assert result.processor.failure_count() == 0
