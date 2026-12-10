"""round(mode=) on Narwhals routes: declared GATE refusal of the two non-default modes (narwhals#3698)."""
import pytest
import mountainash as ma
from mountainash.core.types import BackendCapabilityError
from fixtures.backend_registry import ALL_BACKENDS
from expressions.cross_backend.test_round_modes import NARWHALS_ROUTES, known_failure

NW = sorted(NARWHALS_ROUTES)


@pytest.mark.parametrize("route", NW)
@pytest.mark.parametrize("mode", ["half_away_from_zero", "to_zero"])
def test_refused_modes_blocked_by_declared_gate(route, mode, backend_factory):
    df = backend_factory.create({"v": [0.5, 1.5]}, route)
    with pytest.raises(BackendCapabilityError, match="narwhals#3698"):
        ma.relation(df).select(ma.col("v").round(0, mode=mode)).to_polars()


@pytest.mark.parametrize("route", NW)
def test_explicit_half_to_even_is_allowed_and_equals_default(route, backend_factory):
    data = [0.5, 1.5, 2.5, -2.5]
    df = backend_factory.create({"v": data}, route)
    out = ma.relation(df).select(
        ma.col("v").round(0, mode="half_to_even").alias("e"), ma.col("v").round(0).alias("d")
    ).to_polars()
    assert out["e"].to_list() == out["d"].to_list()  # the explicit default is the default
    with known_failure(route, data=data):  # narwhals-pyarrow ties: declared NW-MATH-11 divergence
        assert out["e"].to_list() == [0.0, 2.0, 2.0, -2.0]


@pytest.mark.parametrize("route", [r for r in ALL_BACKENDS if r not in NW])
def test_non_narwhals_routes_have_no_mode_gate(route, backend_factory):
    df = backend_factory.create({"v": [0.5, 1.5]}, route)
    ma.relation(df).select(ma.col("v").round(0, mode="to_zero").alias("r")).to_polars()
