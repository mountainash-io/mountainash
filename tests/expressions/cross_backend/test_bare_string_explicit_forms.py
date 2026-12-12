"""The supported spellings next to a refused bare string, on every route (backlog 402).

``ma.col("A")`` reads a column and ``ma.lit("A")`` a string value in the positions where Polars
reads a bare string as a column name, and a bare string is still a literal where Polars reads it
as one. Each expectation is the result Polars gives for the same call with a bare string
(``tests/expressions/test_bare_string_refusal.py`` pins that premise against the installed Polars).
"""

from __future__ import annotations

import pytest

import mountainash as ma
from fixtures.backend_registry import ALL_BACKENDS

pytestmark = pytest.mark.cross_backend

DATA = {
    "x": [1, 5, None],
    "A": ["a1", "a2", "a3"],
    "B": ["b1", "b2", "b3"],
    "s": [None, "s2", None],
    "n": [1, 2, 3],
    "k": [1, 1, 2],
    "f": [True, False, True],
    "g": [True, True, False],
}

X = ma.col("x")
N = ma.col("n")
K = ma.col("k")
S = ma.col("s")

# (id, build, expected): positions that refuse a bare string, written with ma.col / ma.lit.
EXPLICIT_FORMS = [
    ("then_otherwise_columns", lambda: ma.when(X > 2).then(ma.col("A")).otherwise(ma.col("B")), ["b1", "a2", "b3"]),
    ("then_otherwise_literals", lambda: ma.when(X > 2).then(ma.lit("A")).otherwise(ma.lit("B")), ["B", "A", "B"]),
    ("when_condition_column", lambda: ma.when(ma.col("f")).then(ma.lit(1)).otherwise(ma.lit(0)), [1, 0, 1]),
    ("coalesce_column", lambda: ma.coalesce(S, ma.col("B")), ["b1", "s2", "b3"]),
    ("coalesce_literal", lambda: ma.coalesce(S, ma.lit("A")), ["A", "s2", "A"]),
    ("sum_horizontal_columns", lambda: ma.sum_horizontal(N, K), [2, 3, 5]),
    ("min_horizontal_columns", lambda: ma.min_horizontal(N, K), [1, 1, 2]),
    ("all_horizontal_columns", lambda: ma.all_horizontal(ma.col("f"), ma.col("g")), [True, False, False]),
    # --- TASK 2 AND 3 EXPLICIT ROWS GO HERE
]

# (id, build, expected): positions that keep reading a bare string as a literal.
LITERAL_POSITIONS = [
    ("fill_null", lambda: S.fill_null("B"), ["B", "s2", "B"]),
    ("equality", lambda: ma.col("A") == "a2", [False, True, False]),
    ("is_in", lambda: ma.col("A").is_in(["a1"]), [True, False, False]),
    ("add_concatenates", lambda: ma.col("A") + "B", ["a1B", "a2B", "a3B"]),
    ("starts_with", lambda: ma.col("A").str.starts_with("a2"), [False, True, False]),
]


@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
class TestExplicitFormsAndLiteralPositions:
    @pytest.mark.parametrize("name,build,expected", EXPLICIT_FORMS, ids=[c[0] for c in EXPLICIT_FORMS])
    def test_explicit_column_and_literal_read_as_written(self, backend_name, backend_factory, collect_expr, name, build, expected):
        frame = backend_factory.create(DATA, backend_name)
        assert collect_expr(frame, build()) == expected, f"[{backend_name}] {name}"

    @pytest.mark.parametrize("name,build,expected", LITERAL_POSITIONS, ids=[c[0] for c in LITERAL_POSITIONS])
    def test_literal_positions_still_read_a_bare_string_as_a_literal(self, backend_name, backend_factory, collect_expr, name, build, expected):
        frame = backend_factory.create(DATA, backend_name)
        assert collect_expr(frame, build()) == expected, f"[{backend_name}] {name}"
