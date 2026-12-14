"""Regression net for the Decimal round gate's metadata resolution (item 441).

Owner decision (item 441): only DIRECT Decimal operands are gated (a column, through an alias, a typed
literal or a cast). Computed expressions are never gated and never inferred, so every float or integer
``round`` (direct or computed, aggregates, wrappers, casts, conditionals, windows, native) behaves as on
``develop`` on all nine routes; computed Decimals are pinned as a known limit.
"""
from __future__ import annotations

import sqlite3
from decimal import Decimal as D

import narwhals as nw
import polars as pl
import pyarrow as pa
import pytest

import mountainash as ma
from mountainash.core.types import BackendCapabilityError
from fixtures.backend_registry import ALL_BACKENDS, REGISTRY
from fixtures.call_expectations import expect_call_failure

ARROW_ROUTES = {"pandas", "narwhals-pandas", "narwhals-pyarrow"}
F = [1.26, 2.74, 3.9]
I = [1, 2, 3]
G = ["a", "a", "b"]


def _col(name):
    return ma.col(name)


NUMERIC_SHAPES = {
    "f": lambda: _col("f"),
    "i": lambda: _col("i"),
    "f*2": lambda: _col("f") * 2,
    "f+i": lambda: _col("f") + _col("i"),
    "i/3": lambda: _col("i") / 3,
    "abs(f)": lambda: _col("f").abs(),
    "floor(f)": lambda: _col("f").floor(),
    "sqrt(f)": lambda: _col("f").sqrt(),
    "f.sum()": lambda: _col("f").sum(),
    "f.mean()": lambda: _col("f").mean(),
    "i.mean()": lambda: _col("i").mean(),
    "i.sum()": lambda: _col("i").sum(),
    "f.min()": lambda: _col("f").min(),
    "i.max()": lambda: _col("i").max(),
    "f - f.mean()": lambda: _col("f") - _col("f").mean(),
    "f.mean()+1": lambda: _col("f").mean() + 1,
    "f.mean().sqrt()": lambda: _col("f").mean().sqrt(),
    "f.min().abs()": lambda: _col("f").min().abs(),
    "i.sum()*2": lambda: _col("i").sum() * 2,
    "f.sum().over(g)": lambda: _col("f").sum().over("g"),
    "f.mean().over(g)+1": lambda: _col("f").mean().over("g") + 1,
    "cast fp64": lambda: _col("i").cast("fp64"),
    "f.mean().cast(fp64)": lambda: _col("f").mean().cast("fp64"),
    "when f/0": lambda: ma.when(_col("f") > 2).then(_col("f")).otherwise(0),
    "coalesce(f,0)": lambda: ma.coalesce(_col("f"), 0),
    "coalesce(i,f)": lambda: ma.coalesce(_col("i"), _col("f")),
    "fill_null(f)": lambda: _col("f").fill_null(0),
    "f.std_dev().abs()": lambda: _col("f").std_dev().abs(),
    "f.variance().sqrt()": lambda: _col("f").variance().sqrt(),
    "f.std_dev()+1": lambda: _col("f").std_dev() + 1,
    "coalesce(f.mean(),f)": lambda: ma.coalesce(_col("f").mean(), _col("f")),
    "i.std_dev()*2": lambda: _col("i").std_dev() * 2,
    "i.sum().abs()": lambda: _col("i").sum().abs(),
    "f.sum().cast(str).len": lambda: _col("f").sum().cast("string").str.len_chars(),
    "i**i": lambda: _col("i") ** _col("i"),
    "coalesce(i**i,i)": lambda: ma.coalesce(_col("i") ** _col("i"), _col("i")),
    "f.mean()>1 -> cast": lambda: (_col("f") > _col("f").mean()).cast("i64"),
    "f.abs().sum()": lambda: _col("f").abs().sum(),
    "when(f.mean())": lambda: ma.when(_col("f") > 2).then(_col("f").mean()).otherwise(0),
}

SQLITE_NO_WINDOW = {"f.std_dev().abs()", "f.variance().sqrt()", "f.std_dev()+1", "i.std_dev()*2"}

NATIVE = {
    "polars-eager": lambda fr: pl.col("f") * 2,
    "polars-lazy": lambda fr: pl.col("f") * 2,
    "pandas": lambda fr: nw.col("f") * 2,
    "narwhals": lambda fr: nw.col("f") * 2,
    "ibis": lambda fr: fr["f"] * 2,
}

DIRECT_DECIMAL = {
    "d": lambda: _col("d"),
    "d.alias": lambda: _col("d").alias("w"),
    "lit D": lambda: ma.lit(D("1.5")),
}
# Computed Decimals that keep the column precision still meet the Arrow carry defect (known limit).
COMPUTED_DECIMAL = {
    "abs(d)": lambda: _col("d").abs(),
    "d.fill_null": lambda: _col("d").fill_null(ma.lit(D("1.0"))),
    "when(d)": lambda: ma.when(_col("f") > 0).then(_col("d")).otherwise(_col("d")),
    "coalesce(d,d)": lambda: ma.coalesce(_col("d"), _col("d")),
}


def _frame(route, with_decimal):
    columns = {"f": pa.array(F), "i": pa.array(I), "g": pa.array(G)}
    if with_decimal:
        columns["d"] = pa.array([D("9.5"), D("1.0"), D("2.5")], pa.decimal128(3, 1))
    return REGISTRY[route].build_typed(pa.table(columns), "t")


def _select(frame, expression):
    return ma.relation(frame).select(expression.alias("r")).to_polars()["r"].to_list()


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
@pytest.mark.parametrize("shape", list(NUMERIC_SHAPES))
def test_float_and_int_round_works_unchanged(backend_name, shape):
    build = NUMERIC_SHAPES[shape]
    reference = _select(_frame("polars", False), build().round(1))
    with expect_call_failure(
        reason="SQLite cannot evaluate this function as a window (engine limit, not the round gate)",
        errors=(sqlite3.OperationalError,),
        when=backend_name == "ibis-sqlite" and shape in SQLITE_NO_WINDOW,
    ):
        actual = _select(_frame(backend_name, False), build().round(1))
        if len(actual) == len(reference):
            # Ibis windows do not preserve row order: compare the multiset of values.
            assert sorted(actual) == pytest.approx(sorted(reference))
        else:
            # A bare aggregate beside a column is one row on pandas and broadcast elsewhere.
            assert {round(v, 6) for v in actual} == {round(v, 6) for v in reference}


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_native_operand_round(backend_name):
    spec = REGISTRY[backend_name]
    frame = _frame(backend_name, False)
    expression = ma.native(NATIVE[spec.family](frame)).round(0)
    assert _select(frame, expression) == pytest.approx([3.0, 5.0, 8.0])


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", [b for b in ALL_BACKENDS if b != "ibis-sqlite"])
@pytest.mark.parametrize("shape", list(DIRECT_DECIMAL))
def test_direct_decimal_round_is_refused_on_arrow_routes_only(backend_name, shape):
    expression = DIRECT_DECIMAL[shape]().round(0)
    frame = _frame(backend_name, True)
    if backend_name in ARROW_ROUTES:
        with pytest.raises(BackendCapabilityError, match="441"):
            _select(frame, expression)
    else:
        _select(frame, expression)


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", [b for b in ALL_BACKENDS if b != "ibis-sqlite"])
@pytest.mark.parametrize("shape", list(COMPUTED_DECIMAL))
def test_computed_decimal_is_not_gated_known_arrow_carry_limit(backend_name, shape):
    """Strict xfail on the Arrow routes: the carry limit of item 441 remains for computed Decimals."""
    columns = {
        "f": pa.array([1.5, 2.5]),
        "d": pa.array([D("9.5"), D("1.0")], pa.decimal128(2, 1)),
    }
    frame = REGISTRY[backend_name].build_typed(pa.table(columns), "t")
    with expect_call_failure(
        reason="computed Decimal round is not gated: Arrow's decimal round loses the carry (item 441 known limit)",
        errors=(AssertionError, pa.lib.ArrowInvalid),
        when=backend_name in ARROW_ROUTES,
    ):
        assert _select(frame, COMPUTED_DECIMAL[shape]().round(0)) == [D("10.0"), D("1.0")]


@pytest.mark.parametrize("backend_name", sorted(ARROW_ROUTES))
def test_integer_power_in_coalesce_stays_an_exact_integer(backend_name):
    frame = _frame(backend_name, False)
    out = ma.relation(frame).select(ma.coalesce(_col("i") ** _col("i"), _col("i")).round(0).alias("r")).to_polars()
    assert out["r"].to_list() == [1, 4, 27]
    assert out["r"].dtype.is_integer()
