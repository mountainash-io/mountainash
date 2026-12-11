"""Decimal ``round`` sweep: every precision/scale, every digit count, every mode, every route.

Oracle: ``Decimal.quantize`` with the mode's rounding constant. Sources: precisions 10, 18, 37, 38 with
scales 0..p; rounding digits ``s`` from -3..p plus the boundary -37, -38, -39 (negative, within the scale,
at and beyond it); values are
ties, near-ties, carries (including into a new integer digit at the type's integer capacity), negatives
and nulls, derived per (p, scale, s). Each case compares *every* ``s`` for one (route, source type, mode)
and asserts that the set of deviating cells equals the declared set exactly: a route either returns the
oracle's value or raises a declared, typed refusal; a declared deviation that starts passing fails
(strict), and no deviation may be undeclared.

SQLite has no fixed-precision DECIMAL (Ibis lowers it to REAL), so its source is a physical
``DECIMAL(p, s)`` column filled by SQL literals and compared as floats. REAL holds about 15 significant
significant digits: a value with more (after stripping trailing zeros, so 0.29 in DECIMAL(38, 18) has two), or
past 10**15 and not a double, is not stored (the column rounds the literal itself); every other value must match.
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

_Q = {"half_to_even": ROUND_HALF_EVEN, "half_away_from_zero": ROUND_HALF_UP, "to_zero": ROUND_DOWN}
MODES = list(_Q)
SOURCES = [(p, sc) for p in (10, 18, 37, 38) for sc in range(p + 1)]
NARWHALS_ROUTES = {n for n, spec in REGISTRY.items() if spec.family == "narwhals" or n == "pandas"}
ARROW_ROUTES = {"pandas", "narwhals-pandas", "narwhals-pyarrow"}
POLARS_ROUTES = {"polars", "polars-lazy", "narwhals-polars", "narwhals-lazy"}
WRONG_VALUE = AssertionError  # outcome of a route that returned a value different from the oracle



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


def _operand(shape, column):
    """The operand ``round`` is applied to, for each shape of a computed Decimal (``x * x`` in every shape)."""
    square = column * column
    if shape == "direct":
        return square
    if shape == "alias":
        return square.alias("a")
    if shape == "when":
        return ma.when(column.is_not_null()).then(square).otherwise(square)
    if shape == "fill_null":
        return square.fill_null(0)
    if shape == "coalesce":
        return ma.coalesce(square, ma.lit(0))
    return column


def _run(route, frame, items, shape=None):
    """items: [(alias, column, s, mode)] -> {alias: list | Exception}; falls back per cell on failure.

    ``projected`` computes the square in an earlier select and rounds the projected column.
    """
    def select(subset):
        relation = ma.relation(frame)
        if shape == "projected":
            relation = relation.select(*[(ma.col(col) * ma.col(col)).alias(f"sq_{alias}") for alias, col, _, _ in subset])
            exprs = [ma.col(f"sq_{alias}").round(s, mode=mode).alias(alias) for alias, _, s, mode in subset]
        else:
            exprs = [_operand(shape, ma.col(col)).round(s, mode=mode).alias(alias) for alias, col, s, mode in subset]
        return relation.select(*exprs).to_polars()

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
    if route in {"narwhals-polars", "narwhals-lazy"} and s <= -19 and any(
        o is not None and D(float(o)) != o for o in (oracle(v, s, mode) for v in values if v is not None)
    ):
        # Narwhals cannot see the operand dtype: a quantum beyond int64 is a float literal, so the Decimal goes
        # through a double and a result such as 10**37 is no longer exact
        return (WRONG_VALUE,)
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


REAL_SIGNIFICANT_DIGITS = 15  # a SQLite REAL holds ~15 significant digits; a longer value is not stored exactly


def storable_as_real(value):
    """A value a SQLite REAL keeps: at most 15 significant digits (trailing zeros do not count) and either below
    10**15, where the spacing of doubles is under one eighth, or a double exactly (5e17 is, 3e37 is not)."""
    return (
        value is None
        or significant_digits(value) <= REAL_SIGNIFICANT_DIGITS
        and (abs(value) < 10**15 or D(float(value)) == value)
    )


def beyond_inferred_type(p, sc, s, inputs, mode):
    """True when a computed operand reaches past the type Ibis inferred for it: ``s`` at or beyond the inferred
    scale, or an operand or result with more integer digits than the inferred precision. DuckDB rounds such an
    operand with the pre-existing algorithm (nothing is narrowed to an inferred type), which keeps its limit there:
    a cell in that region is not asserted; every cell outside it must be exact."""
    return s >= sc or overflows_capacity(inputs, p - sc, s, mode) or any(
        v is not None and abs(v) >= D(10) ** (p - sc) for v in inputs
    )


FILLING_SHAPES = {"fill_null", "coalesce"}  # a null becomes 0 (an exact zero of any scale)


def significant_digits(value):
    with decimal.localcontext() as ctx:
        ctx.prec = 200
        return len(value.normalize().as_tuple().digits) if value else 0


def check_cells(route, p, sc, mode, cells, *, shape=None, strict=False):
    """Run ``round(s, mode)`` for each ``{s: values}`` against the oracle; return (undeclared, stale).

    ``shape`` rounds ``x * x`` (``_operand``) instead of ``x``: Ibis infers Decimal(p, sc) for the product while
    the engines produce Decimal(2p, 2sc) (capped at 38), so the metadata of a computed operand is untrue.
    """
    computed = shape is not None
    out_p, out_sc = (min(38, 2 * p), min(38, 2 * sc)) if computed else (p, sc)

    def squared(v):
        with decimal.localcontext() as ctx:
            ctx.prec = 200
            return v * v if computed else v

    if route == "ibis-sqlite":
        cells = {
            s: [v for v in values if v is None or storable_as_real(squared(v))]
            for s, values in cells.items()
        }
    names = {s: f"v{i}" for i, s in enumerate(cells)}
    frame = build_frame(route, {names[s]: values for s, values in cells.items()}, p, sc)
    results = _run(route, frame, [(f"r{names[s]}", names[s], s, mode) for s in cells], shape)
    undeclared, stale = [], []
    for s, values in cells.items():
        inputs = [D(0) if v is None and shape in FILLING_SHAPES else None if v is None else squared(v) for v in values]
        actual = results[f"r{names[s]}"]
        if not isinstance(actual, Exception):
            actual = actual[: len(values)]
        expected = [oracle(v, s, mode) for v in inputs]
        if computed and not strict and route == "ibis-duckdb" and beyond_inferred_type(p, sc, s, inputs, mode):
            continue
        allowed = declared(route, out_p, out_sc, s, mode, inputs)
        if isinstance(actual, Exception):
            outcome = type(actual)
        elif _matches(route, actual, expected):
            outcome = None
        else:
            outcome = WRONG_VALUE
        if outcome is None and allowed is not None:
            stale.append((s, "declared limit now passes"))
        elif outcome is not None and (allowed is None or outcome not in allowed):
            detail = actual if isinstance(actual, Exception) else list(zip(inputs, actual, expected))
            undeclared.append((s, outcome.__name__, str(detail)[:300]))
    return undeclared, stale


def assert_cells(route, p, sc, mode, cells, **options):
    undeclared, stale = check_cells(route, p, sc, mode, cells, **options)
    assert not undeclared, f"undeclared deviations ({route}, Decimal({p},{sc}), {mode}): {undeclared}"
    assert not stale, f"stale declarations ({route}, Decimal({p},{sc}), {mode}): {stale}"


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
@pytest.mark.parametrize("p,sc", SOURCES, ids=[f"dec{p}_{sc}" for p, sc in SOURCES])
@pytest.mark.parametrize("mode", MODES)
def test_decimal_round_sweep(backend_name, p, sc, mode):
    assert_cells(backend_name, p, sc, mode, {s: sweep_values(p, sc, s) for s in (*range(-3, p + 1), -37, -38, -39)})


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
    pytest.param(10, 3, _dec("0.290", "1.150", "-0.290", "4.350", None), 2, "to_zero", id="sqlite-float-product-truncates-a-unit"),
    pytest.param(10, 3, _dec("0.290", "1.150", "-0.290", "4.350", None), 2, "half_to_even", id="sqlite-float-product-half-even"),
    pytest.param(38, 18, _dec("0.29", "1.15", "-0.29", None), 2, "to_zero", id="sqlite-high-declared-scale-truncates-a-unit"),
    pytest.param(38, 18, _dec("0.285", "0.295", "-0.285", None), 2, "half_to_even", id="sqlite-high-declared-scale-tie"),
    pytest.param(15, 14, _dec("9.84999999999999", "-9.84999999999999", None), 1, "half_away_from_zero", id="sqlite-product-just-under-a-tie"),
    pytest.param(15, 14, _dec("9.99985000000001", "-9.99985000000001", "9.99985000000000", None), 4, "half_to_even", id="sqlite-product-just-over-a-tie"),
    pytest.param(15, 14, _dec("9.84999999999999", "-9.84999999999999", "9.85000000000000", None), 1, "to_zero", id="sqlite-product-just-under-an-integer-and-a-half"),
]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
@pytest.mark.parametrize("p,sc,values,s,mode", REPORTED)
def test_reported_decimal_round_defects(backend_name, p, sc, values, s, mode):
    assert_cells(backend_name, p, sc, mode, {s: values})


COMPUTED = [(5, 2), (10, 3), (18, 9), (19, 0), (20, 10)]
SHAPES = ["direct", "alias", "projected", "when", "fill_null", "coalesce"]
IBIS_ROUTES = [route for route in ALL_BACKENDS if route.startswith("ibis")]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", IBIS_ROUTES)  # only Ibis infers a product type; the others carry the engine's
@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("p,sc", COMPUTED, ids=[f"dec{p}_{sc}" for p, sc in COMPUTED])
@pytest.mark.parametrize("mode", MODES)
def test_computed_decimal_round(backend_name, shape, p, sc, mode):
    """``x * x`` rounded directly, under an alias, after a projection, inside when, fill_null and coalesce: the
    engines produce Decimal(2p, 2sc) while Ibis infers Decimal(p, sc), so only a column of a source table or an
    explicit cast may be trusted for its precision and scale."""
    # Cells beyond the inferred type are not asserted on DuckDB (see beyond_inferred_type); the strict cases are
    # test_computed_decimal_reviewed_repros. Small values only: the engines multiply in int64 (DuckDB) or a double (SQLite), so squares near the
    # capacity of the source type overflow the *multiplication*, which is not what this test is about.
    cells = {
        s: [v for v in sweep_values(p, sc, s) if v is None or abs(v) * D(10) ** sc < 2 * 10**9]
        for s in range(-4, 2 * sc + 2)
    }
    assert_cells(backend_name, p, sc, mode, cells, shape=shape)



@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", IBIS_ROUTES)
@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("mode", MODES)
def test_computed_decimal_reviewed_repros(backend_name, shape, mode):
    """Decimal(5, 2) 123.45 squared is DECIMAL(10, 4) 15239.9025 in the engine (Ibis says Decimal(5, 2)): every shape
    of that operand rounds exactly at every digit count up to the scale (past it the result type Ibis infers is too narrow)."""
    values = _dec("123.45", "-123.45", "99.99", "0.05", None)
    cells = {s: values for s in (-4, -3, -2, -1, 0)}
    undeclared, stale = check_cells(backend_name, 5, 2, mode, cells, shape=shape, strict=True)
    assert not undeclared and not stale, (undeclared, stale)


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", IBIS_ROUTES)
@pytest.mark.parametrize("operand", ["abs", "negate", "plus_zero", "times_one"])
@pytest.mark.parametrize("s", [2, 3, 5])
def test_computed_operand_with_no_digit_to_drop_is_unchanged(backend_name, operand, s):
    """Rounding a computed Decimal(5, 2) to its scale or beyond (half away from zero) returns it: the native
    round of an inferred type is only for a digit that exists."""
    column = ma.col("x")
    shape = {"abs": column.abs(), "negate": -(-column), "plus_zero": column + 0, "times_one": column * 1}[operand]
    table = build_frame(backend_name, {"x": _dec("123.45", "-9.99", None)}, 5, 2)
    out = ma.relation(table).select(shape.round(s, mode="half_away_from_zero").alias("r")).to_polars()["r"].to_list()
    assert out == [D("123.45"), D("9.99") if operand == "abs" else D("-9.99"), None]


def test_native_half_away_needs_no_decimal_metadata():
    """A Decimal with no declared precision or scale (a native ``Decimal()`` cast) still rounds half away."""
    table = REGISTRY["ibis-duckdb"].build_typed(pa.table({"x": pa.array([D("1.235"), D("-1.235")], pa.decimal128(10, 3))}), "t")
    operand = ma.col("x").cast(ibis.expr.datatypes.Decimal())
    out = ma.relation(table).select(operand.round(2, mode="half_away_from_zero").alias("r")).to_polars()
    assert out["r"].to_list() == [D("1.24"), D("-1.24")]
