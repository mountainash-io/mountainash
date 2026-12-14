"""Decimal ``round`` sweep: every precision/scale, every digit count, every mode, every route.

Oracle: ``Decimal.quantize`` with the mode's rounding constant. Sources: precisions 10, 18, 37, 38 with
scales 0..p; rounding digits ``s`` from -3..p (negative, within the scale, at and beyond it); values are
ties, near-ties, carries (including into a new integer digit at the type's integer capacity), negatives
and nulls, derived per (p, scale, s). Each case compares *every* ``s`` for one (route, source type, mode)
and asserts that the set of deviating cells equals the declared set exactly: a route either returns the
oracle's value or raises a declared, typed refusal; a declared deviation that starts passing fails
(strict), and no deviation may be undeclared.

SQLite has no fixed-precision DECIMAL (Ibis lowers it to REAL), so its source is a physical
``DECIMAL(p, s)`` column filled by SQL literals, restricted to values a double holds exactly, and compared
as floats; values beyond 2**52 units of the kept digit exceed a double's 16 digits (declared).
"""
from __future__ import annotations

import decimal
from decimal import ROUND_DOWN, ROUND_HALF_EVEN, ROUND_HALF_UP, Decimal as D

import duckdb
import ibis
import polars as pl
import pyarrow as pa
import pytest

import narwhals.exceptions as nwx

import mountainash as ma
from mountainash.core.types import BackendCapabilityError
from fixtures.backend_registry import ALL_BACKENDS, REGISTRY
from fixtures.call_expectations import ARROW_GATE_ACTIVE

_Q = {"half_to_even": ROUND_HALF_EVEN, "half_away_from_zero": ROUND_HALF_UP, "to_zero": ROUND_DOWN}
MODES = list(_Q)
SOURCES = [(p, sc) for p in (10, 18, 37, 38) for sc in range(p + 1)]
NARWHALS_ROUTES = {n for n, spec in REGISTRY.items() if spec.family == "narwhals" or n == "pandas"}
ARROW_ROUTES = {"pandas", "narwhals-pandas", "narwhals-pyarrow"}
POLARS_ROUTES = {"polars", "polars-lazy", "narwhals-polars", "narwhals-lazy"}
WRONG_VALUE = AssertionError  # outcome of a route that returned a value different from the oracle

NARWHALS_REASON = "NW-MATH-11: Narwhals Expr.round has no mode (narwhals#3698); refused by declared policy"
ARROW_REASON = (
    "pyarrow Decimal round keeps the input precision: a carry into a new digit, or a digit count beyond "
    "precision - scale, cannot be held (ArrowInvalid, native)"
)
PYARROW_TIE_REASON = "NW-MATH-11: Narwhals-on-PyArrow rounds Decimal ties away from zero (no rounding mode)"


def sweep_values(p, sc, s):
    """Non-negative and negative ties, near-ties and carries at ``s`` that fit Decimal(p, sc), plus null."""
    with decimal.localcontext() as ctx:
        ctx.prec = 200
        unit = D(1).scaleb(-sc)
        top = D(10) ** (p - sc) - unit
        quantum = D(1).scaleb(-s)
        kmax = int(top // quantum)
        ks = {0, 1, 2, 3, kmax - 1, kmax} - {-1}
        eps = unit / quantum
        fractions = [D(0), D("0.5"), D("0.5") - eps, D("0.5") + eps, 1 - eps, D("0.25"), D("0.75")]
        found = {top, top - unit, D(0)}
        for k in ks:
            for fraction in fractions:
                candidate = (k + fraction) * quantum
                if 0 <= candidate <= top and candidate == candidate.quantize(unit):
                    found.add(candidate)
        values = []
        for v in sorted(v.quantize(unit) for v in found if 0 <= v <= top):
            values.append(v)
            if v:
                values.append(-v)  # negated under the 200-digit context: the default one would round to 28
    return values + [None]


def oracle(value, s, mode):
    if value is None:
        return None
    with decimal.localcontext() as ctx:
        ctx.prec = 700
        return value.quantize(D(1).scaleb(-s), rounding=_Q[mode])


def float_exact(value):
    return value is None or D(float(value)) == value


def _arrow_table(columns, p, sc):
    width = max(len(v) for v in columns.values())
    data = {name: pa.array(v + [None] * (width - len(v)), pa.decimal128(p, sc)) for name, v in columns.items()}
    return pa.table(data)


def build_frame(route, columns, p, sc):
    if route != "ibis-sqlite":
        return REGISTRY[route].build_typed(_arrow_table(columns, p, sc), "t")
    conn = ibis.sqlite.connect()
    names = list(columns)
    conn.raw_sql(f"CREATE TABLE t ({', '.join(f'{n} DECIMAL({p},{sc})' for n in names)})")
    width = max(len(v) for v in columns.values())

    def literal(v):
        if v is None:
            return "NULL"
        return str(int(v)) if v == v.to_integral_value() and abs(v) < 2**63 else repr(float(v))

    for i in range(width):
        cells = [literal(columns[n][i]) if i < len(columns[n]) else "NULL" for n in names]
        conn.raw_sql(f"INSERT INTO t VALUES ({', '.join(cells)})")
    return conn.table("t")


def _run(route, frame, items):
    """items: [(alias, column, s, mode)] -> {alias: list | Exception}; falls back per cell on failure."""
    def select(subset):
        exprs = [ma.col(col).round(s, mode=mode).alias(alias) for alias, col, s, mode in subset]
        return ma.relation(frame).select(*exprs).to_polars()

    try:
        out = select(items)
        return {alias: out[alias].to_list() for alias, *_ in items}
    except Exception:
        results = {}
        for item in items:
            try:
                results[item[0]] = select([item])[item[0]].to_list()
            except Exception as error:
                results[item[0]] = error
        return results


def overflows_capacity(values, digits, s, mode):
    """True when a rounded value needs more integer digits than ``digits`` (a carry, or a huge quantum)."""
    with decimal.localcontext() as ctx:
        ctx.prec = 700
        capacity = D(10) ** digits
        return any(v is not None and abs(oracle(v, s, mode)) >= capacity for v in values)


def declared(route, p, sc, s, mode, values):
    """The errors a cell may raise (or WRONG_VALUE for a wrong value) under a declared route limit; None = exact."""
    if ARROW_GATE_ACTIVE and route in ARROW_ROUTES:
        # Decimal round is refused at compile time on the Arrow routes (item 441), every cell and mode: the
        # refusal precedes the mode refusal and both are BackendCapabilityError. Below pyarrow 26 the gate is
        # not selected and the branches further down (ArrowInvalid, wrong value, the NW-MATH-11 tie) stand.
        return (BackendCapabilityError,)
    if route in NARWHALS_ROUTES and mode != "half_to_even":
        return (BackendCapabilityError,)
    if route in ARROW_ROUTES:
        if s < 0 and -s >= p - sc:
            return (pa.lib.ArrowInvalid,)  # the quantum alone exceeds the type's integer digits
        if s == 0 and p == sc:
            return (pa.lib.ArrowInvalid,)  # no integer digit at all: pyarrow refuses before looking at a value
        if overflows_capacity(values, p - sc, s, mode):
            return (WRONG_VALUE, pa.lib.ArrowInvalid)
    if route == "ibis-duckdb" and s < 0 and overflows_capacity(values, min(38, p + 1), s, mode):
        return (duckdb.OutOfRangeException, duckdb.ConversionException)
    if route == "ibis-sqlite" and mode == "to_zero" and any(
        v is not None and abs(v) * D(10) ** s >= 2**52 and oracle(v, s, mode) != v for v in values
    ):
        return (WRONG_VALUE,)  # REAL holds ~16 digits: past 2**52 units the value is returned unchanged and the cast to scale s rounds it
    if route in POLARS_ROUTES and overflows_capacity(values, 38 - sc, s, mode):
        return (
            pl.exceptions.ComputeError, pl.exceptions.InvalidOperationError,
            nwx.ComputeError, nwx.InvalidOperationError,
        )
    if route == "narwhals-pyarrow" and mode == "half_to_even" and s < sc and any(
        v is not None and oracle(v, s, "half_to_even") != oracle(v, s, "half_away_from_zero") for v in values
    ):
        return (WRONG_VALUE, pa.lib.ArrowInvalid)
    return None


def _matches(route, actual, expected):
    if len(actual) != len(expected):
        return False
    for a, e in zip(actual, expected):
        if e is None or a is None:
            if a is not e:
                return False
        elif route == "ibis-sqlite":
            if float(a) != float(e):
                return False
        elif a != e:
            return False
    return True


def check_cells(route, p, sc, mode, cells):
    """Run ``round(s, mode)`` for each ``{s: values}`` against the oracle; return (undeclared, stale)."""
    if route == "ibis-sqlite":
        cells = {s: [v for v in values if float_exact(v)] for s, values in cells.items()}
    names = {s: f"v{i}" for i, s in enumerate(cells)}
    frame = build_frame(route, {names[s]: values for s, values in cells.items()}, p, sc)
    results = _run(route, frame, [(f"r{names[s]}", names[s], s, mode) for s in cells])
    undeclared, stale = [], []
    for s, values in cells.items():
        actual = results[f"r{names[s]}"]
        if not isinstance(actual, Exception):
            actual = actual[: len(values)]
        expected = [oracle(v, s, mode) for v in values]
        allowed = declared(route, p, sc, s, mode, values)
        if isinstance(actual, Exception):
            outcome = type(actual)
        elif _matches(route, actual, expected):
            outcome = None
        else:
            outcome = WRONG_VALUE
        if outcome is None and allowed is not None:
            stale.append((s, "declared limit now passes"))
        elif outcome is not None and (allowed is None or outcome not in allowed):
            detail = actual if isinstance(actual, Exception) else list(zip(values, actual, expected))
            undeclared.append((s, outcome.__name__, str(detail)[:300]))
    return undeclared, stale


def assert_cells(route, p, sc, mode, cells):
    undeclared, stale = check_cells(route, p, sc, mode, cells)
    assert not undeclared, f"undeclared deviations ({route}, Decimal({p},{sc}), {mode}): {undeclared}"
    assert not stale, f"stale declarations ({route}, Decimal({p},{sc}), {mode}): {stale}"


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
@pytest.mark.parametrize("p,sc", SOURCES, ids=[f"dec{p}_{sc}" for p, sc in SOURCES])
@pytest.mark.parametrize("mode", MODES)
def test_decimal_round_sweep(backend_name, p, sc, mode):
    assert_cells(backend_name, p, sc, mode, {s: sweep_values(p, sc, s) for s in range(-3, p + 1)})


def _dec(*texts):
    return [None if text is None else D(text) for text in texts]


# The defects found by the sweep, each as the smallest value that triggered it.
REPORTED = [
    pytest.param(37, 37, _dec("0.1", "-0.1", None), -1, "half_to_even", id="quantum-does-not-fit-the-comparison-type"),
    pytest.param(37, 37, _dec("0.1", "-0.1", None), -3, "half_away_from_zero", id="quantum-1000-does-not-fit"),
    pytest.param(38, 37, _dec("5", "-5", None), -1, "half_to_even", id="doubling-the-remainder-overflows"),
    pytest.param(38, 37, _dec("5", "-5", None), -1, "half_away_from_zero", id="doubling-half-away"),
    pytest.param(38, 38, _dec("0.5", "-0.5", None), 0, "half_to_even", id="carry-not-castable-to-saturated-source"),
    pytest.param(38, 38, _dec("0.5", "-0.5", None), 0, "to_zero", id="truncation-carry-saturated-38-38"),
    pytest.param(38, 37, _dec("9.5", "-9.5", None), 0, "to_zero", id="truncation-carry-38-37"),
    pytest.param(38, 38, _dec("0.95", "-0.95", None), 1, "to_zero", id="truncation-carry-at-one-digit"),
    pytest.param(10, 2, _dec("5", "-5", None), -1, "half_to_even", id="sqlite-last-digit-of-5.0-is-not-0"),
    pytest.param(10, 1, _dec("0.5", "-0.5", None), 0, "half_to_even", id="sqlite-1.0-is-not-even"),
]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
@pytest.mark.parametrize("p,sc,values,s,mode", REPORTED)
def test_reported_decimal_round_defects(backend_name, p, sc, values, s, mode):
    assert_cells(backend_name, p, sc, mode, {s: values})
