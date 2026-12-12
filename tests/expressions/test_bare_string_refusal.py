"""A bare str in a position where Polars reads a column name is refused at build time (backlog 402).

REFUSED_POSITIONS is the contract: one row per position, ``build(value)`` places ``value`` in exactly
that position. ``function`` and ``argument`` are what the error names. LITERAL_POSITIONS lists calls
that must keep reading a bare string as a literal. The Polars premise class pins both lists to the
installed Polars, so a Polars change that moves a position fails here first.
"""

from __future__ import annotations

import datetime
import decimal
import enum
import pickle

import polars as pl
import pytest

import mountainash as ma
from mountainash.exceptions import BareStringArgumentError, MountainashError

N = ma.col("n")  # numeric receiver
B = ma.col("f")  # boolean receiver
T = ma.col("s")  # string receiver
D = ma.col("d")  # temporal receiver
L = ma.col("l").list  # list-namespace receiver

NON_STRING_VALUES = [1, 2.5, True, None, b"x", datetime.date(2020, 1, 1), decimal.Decimal("1.5"), ["a"], ("a",)]

# (id, function, argument, build). Tasks 2 and 3 append their groups below the marked lines.
REFUSED_POSITIONS = [
    # --- conditional and free-function entrypoints (Task 1)
    ("when", "when", "condition", lambda s: ma.when(s)),
    ("when_chained", "when", "condition", lambda s: ma.when(N > 2).then(ma.lit(1)).when(s)),
    ("then", "then", "value", lambda s: ma.when(N > 2).then(s)),
    ("otherwise", "otherwise", "value", lambda s: ma.when(N > 2).then(ma.lit(1)).otherwise(s)),
    ("coalesce_last", "coalesce", "exprs", lambda s: ma.coalesce(N, B, s)),
    ("coalesce_first", "coalesce", "exprs", lambda s: ma.coalesce(s, N)),
    ("greatest", "greatest", "exprs", lambda s: ma.greatest(N, s)),
    ("least", "least", "exprs", lambda s: ma.least(N, s)),
    ("min_horizontal", "min_horizontal", "exprs", lambda s: ma.min_horizontal(N, s)),
    ("max_horizontal", "max_horizontal", "exprs", lambda s: ma.max_horizontal(N, s)),
    ("all_horizontal", "all_horizontal", "exprs", lambda s: ma.all_horizontal(B, s)),
    ("any_horizontal", "any_horizontal", "exprs", lambda s: ma.any_horizontal(B, s)),
    ("sum_horizontal", "sum_horizontal", "exprs", lambda s: ma.sum_horizontal(N, s)),
    ("corr_x", "corr", "x", lambda s: ma.corr(s, N)),
    ("corr_y", "corr", "y", lambda s: ma.corr(N, s)),
    ("median_x", "median", "x", lambda s: ma.median(0, s)),
    # --- TASK 2 ROWS GO HERE
    # --- TASK 3 ROWS GO HERE
]


@pytest.mark.parametrize("name,function,argument,build", REFUSED_POSITIONS, ids=[row[0] for row in REFUSED_POSITIONS])
class TestRefusedPositions:
    def test_a_bare_string_is_refused_at_build(self, name, function, argument, build):
        with pytest.raises(BareStringArgumentError) as caught:
            build("A")
        error = caught.value
        assert (error.function, error.argument, error.value) == (function, argument, "A")
        assert f"{function}({argument}=...)" in str(error)

    def test_explicit_column_and_literal_are_accepted(self, name, function, argument, build):
        build(ma.col("A"))
        build(ma.lit("A"))

    @pytest.mark.parametrize("value", NON_STRING_VALUES, ids=repr)
    def test_non_string_values_are_not_refused(self, name, function, argument, build, value):
        build(value)


class TestErrorContract:
    def test_message_names_the_call_and_both_replacements(self):
        with pytest.raises(BareStringArgumentError) as caught:
            ma.when(N > 2).then("A")
        message = str(caught.value)
        assert message == (
            "then(value=...) received the bare string 'A'. Polars reads a bare string in this "
            "position as a column name, and mountainash will not guess which you meant. "
            "Write ma.col('A') for the column or ma.lit('A') for the string value."
        )

    def test_error_is_a_type_error_and_a_mountainash_error(self):
        with pytest.raises(BareStringArgumentError) as caught:
            ma.coalesce(N, "A")
        assert isinstance(caught.value, TypeError)
        assert isinstance(caught.value, MountainashError)

    def test_keyword_arguments_are_checked(self):
        with pytest.raises(BareStringArgumentError, match=r"then\(value=\.\.\.\)"):
            ma.when(N > 2).then(value="A")
        with pytest.raises(BareStringArgumentError, match=r"when\(condition=\.\.\.\)"):
            ma.when(condition="A")

    def test_str_subclass_is_refused_with_its_text(self):
        class Strategy(str, enum.Enum):
            PREFIX = "prefix"

        with pytest.raises(BareStringArgumentError) as caught:
            ma.when(N > 2).then(Strategy.PREFIX)
        assert caught.value.value == "prefix"
        assert "ma.lit('prefix')" in str(caught.value)

    def test_long_string_is_truncated_in_the_message(self):
        with pytest.raises(BareStringArgumentError) as caught:
            ma.when(N > 2).then("x" * 10_000)
        assert len(str(caught.value)) < 400
        assert caught.value.value == "x" * 10_000

    def test_error_pickles_across_processes(self):
        with pytest.raises(BareStringArgumentError) as caught:
            ma.when(N > 2).then("A")
        clone = pickle.loads(pickle.dumps(caught.value))
        assert (clone.function, clone.argument, clone.value) == ("then", "value", "A")
        assert str(clone) == str(caught.value)


class TestPolarsPremise:
    """The table rests on how Polars parses a bare string; pin it so a Polars change shows here first."""

    FRAME = pl.DataFrame(
        {
            "x": [1, 5, None], "A": ["a1", "a2", "a3"], "B": ["b1", "b2", "b3"], "s": [None, "s2", None],
            "n": [1, 2, 3], "k": [1, 1, 2], "f": [True, False, True], "g": [True, True, False],
            "l": [[1, 2], [3, 4], [5, 6]], "w": [3, 4, 5],
        }
    )
    COLUMN = [
        ("then_otherwise", lambda: pl.when(pl.col("x") > 2).then("A").otherwise("B"), ["b1", "a2", "b3"]),
        ("when_condition", lambda: pl.when("f").then(1).otherwise(0), [1, 0, 1]),
        ("coalesce", lambda: pl.coalesce("s", "B"), ["b1", "s2", "b3"]),
        ("sum_horizontal", lambda: pl.sum_horizontal("n", "k"), [2, 3, 5]),
        ("all_horizontal", lambda: pl.all_horizontal("f", "g"), [True, False, False]),
        ("subtract", lambda: pl.col("n") - "k", [0, 1, 1]),
        ("rsubtract", lambda: "k" - pl.col("n"), [0, -1, -1]),
        ("multiply", lambda: pl.col("n") * "k", [1, 2, 6]),
        ("power", lambda: pl.col("n") ** "k", [1, 2, 9]),
        ("and", lambda: pl.col("f") & "g", [True, False, False]),
        ("is_between", lambda: pl.col("n").is_between("k", "n"), [True, True, True]),
        ("clip", lambda: pl.col("n").clip("k", "n"), [1, 2, 3]),
        ("concat_str", lambda: pl.concat_str("A", "B"), ["a1b1", "a2b2", "a3b3"]),
        ("list_head", lambda: pl.col("l").list.head("k"), [[1], [3], [5, 6]]),
        ("zfill", lambda: pl.col("A").str.zfill("w"), ["0a1", "00a2", "000a3"]),
        ("rand", lambda: "f" & pl.col("g"), [True, False, False]),
    ]
    LITERAL = [
        ("fill_null", lambda: pl.col("s").fill_null("B"), ["B", "s2", "B"]),
        ("equality", lambda: pl.col("A") == "a2", [False, True, False]),
        ("add", lambda: pl.col("A") + "B", ["a1B", "a2B", "a3B"]),
        ("is_in", lambda: pl.col("A").is_in(["a1"]), [True, False, False]),
        ("shift_fill_value", lambda: pl.col("A").shift(1, fill_value="B"), ["B", "a1", "a2"]),
    ]

    @pytest.mark.parametrize("name,build,expected", COLUMN, ids=[row[0] for row in COLUMN])
    def test_polars_reads_a_bare_string_as_a_column(self, name, build, expected):
        assert self.FRAME.select(build()).to_series().to_list() == expected

    @pytest.mark.parametrize("name,build,expected", LITERAL, ids=[row[0] for row in LITERAL])
    def test_polars_reads_a_bare_string_as_a_literal(self, name, build, expected):
        assert self.FRAME.select(build()).to_series().to_list() == expected
