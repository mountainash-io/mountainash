"""Declared THROW result protection in relation select/with_columns (backlog 408)."""
from __future__ import annotations

from collections import Counter

import narwhals as nw
import polars as pl
import pytest

import mountainash as ma
from mountainash.core.types import BackendCapabilityError
from mountainash.relations.core.result_protection import MARKER_TOKEN

from fixtures.backend_helpers import BackendResultHelper
from fixtures.backend_registry import ALL_BACKENDS
from fixtures.xsd_protection_routes import ENGINE_RAISES, EXECUTES_THROW, NARWHALS_PROTECTED, PROTECTED

ALIAS = f"__ma_residue_protect_{MARKER_TOKEN}_0_0"  # the first marker alias the visitor allocates

CALLS = {
    "duration": lambda **kw: ma.col("v").dt.parse_xsd_duration(field_name="v", **kw),
    "year": lambda **kw: ma.col("v").dt.parse_xsd_partial_date(kind="year", field_name="v", **kw),
    "yearmonth": lambda **kw: ma.col("v").dt.parse_xsd_partial_date(kind="yearmonth", field_name="v", **kw),
}
# (call id, invalid-bearing values, valid values with a null)
OPERATIONS = [
    pytest.param(CALLS["duration"], ["P1D", "bogus", None], id="duration"),
    pytest.param(CALLS["year"], ["2024", "bogus", None], id="year"),
    pytest.param(CALLS["yearmonth"], ["2024-01", "bogus", None], id="yearmonth"),
]
VALID_OPERATIONS = [
    pytest.param(CALLS["duration"], ["P1D", "P1D", None], id="duration"),
    pytest.param(CALLS["year"], ["2024", "2024", None], id="year"),
    pytest.param(CALLS["yearmonth"], ["2024-01", "2024-01", None], id="yearmonth"),
]
DURATION = lambda **kw: ma.col("v").dt.parse_xsd_duration(field_name="v", **kw)
BAD = {"v": ["P1D", "bogus", None], "k": [1, 2, 3]}
GOOD = {"v": ["P1D", "P2D", None], "k": [1, 2, 3]}


def raises_for_invalid(backend_name):
    """The error an invalid throw-mode lexical raises on this route."""
    return pytest.raises(pl.exceptions.PolarsError if backend_name in ENGINE_RAISES else BackendCapabilityError)


def _bag(rows):
    return Counter(tuple(row.items()) for row in rows)


def _native_names(native):
    collect_schema = getattr(native, "collect_schema", None)
    return list(collect_schema().names()) if callable(collect_schema) else list(native.columns)


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
@pytest.mark.parametrize("make_call,values", OPERATIONS)
@pytest.mark.parametrize("verb", ["with_columns", "select"])
def test_invalid_throw_lexical_is_never_silent(backend_name, backend_factory, make_call, values, verb):
    rel = ma.relation(backend_factory.create({"v": values, "k": [1, 2, 3]}, backend_name))
    with raises_for_invalid(backend_name) as raised:
        getattr(rel, verb)(make_call().alias("x")).to_dicts()
    assert "bogus" not in str(raised.value)  # a raw value never reaches the message


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", PROTECTED)
def test_error_names_the_declared_field(backend_name, backend_factory):
    rel = ma.relation(backend_factory.create(BAD, backend_name))
    with pytest.raises(BackendCapabilityError) as raised:
        rel.with_columns(DURATION().alias("x")).to_dicts()
    assert raised.value.context["field_name"] == "v"


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", EXECUTES_THROW)
@pytest.mark.parametrize("make_call,valid", VALID_OPERATIONS)
def test_valid_and_null_input_is_unchanged_and_markers_do_not_leak(backend_name, backend_factory, make_call, valid):
    rel = ma.relation(backend_factory.create({"v": valid, "k": [1, 2, 3]}, backend_name))
    rows = rel.with_columns(make_call().alias("x")).to_dicts()
    assert [r["x"] for r in rows] == valid and list(rows[0]) == ["v", "k", "x"]
    rows = rel.select(make_call().alias("x"), "k").to_dicts()
    assert [r["x"] for r in rows] == valid and list(rows[0]) == ["x", "k"]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
@pytest.mark.parametrize("make_call,values", OPERATIONS)
def test_explicit_null_failure_behavior_is_not_protected(backend_name, backend_factory, make_call, values):
    rel = ma.relation(backend_factory.create({"v": values, "k": [1, 2, 3]}, backend_name))
    rows = rel.with_columns(make_call(failure_behavior=ma.CaseFailureBehaviour.NULL).alias("x")).to_dicts()
    assert [r["x"] for r in rows] == [values[0], None, None]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", EXECUTES_THROW)
@pytest.mark.parametrize("shape", ["wrapper", "overwrite", "window"])
def test_check_sits_on_the_call_not_on_the_output(backend_name, backend_factory, shape):
    build = {
        "wrapper": lambda: ma.coalesce(DURATION(), ma.lit("fallback")).alias("w"),  # output is never null
        "overwrite": lambda: DURATION().alias("v"),                                 # replaces the marker's input column
        "window": lambda: DURATION().max().over("k").alias("m"),
    }[shape]
    with raises_for_invalid(backend_name):
        ma.relation(backend_factory.create(BAD, backend_name)).with_columns(build()).to_dicts()


def _outcome(run):
    """Rows (as a bag) or the exception type: protection must not change either."""
    try:
        return ("rows", _bag(run()))
    except Exception as error:  # noqa: BLE001 - the unprotected baseline may legitimately fail on a route
        return ("error", type(error))


# (id, projection builder, routes it applies to, which input must raise: "data" = the invalid frame,
# "always" = the expression itself is invalid, "never" = the expression is valid)
REDUCING = [
    ("aggregate-only", lambda p: [p.max().alias("m")], PROTECTED, "data"),
    ("sum-and-aggregate", lambda p: [ma.col("k").sum().alias("s"), p.max().alias("m")], PROTECTED, "data"),
    ("row-and-sum", lambda p: [p.alias("x"), ma.col("k").sum().alias("s")], PROTECTED, "data"),
    ("windowed", lambda p: [p.max().over("k").alias("m")], PROTECTED, "data"),
    # Already-scalar marker conditions must not be reduced again (BOOL_OR of a scalar is an Ibis error).
    ("aggregate-input", lambda p: [ma.col("v").max().dt.parse_xsd_duration(field_name="v").alias("x")], PROTECTED, "data"),
    ("constant-and-count", lambda p: [ma.lit("P1D").dt.parse_xsd_duration(field_name="v").alias("x"), ma.len().alias("n")], PROTECTED, "never"),
    ("constant-invalid-and-count", lambda p: [ma.lit("bogus").dt.parse_xsd_duration(field_name="v").alias("x"), ma.len().alias("n")], PROTECTED, "always"),
    # The call's input aggregates inside the window: the marker must keep the enclosing .over(...).
    ("windowed-input", lambda p: [ma.col("v").max().dt.parse_xsd_duration(field_name="v").over("k").alias("x")], PROTECTED, "data"),
    # Native expressions carry their shape in the compiled native, not in the AST.
    ("native-count", lambda p: [p.max().alias("m"), ma.native(nw.len()).alias("n")], NARWHALS_PROTECTED, "data"),
    ("native-computed-aggregate", lambda p: [p.max().alias("m"), ma.native(nw.col("k").sum() + 1).alias("n")], NARWHALS_PROTECTED, "data"),
    ("native-scalar-input", lambda p: [ma.native(nw.col("v").max()).dt.parse_xsd_duration(field_name="v").alias("x")], NARWHALS_PROTECTED, "data"),
    ("native-row", lambda p: [p.max().alias("m"), ma.native(nw.col("k")).alias("n")], NARWHALS_PROTECTED, "data"),
    ("row-and-native-count", lambda p: [p.alias("x"), ma.native(nw.len()).alias("n")], NARWHALS_PROTECTED, "data"),
]
SHAPE_CASES = [
    pytest.param(backend, build, raises, id=f"{case_id}-{backend}")
    for case_id, build, routes, raises in REDUCING
    for backend in routes
]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", PROTECTED)
@pytest.mark.parametrize("verb", ["select", "with_columns"])
def test_window_keeps_the_marker_per_partition(backend_name, backend_factory, verb):
    # The invalid value is not the global maximum: a marker that lost its .over("k") evaluates the
    # input aggregate globally, sees "P1D", and stays silent.
    windowed = lambda: ma.col("v").max().dt.parse_xsd_duration(field_name="v").over("k").alias("x")
    rel = ma.relation(backend_factory.create({"v": ["P1D", "A", None], "k": [1, 2, 3]}, backend_name))
    with pytest.raises(BackendCapabilityError):
        getattr(rel, verb)(windowed()).to_dicts()


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", PROTECTED)
@pytest.mark.parametrize("verb", ["select", "with_columns"])
@pytest.mark.parametrize("order", ["k-first", "j-first"])
@pytest.mark.parametrize("bad_context", ["k", "j"])
def test_one_node_under_two_windows_is_checked_in_each(backend_name, backend_factory, verb, order, bad_context):
    # The same parse node reused under .over("k") and .over("j"): only one partitioning exposes the
    # invalid value (the other sees a valid group maximum), so each context needs its own marker.
    call = ma.col("v").max().dt.parse_xsd_duration(field_name="v")
    k_out, j_out = call.over("k").alias("x"), call.over("j").alias("y")
    data = {"v": ["P1D", "A", None], "k": [1, 2, 3], "j": [1, 1, 1]}
    if bad_context == "j":
        data["k"], data["j"] = [1, 1, 1], [1, 2, 3]
    outputs = [k_out, j_out] if order == "k-first" else [j_out, k_out]
    rel = ma.relation(backend_factory.create(data, backend_name))
    with pytest.raises(BackendCapabilityError):
        getattr(rel, verb)(*outputs).to_dicts()


NESTED = {
    "two": lambda c: c.over("k").over("j"),
    "three": lambda c: c.over("k").over("j").over("m"),
    "ordered": lambda c: c.over("k", order_by="o").over("j", order_by="o"),
}
# (nesting, the one partition column that separates the invalid row from the valid group maximum)
NESTED_CASES = [
    pytest.param(nest, distinct, id=f"{nest}-{distinct}")
    for nest, columns in (("two", "kj"), ("three", "kjm"), ("ordered", "kj"))
    for distinct in columns
]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", PROTECTED)
@pytest.mark.parametrize("verb", ["select", "with_columns"])
@pytest.mark.parametrize("nest,distinct", NESTED_CASES)
def test_every_enclosing_window_reaches_the_marker(backend_name, backend_factory, verb, nest, distinct):
    # Nested .over() keeps every partitioning in the user's expression, so the marker must too. Some
    # routes cannot compile a nested window at all (pre-existing): protection then changes nothing.
    outputs = lambda: [NESTED[nest](ma.col("v").max().dt.parse_xsd_duration(field_name="v")).alias("x")]
    columns = {"k": [1, 1, 1], "j": [1, 1, 1], "m": [1, 1, 1], "o": [1, 2, 3]}
    columns[distinct] = [1, 2, 3]
    run = lambda v: getattr(ma.relation(backend_factory.create({"v": v, **columns}, backend_name)), verb)(*outputs()).to_dicts()
    good, bad = ["P1D", "P1D", None], ["P1D", "A", None]
    with ma.capability_policy(ma.CapabilityPolicy.trusted()):
        unprotected_good, unprotected_bad = _outcome(lambda: run(good)), _outcome(lambda: run(bad))
    assert _outcome(lambda: run(good)) == unprotected_good
    if unprotected_bad[0] == "rows":
        with pytest.raises(BackendCapabilityError):
            run(bad)
    else:
        assert _outcome(lambda: run(bad)) == unprotected_bad


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name,build,raises", SHAPE_CASES)
@pytest.mark.parametrize("verb", ["select", "with_columns"])
def test_projection_shape_is_unchanged_by_protection(backend_name, backend_factory, build, raises, verb):
    good = ma.relation(backend_factory.create(GOOD, backend_name))
    run = lambda: getattr(good, verb)(*build(DURATION())).to_dicts()
    with ma.capability_policy(ma.CapabilityPolicy.trusted()):
        unprotected = _outcome(run)
    if raises == "always":
        if unprotected[0] == "rows":  # silent without protection
            with pytest.raises(BackendCapabilityError):
                run()
        else:  # the route cannot compile a literal parse input at all (pre-existing); protection changes nothing
            assert _outcome(run) == unprotected
        return
    assert _outcome(run) == unprotected
    if raises == "data" and unprotected[0] == "rows":
        with pytest.raises(BackendCapabilityError):
            getattr(ma.relation(backend_factory.create(BAD, backend_name)), verb)(*build(DURATION())).to_dicts()


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", PROTECTED)
def test_trusted_policy_switches_protection_off_and_debugging_keeps_it(backend_name, backend_factory):
    rel = ma.relation(backend_factory.create(BAD, backend_name))
    with ma.capability_policy(ma.CapabilityPolicy.trusted()):
        rows = rel.with_columns(DURATION().alias("x")).to_dicts()
    assert [r["x"] for r in rows] == ["P1D", None, None] and list(rows[0]) == ["v", "k", "x"]
    with ma.capability_policy(ma.CapabilityPolicy.native_debugging()), pytest.raises(BackendCapabilityError):
        rel.with_columns(DURATION().alias("x")).to_dicts()


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", PROTECTED)
def test_schema_compile_and_explain_expose_no_marker(backend_name, backend_factory):
    rel = ma.relation(backend_factory.create(BAD, backend_name)).with_columns(DURATION().alias("x"))
    assert rel.columns == ["v", "k", "x"] and list(rel.schema) == ["v", "k", "x"]
    assert _native_names(rel.compile()) == ["v", "k", "x"]  # COMPILE returns the native plan: unprotected, documented
    assert str(rel.explain())


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", PROTECTED)
def test_marker_alias_never_collides_with_input_or_alias_names(backend_name, backend_factory):
    rel = ma.relation(backend_factory.create({**GOOD, ALIAS: ["a", "b", "c"]}, backend_name))
    rows = rel.with_columns(DURATION().alias("x")).to_dicts()
    assert [r[ALIAS] for r in rows] == ["a", "b", "c"] and list(rows[0]) == ["v", "k", ALIAS, "x"]
    out = ma.relation(backend_factory.create(GOOD, backend_name)).with_columns(DURATION().alias(ALIAS)).to_dicts()
    assert [r[ALIAS] for r in out] == ["P1D", "P2D", None] and list(out[0]) == ["v", "k", ALIAS]
    with pytest.raises(BackendCapabilityError):
        ma.relation(backend_factory.create({**BAD, ALIAS: ["a", "b", "c"]}, backend_name)).with_columns(DURATION().alias("x")).to_dicts()


NATIVE_OUTPUTS = [
    # (id, native output, the name it emits)
    pytest.param(lambda: ma.native(nw.lit("keep")).alias(ALIAS), ALIAS, id="alias-over-native"),
    pytest.param(lambda: ma.native(nw.lit("keep").alias("__ma_residue_protect_0_0")), "__ma_residue_protect_0_0", id="legacy-name-inside-native"),
]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", NARWHALS_PROTECTED)
@pytest.mark.parametrize("make_native,name", NATIVE_OUTPUTS)
@pytest.mark.parametrize("verb", ["with_columns", "select"])
def test_marker_alias_never_collides_with_native_output_names(backend_name, backend_factory, make_native, name, verb):
    # Only an alias the AST declares can be reserved by name; the per-process token makes any other
    # name unreachable by accident. Exact surviving columns and values are asserted.
    rel = ma.relation(backend_factory.create(GOOD, backend_name))
    rows = getattr(rel, verb)(DURATION().alias("x"), make_native()).to_dicts()
    assert [r["x"] for r in rows] == ["P1D", "P2D", None]
    assert [r[name] for r in rows] == ["keep"] * 3
    assert list(rows[0]) == (["v", "k", "x", name] if verb == "with_columns" else ["x", name])
    with pytest.raises(BackendCapabilityError):
        getattr(ma.relation(backend_factory.create(BAD, backend_name)), verb)(DURATION().alias("x"), make_native()).to_dicts()


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", NARWHALS_PROTECTED)
def test_native_expansion_beside_a_protected_call_keeps_every_input_column(backend_name, backend_factory):
    rel = ma.relation(backend_factory.create({**GOOD, ALIAS: ["a", "b", "c"]}, backend_name))
    rows = rel.with_columns(ma.native(nw.all()), DURATION().alias("x")).to_dicts()
    assert list(rows[0]) == ["v", "k", ALIAS, "x"] and [r[ALIAS] for r in rows] == ["a", "b", "c"]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", PROTECTED)
def test_bare_expression_compile_is_unprotected_documented_limit(backend_name, backend_factory, request):
    # An expression compiled on its own has no result frame to carry a marker (owner decision 2026-12-10).
    request.applymarker(pytest.mark.xfail(
        strict=True, raises=pytest.fail.Exception,
        reason="408: bare expr.compile(df) has no result frame; documented limit, protection only in relation verbs",
    ))
    frame = backend_factory.create(BAD, backend_name)
    compiled = ma.col("v").dt.parse_xsd_duration(field_name="v").compile(frame)
    with pytest.raises(BackendCapabilityError):
        BackendResultHelper.select_and_extract(frame, compiled, "v", backend_name)
