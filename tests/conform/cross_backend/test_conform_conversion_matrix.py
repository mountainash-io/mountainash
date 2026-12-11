"""Cross-backend conform conversion matrix (backlog 432): uniform or declared on all nine routes."""
from __future__ import annotations

import pyarrow as pa
import pytest

import mountainash as ma
from fixtures.backend_registry import ALL_BACKENDS, REGISTRY
from fixtures.call_expectations import expect_call_failure
from mountainash.conform import FractionalIntegerConversionError, InvalidBooleanValueError
from mountainash.core.dtypes import ListDtype, MountainashDtype, StructDtype, TimestampDtype
from mountainash.core.types import BackendCapabilityError
from mountainash.typespec import FieldDefinition, TableSchema, UniversalType

PANDAS_ROUTES = {"pandas", "narwhals-pandas"}


def conform_column(
    backend_name, values, field, *, contract=None, typed: pa.DataType | None = None, schema_rounding=None,
):
    """Build one column ``x`` on the route and return the conform relation."""
    if typed is None:
        source = REGISTRY[backend_name].build({"x": values}, "t")
    else:
        source = REGISTRY[backend_name].build_typed(pa.table({"x": pa.array(values, typed)}), "t")
    kwargs = {"contract": contract} if contract else {}
    return ma.relation(source).conform(TableSchema(fields={"x": field}, rounding=schema_rounding), **kwargs)


def conformed(backend_name, values, field, **kw):
    return conform_column(backend_name, values, field, **kw).to_polars()["x"].to_list()


# ---------------------------------------------------------------------------
# float -> integer (D1): scale-0 rescale; declared ``rounding``; fractional fails by default
# ---------------------------------------------------------------------------

TIES = [1.5, 2.5, -1.5, -2.5, 0.5]
EXPECTED = {
    "half_to_even": [2, 2, -2, -2, 0],
    "half_away_from_zero": [2, 3, -2, -3, 1],
    "to_zero": [1, 2, -1, -2, 0],
}
NARWHALS_NO_MODE = {"pandas", "narwhals-polars", "narwhals-pandas", "narwhals-lazy", "narwhals-pyarrow"}
PYARROW_TIE = "NW-MATH-11: Narwhals-on-PyArrow rounds float ties away from zero; Expr.round has no mode (narwhals#3698)"


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
@pytest.mark.parametrize("mode", EXPECTED)
def test_float_to_integer_with_declared_rounding(backend_name, mode):
    field = FieldDefinition(type=UniversalType.INTEGER, rounding=mode)
    if mode != "half_to_even" and backend_name in NARWHALS_NO_MODE:
        with pytest.raises(BackendCapabilityError):
            conformed(backend_name, TIES, field)
        return
    with expect_call_failure(
        when=backend_name == "narwhals-pyarrow" and mode == "half_to_even",
        reason=PYARROW_TIE,
        errors=(AssertionError,),
    ):
        assert conformed(backend_name, TIES, field) == EXPECTED[mode]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
@pytest.mark.parametrize("values", [[1.5], [1.0, 2.5]])
def test_fractional_float_with_error_policy_fails_typed(backend_name, values):
    with pytest.raises(FractionalIntegerConversionError) as raised:
        conformed(backend_name, values, FieldDefinition(type=UniversalType.INTEGER, rounding="error"))
    assert raised.value.field_name == "x"


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_whole_valued_float_without_rounding_converts(backend_name):
    out = conformed(backend_name, [1.0, 2.0, -3.0, 1e15], FieldDefinition(type=UniversalType.INTEGER))
    assert out == [1, 2, -3, 1000000000000000]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_null_float_without_rounding_stays_null(backend_name):
    out = conformed(backend_name, [1.0, None, 2.0], FieldDefinition(type=UniversalType.INTEGER), typed=pa.float64())
    assert out == [1, None, 2]


INTEGER = FieldDefinition(type=UniversalType.INTEGER)
STRICT = FieldDefinition(type=UniversalType.INTEGER, rounding="error")  # policy "error": fractional values fail
DISCARD_VALUE = {"data_type": "discard_value"}
DISCARD_ROW = {"data_type": "discard_row"}
NAN, INF = float("nan"), float("inf")
INT_CAST_NAN_QUIRK = "numpy-backed pandas cannot hold nulls in an integer cast input (pre-existing IntCastingNaNError)"


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_fractional_under_discard_value_is_null(backend_name):
    out = conformed(backend_name, [1.5, 2.0], STRICT, contract=DISCARD_VALUE, typed=pa.float64())
    assert out == [None, 2]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_fractional_under_discard_row_drops_the_row(backend_name):
    out = conformed(backend_name, [1.5, 2.0], STRICT, contract=DISCARD_ROW, typed=pa.float64())
    assert out == [2]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_plain_numpy_pandas_discard_keeps_its_null_cast_quirk(backend_name):
    from pandas.errors import IntCastingNaNError

    with expect_call_failure(
        when=backend_name in PANDAS_ROUTES, reason=INT_CAST_NAN_QUIRK, errors=(IntCastingNaNError,),
    ):
        assert conformed(backend_name, [1.5, 2.0], STRICT, contract=DISCARD_VALUE) == [None, 2]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_overflow_and_nonfinite_under_discard_value_are_null(backend_name):
    out = conformed(
        backend_name, [1e20, NAN, INF, -INF, 2.0], INTEGER, contract=DISCARD_VALUE, typed=pa.float64(),
    )
    assert out == [None, None, None, None, 2]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_overflow_under_discard_value_with_rounding_is_null(backend_name):
    field = FieldDefinition(type=UniversalType.INTEGER, rounding="half_to_even")
    out = conformed(backend_name, [1.5, 2.0, 1e20], field, contract=DISCARD_VALUE, typed=pa.float64())
    assert out == [2, 2, None]


# Non-finite and overflow under coerce keep today's engine behaviour (not "fractional").
# Probed: Polars/Narwhals-Polars/Narwhals-lazy/PyArrow/DuckDB raise their engine error;
# numpy-backed pandas and SQLite saturate 1e20 to int64 max (pre-existing, out of scope).
SATURATING = {"pandas", "narwhals-pandas", "ibis-sqlite"}


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_overflow_under_coerce_keeps_engine_behaviour(backend_name):
    if backend_name in SATURATING:
        assert conformed(backend_name, [1e20, 2.0], INTEGER) == [9223372036854775807, 2]
        return
    with pytest.raises(Exception) as raised:
        conformed(backend_name, [1e20, 2.0], INTEGER)
    assert not isinstance(raised.value, FractionalIntegerConversionError)


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
@pytest.mark.parametrize("bad", [NAN, INF, -INF])
def test_nonfinite_is_not_reported_as_fractional(backend_name, bad):
    try:
        conformed(backend_name, [bad, 2.0], INTEGER, typed=pa.float64())
    except FractionalIntegerConversionError:
        pytest.fail("non-finite values keep engine behaviour, they are not 'fractional'")
    except Exception:
        pass


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
@pytest.mark.parametrize("rounding", [None, "half_to_even"])
def test_integer_source_declared_integer_is_untouched(backend_name, rounding):
    field = FieldDefinition(type=UniversalType.INTEGER, rounding=rounding)
    assert conformed(backend_name, [1, 2], field, typed=pa.int64()) == [1, 2]



# Nested members and elements (probed). Routes that cannot hold or convert the structure at
# all refuse independently of this feature: pandas routes cannot preserve null struct input,
# Narwhals has no native list-element expression, SQLite has no struct/array types.
def _struct_field(rounding):
    return FieldDefinition(
        type=UniversalType.OBJECT, fields={"a": FieldDefinition(type=UniversalType.INTEGER, rounding=rounding)},
    )


def _array_field(rounding):
    return FieldDefinition(
        type=UniversalType.ARRAY, element=FieldDefinition(type=UniversalType.INTEGER, rounding=rounding),
    )


NESTED = {
    "struct": (_struct_field, pa.struct([("a", pa.float64())]), lambda v: {"a": v}),
    "array": (_array_field, pa.list_(pa.float64()), lambda v: [v]),
}
NESTED_REFUSING = {"pandas", "narwhals-pandas", "narwhals-polars", "narwhals-lazy", "narwhals-pyarrow"}  # array routes


# NW-CAST-03: Narwhals-on-PyArrow struct construction fails on one-row inputs (see
# tests/expressions/cross_backend/test_nested_cast.py), so nested cases use two rows.
def _nested_expected(kind, backend_name):
    """Pre-existing refusal class for a route that cannot run the nested conversion, else None."""
    from ibis.common.exceptions import UnsupportedBackendType

    if backend_name == "ibis-sqlite":
        return UnsupportedBackendType
    if kind == "struct" and backend_name in PANDAS_ROUTES:
        return BackendCapabilityError
    return None


# Owner decision: on Narwhals routes nested float->integer members keep the direct container cast
# (whole values convert, fractional values truncate or hit the engine's own strict cast) because
# Narwhals has no list-element expression (declared fact, known-divergences.md). Strict xfail pins it.
NESTED_CHECKED = {"polars", "polars-lazy", "ibis-duckdb"}
NESTED_TRUNCATING = {"narwhals-polars", "narwhals-lazy"}


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
@pytest.mark.parametrize("kind", NESTED)
def test_nested_fractional_without_rounding_fails(backend_name, kind):
    build, typ, wrap = NESTED[kind]
    refusal = _nested_expected(kind, backend_name)
    rows = [wrap(2.0), wrap(1.5)]
    if refusal is not None:
        with pytest.raises(refusal):
            conformed(backend_name, rows, build("error"), typed=typ)
        return
    if backend_name in NESTED_CHECKED:
        with pytest.raises(FractionalIntegerConversionError):
            conformed(backend_name, rows, build("error"), typed=typ)
        return
    errors = (pytest.fail.Exception,) if backend_name in NESTED_TRUNCATING else (pa.ArrowInvalid,)
    with expect_call_failure(
        reason=(
            "Narwhals has no list-element expression (declared fact): nested float->integer keeps the "
            "direct container cast; fractional values truncate (Polars) or hit the engine's strict cast (PyArrow)"
        ),
        errors=errors,
    ):
        with pytest.raises(FractionalIntegerConversionError):
            conformed(backend_name, rows, build("error"), typed=typ)


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
@pytest.mark.parametrize("kind", NESTED)
def test_nested_whole_valued_without_rounding_converts(backend_name, kind):
    build, typ, wrap = NESTED[kind]
    refusal = _nested_expected(kind, backend_name)
    rows = [wrap(2.0), wrap(3.0)]
    if refusal is not None:
        with pytest.raises(refusal):
            conformed(backend_name, rows, build("error"), typed=typ)
        return
    assert conformed(backend_name, rows, build("error"), typed=typ) == [wrap(2), wrap(3)]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ["polars", "polars-lazy", "ibis-duckdb"])
@pytest.mark.parametrize("kind", NESTED)
def test_nested_declared_rounding_converts(backend_name, kind):
    build, typ, wrap = NESTED[kind]
    assert conformed(backend_name, [wrap(2.5)], build("half_to_even"), typed=typ) == [wrap(2)]


def test_narwhals_list_element_gap_is_a_declared_information_fact():
    from mountainash.core.capabilities import CapabilityRegistry
    from mountainash.core.capabilities.catalogue import InformationQuery
    from mountainash.core.capabilities.schema import CapabilityLevel
    from mountainash.expressions.backends.capabilities.narwhals.family._scope import SCOPE
    from mountainash.expressions.core.expression_system.function_keys.enums import FKEY_MOUNTAINASH_SCALAR_LIST

    found = CapabilityRegistry.reader(SCOPE).search(
        InformationQuery(operation=FKEY_MOUNTAINASH_SCALAR_LIST.ELEMENT, level=CapabilityLevel.UNSUPPORTED)
    )
    assert len(found) == 1
    assert "truncates fractional values" in found[0].assertion.message


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ["narwhals-polars", "narwhals-lazy", "narwhals-pandas", "narwhals-pyarrow"])
def test_array_element_rounding_stays_refused_on_narwhals(backend_name):
    """Pre-existing: per-element conversion needs a list-element expression Narwhals lacks."""
    build, typ, wrap = NESTED["array"]
    with pytest.raises(BackendCapabilityError):
        conformed(backend_name, [wrap(2.5), wrap(3.5)], build("half_to_even"), typed=typ)


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_other_nested_conversions_are_unchanged(backend_name):
    """Only float->integer children take the new path: an integer array/struct member is untouched."""
    for kind, typ, wrap in (
        ("array", pa.list_(pa.int64()), lambda v: [v]),
        ("struct", pa.struct([("a", pa.int64())]), lambda v: {"a": v}),
    ):
        build = NESTED[kind][0]
        if _nested_expected(kind, backend_name) is not None:
            continue
        assert conformed(backend_name, [wrap(2), wrap(3)], build("error"), typed=typ) == [wrap(2), wrap(3)]


def test_fractional_under_trusted_execution_still_fails():
    """Fractional rejection is data validity, not result protection: it survives trusted()."""
    import polars as pl

    from mountainash.core.capabilities.policy import CapabilityPolicy, _new_execution_context
    from mountainash.core.constants import CONST_BACKEND
    from mountainash.expressions.core.expression_system.expsys_base import get_expression_system
    from mountainash.expressions.core.unified_visitor import UnifiedExpressionVisitor
    from mountainash.relations.core.relation_protocols.relsys_base import get_relation_system
    from mountainash.relations.core.unified_visitor.relation_visitor import UnifiedRelationVisitor

    lf = pl.DataFrame({"x": [1.5]}).lazy()
    context = _new_execution_context(lf, policy=CapabilityPolicy.trusted())
    backend = CONST_BACKEND.POLARS
    expr_sys = get_expression_system(backend)(execution_context=context)
    expr_visitor = UnifiedExpressionVisitor(expr_sys, input_data=lf, execution_context=context)
    visitor = UnifiedRelationVisitor(get_relation_system(backend)(), expr_visitor, execution_context=context)
    from mountainash.core.limitations import enrich_materialization

    result = visitor.apply_conform(lf, TableSchema(fields={"x": STRICT}))
    with pytest.raises(FractionalIntegerConversionError):
        enrich_materialization(
            visitor.backend, result.collect, residue_checks=visitor.terminal_residue_checks(),
            execution_context=context,
        )


@pytest.mark.cross_backend
def test_bare_cast_keeps_engine_semantics():
    """Scope guard: only conform changes; bare cast keeps engine semantics."""
    duck = REGISTRY["ibis-duckdb"].build({"x": [2.5]}, "t")
    out = ma.relation(duck).select(ma.col("x").cast("i64").name.alias("x")).to_polars()["x"].to_list()
    assert out == [2]
    pol = REGISTRY["polars"].build({"x": [1.1, 2.9]}, "t")
    assert ma.relation(pol).select(ma.col("x").cast("i64").name.alias("x")).to_polars()["x"].to_list() == [1, 2]


# ---------------------------------------------------------------------------
# Boolean -> text canonical; typed boolean errors (D2, e)
# ---------------------------------------------------------------------------

TEXT = FieldDefinition(type=UniversalType.STRING)
BOOLEAN = FieldDefinition(type=UniversalType.BOOLEAN)
SENTINEL = "__invalid_boolean_token__"


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_boolean_to_text_is_canonical(backend_name):
    assert conformed(backend_name, [True, False], TEXT) == ["true", "false"]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_boolean_to_text_keeps_null(backend_name):
    assert conformed(backend_name, [True, None, False], TEXT, typed=pa.bool_()) == ["true", None, "false"]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
@pytest.mark.parametrize("values", [[0, 1, 2], [2]])
def test_integer_outside_tokens_to_boolean_is_typed(backend_name, values):
    if backend_name == "ibis-sqlite":
        with pytest.raises(BackendCapabilityError) as raised:
            conformed(backend_name, values, BOOLEAN)
        assert raised.value.limitation is not None
        assert "SQLite CAST leniency" in str(raised.value)
        return
    with pytest.raises(InvalidBooleanValueError) as raised:
        conformed(backend_name, values, BOOLEAN)
    assert raised.value.field_name == "x"
    assert SENTINEL not in str(raised.value)
    assert SENTINEL not in repr(raised.value.__cause__)


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_text_outside_tokens_to_boolean_is_typed(backend_name):
    if backend_name == "ibis-sqlite":
        with pytest.raises(BackendCapabilityError):
            conformed(backend_name, ["true", "no"], BOOLEAN)
        return
    with pytest.raises(InvalidBooleanValueError):
        conformed(backend_name, ["true", "no"], BOOLEAN)


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_integer_zero_one_to_boolean(backend_name):
    if backend_name == "ibis-sqlite":
        with pytest.raises(BackendCapabilityError):
            conformed(backend_name, [0, 1], BOOLEAN)
        return
    assert conformed(backend_name, [0, 1], BOOLEAN) == [False, True]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_text_invalid_token_under_discard_value_is_null(backend_name):
    out = conformed(backend_name, ["true", "no"], BOOLEAN, contract=DISCARD_VALUE)
    assert out == [True, None]


# ---------------------------------------------------------------------------
# bytes -> text decodes UTF-8 (a)
# ---------------------------------------------------------------------------

@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_bytes_to_text_decodes_utf8(backend_name):
    assert conformed(backend_name, ["é".encode(), b"abc"], TEXT) == ["é", "abc"]


# Invalid UTF-8 (probed): every route raises under throw; null mode only works where the engine has a
# native try-decode: DuckDB. Polars raises even for a non-strict cast, Narwhals has no null-on-failure
# cast, SQLite has no TryCast (all pre-existing, unchanged by this work).


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_invalid_utf8_throws_never_escaped(backend_name):
    with pytest.raises(Exception) as raised:
        conformed(backend_name, [b"\xff"], TEXT)
    assert not isinstance(raised.value, AssertionError)


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_invalid_utf8_under_discard_value_is_null_or_declared(backend_name):
    from polars.exceptions import ComputeError
    from ibis.common.exceptions import OperationNotDefinedError

    if backend_name in NARWHALS_NO_MODE:
        with pytest.raises(BackendCapabilityError):
            conformed(backend_name, [b"\xff", b"ok"], TEXT, contract=DISCARD_VALUE)
        return
    errors = {"polars": ComputeError, "polars-lazy": ComputeError, "ibis-sqlite": OperationNotDefinedError}
    with expect_call_failure(
        when=backend_name in errors,
        reason="engine has no native null-on-invalid-UTF-8 binary to text cast (pre-existing)",
        errors=(errors.get(backend_name, AssertionError),),
    ):
        assert conformed(backend_name, [b"\xff", b"ok"], TEXT, contract=DISCARD_VALUE) == [None, "ok"]


# ---------------------------------------------------------------------------
# text -> datetime, default format (b): native on DuckDB and Narwhals; SQLite declared
# ---------------------------------------------------------------------------

DATETIME = FieldDefinition(type=UniversalType.DATETIME)
NS_DATETIME = FieldDefinition(type=UniversalType.DATETIME, dtype=TimestampDtype(9, False, None))
VALID = ["2026-01-01T00:00:00", "2026-01-02T03:04:05"]
OFFSETS = ["2026-01-01T00:00:00+02:00", "2026-01-01T00:00:00Z"]
INVALID_DATETIME = [["2026-02-30T00:00:00"], ["2026-01-01"], ["2026-01-01 00:00:00"]]


def _sqlite_refuses(backend_name, values, field, **kw):
    with pytest.raises(BackendCapabilityError) as raised:
        conformed(backend_name, values, field, **kw)
    assert raised.value.limitation is not None
    assert "SQLite has no native formatted timestamp parse" in str(raised.value)


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_text_to_datetime_default_format(backend_name):
    if backend_name == "ibis-sqlite":
        _sqlite_refuses(backend_name, VALID, DATETIME)
        return
    out = [str(v) for v in conformed(backend_name, VALID, DATETIME)]
    assert out == ["2026-01-01 00:00:00", "2026-01-02 03:04:05"]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_text_to_datetime_default_offsets_normalise_to_utc_naive(backend_name):
    if backend_name == "ibis-sqlite":
        _sqlite_refuses(backend_name, OFFSETS, DATETIME)
        return
    out = [str(v) for v in conformed(backend_name, OFFSETS, DATETIME)]
    assert out == ["2025-12-31 22:00:00", "2026-01-01 00:00:00"]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
@pytest.mark.parametrize("values", INVALID_DATETIME)
def test_text_to_datetime_default_invalid_fails_or_nulls(backend_name, values):
    if backend_name == "ibis-sqlite":
        _sqlite_refuses(backend_name, values, DATETIME)
        return
    with pytest.raises(Exception) as raised:
        conformed(backend_name, values, DATETIME)
    assert not isinstance(raised.value, AssertionError)
    if backend_name in NARWHALS_NO_MODE:
        # Narwhals has no null-on-failure cast: the null policy is a declared refusal.
        with pytest.raises(BackendCapabilityError):
            conformed(backend_name, values, DATETIME, contract=DISCARD_VALUE)
        return
    assert conformed(backend_name, values, DATETIME, contract=DISCARD_VALUE) == [None]


def _epoch_ns(backend_name, values, field):
    import polars as pl

    return conform_column(backend_name, values, field).to_polars().select(
        pl.col("x").dt.epoch("ns")
    )["x"].to_list()


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_text_to_datetime_default_nanoseconds_retained(backend_name):
    if backend_name == "ibis-sqlite":
        _sqlite_refuses(backend_name, ["2026-01-01T00:00:00.123456789"], NS_DATETIME)
        return
    assert _epoch_ns(backend_name, ["2026-01-01T00:00:00.123456789"], NS_DATETIME) == [1767225600123456789]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_text_to_datetime_default_microsecond_dtype_truncates_fraction(backend_name):
    if backend_name == "ibis-sqlite":
        _sqlite_refuses(backend_name, ["2026-01-01T00:00:00.123456789"], DATETIME)
        return
    assert _epoch_ns(backend_name, ["2026-01-01T00:00:00.123456789"], DATETIME) == [1767225600123456000]


# ---------------------------------------------------------------------------
# Remaining matrix cells (probed): text->integer, text->date, text->Boolean tokens,
# number->text (value equivalence only), Boolean->integer.
# Cells that diverge are strict expect_call_failure with the reason, never papered over.
# ---------------------------------------------------------------------------

INTEGER_FIELD = FieldDefinition(type=UniversalType.INTEGER)
DATE_FIELD = FieldDefinition(type=UniversalType.DATE)
WHITESPACE_REJECTED = {"polars", "polars-lazy", "narwhals-polars", "narwhals-lazy", "narwhals-pyarrow"}


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_text_to_integer_plain_values(backend_name):
    assert conformed(backend_name, ["1", "-3"], INTEGER_FIELD) == [1, -3]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_text_to_integer_surrounding_whitespace_is_accepted(backend_name):
    """DIVERGENCE (pre-existing): Polars-family and PyArrow engines reject ' 2 '; pandas, DuckDB, SQLite trim."""
    import narwhals as nw
    from polars.exceptions import InvalidOperationError

    errors = {
        "polars": InvalidOperationError, "polars-lazy": InvalidOperationError,
        "narwhals-polars": nw.exceptions.InvalidOperationError,
        "narwhals-lazy": nw.exceptions.InvalidOperationError,
        "narwhals-pyarrow": pa.ArrowInvalid,
    }
    with expect_call_failure(
        when=backend_name in WHITESPACE_REJECTED,
        reason="engine integer parse rejects surrounding whitespace; pandas/DuckDB/SQLite trim it",
        errors=(errors.get(backend_name, AssertionError),),
    ):
        assert conformed(backend_name, [" 2 "], INTEGER_FIELD) == [2]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_fractional_text_to_integer_fails(backend_name):
    with expect_call_failure(
        when=backend_name in {"ibis-duckdb", "ibis-sqlite"},
        reason="DIVERGENCE (pre-existing): DuckDB rounds '1.5' to 2 and SQLite truncates it to 1 instead of failing",
        errors=(pytest.fail.Exception,),
    ):
        with pytest.raises(Exception):
            conformed(backend_name, ["1.5"], INTEGER_FIELD)


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_text_to_iso_date(backend_name):
    assert [str(v) for v in conformed(backend_name, ["2026-01-02"], DATE_FIELD)] == ["2026-01-02"]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_text_impossible_date_fails(backend_name):
    with expect_call_failure(
        when=backend_name == "ibis-sqlite",
        reason="DIVERGENCE (pre-existing): SQLite rolls 2026-02-30 over to 2026-03-02 instead of failing",
        errors=(pytest.fail.Exception,),
    ):
        with pytest.raises(Exception):
            conformed(backend_name, ["2026-02-30"], DATE_FIELD)


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_text_to_boolean_valid_tokens(backend_name):
    values = ["true", "FALSE", "1", "0"]
    if backend_name == "ibis-sqlite":
        with pytest.raises(BackendCapabilityError):
            conformed(backend_name, values, BOOLEAN)
        return
    assert conformed(backend_name, values, BOOLEAN) == [True, False, True, False]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_number_to_text_is_value_equivalent(backend_name):
    """Spelling (1 vs 1.0, 1e-07 vs 1e-7, 1.0e-07) is the recorded incidental divergence; values must round-trip."""
    values = [1.5, 2.0, -3.25, 1e-7]
    out = conformed(backend_name, values, TEXT)
    assert [float(v) for v in out] == values


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_boolean_to_integer(backend_name):
    assert conformed(backend_name, [True, False], INTEGER_FIELD) == [1, 0]
    assert conformed(backend_name, [True, None], INTEGER_FIELD, typed=pa.bool_()) == [1, None]


# ---------------------------------------------------------------------------
# PR 484 review fixes
# ---------------------------------------------------------------------------

@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ["polars", "polars-lazy"])
def test_native_integer_target_honours_rounding_and_fractional_rejection(backend_name):
    import polars as pl

    rounded = FieldDefinition(type=UniversalType.INTEGER, backend_type=pl.Int64, rounding="to_zero")
    assert conformed(backend_name, [1.5, 2.5], rounded) == [1, 2]
    default = FieldDefinition(type=UniversalType.INTEGER, backend_type=pl.Int64)
    assert conformed(backend_name, [1.5, 2.5, 3.0], default) == [2, 2, 3]
    strict = FieldDefinition(type=UniversalType.INTEGER, backend_type=pl.Int64, rounding="error")
    with pytest.raises(FractionalIntegerConversionError):
        conformed(backend_name, [1.5], strict)
    assert conformed(backend_name, [3.0], strict) == [3]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_arrow_typed_fractional_float_raises_typed_error(backend_name):
    with pytest.raises(FractionalIntegerConversionError):
        conformed(backend_name, [1.5, 2.0], STRICT, typed=pa.float64())


DTYPE_ONLY = {
    "array": (lambda: FieldDefinition(dtype=ListDtype(MountainashDtype.I64)), pa.list_(pa.float64()), lambda v: [v]),
    "struct": (
        lambda: FieldDefinition(dtype=StructDtype((("a", MountainashDtype.I64),))),
        pa.struct([("a", pa.float64())]), lambda v: {"a": v},
    ),
}


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ["polars", "polars-lazy", "ibis-duckdb"])
@pytest.mark.parametrize("kind", DTYPE_ONLY)
def test_dtype_only_nested_integer_declaration_rejects_fractional(backend_name, kind):
    build, typ, wrap = DTYPE_ONLY[kind]
    with pytest.raises(FractionalIntegerConversionError):
        conformed(backend_name, [wrap(2.0), wrap(1.5)], build(), typed=typ, schema_rounding="error")
    assert conformed(backend_name, [wrap(2.0), wrap(3.0)], build(), typed=typ) == [wrap(2), wrap(3)]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
@pytest.mark.parametrize("text", ["2026-01-01T00:00:00+00:99", "2026-01-01T00:00:00+99:00", "2026-01-01T00:00:00+15:00"])
def test_default_datetime_offset_components_are_validated(backend_name, text):
    if backend_name == "ibis-sqlite":
        _sqlite_refuses(backend_name, [text], DATETIME)
        return
    with pytest.raises(Exception) as raised:
        conformed(backend_name, [text], DATETIME)
    assert not isinstance(raised.value, AssertionError)
    if backend_name not in NARWHALS_NO_MODE:
        assert conformed(backend_name, [text], DATETIME, contract=DISCARD_VALUE) == [None]
        assert conformed(backend_name, [text], DATETIME, contract=DISCARD_ROW) == []


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
@pytest.mark.parametrize("year", ["1500", "2500"])
def test_default_datetime_microsecond_range_is_not_limited_to_nanoseconds(backend_name, year):
    if backend_name == "ibis-sqlite":
        _sqlite_refuses(backend_name, [f"{year}-01-01T00:00:00"], DATETIME)
        return
    out = conformed(backend_name, [f"{year}-01-01T00:00:00"], DATETIME)
    assert [str(v) for v in out] == [f"{year}-01-01 00:00:00"]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", [b for b in ALL_BACKENDS if b != "ibis-sqlite"])
@pytest.mark.parametrize("good,bad", [([1], [2]), (["true"], ["no"])])
def test_invalid_boolean_error_does_not_blame_a_valid_field(backend_name, good, bad):
    source = REGISTRY[backend_name].build({"good": good, "bad": bad}, "t")
    spec = TableSchema(fields={"good": BOOLEAN, "bad": BOOLEAN})
    with pytest.raises(InvalidBooleanValueError) as raised:
        ma.relation(source).conform(spec).to_polars()
    assert "bad" in raised.value.field_names
    assert raised.value.field_name is None or raised.value.field_name == "bad"


# ---------------------------------------------------------------------------
# PR 484 confirmation review
# ---------------------------------------------------------------------------

@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_fractional_is_not_hidden_by_a_later_filter(backend_name):
    rel = conform_column(backend_name, [1.5, 2.0], STRICT, typed=pa.float64())
    with pytest.raises(FractionalIntegerConversionError):
        rel.filter(ma.col("x") > 0).to_polars()


NESTED_DTYPES = {
    "list-of-list": (
        lambda: FieldDefinition(dtype=ListDtype(ListDtype(MountainashDtype.I64))),
        pa.list_(pa.list_(pa.float64())), lambda v: [[v]],
    ),
    "struct-of-list": (
        lambda: FieldDefinition(dtype=StructDtype((("a", ListDtype(MountainashDtype.I64)),))),
        pa.struct([("a", pa.list_(pa.float64()))]), lambda v: {"a": [v]},
    ),
    "native-list": (
        lambda: FieldDefinition(type=UniversalType.ARRAY, backend_type=__import__("polars").List(__import__("polars").Int64)),
        pa.list_(pa.float64()), lambda v: [v],
    ),
}


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ["polars", "polars-lazy", "ibis-duckdb"])
@pytest.mark.parametrize("kind", NESTED_DTYPES)
def test_nested_dtype_only_declarations_recurse(backend_name, kind):
    build, typ, wrap = NESTED_DTYPES[kind]
    if backend_name == "ibis-duckdb" and kind == "native-list":
        pytest.skip("native Polars List type is a Polars-only declaration")
    with pytest.raises(FractionalIntegerConversionError):
        conformed(backend_name, [wrap(2.0), wrap(1.5)], build(), typed=typ, schema_rounding="error")
    assert conformed(backend_name, [wrap(2.0), wrap(3.0)], build(), typed=typ) == [wrap(2), wrap(3)]


# ---------------------------------------------------------------------------
# Rounding policy (owner decision 2026-12-10): field > TableSchema.rounding > built-in half_to_even; "error" fails
# ---------------------------------------------------------------------------

@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_float_to_integer_defaults_to_half_to_even(backend_name):
    with expect_call_failure(
        when=backend_name == "narwhals-pyarrow", reason=PYARROW_TIE, errors=(AssertionError,),
    ):
        assert conformed(backend_name, TIES, INTEGER) == EXPECTED["half_to_even"]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
@pytest.mark.parametrize("mode", ["half_away_from_zero", "to_zero"])
def test_schema_rounding_applies_and_field_overrides_it(backend_name, mode):
    if backend_name in NARWHALS_NO_MODE:
        with pytest.raises(BackendCapabilityError):
            conformed(backend_name, TIES, INTEGER, schema_rounding=mode)
        return
    assert conformed(backend_name, TIES, INTEGER, schema_rounding=mode) == EXPECTED[mode]
    overriding = FieldDefinition(type=UniversalType.INTEGER, rounding="half_to_even")
    assert conformed(backend_name, TIES, overriding, schema_rounding=mode) == EXPECTED["half_to_even"]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_field_error_overrides_a_schema_rounding_mode(backend_name):
    with pytest.raises(FractionalIntegerConversionError):
        conformed(backend_name, [1.5], STRICT, schema_rounding="half_to_even")


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_schema_error_policy_fails_and_field_mode_overrides_it(backend_name):
    with pytest.raises(FractionalIntegerConversionError):
        conformed(backend_name, [1.5], INTEGER, schema_rounding="error")
    rounded = FieldDefinition(type=UniversalType.INTEGER, rounding="half_to_even")
    assert conformed(backend_name, [1.5, 3.0], rounded, schema_rounding="error") == [2, 3]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_default_rounding_applies_under_discard_policies(backend_name):
    assert conformed(backend_name, [1.5, 3.0], INTEGER, contract=DISCARD_VALUE, typed=pa.float64()) == [2, 3]
    assert conformed(backend_name, [1e20, 2.0], INTEGER, contract=DISCARD_ROW, typed=pa.float64()) == [2]


def test_schema_rounding_validates_and_round_trips():
    from mountainash.typespec.errors import InvalidDtypeDeclaration
    from mountainash.typespec.frictionless import table_schema_from_frictionless, table_schema_to_frictionless

    descriptor = {
        "fields": [{"name": "n", "type": "integer"}],
        "x-mountainash": {"rounding": "half_away_from_zero"},
    }
    spec = table_schema_from_frictionless(descriptor)
    assert spec.rounding == "half_away_from_zero"
    assert table_schema_to_frictionless(spec) == descriptor
    assert TableSchema(fields={}, rounding="error").rounding == "error"
    with pytest.raises(InvalidDtypeDeclaration):
        TableSchema(fields={}, rounding="up")


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ["polars", "polars-lazy", "ibis-duckdb"])
@pytest.mark.parametrize("kind", NESTED)
def test_nested_children_default_to_half_to_even(backend_name, kind):
    build, typ, wrap = NESTED[kind]
    assert conformed(backend_name, [wrap(2.5), wrap(1.5)], build(None), typed=typ) == [wrap(2), wrap(2)]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ["polars", "polars-lazy", "ibis-duckdb"])
@pytest.mark.parametrize("kind", DTYPE_ONLY)
def test_dtype_only_nested_defaults_to_half_to_even(backend_name, kind):
    build, typ, wrap = DTYPE_ONLY[kind]
    assert conformed(backend_name, [wrap(2.5), wrap(1.5)], build(), typed=typ) == [wrap(2), wrap(2)]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ["narwhals-polars", "narwhals-lazy"])
def test_narwhals_nested_keeps_the_container_cast_divergence(backend_name):
    """Owner override: Narwhals nested float->integer is the container cast (truncates), not half_to_even."""
    build, typ, wrap = NESTED["struct"]
    out = conformed(backend_name, [wrap(1.5), wrap(2.5)], build(None), typed=typ)
    assert out == [wrap(1), wrap(2)]


# ---------------------------------------------------------------------------
# Decimal under the rounding policy: native rescale up to precision 38; nested/native/multi-dimensional
# ---------------------------------------------------------------------------

from decimal import Decimal as D  # noqa: E402

from mountainash.conform import DecimalConversionRequiredError  # noqa: E402

DECIMAL_ROUTES = ["polars", "polars-lazy", "ibis-duckdb"]


def _decimal_field(precision, scale, rounding=None):
    return FieldDefinition(type=UniversalType.NUMBER, dtype=ma.DecimalDtype(precision, scale), rounding=rounding)


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", DECIMAL_ROUTES)
@pytest.mark.parametrize("source,target", [((38, 3), (38, 2)), ((20, 4), (18, 2))])
@pytest.mark.parametrize("contract", [None, DISCARD_VALUE, DISCARD_ROW])
def test_high_precision_decimal_rescale_follows_the_policy(backend_name, source, target, contract):
    typed = pa.decimal128(*source)
    values = [D("12.345").quantize(D(1).scaleb(-source[1])), D("-12.345").quantize(D(1).scaleb(-source[1]))]
    field = _decimal_field(*target)
    assert conformed(backend_name, values, field, typed=typed, contract=contract) == [D("12.34"), D("-12.34")]
    away = conformed(backend_name, values, field, typed=typed, contract=contract, schema_rounding="half_away_from_zero")
    assert away == [D("12.35"), D("-12.35")]
    with pytest.raises(DecimalConversionRequiredError):
        conformed(backend_name, values, field, typed=typed, contract=contract, schema_rounding="error")


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ["polars", "polars-lazy", "ibis-duckdb"])
def test_struct_with_float_integer_and_high_precision_decimal_members(backend_name):
    field = FieldDefinition(
        type=UniversalType.OBJECT,
        fields={"a": FieldDefinition(type=UniversalType.INTEGER), "d": _decimal_field(38, 2)},
    )
    typ = pa.struct([("a", pa.float64()), ("d", pa.decimal128(38, 3))])
    rows = [{"a": 1.5, "d": D("1.235")}, {"a": 2.5, "d": D("2.345")}]
    out = conformed(backend_name, rows, field, typed=typ)
    assert out == [{"a": 2, "d": D("1.24")}, {"a": 2, "d": D("2.34")}]


NESTED_DECIMALS = {
    "list": (
        lambda rounding: FieldDefinition(
            type=UniversalType.ARRAY, element=_decimal_field(10, 2, rounding),
        ),
        pa.list_(pa.decimal128(10, 3)), lambda v: [v],
    ),
    "struct": (
        lambda rounding: FieldDefinition(type=UniversalType.OBJECT, fields={"d": _decimal_field(10, 2, rounding)}),
        pa.struct([("d", pa.decimal128(10, 3))]), lambda v: {"d": v},
    ),
    "list-dtype-only": (
        lambda rounding: FieldDefinition(dtype=ListDtype(ma.DecimalDtype(10, 2))),
        pa.list_(pa.decimal128(10, 3)), lambda v: [v],
    ),
    "struct-dtype-only": (
        lambda rounding: FieldDefinition(dtype=StructDtype((("d", ma.DecimalDtype(10, 2)),))),
        pa.struct([("d", pa.decimal128(10, 3))]), lambda v: {"d": v},
    ),
}


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ["polars", "polars-lazy", "ibis-duckdb"])
@pytest.mark.parametrize("kind", NESTED_DECIMALS)
def test_nested_decimal_children_follow_the_effective_policy(backend_name, kind):
    build, typ, wrap = NESTED_DECIMALS[kind]
    rows = [wrap(D("1.235")), wrap(D("2.345"))]
    assert conformed(backend_name, rows, build(None), typed=typ) == [wrap(D("1.24")), wrap(D("2.34"))]
    assert conformed(backend_name, rows, build(None), typed=typ, schema_rounding="half_away_from_zero") == [
        wrap(D("1.24")), wrap(D("2.35")),
    ]
    with pytest.raises(DecimalConversionRequiredError):
        conformed(backend_name, rows, build(None), typed=typ, schema_rounding="error")


@pytest.mark.cross_backend
def test_native_decimal_targets_go_through_the_policy():
    import polars as pl

    for backend_name, native in (("polars", pl.Decimal(10, 2)), ("polars-lazy", pl.Decimal(10, 2)), ("ibis-duckdb", "decimal(10,2)")):
        field = FieldDefinition(type=UniversalType.NUMBER, backend_type=native)
        assert conformed(backend_name, [12.345, 1.5], field, typed=pa.float64()) in (
            [D("12.35"), D("1.50")], [D("12.34"), D("1.50")],
        )
        strict = FieldDefinition(type=UniversalType.NUMBER, backend_type=native, rounding="error")
        with pytest.raises(DecimalConversionRequiredError):
            conformed(backend_name, [12.345], strict, typed=pa.float64())
        away = FieldDefinition(type=UniversalType.NUMBER, backend_type=native, rounding="half_away_from_zero")
        assert conformed(backend_name, ["12.345"], away) == [D("12.35")]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ["polars", "polars-lazy", "ibis-duckdb"])
def test_multi_dimensional_array_under_error_policy_lifts_every_dimension(backend_name):
    from mountainash.core.dtypes import ArrayDtype

    field = FieldDefinition(dtype=ArrayDtype(MountainashDtype.I64, (2, 2)))
    typ = pa.list_(pa.list_(pa.float64()))
    whole = [[[1.0, 2.0], [3.0, 4.0]]]
    assert conformed(backend_name, whole, field, typed=typ, schema_rounding="error") == [[[1, 2], [3, 4]]]
    with pytest.raises(FractionalIntegerConversionError):
        conformed(backend_name, [[[1.0, 2.5], [3.0, 4.0]]], field, typed=typ, schema_rounding="error")
    assert conformed(backend_name, [[[1.0, 2.5], [3.0, 4.0]]], field, typed=typ) == [[[1, 2], [3, 4]]]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ["pandas", "narwhals-polars", "narwhals-pandas", "narwhals-lazy", "narwhals-pyarrow"])
@pytest.mark.parametrize("precision", [10, 38])
def test_decimal_rescale_on_narwhals_routes_defaults_to_half_to_even(backend_name, precision):
    field = _decimal_field(precision, 2)
    typed = pa.decimal128(precision, 3)
    with expect_call_failure(
        when=backend_name == "narwhals-pyarrow", reason=PYARROW_TIE, errors=(AssertionError,),
    ):
        assert conformed(backend_name, [D("12.345")], field, typed=typed) == [D("12.34")]
    with pytest.raises(BackendCapabilityError):
        conformed(backend_name, [D("12.345")], field, typed=typed, schema_rounding="half_away_from_zero")


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ["polars", "ibis-duckdb"])
def test_text_to_decimal_above_precision_16_is_a_declared_refusal(backend_name):
    """Text/float sources parse through DECIMAL_CAST, capped at precision 16 (Polars Decimal.round can carry out
    of the type's width with no wider type to hold it); only decimal sources rescale natively up to 38."""
    from mountainash.exceptions import InvalidOptionValueError

    with pytest.raises(InvalidOptionValueError):
        conformed(backend_name, ["12.345"], _decimal_field(38, 2))


# ---------------------------------------------------------------------------
# Decimal rescale overflow, nested native decimals, decimal children on Narwhals (PR 484 round 3)
# ---------------------------------------------------------------------------

NINES = "9" * 35
BAND_CASES = [  # (source text at scale 3, {mode: expected at scale 2}) for a (38, 3) source near its maximum
    (NINES + ".995", {"half_to_even": D("1E+35"), "half_away_from_zero": D("1E+35"), "to_zero": D(NINES + ".99")}),
    (NINES + ".996", {"half_to_even": D("1E+35"), "half_away_from_zero": D("1E+35"), "to_zero": D(NINES + ".99")}),
    (NINES + ".994", {"half_to_even": D(NINES + ".99"), "half_away_from_zero": D(NINES + ".99"), "to_zero": D(NINES + ".99")}),
]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", DECIMAL_ROUTES)
@pytest.mark.parametrize("mode", ["half_to_even", "half_away_from_zero", "to_zero"])
@pytest.mark.parametrize("text,expected", BAND_CASES)
@pytest.mark.parametrize("negative", [False, True])
def test_rescale_of_a_38_digit_decimal_near_its_maximum(backend_name, mode, text, expected, negative):
    sign = "-" if negative else ""
    value = D(sign + text)
    want = D(sign + str(expected[mode])) if negative else expected[mode]
    out = conformed(backend_name, [value], _decimal_field(38, 2), typed=pa.decimal128(38, 3), schema_rounding=mode)
    assert out == [want]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ["polars", "polars-lazy", "ibis-duckdb", "pandas", "narwhals-polars", "narwhals-pandas", "narwhals-lazy", "narwhals-pyarrow"])
def test_rescale_carry_out_of_the_source_precision_converts(backend_name):
    values = [D("999.995"), D("-999.995")]
    out = conformed(backend_name, values, _decimal_field(6, 2), typed=pa.decimal128(6, 3))
    assert out == [D("1000.00"), D("-1000.00")]


NATIVE_DECIMAL_CHILD = {
    "polars": __import__("polars").Decimal(10, 2),
    "polars-lazy": __import__("polars").Decimal(10, 2),
    "ibis-duckdb": "decimal(10,2)",
}


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", list(NATIVE_DECIMAL_CHILD))
@pytest.mark.parametrize("container", ["struct", "list"])
def test_nested_native_decimal_children_follow_the_policy(backend_name, container):
    native = NATIVE_DECIMAL_CHILD[backend_name]

    def build(rounding):
        child = FieldDefinition(type=UniversalType.NUMBER, backend_type=native, rounding=rounding)
        if container == "struct":
            return FieldDefinition(type=UniversalType.OBJECT, fields={"d": child})
        return FieldDefinition(type=UniversalType.ARRAY, element=child)

    typ = pa.struct([("d", pa.decimal128(10, 3))]) if container == "struct" else pa.list_(pa.decimal128(10, 3))
    wrap = (lambda v: {"d": v}) if container == "struct" else (lambda v: [v])
    rows = [wrap(D("1.235")), wrap(D("2.345"))]
    assert conformed(backend_name, rows, build(None), typed=typ) == [wrap(D("1.24")), wrap(D("2.34"))]
    assert conformed(backend_name, rows, build("half_away_from_zero"), typed=typ) == [wrap(D("1.24")), wrap(D("2.35"))]
    with pytest.raises(DecimalConversionRequiredError):
        conformed(backend_name, rows, build("error"), typed=typ)


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ["pandas", "narwhals-polars", "narwhals-pandas", "narwhals-lazy", "narwhals-pyarrow"])
@pytest.mark.parametrize("kind", ["list", "struct"])
def test_decimal_children_on_narwhals_follow_the_policy_or_refuse(backend_name, kind):
    """The owner's Narwhals divergence covers float->integer only: Decimal children are never silently cast."""
    build, typ, wrap = NESTED_DECIMALS[kind]
    rows = [wrap(D("1.235")), wrap(D("2.345"))]
    with pytest.raises(DecimalConversionRequiredError):
        conformed(backend_name, rows, build(None), typed=typ, schema_rounding="error")
    refused = kind == "list" or backend_name in {"pandas", "narwhals-pandas"}
    if refused:
        with pytest.raises(BackendCapabilityError):
            conformed(backend_name, rows, build(None), typed=typ)
        return
    with expect_call_failure(
        when=backend_name == "narwhals-pyarrow", reason=PYARROW_TIE, errors=(AssertionError,),
    ):
        assert conformed(backend_name, rows, build(None), typed=typ) == [wrap(D("1.24")), wrap(D("2.34"))]


# ---------------------------------------------------------------------------
# Decimal rescale regression net: the 38-digit boundary branch must never reject ordinary values
# ---------------------------------------------------------------------------

SWEEP_ROUTES = ["polars", "polars-lazy", "ibis-duckdb", "pandas", "narwhals-polars", "narwhals-pandas", "narwhals-lazy", "narwhals-pyarrow"]
SWEEP_SOURCES = [(5, 3), (10, 3), (20, 4), (37, 3), (38, 3), (10, 10), (38, 38)]
SWEEP_TARGETS = [
    (5, 0), (5, 2), (10, 0), (10, 3), (18, 2), (18, 4), (38, 0), (38, 2), (38, 4), (38, 6), (38, 36), (38, 37),
]
PYTHON_ROUNDING = {"half_to_even": "ROUND_HALF_EVEN", "half_away_from_zero": "ROUND_HALF_UP", "to_zero": "ROUND_DOWN"}


def _sweep_values(source, target_scale):
    """Ties (the kept digit even and odd) and neighbours at the target scale, both signs, that fit the source type."""
    precision, scale = source
    texts = []
    for integer in (("12", "13") if precision - scale >= 2 else ("0",)):
        for last in ("2", "3"):
            digits = ("345678901" * 4)[: max(target_scale - 1, 0)] + (last if target_scale else "")
            for tail in ("5", "51", "49", "50"):
                fraction = (digits + tail).ljust(scale, "0")[:scale]
                texts.append(f"{integer}.{fraction}")
    return [D(sign + text) for text in dict.fromkeys(texts) for sign in ("", "-")]


def _sweep_fits(source, target):
    """The sweep's values (integer part 12/13, or 0 for a fraction-only source) must fit the target."""
    needed = 2 if source[0] - source[1] >= 2 else 1
    return target[0] - target[1] >= needed


SWEEP_CASES = [(source, target) for source in SWEEP_SOURCES for target in SWEEP_TARGETS if _sweep_fits(source, target)]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", SWEEP_ROUTES)
@pytest.mark.parametrize("source,target", SWEEP_CASES)
@pytest.mark.parametrize("mode", list(PYTHON_ROUNDING))
def test_decimal_rescale_sweep(backend_name, source, target, mode):
    """Every precision/scale/mode (ties included) against Python Decimal's matching rounding constant."""
    import decimal

    if target[1] >= source[1] and source[1] != 38 and target[1] > source[1]:
        pass  # widening scale: no digit is dropped, still must convert
    values = _sweep_values(source, min(target[1], source[1] - 1) if source[1] > 0 else 0)
    constant = getattr(decimal, PYTHON_ROUNDING[mode])
    # A (38, 38) source to a whole-number target is decided by comparison alone (no engine round), so every
    # route is exact in every mode there; elsewhere Narwhals routes follow NW-MATH-11.
    comparison_only = source == (38, 38) and target[1] == 0
    if backend_name == "narwhals-pyarrow" and mode == "half_to_even" and not comparison_only:
        constant = decimal.ROUND_HALF_UP  # NW-MATH-11: PyArrow rounds ties away from zero
    quantum = D(1).scaleb(-target[1])
    with decimal.localcontext() as context:
        context.prec = 60
        expected = [v.quantize(quantum, rounding=constant) for v in values]
    if mode != "half_to_even" and backend_name in NARWHALS_NO_MODE and target[1] < source[1] and not comparison_only:
        with pytest.raises(BackendCapabilityError):
            conformed(backend_name, values, _decimal_field(*target), typed=pa.decimal128(*source), schema_rounding=mode)
        return
    out = conformed(backend_name, values, _decimal_field(*target), typed=pa.decimal128(*source), schema_rounding=mode)
    assert out == expected


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ["polars", "polars-lazy", "pandas", "narwhals-polars", "narwhals-pandas", "narwhals-lazy", "narwhals-pyarrow"])
def test_inferred_decimal_source_converts_to_a_narrow_target(backend_name):
    import polars as pl

    # develop: pl.DataFrame infers Decimal(38, 3) and the conversion to (5, 2) returns 12.34
    source = REGISTRY[backend_name].build({"x": [D("12.345")]}, "t") if backend_name != "polars" else pl.DataFrame({"x": [D("12.345")]})
    field = FieldDefinition(type=UniversalType.NUMBER, dtype=ma.DecimalDtype(5, 2), rounding="half_to_even")
    rel = ma.relation(source).conform(TableSchema(fields={"x": field}))
    if backend_name in {"pandas", "narwhals-pandas"}:
        # numpy-backed pandas holds Python objects, not a decimal type: the text-parsing DECIMAL_CAST is refused.
        with pytest.raises(BackendCapabilityError):
            rel.to_polars()
        return
    assert rel.to_polars()["x"].to_list() in ([D("12.34")], [D("12.35")])  # PyArrow ties follow NW-MATH-11


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", ["polars", "polars-lazy", "ibis-duckdb"])
def test_native_override_wins_over_dtype_for_nested_decimal_children(backend_name):
    native = NATIVE_DECIMAL_CHILD[backend_name]

    def build(rounding):
        child = FieldDefinition(
            type=UniversalType.NUMBER, dtype=ma.DecimalDtype(10, 3), backend_type=native, rounding=rounding,
        )
        return FieldDefinition(type=UniversalType.OBJECT, fields={"d": child})

    typ = pa.struct([("d", pa.decimal128(10, 3))])
    rows = [{"d": D("1.235")}, {"d": D("2.345")}]
    assert conformed(backend_name, rows, build(None), typed=typ) == [{"d": D("1.24")}, {"d": D("2.34")}]
    with pytest.raises(DecimalConversionRequiredError):
        conformed(backend_name, rows, build("error"), typed=typ)


@pytest.mark.parametrize("scale_digits", range(0, 10))
@pytest.mark.parametrize("mode", list(PYTHON_ROUNDING))
def test_duckdb_decimal_round_of_a_scale_equals_precision_column(scale_digits, mode):
    """Expression-level DuckDB decimal round: exact for every digit count, ties and nulls included (half-unit text is fixed-point)."""
    import decimal

    values = [D("0.1250000000"), D("-0.1250000000"), None, D("0.5000000000"), D("0.0000005000"), D("-0.0000005000"), D("0.9999999995")]
    source = REGISTRY["ibis-duckdb"].build_typed(pa.table({"x": pa.array(values, pa.decimal128(10, 10))}), "t")
    out = ma.relation(source).select(ma.col("x").round(scale_digits, mode=mode).alias("x")).to_polars()["x"].to_list()
    quantum = D(1).scaleb(-scale_digits)
    constant = getattr(decimal, PYTHON_ROUNDING[mode])
    expected = [None if v is None else v.quantize(quantum, rounding=constant) for v in values]
    assert out == expected
