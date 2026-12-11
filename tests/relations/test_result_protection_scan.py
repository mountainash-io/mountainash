"""AST scan for result protection (backlog 408): which calls are protected, which projections reduce."""
import pytest

import mountainash as ma
import narwhals as nw

from mountainash.expressions.core.expression_system.function_keys.enums import (
    FKEY_SUBSTRAIT_SCALAR_AGGREGATE,
    FKEY_SUBSTRAIT_SCALAR_BOOLEAN,
)
from mountainash.relations.core.result_protection import (
    declared_output_names, find_protected_calls, marker_for, projection_is_reduced,
)

P = lambda **kw: ma.col("v").dt.parse_xsd_duration(field_name="v", **kw)
ANY_KEY = lambda key: True


def test_finds_a_call_under_wrappers_and_dedupes_shared_nodes():
    call = P()
    found = find_protected_calls([ma.coalesce(call, ma.lit("f")).alias("w"), call.is_null().alias("n")], ANY_KEY)
    assert len(found) == 1 and found[0] is call._node


def test_ignores_null_policy_unprotected_keys_strings_and_native_expressions():
    assert find_protected_calls([P(failure_behavior=ma.CaseFailureBehaviour.NULL).alias("x")], ANY_KEY) == []
    assert find_protected_calls([P().alias("x")], lambda key: False) == []
    assert find_protected_calls(["v", ma.col("k").alias("k2")], ANY_KEY) == []


def test_finds_several_distinct_calls_in_order():
    a, b = P(), ma.col("w").dt.parse_xsd_duration(field_name="w")
    assert [c.diagnostic_context["field_name"] for c in find_protected_calls([a.alias("x"), b.alias("y")], ANY_KEY)] == ["v", "w"]


@pytest.mark.parametrize("build,expected", [
    (lambda p: [p.max().alias("m")], True),
    (lambda p: [ma.col("k").sum().alias("s"), p.max().alias("m")], True),
    (lambda p: [p.max().alias("m"), ma.lit(1).alias("one")], True),
    (lambda p: [p.alias("x")], False),
    (lambda p: [p.max().over("k").alias("m")], False),
    (lambda p: [p.max().alias("m"), ma.col("k")], False),
    (lambda p: [p.alias("x"), ma.col("k").sum().alias("s")], False),
    (lambda p: ["k"], False),
    (lambda p: [ma.lit(1).alias("one")], False),
    (lambda p: [], False),
])
def test_projection_is_reduced_only_when_every_output_is_an_aggregate(build, expected):
    assert projection_is_reduced(build(P())) is expected


@pytest.mark.parametrize("flags,expected", [
    (lambda index: True, True),    # the native count is one value per relation
    (lambda index: False, False),  # a per-row native keeps the projection row-shaped
    (lambda index: None, False),   # unknown native shape is treated as per-row
    (None, False),
])
def test_native_expression_shape_comes_from_the_compiled_native(flags, expected):
    outputs = [P().max().alias("m"), ma.native(nw.len()).alias("n")]
    assert projection_is_reduced(outputs, flags) is expected


def test_declared_output_names_include_root_aliases_over_native_expressions():
    outputs = [P().alias("x"), ma.native(nw.lit(1)).alias("n"), ma.col("k"), "w", ma.native(nw.col("a", "b"))]
    assert declared_output_names(outputs) == {"x", "n", "k", "w"}


@pytest.mark.parametrize("build,reduced,expected", [
    (lambda: P(), False, FKEY_SUBSTRAIT_SCALAR_BOOLEAN.AND),
    (lambda: P(), True, FKEY_SUBSTRAIT_SCALAR_AGGREGATE.BOOL_OR),                   # per-row condition in an aggregate select
    (lambda: ma.col("v").max().dt.parse_xsd_duration(field_name="v"), True, FKEY_SUBSTRAIT_SCALAR_BOOLEAN.AND),  # already scalar
    (lambda: ma.lit("P1D").dt.parse_xsd_duration(field_name="v"), True, FKEY_SUBSTRAIT_SCALAR_BOOLEAN.AND),     # constant
])
def test_marker_is_reduced_only_when_its_condition_is_per_row(build, reduced, expected):
    marker = marker_for(build()._node, "m", reduced=reduced)
    assert marker.arguments[0].function_key is expected
