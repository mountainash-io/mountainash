"""A Python bool literal in a ternary logic operator is True=1 / False=-1 (backlog 424, literals).

The literal `False` used to be read as the integer 0, i.e. UNKNOWN.
"""

from __future__ import annotations

import pytest
from narwhals.exceptions import InvalidOperationError as NarwhalsInvalidOperationError

import mountainash as ma
from fixtures.backend_registry import ALL_BACKENDS
from fixtures.call_expectations import expect_call_failure

pytestmark = pytest.mark.cross_backend

DATA = {"n": [40, 20, None]}  # n > 30: TRUE, FALSE, UNKNOWN


def over_30():
    return ma.col("n").t_gt(30)


CASES = [
    ("or_false_literal", lambda: over_30().t_or(ma.lit(False)), [1, -1, 0]),
    ("or_false_python_bool", lambda: over_30().t_or(False), [1, -1, 0]),
    ("and_true_literal", lambda: over_30().t_and(ma.lit(True)), [1, -1, 0]),
    ("and_false_literal", lambda: over_30().t_and(False), [-1, -1, -1]),
    ("or_true_literal", lambda: over_30().t_or(True), [1, 1, 1]),
    ("xor_true_literal", lambda: over_30().t_xor(True), [-1, 1, 0]),
    ("xor_parity_false_literal", lambda: over_30().t_xor_parity(ma.lit(False)), [1, -1, 0]),
    ("literal_first_or", lambda: ma.lit(False).t_or(over_30()), [1, -1, 0]),
    ("chained", lambda: over_30().t_and(True, False), [-1, -1, -1]),
]


@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
@pytest.mark.parametrize("name,build,expected", CASES, ids=[c[0] for c in CASES])
def test_boolean_literal_operand(backend_name, backend_factory, collect_expr, name, build, expected):
    df = backend_factory.create(DATA, backend_name)
    assert collect_expr(df, build()) == expected, f"[{backend_name}] {name}"


NARWHALS_FILTER_BACKENDS = {"pandas", "narwhals-polars", "narwhals-pandas", "narwhals-lazy", "narwhals-pyarrow"}
SINGLETONS = ["t_and", "t_or", "t_xor", "t_xor_parity"]


@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
@pytest.mark.parametrize("method", SINGLETONS)
@pytest.mark.parametrize("literal,raw,kept", [(True, 1, 3), (False, -1, 0)])
class TestSingletonBooleanLiteral:
    """`ma.lit(b).t_<op>()` is still a ternary operation: it booleanizes in filters and compile."""

    def test_projection_keeps_the_raw_integer(self, backend_name, backend_factory, method, literal, raw, kept):
        df = backend_factory.create(DATA, backend_name)
        expr = getattr(ma.lit(literal), method)().alias("r")
        assert ma.relation(df).select(expr).to_dict()["r"] == [raw] * 3

    def test_filter_booleanizes(self, backend_name, backend_factory, method, literal, raw, kept):
        df = backend_factory.create(DATA, backend_name)
        rel = ma.relation(df).filter(getattr(ma.lit(literal), method)())
        with expect_call_failure(
            reason="Narwhals filter rejects a scalar-literal predicate (same for plain ma.lit(True))",
            errors=(NarwhalsInvalidOperationError,),
            when=backend_name in NARWHALS_FILTER_BACKENDS,
        ):
            assert len(rel.to_dict()["n"]) == kept

    def test_compile_booleanizes(self, backend_name, backend_factory, select_and_extract, method, literal, raw, kept):
        df = backend_factory.create(DATA, backend_name)
        compiled = getattr(ma.lit(literal), method)().compile(df)
        # A scalar literal is one row on the Polars and Narwhals families; only its value matters.
        assert set(select_and_extract(df, compiled, "x", backend_name)) == {literal}
