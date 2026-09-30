from __future__ import annotations

import json
from dataclasses import replace

from packaging.version import Version

from mountainash.core.capabilities.applicability import (
    Applicability,
    CoordinateConstraint,
    Region,
)
from mountainash.core.capabilities.capture import Environment, EnvironmentCoordinate
from mountainash.core.capabilities.catalogue import (
    CatalogueQuery,
    InformationQuery,
    PolicyQuery,
)
from mountainash.core.capabilities.bootstrap import load_all_capability_declarations
from mountainash.core.capabilities.schema import InformationLayer
from mountainash.core.capabilities.registry import CapabilityRegistry
from scripts.verification import boundaries


def _claim(*regions: tuple[CoordinateConstraint, ...]) -> Applicability:
    return Applicability(tuple(Region(region) for region in regions))


def test_excluded_release_has_two_adjacent_transitions():
    claim = _claim((CoordinateConstraint("package", "example", specifier="!=2"),))
    environment = Environment((EnvironmentCoordinate("package", "example", "1"),))

    assert boundaries.adjacent_transitions(
        claim, environment, ("package", "example"), ["1", "2", "3"]
    ) == [("1", "2"), ("2", "3")]


def test_numeric_release_adjacency_does_not_use_numeric_looking_heuristics():
    claim = _claim((CoordinateConstraint("package", "example", specifier=">=11"),))
    environment = Environment((EnvironmentCoordinate("package", "example", "1"),))

    assert boundaries.adjacent_transitions(
        claim, environment, ("package", "example"), ["9", "10", "11", "13"]
    ) == [("10", "11")]


def test_exact_release_has_only_its_two_adjacent_edges():
    claim = _claim((CoordinateConstraint("package", "example", specifier="==2.0"),))
    environment = Environment((EnvironmentCoordinate("package", "example", "1.0"),))

    assert boundaries.adjacent_transitions(
        claim, environment, ("package", "example"), ["1.0", "2.0", "3.0"]
    ) == [("1.0", "2.0"), ("2.0", "3.0")]


def test_disjoint_union_retains_each_transition():
    claim = _claim(
        (CoordinateConstraint("package", "example", specifier="<2"),),
        (CoordinateConstraint("package", "example", specifier=">=4"),),
    )
    environment = Environment((EnvironmentCoordinate("package", "example", "1"),))

    assert boundaries.adjacent_transitions(
        claim, environment, ("package", "example"), ["1", "2", "3", "4", "5"]
    ) == [("1", "2"), ("3", "4")]


def test_conjunction_masks_other_coordinate_transition():
    claim = _claim((
        CoordinateConstraint("package", "example", specifier=">=2"),
        CoordinateConstraint("package", "guard", specifier=">=5"),
    ))
    environment = Environment((
        EnvironmentCoordinate("package", "example", "1"),
        EnvironmentCoordinate("package", "guard", "1"),
    ))

    assert boundaries.adjacent_transitions(
        claim, environment, ("package", "example"), ["1", "2", "3"]
    ) == []


def test_alternative_region_masks_locally_apparent_transition():
    claim = _claim(
        (CoordinateConstraint("package", "example", specifier=">=2"),),
        (CoordinateConstraint("package", "guard", specifier=">=1"),),
    )
    environment = Environment((
        EnvironmentCoordinate("package", "example", "1"),
        EnvironmentCoordinate("package", "guard", "2"),
    ))

    assert boundaries.adjacent_transitions(
        claim, environment, ("package", "example"), ["1", "2", "3"]
    ) == []


def test_unrelated_indeterminate_middle_release_is_not_jumped():
    claim = _claim((CoordinateConstraint("package", "example", specifier="!=2"),))
    environment = Environment((EnvironmentCoordinate("package", "example", "1"),))

    assert boundaries.adjacent_transitions(
        claim, environment, ("package", "example"), ["1", "not-a-version", "2", "3"]
    ) == []


def test_native_and_public_information_layers_keep_distinct_inventory_identity():
    load_all_capability_declarations()
    result = CapabilityRegistry.capture().search(CatalogueQuery(
        information=InformationQuery(), policies=PolicyQuery(),
    ))

    def identity(row):
        scope = row.key.scope
        applicability = scope.applicability
        scope_value = {
            "backend": scope.backend.value,
            "applicability": {
                "kind": "family" if type(applicability).__name__ == "FamilyWide" else "dialect",
                "name": None if type(applicability).__name__ == "FamilyWide" else applicability.name,
            },
        }
        local = row.key.local
        operation = local.operation
        selector = local.selector
        layer = getattr(row.key, "layer", None)
        return (
            "information" if layer is not None else "policy",
            scope_value["backend"],
            scope_value["applicability"]["kind"],
            scope_value["applicability"]["name"],
            type(operation).__module__,
            type(operation).__qualname__,
            operation.name,
            local.subject,
            selector.kind,
            local.variant,
            layer.value if layer is not None else None,
        )

    expected = {identity(record) for record in result.information or ()}
    expected.update(identity(record) for record in result.policies or ())
    records = boundaries.inventory()
    actual = {
        (row["namespace"], row["scope"]["backend"], row["scope"]["applicability"]["kind"],
         row["scope"]["applicability"]["name"], row["local"]["operation"]["module"],
         row["local"]["operation"]["qualname"], row["local"]["operation"]["name"],
         row["local"]["subject"], row["local"]["selector"]["kind"], row["local"]["variant"],
         row.get("layer"))
        for row in records
    }
    assert actual == expected
    assert all("value" in row["local"]["selector"] for row in records)
    assert {record["namespace"] for record in records} == {"information", "policy"}
    assert all(record["source_revision"] for record in records)
    assert all(row["identity"]["scope"] == row["scope"] for row in records)
    sample = (result.information or ())[0]
    native = boundaries._record(
        "information", sample.key, replace(sample.assertion, layer=InformationLayer.NATIVE), "a" * 40
    )
    public = boundaries._record(
        "information", sample.key, replace(sample.assertion, layer=InformationLayer.PUBLIC), "a" * 40
    )
    assert native["identity"]["scope"] == public["identity"]["scope"]
    assert native["identity"]["local"] == public["identity"]["local"]
    assert (native["identity"]["layer"], public["identity"]["layer"]) == ("native", "public")
    assert native["identity_id"] != public["identity_id"]
    assert all("applicability" in record for record in records)


def test_all_unbounded_inventory_is_a_valid_empty_execution_matrix():
    record = {
        "identity_id": "a" * 64,
        "identity": {"namespace": "information"},
        "namespace": "information",
        "scope": {"backend": "polars", "applicability": {"kind": "family", "name": None}},
        "local": {"operation": {"module": "x", "qualname": "Op", "name": "OP"},
                  "subject": "value", "selector": {"kind": "unconditioned", "value": None},
                  "variant": None},
        "layer": "native",
        "applicability": None,
        "source_revision": "a" * 40,
    }
    environment = Environment((EnvironmentCoordinate("package", "example", "1"),))

    manifest = boundaries.plan_boundaries([record], environment, {"example": []}, "a" * 40)

    assert manifest["pairs"] == []
    assert any(
        disposition.get("reason") == "unbounded_applicability"
        for disposition in manifest["dispositions"]
    )


def test_no_releases_has_explicit_per_coordinate_disposition():
    record = {
        "identity_id": "b" * 64,
        "identity": {"namespace": "information"},
        "namespace": "information",
        "scope": {"backend": "polars", "applicability": {"kind": "family", "name": None}},
        "local": {"operation": {"module": "x", "qualname": "Op", "name": "OP"},
                  "subject": "value", "selector": {"kind": "unconditioned", "value": None},
                  "variant": None},
        "layer": "native",
        "applicability": {"regions": [{"id": "region", "constraints": [
            {"kind": "package", "name": "example", "specifier": ">=1"},
        ]}]},
        "source_revision": "a" * 40,
    }
    environment = Environment((EnvironmentCoordinate("package", "example", "1"),))

    manifest = boundaries.plan_boundaries(
        [record], environment, {"coordinates": {"package:example": {"status": "ok", "releases": []}}}, "a" * 40
    )

    assert manifest["pairs"] == []
    assert any(item.get("reason") == "no_eligible_releases" for item in manifest["dispositions"])


def test_eligible_release_transition_produces_complete_pair_and_retains_exclusions():
    record = {
        "identity_id": "c" * 64,
        "identity": {"namespace": "information"},
        "namespace": "information",
        "scope": {"backend": "polars", "applicability": {"kind": "family", "name": None}},
        "local": {"operation": {"module": "x", "qualname": "Op", "name": "OP"},
                  "subject": "value", "selector": {"kind": "unconditioned", "value": None},
                  "variant": None},
        "layer": "native",
        "applicability": {"regions": [{"id": "region-a", "constraints": [
            {"kind": "package", "name": "example", "specifier": ">=2"},
        ]}]},
        "source_revision": "a" * 40,
    }
    environment = Environment((EnvironmentCoordinate("package", "example", "2", "Example-PKG"),))
    releases = {"coordinates": {"package:example": {
        "status": "ok", "releases": ["1", "2"],
        "excluded": [{"release": "2rc1", "reason": "prerelease"}],
    }}}

    manifest = boundaries.plan_boundaries([record], environment, releases, "a" * 40)

    assert len(manifest["pairs"]) == 1
    pair = manifest["pairs"][0]
    assert pair["releases"] == ["1", "2"]
    assert (pair["inside_release"], pair["outside_release"]) == ("2", "1")
    assert pair["contributing_region_ids"] == ["region-a"]
    assert pair["reference_environment"] == {"coordinates": [
        {"kind": "package", "name": "example", "version": "2", "original_label": "Example-PKG"}
    ]}
    assert manifest["release_discovery"]["package:example"]["excluded"] == [
        {"release": "2rc1", "reason": "prerelease"}
    ]

    unavailable = boundaries.plan_boundaries(
        [record], None, releases, "a" * 40, "reference_environment_not_captured"
    )
    assert unavailable["status"] == "inconclusive"
    assert unavailable["pairs"] == []
    assert any(item["reason"] == "reference_environment_unavailable"
               for item in unavailable["dispositions"])


def test_eligible_releases_excludes_prerelease_dev_empty_and_fully_yanked_files():
    payload = {
        "releases": {
            "1.0": [{"yanked": False, "filename": "example-1.0-py3-none-any.whl"}],
            "1.1rc1": [{"yanked": False, "filename": "example-1.1rc1-py3-none-any.whl"}],
            "1.2.dev1": [{"yanked": False, "filename": "example-1.2.dev1-py3-none-any.whl"}],
            "2.0": [],
            "3.0": [{"yanked": True, "filename": "example-3.0-py3-none-any.whl"}],
            "malformed-tag": [{"yanked": False, "filename": "example-malformed.whl"}],
        }
    }

    assert boundaries.eligible_releases("example", payload) == ["1.0"]
def test_eligible_release_sorting_uses_versions_and_preserves_original_labels():
    payload = {
        "releases": {
            "1.10": [{"yanked": False, "filename": "a.whl"}],
            "1.2": [{"yanked": False, "filename": "b.whl"}],
        }
    }

    assert boundaries.eligible_releases("example", payload) == ["1.2", "1.10"]
    assert [Version(label) for label in boundaries.eligible_releases("example", payload)] == sorted(
        Version(label) for label in payload["releases"]
    )



def test_release_discovery_retains_coordinate_failure_and_queries_distribution_once(monkeypatch):
    calls = []

    def lookup(package):
        calls.append(package)
        if package == "missing":
            raise OSError("discovery unavailable")
        return {"status": "ok", "releases": ["1.0"], "excluded": []}

    monkeypatch.setattr(boundaries, "_pypi_inventory", lookup)
    records = [
        {"applicability": {"regions": [{"constraints": [
            {"kind": "package", "name": "duckdb", "specifier": ">=1"},
            {"kind": "engine", "name": "duckdb", "specifier": ">=1"},
            {"kind": "package", "name": "missing", "specifier": ">=1"},
        ]}]}}
    ]

    result = boundaries.discover_releases(records)["coordinates"]

    assert calls.count("duckdb") == 1
    assert result["package:missing"]["status"] == "inconclusive"
    assert result["package:duckdb"]["releases"] == ["1.0"]
    assert result["engine:duckdb"]["status"] == "provider_acquisition_required"

def test_registry_scope_mapping_is_registry_backed_and_family_complete():
    from tests.fixtures.backend_registry import REGISTRY

    mappings = boundaries.REGISTRY_SCOPE_MAP
    assert set(mappings["polars-family"]) == {name for name, spec in REGISTRY.items()
                                                if spec.family in {"polars-eager", "polars-lazy"}}
    assert set(mappings["narwhals-family"]) == {name for name, spec in REGISTRY.items()
                                                 if spec.family == "narwhals"}
    assert set(mappings["ibis-family"]) == {name for name, spec in REGISTRY.items()
                                             if spec.family == "ibis"}
    assert mappings["ibis-duckdb"] == ("ibis-duckdb",)
    assert mappings["ibis-sqlite"] == ("ibis-sqlite",)
    assert mappings["ibis-polars"] == ("ibis-polars",)
    assert mappings["polars"] == ("polars",)
    assert mappings["narwhals-polars"] == ("narwhals-polars",)
    assert mappings["narwhals-pandas"] == ("narwhals-pandas",)
    assert mappings["narwhals-lazy"] == ("narwhals-lazy",)
    assert boundaries.backends_for_scope("unknown-scope") is None
def test_engine_provider_reads_raw_duckdb_engine_version_not_distribution_version():
    observed = boundaries.observe_engine("duckdb", lambda: "v1.2.3")

    assert observed == EnvironmentCoordinate("engine", "duckdb", "v1.2.3")
    assert boundaries.ENGINE_PROVIDERS["duckdb"].distribution == "duckdb"
    assert boundaries.ENGINE_PROVIDERS["duckdb"].observer is not None


def test_engine_acquisition_requires_and_retains_sql_observed_versions():
    observed = {
        "1.0": "v2.0.0",
        "1.1": "v2.1.0",
    }
    acquired = boundaries.acquire_engine_releases(
        "duckdb", ["1.0", "1.1"],
        lambda distribution, version: observed[version] if distribution == "duckdb" else "",
    )

    assert acquired["releases"] == [
        {"engine_version": "v2.0.0", "distribution_version": "1.0"},
        {"engine_version": "v2.1.0", "distribution_version": "1.1"},
    ]
    assert acquired["status"] == "provider_acquisition_required"
    assert acquired["acquisition_complete"] is True
    assert acquired["not_acquired"] == []


def test_reconcile_rejects_post_resolution_witness_invalidation():
    pair = {
        "reference_environment": {"coordinates": [
            {"kind": "package", "name": "example", "version": "2"},
            {"kind": "package", "name": "guard", "version": "2"},
        ]},
        "required_observations": [{"kind": "package", "name": "guard", "version": "2"}],
        "coordinate": {"kind": "package", "name": "example"},
        "inside_release": "2",
        "outside_release": "1",
        "applicability": {"regions": [{"constraints": [
            {"kind": "package", "name": "example", "specifier": ">=2"}
        ]}]},
    }
    inside = {"coordinates": [
        {"kind": "package", "name": "example", "version": "3"},
        {"kind": "package", "name": "guard", "version": "4"},
    ]}
    outside = {"coordinates": [
        {"kind": "package", "name": "example", "version": "1"},
        {"kind": "package", "name": "guard", "version": "2"},
    ]}

    result = boundaries.reconcile_pair(pair, inside, outside)

    assert result["status"] == "invalidated"
    assert result["reason"] == "required_observation_changed"
    assert result["solver_diff"]


def test_reconcile_witness_requires_definite_opposite_full_matcher_results():
    pair = {
        "reference_environment": {"coordinates": []},
        "coordinate": {"kind": "package", "name": "example"},
        "inside_release": "2",
        "outside_release": "1",
        "applicability": {"regions": [{"constraints": [
            {"kind": "package", "name": "example", "specifier": ">=2"}
        ]}]},
    }
    inside = {"coordinates": [{"kind": "package", "name": "example", "version": "2"}]}
    outside = {"coordinates": [{"kind": "package", "name": "example", "version": "1"}]}

    result = boundaries.reconcile_pair(pair, inside, outside)
    assert result["status"] == "witnessed"

    wrong_inside = {"coordinates": [{"kind": "package", "name": "example", "version": "3"}]}
    mismatch = boundaries.reconcile_pair(pair, wrong_inside, outside)
    assert mismatch["status"] == "invalidated"
    assert mismatch["reason"] == "selected_coordinate_version_mismatch"
    assert result["actual_match"] == {"inside": "applicable", "outside": "not_applicable"}

    masked = {
        "reference_environment": {"coordinates": []},
        "applicability": {"regions": [{"constraints": [
            {"kind": "package", "name": "example", "specifier": ">=2"},
            {"kind": "package", "name": "guard", "specifier": ">=5"},
        ]}]},
    }
    assert boundaries.reconcile_pair(masked, inside, outside)["status"] == "setup_failure"
