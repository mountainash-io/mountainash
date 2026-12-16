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
    # --- arithmetic: methods, aliases, operators and reflected operators (Task 2)
    ("subtract", "subtract", "other", lambda s: N.subtract(s)),
    ("subtract_operator", "subtract", "other", lambda s: N - s),
    ("rsubtract_operator", "rsubtract", "other", lambda s: s - N),
    ("multiply", "multiply", "other", lambda s: N.multiply(s)),
    ("multiply_operator", "multiply", "other", lambda s: N * s),
    ("multiply_reflected", "multiply", "other", lambda s: s * N),
    ("divide_operator", "divide", "other", lambda s: N / s),
    ("rdivide_operator", "rdivide", "other", lambda s: s / N),
    ("modulus", "modulus", "other", lambda s: N.modulus(s)),
    ("modulus_operator", "modulo", "other", lambda s: N % s),
    ("rmodulus", "rmodulus", "other", lambda s: N.rmodulus(s)),
    ("power_operator", "power", "other", lambda s: N**s),
    ("rpower_operator", "rpower", "other", lambda s: s**N),
    ("atan2", "atan2", "other", lambda s: N.atan2(s)),
    ("bitwise_and", "bitwise_and", "other", lambda s: N.bitwise_and(s)),
    ("bitwise_or", "bitwise_or", "other", lambda s: N.bitwise_or(s)),
    ("bitwise_xor", "bitwise_xor", "other", lambda s: N.bitwise_xor(s)),
    ("floor_divide", "floor_divide", "other", lambda s: N.floor_divide(s)),
    ("floordiv_operator", "floor_divide", "other", lambda s: N // s),
    ("rfloor_divide", "rfloor_divide", "other", lambda s: s // N),
    ("sub", "sub", "other", lambda s: N.sub(s)),
    ("mul", "mul", "other", lambda s: N.mul(s)),
    ("truediv", "truediv", "other", lambda s: N.truediv(s)),
    ("mod", "mod", "other", lambda s: N.mod(s)),
    ("pow", "pow", "other", lambda s: N.pow(s)),
    ("modulo", "modulo", "other", lambda s: N.modulo(s)),
    ("rmodulo", "rmodulo", "other", lambda s: N.rmodulo(s)),
    ("log_base", "log", "base", lambda s: N.log(s)),
    ("pct_change", "pct_change", "n", lambda s: N.pct_change(s)),
    # --- boolean and ternary logic
    ("and_", "and_", "others", lambda s: B.and_(s)),
    ("and_operator", "and_", "others", lambda s: B & s),
    ("or_", "or_", "others", lambda s: B.or_(s)),
    ("or_operator", "or_", "others", lambda s: B | s),
    ("and_not", "and_not", "other", lambda s: B.and_not(s)),
    ("xor", "xor", "other", lambda s: B.xor(s)),
    ("xor_", "xor_", "others", lambda s: B.xor_(s)),
    ("xor_operator", "xor_", "others", lambda s: B ^ s),
    ("rand_operator", "and_", "others", lambda s: s & B),
    ("ror_operator", "or_", "others", lambda s: s | B),
    ("rxor_operator", "xor_", "others", lambda s: s ^ B),
    ("xor_parity", "xor_parity", "others", lambda s: B.xor_parity(s)),
    ("t_and", "t_and", "others", lambda s: B.t_and(s)),
    ("t_or", "t_or", "others", lambda s: B.t_or(s)),
    ("t_xor", "t_xor", "others", lambda s: B.t_xor(s)),
    ("t_xor_parity", "t_xor_parity", "others", lambda s: B.t_xor_parity(s)),
    # --- comparison family that Polars reads as columns
    ("between_low", "between", "low", lambda s: N.between(s, ma.lit(3))),
    ("between_high", "between", "high", lambda s: N.between(ma.lit(1), s)),
    ("is_between_low", "is_between", "low", lambda s: N.is_between(s, ma.lit(3))),
    ("is_between_high", "is_between", "high", lambda s: N.is_between(ma.lit(1), s)),
    ("clip_lower", "clip", "lower", lambda s: N.clip(s, ma.lit(3))),
    ("clip_upper", "clip", "upper", lambda s: N.clip(ma.lit(1), s)),
    ("is_close", "is_close", "other", lambda s: N.is_close(s)),
    ("coalesce_method", "coalesce", "others", lambda s: N.coalesce(s)),
    ("least_method", "least", "others", lambda s: N.least(s)),
    ("greatest_method", "greatest", "others", lambda s: N.greatest(s)),
    ("least_skip_null", "least_skip_null", "others", lambda s: N.least_skip_null(s)),
    ("greatest_skip_null", "greatest_skip_null", "others", lambda s: N.greatest_skip_null(s)),
    # --- window offsets (not their defaults)
    ("lag_offset", "lag", "offset", lambda s: N.lag(s)),
    ("lead_offset", "lead", "offset", lambda s: N.lead(s)),
    ("nth_value", "nth_value", "n", lambda s: N.nth_value(s)),
    ("shift", "shift", "n", lambda s: N.shift(s)),
    # --- datetime differences and offsets
    ("diff_years", "diff_years", "other", lambda s: D.dt.diff_years(s)),
    ("diff_months", "diff_months", "other", lambda s: D.dt.diff_months(s)),
    ("diff_days", "diff_days", "other", lambda s: D.dt.diff_days(s)),
    ("diff_hours", "diff_hours", "other", lambda s: D.dt.diff_hours(s)),
    ("diff_minutes", "diff_minutes", "other", lambda s: D.dt.diff_minutes(s)),
    ("diff_seconds", "diff_seconds", "other", lambda s: D.dt.diff_seconds(s)),
    ("diff_milliseconds", "diff_milliseconds", "other", lambda s: D.dt.diff_milliseconds(s)),
    ("add_years", "add_years", "years", lambda s: D.dt.add_years(s)),
    ("add_months", "add_months", "months", lambda s: D.dt.add_months(s)),
    ("add_days", "add_days", "days", lambda s: D.dt.add_days(s)),
    ("add_hours", "add_hours", "hours", lambda s: D.dt.add_hours(s)),
    ("add_minutes", "add_minutes", "minutes", lambda s: D.dt.add_minutes(s)),
    ("add_seconds", "add_seconds", "seconds", lambda s: D.dt.add_seconds(s)),
    ("add_milliseconds", "add_milliseconds", "milliseconds", lambda s: D.dt.add_milliseconds(s)),
    ("add_microseconds", "add_microseconds", "microseconds", lambda s: D.dt.add_microseconds(s)),
    # --- string operands and numeric string parameters (Task 3)
    ("str_concat", "concat", "others", lambda s: T.str.concat(s)),
    ("str_concat_ws", "concat_ws", "others", lambda s: T.str.concat_ws(",", s)),
    ("str_lpad", "lpad", "length", lambda s: T.str.lpad(s)),
    ("str_rpad", "rpad", "length", lambda s: T.str.rpad(s)),
    ("str_center", "center", "length", lambda s: T.str.center(s)),
    ("str_substring_start", "substring", "start", lambda s: T.str.substring(s)),
    ("str_substring_length", "substring", "length", lambda s: T.str.substring(1, s)),
    ("str_left", "left", "count", lambda s: T.str.left(s)),
    ("str_right", "right", "count", lambda s: T.str.right(s)),
    ("str_zfill", "zfill", "length", lambda s: T.str.zfill(s)),
    ("str_slice", "substring", "start", lambda s: T.str.slice(s)),
    # --- list namespace
    ("list_head", "head", "n", lambda s: L.head(s)),
    ("list_tail", "tail", "n", lambda s: L.tail(s)),
    ("list_slice", "slice", "offset", lambda s: L.slice(s)),
    ("list_gather", "gather", "indices", lambda s: L.gather(s)),
    ("list_gather_every", "gather_every", "n", lambda s: L.gather_every(s)),
    ("list_shift", "shift", "n", lambda s: L.shift(s)),
    ("list_sample", "sample", "n", lambda s: L.sample(s)),
    ("list_set_union", "set_union", "other", lambda s: L.set_union(s)),
    ("list_set_intersection", "set_intersection", "other", lambda s: L.set_intersection(s)),
    ("list_set_difference", "set_difference", "other", lambda s: L.set_difference(s)),
    ("list_set_symmetric_difference", "set_symmetric_difference", "other", lambda s: L.set_symmetric_difference(s)),
    ("list_concat", "concat", "other", lambda s: L.concat(s)),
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


# (id, build): calls where a bare string must keep building (Polars reads it as a literal).
LITERAL_POSITIONS = [
    ("add", lambda s: N.add(s)),
    ("add_operator", lambda s: T + s),
    ("radd_operator", lambda s: s + T),
    ("eq_operator", lambda s: T == s),
    ("ne_operator", lambda s: T != s),
    ("lt_operator", lambda s: T < s),
    ("gt_operator", lambda s: T > s),
    ("le_operator", lambda s: T <= s),
    ("ge_operator", lambda s: T >= s),
    ("eq", lambda s: T.eq(s)),
    ("equal", lambda s: T.equal(s)),
    ("not_equal", lambda s: T.not_equal(s)),
    ("lte", lambda s: T.lte(s)),
    ("eq_missing", lambda s: T.eq_missing(s)),
    ("ne_missing", lambda s: T.ne_missing(s)),
    ("t_eq", lambda s: T.t_eq(s)),
    ("t_ge", lambda s: T.t_ge(s)),
    ("fill_null", lambda s: T.fill_null(s)),
    ("fill_nan", lambda s: N.fill_nan(s)),
    ("null_if", lambda s: T.null_if(s)),
    ("nullif", lambda s: T.nullif(s)),
    ("is_in_scalar", lambda s: T.is_in(s)),
    ("is_in_list", lambda s: T.is_in([s])),
    ("is_not_in", lambda s: T.is_not_in([s])),
    ("t_is_in", lambda s: T.t_is_in([s])),
    ("index_in", lambda s: T.index_in(s)),
    ("str_contains", lambda s: T.str.contains(s)),
    ("str_starts_with", lambda s: T.str.starts_with(s)),
    ("str_ends_with", lambda s: T.str.ends_with(s)),
    ("str_strpos", lambda s: T.str.strpos(s)),
    ("str_count_substring", lambda s: T.str.count_substring(s)),
    ("str_replace_old", lambda s: T.str.replace(s, "b")),
    ("str_replace_new", lambda s: T.str.replace("a", s)),
    ("str_like", lambda s: T.str.like(s)),
    ("str_regex_contains", lambda s: T.str.regex_contains(s)),
    ("str_regexp_replace", lambda s: T.str.regexp_replace(s, "x")),
    ("str_split", lambda s: T.str.string_split(s)),
    ("str_trim", lambda s: T.str.trim(s)),
    ("str_ltrim", lambda s: T.str.ltrim(s)),
    ("str_lpad_characters", lambda s: T.str.lpad(5, s)),
    ("str_rpad_characters", lambda s: T.str.rpad(5, s)),
    ("str_concat_ws_separator", lambda s: T.str.concat_ws(s, ma.lit("a"))),
    ("list_contains", lambda s: L.contains(s)),
    ("list_t_contains", lambda s: L.t_contains(s)),
    ("list_count_matches", lambda s: L.count_matches(s)),
    ("lag_default", lambda s: N.lag(1, s)),
    ("lead_default", lambda s: N.lead(1, s)),
    ("shift_fill_value", lambda s: N.shift(1, fill_value=s)),
    ("quantile_distribution", lambda s: ma.quantile(0.5, 0, 0, s)),
    ("median_precision", lambda s: ma.median(s, N)),
]


@pytest.mark.parametrize("name,build", LITERAL_POSITIONS, ids=[row[0] for row in LITERAL_POSITIONS])
def test_literal_positions_still_accept_a_bare_string(name, build):
    build("A")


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

    def test_keyword_arguments_are_checked_on_methods(self):
        with pytest.raises(BareStringArgumentError, match=r"subtract\(other=\.\.\.\)"):
            N.subtract(other="A")
        with pytest.raises(BareStringArgumentError, match=r"between\(low=\.\.\.\)"):
            N.between(low="A", high=ma.lit(3))
        with pytest.raises(BareStringArgumentError, match=r"clip\(upper=\.\.\.\)"):
            N.clip(lower=ma.lit(1), upper="A")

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
