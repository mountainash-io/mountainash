"""Tests for DataPackage.to_relation_dag() — Task 19."""
from __future__ import annotations

import polars as pl
import pytest

from mountainash.typespec.datapackage import DataPackage, DataResource


def _csv_pkg(tmp_path):
    p = tmp_path / "orders.csv"
    p.write_text("id,amount\n1,10\n2,20\n")
    return DataPackage(resources=[
        DataResource(name="orders", path=str(p), format="csv", type="table"),
    ])


def test_package_to_dag_basic(tmp_path):
    pkg = _csv_pkg(tmp_path)
    dag = pkg.to_relation_dag()
    assert "orders" in dag.relations
    result = dag.collect("orders")
    df = result.collect() if hasattr(result, "collect") else result
    assert df["amount"].sum() == 30


def test_package_to_dag_overrides(tmp_path):
    pkg = _csv_pkg(tmp_path)
    override_df = pl.DataFrame({"id": [99], "amount": [999]})
    dag = pkg.to_relation_dag(overrides={"orders": override_df})
    result = dag.collect("orders")
    df = result.collect() if hasattr(result, "collect") else result
    assert df["amount"].to_list() == [999]


def test_constraint_edges_from_foreign_keys():
    cust_schema = {
        "fields": [{"name": "id", "type": "integer"}],
    }
    order_schema = {
        "fields": [
            {"name": "id", "type": "integer"},
            {"name": "customer_id", "type": "integer"},
        ],
        "foreignKeys": [
            {
                "fields": ["customer_id"],
                "reference": {"resource": "customers", "fields": ["id"]},
            }
        ],
    }
    pkg = DataPackage(resources=[
        DataResource(name="customers", path="customers.csv", table_schema=cust_schema, type="table"),
        DataResource(name="orders", path="orders.csv", table_schema=order_schema, type="table"),
    ])
    dag = pkg.to_relation_dag()
    assert ("customers", "orders") in dag.constraint_edges
    # Foreign keys must NOT be promoted to dependency edges
    assert dag.dependency_edges == set()


def test_constraint_metadata_from_foreign_keys():
    """Item 46 (c): descriptor FK field detail survives parsing."""
    cust_schema = {"fields": [{"name": "id", "type": "integer"}]}
    order_schema = {
        "fields": [
            {"name": "id", "type": "integer"},
            {"name": "customer_id", "type": "integer"},
        ],
        "foreignKeys": [
            {
                "fields": ["customer_id"],
                "reference": {"resource": "customers", "fields": ["id"]},
            }
        ],
    }
    pkg = DataPackage(resources=[
        DataResource(name="customers", path="customers.csv", table_schema=cust_schema, type="table"),
        DataResource(name="orders", path="orders.csv", table_schema=order_schema, type="table"),
    ])
    dag = pkg.to_relation_dag()
    edge = ("customers", "orders")
    assert edge in dag.constraint_edges          # unchanged contract
    [fk] = dag.constraint_metadata[edge]
    assert fk.fields == ["customer_id"]
    assert fk.reference.resource == "customers"
    assert fk.reference.fields == ["id"]
    assert set(dag.constraint_metadata.keys()) <= dag.constraint_edges


def test_non_tabular_resource_becomes_asset(tmp_path):
    p = tmp_path / "logo.png"
    p.write_bytes(b"\x89PNG...")
    pkg = DataPackage(resources=[
        DataResource(name="logo", path=str(p), format="png"),
    ])
    dag = pkg.to_relation_dag()
    assert "logo" in dag.assets
    assert "logo" not in dag.relations


def _schema_pkg(*names):
    return DataPackage.from_descriptor({"resources": [
        {"name": n, "data": [{"a": 1}], "schema": {"fields": [{"name": "a", "type": "integer"}]}}
        for n in names]})


def test_package_dag_classifies_schema_resource_as_relation():
    pkg = _schema_pkg("r")
    dag = pkg.to_relation_dag()
    assert list(dag.relations) == ["r"] and not dag.assets
    stored = pkg.resources[0]
    assert stored.type is None and stored.format is None   # classification is derived, never written back


def test_override_on_asset_raises():
    from mountainash.relations.dag.errors import OverrideTargetNotTabular

    pkg = DataPackage.from_descriptor({"resources": [{"name": "logo", "path": "logo.png", "format": "png"}]})
    with pytest.raises(OverrideTargetNotTabular, match="logo"):
        pkg.to_relation_dag(overrides={"logo": pl.DataFrame({"a": [1]})})


def test_override_typo_raises_listing_valid_names():
    from mountainash.relations.dag.errors import DAGError, UnknownOverrideTarget

    pkg = _schema_pkg("orders")
    with pytest.raises(UnknownOverrideTarget) as exc:
        pkg.to_relation_dag(overrides={"ordres": pl.DataFrame({"a": [1]})})
    assert "ordres" in str(exc.value) and "orders" in str(exc.value)
    assert isinstance(exc.value, (DAGError, KeyError))


def test_mixed_valid_and_invalid_override_keys_raise_before_any_is_applied():
    from mountainash.relations.dag.errors import UnknownOverrideTarget

    pkg = _schema_pkg("orders", "customers")
    calls = []

    class Recording:                      # a frame whose use would be observable
        def __getattr__(self, name):
            calls.append(name)
            raise AssertionError("override applied")

    with pytest.raises(UnknownOverrideTarget):
        pkg.to_relation_dag(overrides={"orders": Recording(), "nope": pl.DataFrame({"a": [1]})})
    assert calls == []
