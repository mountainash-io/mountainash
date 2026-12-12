"""Verb result protection survives (and is bounded by) later relation operations (backlog 408 / 446)."""
from __future__ import annotations

import pytest

import mountainash as ma
from mountainash.core.types import BackendCapabilityError
from mountainash.relations.dag.dag import RelationDAG

from fixtures.xsd_protection_routes import PROTECTED

P = lambda: ma.col("v").dt.parse_xsd_duration(field_name="v")
BAD = {"v": ["P1D", "bogus", None], "k": [1, 2, 3]}
OTHER = {"k": [1, 2, 3], "z": [10, 20, 30]}

# Operations that keep the bad row (k == 2) in the result, or consume its marker: the error must surface.
KEEPING = [
    pytest.param(lambda r, o: r.sort("k"), id="sort"),
    pytest.param(lambda r, o: r.head(2), id="head-keeps-bad"),
    pytest.param(lambda r, o: r.unique(), id="unique"),
    pytest.param(lambda r, o: r.rename({"x": "y"}), id="rename"),
    pytest.param(lambda r, o: r.drop("v"), id="drop-discharges"),
    pytest.param(lambda r, o: r.select("x"), id="select-discharges"),
    pytest.param(lambda r, o: r.filter(ma.col("k") >= 2), id="filter-keeps-bad"),
    pytest.param(lambda r, o: r.join(o, on="k"), id="join-left"),
    pytest.param(lambda r, o: o.join(r, on="k"), id="join-right"),
    pytest.param(lambda r, o: r.group_by("k").agg(ma.col("x").max().alias("mx")), id="group_by"),
    pytest.param(lambda r, o: r.with_columns(ma.col("k").add(1).alias("k2")), id="plain-with_columns"),
    pytest.param(lambda r, o: r.with_columns(P().alias("x2")), id="second-protected-verb"),
]


def _rel(backend_factory, backend_name, data=BAD):
    return ma.relation(backend_factory.create(data, backend_name)).with_columns(P().alias("x"))


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", PROTECTED)
@pytest.mark.parametrize("op", KEEPING)
def test_later_operations_keep_the_check_when_the_bad_row_survives(backend_name, backend_factory, op):
    other = ma.relation(backend_factory.create(OTHER, backend_name))
    with pytest.raises(BackendCapabilityError):
        op(_rel(backend_factory, backend_name), other).to_dicts()
    good = {"v": ["P1D", "P2D", None], "k": [1, 2, 3]}
    assert op(_rel(backend_factory, backend_name, good), other).to_dicts() is not None  # valid data: no error, no marker


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", PROTECTED)
def test_two_protected_verbs_report_without_naming_conform(backend_name, backend_factory):
    rel = _rel(backend_factory, backend_name).with_columns(P().alias("x2"))
    with pytest.raises(BackendCapabilityError) as raised:
        rel.to_dicts()
    assert "conform" not in str(raised.value)


# 446: an operation that removes the bad row before the terminal hides the check. Strict pins: the
# desired behaviour is the typed error; they become strict XPASS (and must be reconciled) when 446 lands.
DROPPING = [
    pytest.param(lambda r, o: r.filter(ma.col("k") != 2), id="filter"),
    pytest.param(lambda r, o: r.remove(ma.col("k") == 2), id="remove"),
    pytest.param(lambda r, o: r.drop_nulls(subset=["x"]), id="drop_nulls"),
    pytest.param(lambda r, o: r.sort("k", descending=True).head(1), id="sort-head"),
    pytest.param(lambda r, o: r.join(o.filter(ma.col("k") != 2), on="k"), id="inner-join-without-key"),
]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", PROTECTED)
@pytest.mark.parametrize("op", DROPPING)
def test_row_dropping_operations_hide_the_check_until_446(backend_name, backend_factory, op, request):
    request.applymarker(pytest.mark.xfail(
        strict=True, raises=pytest.fail.Exception,
        reason="446: a row-dropping operation after the protected verb removes the bad row (and its marker) before the terminal",
    ))
    other = ma.relation(backend_factory.create(OTHER, backend_name))
    with pytest.raises(BackendCapabilityError):
        op(_rel(backend_factory, backend_name), other).to_dicts()


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", PROTECTED)
@pytest.mark.parametrize("verb", ["with_columns", "select"])
def test_dag_collect_is_protected(backend_name, backend_factory, verb):
    def build(data):
        dag = RelationDAG()
        dag.add("a", getattr(ma.relation(backend_factory.create(data, backend_name)), verb)(P().alias("x")))
        return dag
    assert "x" in build({"v": ["P1D", "P2D", None], "k": [1, 2, 3]}).collect("a").columns
    with pytest.raises(BackendCapabilityError):
        build(BAD).collect("a")


def _ref_dag(backend_factory, backend_name, data, verb):
    dag = RelationDAG()
    dag.add("p", getattr(ma.relation(backend_factory.create(data, backend_name)), verb)(P().alias("x"), "k"))
    return dag


GOOD = {"v": ["P1D", "P2D", None], "k": [1, 2, 3]}
REF_USES = [
    pytest.param(lambda dag: dag.ref("p"), id="bare-ref"),
    pytest.param(lambda dag: dag.ref("p").select("x"), id="ref-select-discharges"),
    pytest.param(lambda dag: dag.ref("p").filter(ma.col("k") >= 2), id="ref-filter-keeps-bad"),
]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", PROTECTED)
@pytest.mark.parametrize("verb", ["with_columns", "select"])
@pytest.mark.parametrize("use", REF_USES)
def test_adopted_checks_survive_a_dag_ref(backend_name, backend_factory, verb, use):
    # visit_ref adopts the referenced envelope; its checks must stay owned by the ref node so the
    # terminal checks and strips them and a marker-dropping projection discharges them.
    with pytest.raises(BackendCapabilityError):
        use(_ref_dag(backend_factory, backend_name, BAD, verb)).to_dicts()
    rows = use(_ref_dag(backend_factory, backend_name, GOOD, verb)).to_dicts()
    assert not [name for name in rows[0] if name.startswith("__ma_residue")]


@pytest.mark.cross_backend
@pytest.mark.parametrize("backend_name", PROTECTED)
def test_registered_downstream_ref_keeps_the_check(backend_name, backend_factory):
    def build(data):
        dag = _ref_dag(backend_factory, backend_name, data, "with_columns")
        dag.add("q", dag.ref("p").select("x"))
        return dag
    assert [row["x"] for row in ma.relation(build(GOOD).collect("q")).to_dicts()] == ["P1D", "P2D", None]
    with pytest.raises(BackendCapabilityError):
        build(BAD).collect("q")
