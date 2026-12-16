"""round(): half-to-even default and mode= on every backend (backlog 244; narwhals#3698)."""
from __future__ import annotations

import math
import random
from decimal import ROUND_DOWN, ROUND_HALF_EVEN, ROUND_HALF_UP, Decimal, localcontext

import polars as pl
import pyarrow as pa
import pytest

import mountainash as ma
from mountainash.core.constants import DECIMAL_ROUNDING_MODES
from mountainash.core.types import BackendCapabilityError
from fixtures.backend_registry import ALL_BACKENDS, REGISTRY
from fixtures.call_expectations import ARROW_GATE_ACTIVE, expect_call_failure

_Q = {"half_to_even": ROUND_HALF_EVEN, "half_away_from_zero": ROUND_HALF_UP, "to_zero": ROUND_DOWN}
INT64_MIN, INT64_MAX = -(2**63), 2**63 - 1
NARWHALS_ROUTES = {n for n, s in REGISTRY.items() if s.family == "narwhals" or n == "pandas"}
PANDAS_ROUTES = {"pandas", "narwhals-pandas"}
NARWHALS_REFUSED_MODES = {"half_away_from_zero", "to_zero"}



def oracle_round(x, s, mode="half_to_even"):
    """The contract. int/Decimal: exact quantize. float, s<0: exact on the binary value.
    float, s>=0: ties judged on the IEEE product y = x*10**s; |y| >= 2**52 and non-finite
    values are returned unchanged."""
    if x is None:
        return None
    q = _Q[mode]
    with localcontext() as ctx:
        ctx.prec = 700
        if isinstance(x, int):
            return x if s >= 0 else int(Decimal(x).quantize(Decimal(1).scaleb(-s), rounding=q))
        if isinstance(x, Decimal):
            return x.quantize(Decimal(1).scaleb(-s), rounding=q)
        if math.isnan(x) or math.isinf(x):
            return x
        if s < 0:
            return float(Decimal(x).quantize(Decimal(1).scaleb(-s), rounding=q))
        y = x * 10**s
        if abs(y) >= 2**52:
            return x
        return float(Decimal(y).quantize(Decimal(1), rounding=q)) / 10**s


def fits_int64(v):
    return v is None or INT64_MIN <= v <= INT64_MAX


def has_tie(data, s):
    """True when the dataset holds an exact tie at ``s`` (half-even and half-away differ)."""
    return any(
        x is not None and not (isinstance(x, float) and (math.isnan(x) or math.isinf(x)))
        and oracle_round(x, s, "half_to_even") != oracle_round(x, s, "half_away_from_zero")
        for x in data
    )


TIES = [0.5, 1.5, 2.5, -0.5, -1.5, -2.5, 0.0, None]
NEAR = [0.125, 0.25, 0.375, 1.005, 2.675, 0.285, 1.15, -0.125, -2.675, None]
HUGE = [1e307, 2251799813685248.5, -2251799813685248.5, 1234.5678, None]            # s >= 0 only
NONFINITE = [float("inf"), float("-inf"), float("nan"), 0.5, None]
FLOATS_NEG = [15.0, 25.0, -25.0, 35.0, 1234.5, 5.0, -5.0, 4.999999999999999, None]  # |x| < 2**52
INTS = [15, 25, -25, 35, -15, 5, 0, 1234, None]                                      # nullable, typed
BIG_INTS = [45035996273704965, -45035996273704965, 4611686018427387905, -4611686018427387905,
            9000000000000000005, -9000000000000000005, 15, 25]                       # no nulls (sqlite ingest)
EXTREME_INTS = [INT64_MIN, INT64_MIN + 1, INT64_MIN + 2, INT64_MIN + 4, INT64_MAX, INT64_MAX - 1,
                INT64_MAX - 2, INT64_MAX - 4, 5, -5]                                 # no nulls; filtered per (s, mode)
DEC = [Decimal(v) if v is not None else None
       for v in ["-2.345", "0.000", "1.239", "1.235", "-1.235", "2.500", "-0.005", "15.000", "35.500", None]]
DEC_CARRY21 = [Decimal(v) if v is not None else None for v in ["9.5", "-9.5", "9.4", "5.0", "-0.5", "0.0", None]]
DEC_CARRY32 = [Decimal(v) if v is not None else None for v in ["9.99", "-9.99", "9.50", "0.05", "5.55", None]]
DEC38 = [Decimal(v) if v is not None else None
         for v in ["1234567890123456.785", "-1234567890123456.785", "1234567890123456.775",
                   "99999999999999999999999999999999.995", None]]


def frame(route, data, arrow_type):
    """Typed native frame (pandas routes: ArrowDtype; nullable ints stay ints)."""
    return REGISTRY[route].build_typed(pa.table({"v": pa.array(data, type=arrow_type)}), "t")


def run(route, data, expr, arrow_type=pa.float64()):
    out = ma.relation(frame(route, data, arrow_type)).select(expr.alias("r")).to_polars()
    return out["r"].to_list(), out.schema["r"]


def same(actual, expected, *, route=None):
    assert len(actual) == len(expected), (actual, expected)
    for a, e in zip(actual, expected):
        if isinstance(e, float) and math.isnan(e):
            ok = a is None if route == "ibis-sqlite" else (a is not None and math.isnan(a))
            assert ok, (actual, expected)
        elif e is None:
            assert a is None, (actual, expected)
        else:
            assert a == e, (actual, expected)


NARWHALS_REASON = "NW-MATH-11: Narwhals Expr.round has no mode (narwhals#3698); refused by declared policy"
PYARROW_TIE_REASON = (
    "NW-MATH-11: Narwhals-on-PyArrow rounds float and Decimal ties away from zero (and raises "
    "ArrowInvalid when a negative-decimals tie rounds past int64); Expr.round has no mode "
    "(narwhals#3698), no dtype-free Narwhals expression can correct it"
)
PYARROW_OVERFLOW_REASON = (
    "NW-MATH-11: pyarrow rounding multiplies by 10**s and raises ArrowInvalid on overflow "
    "(round(1e307, 2)); extreme edge, raises rather than returning a wrong value"
)
PYARROW_RANGE_REASON = "pyarrow cannot round an integer type to more negative digits than its range holds (ArrowInvalid; pre-existing)"
PYARROW_ULP_REASON = (
    "native pyarrow float round returns a value within one ulp of a representable result unchanged "
    "(round(1.9000000000000001, 1) is 1.9000000000000001; observed at 1 and 2 digits); pre-existing"
)
PYARROW_DECIMAL_REASON = (
    "pyarrow Decimal round keeps the input precision: a carry into a new digit overflows silently "
    "(wrong value) and negative digits beyond precision - scale raise ArrowInvalid (pre-existing, native)"
)
DECIMAL_REFUSAL_REASON = (
    "Decimal round is refused on the Arrow routes (pyarrow>=26.0.0; Arrow decimal kernel loses overflow status, item 441)"
)
NARWHALS_POLARS = {"narwhals-polars", "narwhals-lazy"}
NARWHALS_WIDEN_REASON = (
    "Narwhals cannot see the operand dtype: a 10**k literal beyond the integer range widens the "
    "result dtype (values are exact); Polars/Ibis keep the dtype"
)
SQLITE_UNTYPED = {"uint8", "uint16", "uint64"}
SQLITE_UNSIGNED_REASON = "ibis-sqlite cannot type unsigned integer columns (UnknownColumn); engine/ingest limit, not rounding"
NUMPY_PANDAS_REASON = "pandas Series.round on numpy int64 is float-based: inexact above 2**53 (pre-existing)"


def _product_overflows(data, s):
    return any(isinstance(x, float) and math.isfinite(x) and math.isinf(x * 10**s) for x in data)


def known_failure(route, *, mode=None, s=0, data=(), typed=True, int_max=None, dtype=None, decimal=None, ulp_neighbors=False):
    """Strict xfail for the declared, pre-existing engine limits; everything else must pass."""
    default_mode = mode in (None, "half_to_even")
    if ARROW_GATE_ACTIVE and decimal is not None and route in PANDAS_ROUTES | {"narwhals-pyarrow"}:
        # The declared Decimal round refusal precedes every older expectation (below pyarrow 26 they stand).
        return expect_call_failure(reason=DECIMAL_REFUSAL_REASON, errors=(BackendCapabilityError,))
    if route in NARWHALS_ROUTES and mode in NARWHALS_REFUSED_MODES:
        return expect_call_failure(reason=NARWHALS_REASON, errors=(BackendCapabilityError,))
    if ulp_neighbors and route in PANDAS_ROUTES and default_mode and s in (1, 2):
        return expect_call_failure(reason=PYARROW_ULP_REASON, errors=(AssertionError,))
    if decimal is not None and route in PANDAS_ROUTES | {"narwhals-pyarrow"}:
        precision, scale = decimal
        if s < 0 and -s >= precision - scale:
            return expect_call_failure(reason=PYARROW_DECIMAL_REASON, errors=(pa.lib.ArrowInvalid,))
        if s >= 0 and any(
            x is not None and abs(oracle_round(x, s, mode or "half_to_even")) >= 10 ** (precision - scale)
            for x in data
        ):
            return expect_call_failure(reason=PYARROW_DECIMAL_REASON, errors=(AssertionError, pa.lib.ArrowInvalid))
    if route in NARWHALS_POLARS and int_max is not None and s < 0 and 10 ** (-s) > int_max:
        return expect_call_failure(reason=NARWHALS_WIDEN_REASON, errors=(AssertionError,))
    if route == "ibis-sqlite" and dtype in SQLITE_UNTYPED:
        return expect_call_failure(reason=SQLITE_UNSIGNED_REASON, errors=(AttributeError, TypeError))
    if s < 0 and 10 ** (-s) > (int_max or INT64_MAX) and route in PANDAS_ROUTES | {"narwhals-pyarrow"} and typed:
        return expect_call_failure(reason=PYARROW_RANGE_REASON, errors=(pa.lib.ArrowInvalid,))
    if route in PANDAS_ROUTES | {"narwhals-pyarrow"} and typed and s > 0 and _product_overflows(data, s):
        return expect_call_failure(reason=PYARROW_OVERFLOW_REASON, errors=(pa.lib.ArrowInvalid,))
    if route == "narwhals-pyarrow" and default_mode and has_tie(data, s):
        return expect_call_failure(reason=PYARROW_TIE_REASON, errors=(AssertionError, pa.lib.ArrowInvalid))
    if route in PANDAS_ROUTES and not typed and s < 0 and any(
        isinstance(x, int) and abs(x) > 2**53 for x in data
    ):
        return expect_call_failure(reason=NUMPY_PANDAS_REASON, errors=(AssertionError,))
    return expect_call_failure(when=False, reason="", errors=())


def test_oracle_agrees_with_polars_reference():
    """The oracle is trusted because Polars (the reference backend) agrees on a sweep."""
    rnd = random.Random(244)
    xs = [round(rnd.uniform(-50, 50), rnd.randint(0, 4)) for _ in range(1500)] + [k / 8 for k in range(-40, 40)]
    for s in (0, 1, 2, 3):
        for mode in ("half_to_even", "half_away_from_zero"):
            got = pl.DataFrame({"x": xs}).select(pl.col("x").round(s, mode=mode))["x"].to_list()
            assert got == [oracle_round(x, s, mode) for x in xs], (s, mode)


@pytest.mark.parametrize("route", ALL_BACKENDS)
def test_typed_fixture_round_trips_big_ints_and_nullable_ints(route):
    """Guards the harness itself: large ints exact, nullable ints stay integer-typed."""
    got, dtype = run(route, BIG_INTS + EXTREME_INTS, ma.col("v"), pa.int64())
    assert got == BIG_INTS + EXTREME_INTS and dtype == pl.Int64
    got, dtype = run(route, [1, None, 3], ma.col("v"), pa.int64())
    assert got == [1, None, 3] and dtype == pl.Int64


def _extreme(s, mode):
    return [v for v in EXTREME_INTS if fits_int64(oracle_round(v, s, mode))]


@pytest.mark.cross_backend
@pytest.mark.parametrize("route", ALL_BACKENDS)
class TestDefaultIsHalfToEven:
    @pytest.mark.parametrize("s", [0, 1, 2])
    @pytest.mark.parametrize("data", [TIES, NEAR, HUGE, NONFINITE], ids=["ties", "near", "huge", "nonfinite"])
    def test_float_default_matches_oracle(self, route, data, s):
        with known_failure(route, s=s, data=data):
            actual, _ = run(route, data, ma.col("v").round(s))
            same(actual, [oracle_round(x, s) for x in data], route=route)

    def test_documented_example(self, route):
        data = [0.5, 1.5, 2.5, -0.5, -2.5]
        with known_failure(route, data=data):
            actual, _ = run(route, data, ma.col("v").round(0))
            assert actual == [0.0, 2.0, 2.0, 0.0, -2.0]

    @pytest.mark.parametrize("s", [0, 2])
    def test_float_result_dtype_is_float64(self, route, s):
        _, dtype = run(route, [0.5, 1.5, None], ma.col("v").round(s))
        assert dtype == pl.Float64

    @pytest.mark.parametrize("s", [0, 1])
    def test_integer_non_negative_decimals_is_identity(self, route, s):
        data = INTS[:-1] + BIG_INTS + EXTREME_INTS
        actual, dtype = run(route, data, ma.col("v").round(s), pa.int64())
        assert actual == data and dtype == pl.Int64

    @pytest.mark.parametrize("s", [-1, -2, -3])
    @pytest.mark.parametrize("name", ["nullable", "big", "extreme"])
    def test_integer_negative_decimals_default_exact(self, route, name, s):
        data = {"nullable": INTS, "big": BIG_INTS, "extreme": _extreme(s, "half_to_even")}[name]
        with known_failure(route, s=s, data=data):
            actual, dtype = run(route, data, ma.col("v").round(s), pa.int64())
            assert actual == [oracle_round(x, s) for x in data]
            assert dtype == pl.Int64

    @pytest.mark.parametrize("s", [-1, -2])
    @pytest.mark.parametrize("data", [FLOATS_NEG, NONFINITE], ids=["floats", "nonfinite"])
    def test_float_negative_decimals_default(self, route, data, s):
        with known_failure(route, s=s, data=data):
            actual, dtype = run(route, data, ma.col("v").round(s))
            same(actual, [oracle_round(x, s) for x in data], route=route)
            assert dtype == pl.Float64

    @pytest.mark.parametrize("s", [-1, -2])
    def test_negative_decimals_numpy_backed_untyped(self, route, s, backend_factory):
        """Untyped (numpy-backed pandas) frames: non-null ints incl. large, and floats."""
        for data in (BIG_INTS, FLOATS_NEG[:-1] + [float("inf")]):
            with known_failure(route, s=s, data=data, typed=False):
                df = backend_factory.create({"v": data}, route)
                out = ma.relation(df).select(ma.col("v").round(s).alias("r")).to_polars()["r"].to_list()
                same(out, [oracle_round(x, s) for x in data], route=route)


@pytest.mark.cross_backend
@pytest.mark.parametrize("route", ALL_BACKENDS)
@pytest.mark.parametrize("mode", DECIMAL_ROUNDING_MODES)
class TestExplicitMode:
    @pytest.mark.parametrize("s", [0, 1, 2])
    @pytest.mark.parametrize("data", [TIES + NEAR[:-1], HUGE, NONFINITE], ids=["ties", "huge", "nonfinite"])
    def test_float_mode_matches_oracle(self, route, mode, s, data):
        with known_failure(route, mode=mode, s=s, data=data):
            actual, _ = run(route, data, ma.col("v").round(s, mode=mode))
            same(actual, [oracle_round(x, s, mode) for x in data], route=route)

    @pytest.mark.parametrize("s", [1, 2])
    def test_integer_non_negative_decimals_identity_in_every_mode(self, route, mode, s):
        """to_zero on ints must not go through a float product (1844674407370955161 * 10 overflows)."""
        data = [1844674407370955161, 9000000000000000005, -9000000000000000005, INT64_MAX, INT64_MIN, 15]
        with known_failure(route, mode=mode, s=s, data=data):
            actual, dtype = run(route, data, ma.col("v").round(s, mode=mode), pa.int64())
            assert actual == data and dtype == pl.Int64

    @pytest.mark.parametrize("s", [-1, -2, -3])
    @pytest.mark.parametrize("name", ["nullable", "big", "extreme"])
    def test_integer_negative_decimals_mode(self, route, mode, s, name):
        data = {"nullable": INTS, "big": BIG_INTS, "extreme": _extreme(s, mode)}[name]
        with known_failure(route, mode=mode, s=s, data=data):
            actual, dtype = run(route, data, ma.col("v").round(s, mode=mode), pa.int64())
            assert actual == [oracle_round(x, s, mode) for x in data] and dtype == pl.Int64

    @pytest.mark.parametrize("s", [-1, -2])
    @pytest.mark.parametrize("data", [FLOATS_NEG, NONFINITE], ids=["floats", "nonfinite"])
    def test_float_negative_decimals_mode(self, route, mode, s, data):
        with known_failure(route, mode=mode, s=s, data=data):
            actual, _ = run(route, data, ma.col("v").round(s, mode=mode))
            same(actual, [oracle_round(x, s, mode) for x in data], route=route)

    def test_mode_without_decimals(self, route, mode):
        with known_failure(route, mode=mode, data=TIES):
            actual, _ = run(route, TIES, ma.col("v").round(mode=mode))
            same(actual, [oracle_round(x, 0, mode) for x in TIES], route=route)

    @pytest.mark.parametrize("s", [-19, -20])
    def test_very_large_negative_precision_rounds_ints_to_zero(self, route, mode, s):
        with known_failure(route, mode=mode, s=s, data=INTS):
            actual, _ = run(route, INTS, ma.col("v").round(s, mode=mode), pa.int64())
            assert actual == [None if x is None else 0 for x in INTS]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", [r for r in ALL_BACKENDS if r != "ibis-sqlite"])  # sqlite has no DECIMAL (declared refusal covered in test_arithmetic_essentials)
@pytest.mark.parametrize("s", [3, 2, 0, -1, -2])
@pytest.mark.parametrize("mode", [None, *DECIMAL_ROUNDING_MODES])
@pytest.mark.parametrize("scale", [(12, 3), (38, 3), (2, 1), (3, 2)], ids=["dec12", "dec38", "dec21", "dec32"])
def test_decimal_operands_honour_mode(backend_name, s, mode, scale, declared_decimal_frame):
    """Includes carry into a new digit (Decimal(2,1) 9.5 -> 10; Decimal(3,2) 9.99 -> 10.00)."""
    route = backend_name
    data = {(12, 3): DEC, (38, 3): DEC38, (2, 1): DEC_CARRY21, (3, 2): DEC_CARRY32}[scale]
    frame_ = declared_decimal_frame({"a": data}, {"a": scale})
    expr = ma.col("a").round(s) if mode is None else ma.col("a").round(s, mode=mode)
    expected = [oracle_round(x, s, mode or "half_to_even") for x in data]
    # With the gate active the Decimal refusal (known_failure) precedes the tie limit, which is retired for Decimals.
    default_tie = (
        not ARROW_GATE_ACTIVE and route == "narwhals-pyarrow" and mode in (None, "half_to_even") and has_tie(data, s)
    )
    with known_failure(route, mode=mode, s=s, data=data, decimal=scale) if not default_tie else expect_call_failure(
        reason="NW-MATH-11: Narwhals-on-PyArrow Decimal ties round half away from zero (declared; "
               "equally for the default and an explicit half_to_even)",
        errors=(AssertionError, pa.lib.ArrowInvalid),
    ):
        out = ma.relation(frame_).select(expr.alias("r")).to_polars()
        assert out.schema["r"].is_decimal()
        if s >= 0 and route.startswith("ibis"):
            assert out.schema["r"].scale == min(s, scale[1])  # Ibis types Decimal.round(s) as scale s
        assert out["r"].to_list() == expected


POLARS_ENGINE_ROUTES = {"polars", "polars-lazy", "narwhals-polars", "narwhals-lazy"}
LARGE_FLOAT_REASON = (
    "known divergence (round, negative decimals): floats >= 2**52 can be one ulp inexact on "
    "Polars-engine routes because Polars float % is a - floor(a / p) * p"
)


@pytest.mark.cross_backend
@pytest.mark.parametrize("route", ALL_BACKENDS)
def test_large_float_negative_decimals(route):
    """Pins the accepted divergence: round(5.4340135638844944e23, -1) is exact on every route but
    the Polars engine, whose float remainder is inexact at this magnitude (one ulp)."""
    data = [5.4340135638844944e23]
    expected = [oracle_round(x, -1) for x in data]
    with expect_call_failure(
        when=route in POLARS_ENGINE_ROUTES, reason=LARGE_FLOAT_REASON, errors=(AssertionError,)
    ):
        actual, _ = run(route, data, ma.col("v").round(-1))
        same(actual, expected, route=route)


def _narrow_cases():
    out = []
    for name, (at, lo, hi) in {
        "int8": (pa.int8(), -(2**7), 2**7 - 1), "int16": (pa.int16(), -(2**15), 2**15 - 1),
        "int32": (pa.int32(), -(2**31), 2**31 - 1), "uint8": (pa.uint8(), 0, 2**8 - 1),
        "uint16": (pa.uint16(), 0, 2**16 - 1), "uint32": (pa.uint32(), 0, 2**32 - 1),
        "uint64": (pa.uint64(), 0, 2**63 - 1),
    }.items():
        base = [65, -65, 15, 25, -25, 35, 5, 0, 1, 127, -128, lo, hi, hi - 1, lo + 1]
        out.append(pytest.param(at, lo, hi, sorted({v for v in base if lo <= v <= hi}), id=name))
    return out


@pytest.mark.cross_backend
@pytest.mark.parametrize("route", ALL_BACKENDS)
@pytest.mark.parametrize("arrow_type,lo,hi,base", _narrow_cases())
@pytest.mark.parametrize("mode", [None, *DECIMAL_ROUNDING_MODES])
@pytest.mark.parametrize("s", [-1, -2, -3, 0, 1])
def test_narrow_and_unsigned_integers(route, arrow_type, lo, hi, base, mode, s):
    """Narrow/unsigned ints: intermediates must not wrap; the input dtype is kept where the
    correctly rounded result is representable (others are the documented overflow case)."""
    data = [v for v in base if lo <= oracle_round(v, s, mode or "half_to_even") <= hi]
    expr = ma.col("v").round(s) if mode is None else ma.col("v").round(s, mode=mode)
    with known_failure(route, mode=mode, s=s, data=data, int_max=hi, dtype=str(arrow_type)):
        actual, dtype = run(route, data, expr, arrow_type)
        assert actual == [oracle_round(v, s, mode or "half_to_even") for v in data]
        if route == "ibis-sqlite":  # SQLite has one integer storage class: width is not carried
            assert dtype.is_integer()
        else:
            assert dtype == pl.from_arrow(pa.array([], type=arrow_type)).dtype


@pytest.mark.cross_backend
@pytest.mark.parametrize("route", ALL_BACKENDS)
@pytest.mark.parametrize("mode", [None, *DECIMAL_ROUNDING_MODES])
@pytest.mark.parametrize("s", [0, 1, 2, 3])
def test_float_near_tie_sweep(route, mode, s):
    """Every x.xx5-style decimal tie judged on the IEEE product, not the engine's own tie rule."""
    grid = [k / 200 for k in range(-400, 400)]
    near = [math.nextafter(v, d) for v in grid for d in (math.inf, -math.inf)]  # one ulp either side of each tie
    data = grid + near + [4.85, 4.65, 0.285, 1.005, 2.675, 1.15] + [
        -0.49999999999999994, 0.49999999999999994, -0.049999999999999996, 0.049999999999999996,
        -0.004999999999999999, 0.004999999999999999,
    ]
    expr = ma.col("v").round(s) if mode is None else ma.col("v").round(s, mode=mode)
    with known_failure(route, mode=mode, s=s, data=data, ulp_neighbors=True):
        actual, _ = run(route, data, expr)
        same(actual, [oracle_round(x, s, mode or "half_to_even") for x in data], route=route)


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend", ["polars", "polars-lazy"])
@pytest.mark.parametrize("rows", [3, 0])
def test_literal_round_keeps_relation_cardinality(backend, rows):
    """A projection of only a literal still has one row per input row (project broadcast)."""
    df = pl.DataFrame({"a": pl.Series(list(range(rows)), dtype=pl.Int64)})
    source = df.lazy() if backend == "polars-lazy" else df
    out = ma.relation(source).select(ma.lit(1.239).round(2, mode="to_zero").alias("r")).to_polars()
    assert out.height == rows
