"""Schema-only resources are relations; overrides conform to the declared schema (410 item 3)."""

from __future__ import annotations

import pytest

from fixtures.backend_registry import ALL_BACKENDS
from mountainash.typespec.datapackage import DataPackage


@pytest.mark.parametrize("backend_name", ALL_BACKENDS)
def test_schema_only_resource_override_is_conformed(backend_name, backend_factory):
    pkg = DataPackage.from_descriptor({"resources": [
        {"name": "r", "data": [{"a": 1}], "schema": {"fields": [{"name": "a", "type": "integer"}]}}]})
    override = backend_factory.create({"a": [1, 2]}, backend_name)
    dag = pkg.to_relation_dag(overrides={"r": override})
    assert "r" in dag.relations
    result = dag.collect("r")
    df = result.collect() if hasattr(result, "collect") else result
    import mountainash as ma

    assert ma.relation(df).to_polars()["a"].to_list() == [1, 2]
