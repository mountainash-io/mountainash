"""The local validation view is built only when a consumer needs it (249 F1)."""
import pytest

import mountainash as ma
import mountainash.relations.core.logical_snapshot as logical_snapshot
from fixtures.backend_registry import ALL_BACKENDS
from mountainash.validation import (
    RelationRule,
    RowRule,
    ScalarRule,
    ValidationRunner,
    ValueRule,
)
from mountainash.validation.checks import ValueValidatorKey
from mountainash.validation.identity import RowIdentity

DATA = {"id": [1, 2, 3, 4], "x": [1, -2, -3, -4]}


@pytest.fixture
def builds(monkeypatch):
    seen = {"n": 0}
    original = logical_snapshot.logical_terminal_snapshot

    def counted(*args, **kwargs):
        seen["n"] += 1
        return original(*args, **kwargs)

    monkeypatch.setattr(logical_snapshot, "logical_terminal_snapshot", counted)
    return seen


def _unique(check_id, field):
    return ValueRule(id=check_id, validator=ValueValidatorKey.UNIQUE, fields=(field,), options={})


def _native_checks():
    return [
        RowRule(id="pos", expr=ma.col("x") > 0, fields=["x"]),
        ScalarRule(id="has_rows", expr=ma.count_records() > 0),
        RelationRule(id="neg", plan=lambda rel: rel.filter(ma.col("x") < 0)),
    ]


def _statuses(result):
    return dict(result.check_summaries.select("check_id", "status").rows())


@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
@pytest.mark.parametrize("identity", [None, RowIdentity("row_number")])
def test_native_checks_build_no_view(backend_name, identity, builds, backend_factory):
    source = ma.relation(backend_factory.create(DATA, backend_name))
    result = ValidationRunner().validate_relation(
        source, _native_checks(), identity=identity, failure_sample=1,
    )
    assert builds["n"] == 0
    assert _statuses(result) == {"pos": "failed", "has_rows": "passed", "neg": "failed"}
    assert result.check_summaries.filter(ma_pl_col_eq("check_id", "pos"))["fail_count"].item() == 3
    per_check = result.failure_cases.group_by("check_id").len()
    assert all(n <= 1 for n in per_check["len"].to_list())
    assert result._materialized_source is None


def ma_pl_col_eq(name, value):
    import polars as pl

    return pl.col(name) == value


@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_value_rules_share_one_build(backend_name, builds, backend_factory):
    source = ma.relation(backend_factory.create({"id": [1, 2, 2], "x": [1, 2, 3]}, backend_name))
    checks = [*_native_checks(), _unique("u_id", "id"), _unique("u_x", "x")]
    result = ValidationRunner().validate_relation(source, checks)
    assert builds["n"] == 1
    assert _statuses(result)["u_id"] == "failed"
    assert _statuses(result)["u_x"] == "passed"


@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_transported_required_builds_view(backend_name, builds, backend_factory):
    from mountainash.datacontracts.compiler import compile_datacontract
    from mountainash.typespec.spec import FieldDefinition, TableSchema
    from mountainash.typespec.universal_types import UniversalType

    plan = compile_datacontract(TableSchema(fields={
        "payload": FieldDefinition(type=UniversalType.OBJECT, required=True),
    }))
    source = ma.relation(backend_factory.create({"payload": ['{"a": 1}', None]}, backend_name))
    result = ValidationRunner().validate_relation(source, plan=plan)
    assert builds["n"] == 1
    assert _statuses(result)["payload__not_null"] == "failed"


@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_foreign_key_builds_child_and_parent_views(backend_name, builds, backend_factory):
    from mountainash.relations.dag.dag import RelationDAG
    from mountainash.validation import ForeignKeyRule

    dag = RelationDAG()
    dag.add("customers", ma.relation(backend_factory.create({"id": [1, 2]}, backend_name)))
    dag.add("orders", ma.relation(backend_factory.create({"customer_id": [1, 3]}, backend_name)))
    fk = ForeignKeyRule(
        id="fk", child="orders", parent="customers",
        child_fields=["customer_id"], parent_fields=["id"],
    )
    result = ValidationRunner().validate_dag(dag, {"orders": [fk]})
    fk_summary = result.fk_result.check_summaries.row(0, named=True)
    assert (fk_summary["status"], fk_summary["fail_count"]) == ("failed", 1)  # orphan 3
    assert builds["n"] == 2


def test_view_build_failure_is_scoped_and_memoised(monkeypatch):
    import polars as pl

    attempts = {"n": 0}

    def failing(*_args, **_kwargs):
        attempts["n"] += 1
        raise RuntimeError("view build failed")

    monkeypatch.setattr(logical_snapshot, "logical_terminal_snapshot", failing)
    checks = [*_native_checks(), _unique("u_id", "id"), _unique("u_x", "x")]
    result = ValidationRunner().validate_relation(ma.relation(pl.DataFrame(DATA)), checks)
    statuses = _statuses(result)
    assert statuses["u_id"] == statuses["u_x"] == "error"
    assert {statuses[c] for c in ("pos", "has_rows", "neg")} <= {"passed", "failed"}
    assert attempts["n"] == 1


# -- native ground truth: Polars + Ibis-DuckDB (375 style) -------------------

import ibis  # noqa: E402
import polars as pl  # noqa: E402


@pytest.fixture
def native_truth(monkeypatch):
    """Native work: Polars collects, DuckDB queries, and owned copies (CREATE TABLE AS)."""
    from ibis.backends.duckdb import Backend as DuckDB

    import mountainash.relations.core.owned_copy as owned_copy

    truth = {"n": 0}
    orig_collect, orig_rel = pl.LazyFrame.collect, DuckDB._to_duckdb_relation
    orig_copy = owned_copy.owned_ibis_table

    def collect(self, *a, **k):
        truth["n"] += 1
        return orig_collect(self, *a, **k)

    def rel(self, *a, **k):
        truth["n"] += 1
        return orig_rel(self, *a, **k)

    def copy(expr):
        truth["n"] += 1
        return orig_copy(expr)

    monkeypatch.setattr(pl.LazyFrame, "collect", collect)
    monkeypatch.setattr(DuckDB, "_to_duckdb_relation", rel)
    monkeypatch.setattr(owned_copy, "owned_ibis_table", copy)
    return truth


def _native(kind, data):
    if kind == "polars":
        return pl.DataFrame(data)
    return ibis.duckdb.connect().create_table("t", pl.DataFrame(data).to_arrow())


@pytest.mark.parametrize("kind", ["polars", "duckdb"])
@pytest.mark.parametrize("with_value_rule", [False, True])
def test_ground_truth(kind, with_value_rule, native_truth, builds):
    checks = [RowRule(id="pos", expr=ma.col("x") > 0)]
    if with_value_rule:
        checks.append(_unique("u_id", "id"))
    source = ma.relation(_native(kind, DATA))
    native_truth["n"] = 0
    with ma.observe_executions() as obs:
        ValidationRunner().validate_relation(source, checks)
    assert obs.total == native_truth["n"]
    assert builds["n"] == (1 if with_value_rule else 0)


@pytest.mark.parametrize("kind", ["polars", "duckdb"])
def test_captured_source_is_not_read(kind, native_truth, builds):
    captured = ma.relation(_native(kind, DATA)).snapshot()
    native_truth["n"] = 0
    with ma.observe_executions() as obs:
        result = ValidationRunner().validate_relation(captured, [RowRule(id="pos", expr=ma.col("x") > 0)])
    assert builds["n"] == 0
    assert result.execution_counts["source_prepare"] == 0
    assert obs.total == native_truth["n"]


# -- keyed identity (Task 2) -------------------------------------------------

KEYED = RowIdentity("keyed", ("scope", "uuid"))


@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
@pytest.mark.parametrize(
    "data, expected",
    [
        ({"scope": ["a", "a", "b"], "uuid": [1, 2, 1]},
         {"null_key_rows": 0, "unknown_key_rows": 0, "duplicate_key_tuples": 0}),
        ({"scope": ["a", "a", "b", "b", "b"], "uuid": [1, 1, 2, 2, 2]},
         {"null_key_rows": 0, "unknown_key_rows": 0, "duplicate_key_tuples": 2}),
        ({"scope": ["a", None, "b", "b"], "uuid": [1, 1, None, 3]},
         {"null_key_rows": 2, "unknown_key_rows": 0, "duplicate_key_tuples": 0}),
    ],
    ids=["valid", "duplicates", "partial_null_composite"],
)
def test_native_keyed_identity(backend_name, data, expected, builds, backend_factory):
    source = ma.relation(backend_factory.create(data, backend_name))
    result = ValidationRunner().validate_relation(
        source, [RowRule(id="any", expr=ma.col("uuid").is_null() | (ma.col("uuid") > 0))],
        identity=KEYED, allow_imperfect_key=True,
    )
    assert result.identity_diagnostics == expected
    assert builds["n"] == 0


@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_native_keyed_identity_refuses_imperfect_key(backend_name, backend_factory):
    from mountainash.validation.errors import IdentityInvalidError

    source = ma.relation(backend_factory.create({"scope": ["a", "a"], "uuid": [1, 1]}, backend_name))
    with pytest.raises(IdentityInvalidError, match="0 null-key rows, 0 unknown-key rows, 1 duplicate key tuples"):
        ValidationRunner().validate_relation(source, identity=KEYED)


@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_native_keyed_identity_missing_key_field(backend_name, backend_factory):
    from mountainash.validation.errors import IdentityInvalidError

    source = ma.relation(backend_factory.create({"scope": ["a"]}, backend_name))
    with pytest.raises(IdentityInvalidError, match="key fields missing from data"):
        ValidationRunner().validate_relation(source, identity=KEYED)


def _structured(data):
    from mountainash.typespec.spec import FieldDefinition, TableSchema
    from mountainash.typespec.universal_types import UniversalType

    spec = TableSchema(fields_match="open", fields={"meta": FieldDefinition(type=UniversalType.OBJECT)})
    return ma.relation(pl.DataFrame(data)).conform(spec, contract={"data_type": "coerce"})


def test_keyed_identity_with_structured_plans_stays_local(builds):
    result = ValidationRunner().validate_relation(
        _structured({"scope": ["a", "a"], "uuid": [1, 2], "meta": ["{}", "{}"]}),
        identity=KEYED,
    )
    assert builds["n"] == 1
    assert result.identity_diagnostics["duplicate_key_tuples"] == 0


def test_identity_view_failure_errors_every_check(monkeypatch):
    def failing(*_args, **_kwargs):
        raise RuntimeError("view build failed")

    monkeypatch.setattr(logical_snapshot, "logical_terminal_snapshot", failing)
    result = ValidationRunner().validate_relation(
        _structured({"scope": ["a"], "uuid": [1], "meta": ["{}"]}),
        _native_checks(), identity=KEYED,
    )
    statuses = dict(result.check_summaries.select("check_id", "status").rows())
    assert statuses == {"__identity__": "error", "pos": "error", "has_rows": "error", "neg": "error"}
    assert all("view build failed" in e for e in result.check_summaries["error"])


def test_identity_failure_blocks_a_run_without_checks(monkeypatch):
    def failing(*_args, **_kwargs):
        raise RuntimeError("view build failed")

    monkeypatch.setattr(logical_snapshot, "logical_terminal_snapshot", failing)
    result = ValidationRunner().validate_relation(
        _structured({"scope": ["a"], "uuid": [1], "meta": ["{}"]}), identity=KEYED,
    )
    assert not result.passes
    assert result.check_summaries["check_id"].to_list() == ["__identity__"]


@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_native_keyed_identity_key_named_like_the_count_alias(backend_name, backend_factory):
    data = {"__ma_key_rows__": [1, 1, 2], "v": [1, 2, 3]}
    source = ma.relation(backend_factory.create(data, backend_name))
    result = ValidationRunner().validate_relation(
        source, identity=RowIdentity("keyed", ("__ma_key_rows__",)), allow_imperfect_key=True,
    )
    assert result.identity_diagnostics["duplicate_key_tuples"] == 1


def test_dag_consumer_view_failure_is_scoped(monkeypatch):
    from mountainash.relations.dag.dag import RelationDAG

    def failing(*_args, **_kwargs):
        raise RuntimeError("view build failed")

    monkeypatch.setattr(logical_snapshot, "logical_terminal_snapshot", failing)
    dag = RelationDAG()
    dag.add("r", ma.relation(pl.DataFrame(DATA)))
    result = ValidationRunner().validate_dag(dag, {"r": [*_native_checks(), _unique("u_id", "id")]})
    statuses = _statuses(result.results["r"])
    assert statuses["u_id"] == "error"
    assert {statuses[c] for c in ("pos", "has_rows", "neg")} <= {"passed", "failed"}


def test_requested_source_is_not_built_for_a_passing_run(builds):
    result = ValidationRunner().validate_relation(
        ma.relation(pl.DataFrame({"x": [1, 2]})), [RowRule(id="pos", expr=ma.col("x") > 0)],
        _retain_source_on_failure=True,
    )
    assert result.passes
    assert builds["n"] == 0
    assert result._materialized_source is None


def test_failure_rows_are_bounded_when_transferred(monkeypatch):
    from mountainash.relations.core.relation_api.relation import Relation

    heights = []
    original = Relation._to_polars

    def recording(self, *args, **kwargs):
        frame = original(self, *args, **kwargs)
        heights.append(frame.height)
        return frame

    monkeypatch.setattr(Relation, "_to_polars", recording)
    source = ma.relation(pl.DataFrame({"x": [-1] * 100}))
    result = ValidationRunner().validate_relation(
        source, [RowRule(id="pos", expr=ma.col("x") > 0, fields=["x"])], failure_sample=1,
    )
    assert result.check_summaries["fail_count"].item() == 100
    assert heights and max(heights) <= 1  # one outcome-count row; one sampled failure row


def test_dag_identity_view_failure_errors_the_resource(monkeypatch):
    from mountainash.relations.dag.dag import RelationDAG

    def failing(*_args, **_kwargs):
        raise RuntimeError("view build failed")

    monkeypatch.setattr(logical_snapshot, "logical_terminal_snapshot", failing)
    dag = RelationDAG()
    dag.add("r", _structured({"scope": ["a"], "uuid": [1], "meta": ["{}"]}))
    result = ValidationRunner().validate_dag(
        dag, {"r": _native_checks()}, identity_by_resource={"r": KEYED},
    )
    resource = result.results["r"]
    assert not resource.passes
    assert set(resource.check_summaries["status"].to_list()) == {"error"}


# -- Validator source on failure (Task 2) -------------------------------------

def _contract():
    from mountainash.datacontracts.contract import BaseDataContract
    from mountainash.typespec import FieldDefinition, UniversalType

    class Contract(BaseDataContract):
        age: int = FieldDefinition(type=UniversalType.INTEGER, minimum=0)

    return Contract


def test_passing_validator_keeps_no_source():
    from mountainash.datacontracts import Validator

    result = Validator(name="v", contract=_contract()).validate(pl.DataFrame({"age": [1, 2]}))
    assert result.passes
    assert result._materialized_source is None


def test_validator_source_build_failure_keeps_result(monkeypatch):
    from mountainash.datacontracts import Validator
    from mountainash.validation.runner import ValidationRunner as Runner

    def failing(_self):
        raise RuntimeError("source build failed")

    validator = Validator(name="v", contract=_contract())
    expected = validator.validate(pl.DataFrame({"age": [-1, 2]}))
    monkeypatch.setattr(Runner, "_retained_source", failing)
    result = validator.validate(pl.DataFrame({"age": [-1, 2]}))
    assert not result.passes
    assert result.check_summaries.drop("elapsed").equals(expected.check_summaries.drop("elapsed"))
    assert result._materialized_source is None
