"""Captured artifacts and engines, not package versions alone, identify a stack."""

from __future__ import annotations

import copy

from scripts.verification.evidence import result_id, stack_hash, write_bundle


def test_identity_changes_with_observed_engine_or_selected_artifact():
    manifest = {
        "coordinates": [{"kind": "engine", "name": "duckdb", "version": "1.2.2"}],
        "distributions": [{"name": "duckdb", "version": "1.2.2", "source": {"sha256": "a" * 64}}],
    }
    changed_engine = copy.deepcopy(manifest)
    changed_engine["coordinates"][0]["version"] = "1.2.3"
    changed_artifact = copy.deepcopy(manifest)
    changed_artifact["distributions"][0]["source"]["sha256"] = "b" * 64
    assert stack_hash(manifest) != stack_hash(changed_engine)
    assert stack_hash(manifest) != stack_hash(changed_artifact)


def test_identity_is_order_independent_but_result_binds_source_and_attempt():
    manifest = {
        "coordinates": [
            {"kind": "package", "name": "a", "version": "1"},
            {"kind": "engine", "name": "sqlite", "version": "3.46"},
        ],
        "distributions": [
            {"name": "a", "version": "1", "source": {"sha256": "a" * 64}},
            {"name": "b", "version": "2", "source": {"sha256": "b" * 64}},
        ],
    }
    reordered = {name: list(reversed(rows)) for name, rows in reversed(list(manifest.items()))}
    digest = stack_hash(manifest)
    assert stack_hash(reordered) == digest
    original = {"source_revision": "a" * 40, "run_attempt": 1}
    assert result_id(original, digest) != result_id(dict(original, source_revision="b" * 40), digest)
    assert result_id(original, digest) != result_id(dict(original, run_attempt=2), digest)


def test_failed_setup_bundle_has_run_identity_without_fabricated_stack(tmp_path):
    import json

    descriptor = {"lane": "reference", "source_revision": "a" * 40, "run_id": "42", "run_attempt": 1}
    outcomes = {"stages": {"resolve": {"status": "failed", "reason": "missing lock"}}, "complete": False}
    receipt = write_bundle(tmp_path, descriptor, None, outcomes)
    saved = json.loads((tmp_path / "bundle.json").read_text())
    assert saved["stack_hash"] is None
    assert saved["result_id"] == result_id(descriptor, None)
    assert "environment.json" in saved["missing_files"]
    assert "junit.xml" in saved["missing_files"]
    assert receipt["artifact_name"] == saved["artifact_name"]
    assert json.loads((tmp_path / "outcomes.json").read_text()) == outcomes


def test_vcs_subdirectory_changes_identity_and_rejects_installed_mismatch(tmp_path, monkeypatch):
    import importlib.metadata
    import json
    import sys
    from pathlib import Path

    import pytest

    from scripts.verification.evidence import capture_environment, select_artifacts

    metadata = tmp_path / "probe-1.0.dist-info"
    metadata.mkdir()
    (metadata / "METADATA").write_text("Metadata-Version: 2.3\nName: probe\nVersion: 1.0\n")
    monkeypatch.setattr(importlib.metadata, "distributions", lambda: [importlib.metadata.Distribution.at(metadata)])
    manifests = []
    receipts = []
    for subdirectory in ("projects/first", "projects/second"):
        lock = tmp_path / "pylock.probe.toml"
        lock.write_text(
            'lock-version = "1.0"\ncreated-by = "test"\n[[packages]]\nname = "probe"\nversion = "1.0"\n'
            '[packages.vcs]\ntype = "git"\nurl = "https://example.com/repo.git"\n'
            f'commit-id = "{"a" * 40}"\nsubdirectory = "{subdirectory}"\n'
        )
        selected = select_artifacts(lock, Path(sys.executable), tmp_path / subdirectory)
        (metadata / "direct_url.json").write_text(json.dumps({
            "url": "https://example.com/repo.git", "subdirectory": subdirectory,
            "vcs_info": {"vcs": "git", "commit_id": "a" * 40},
        }))
        receipts.append(selected)
        manifests.append(capture_environment(selected, []))
    assert stack_hash(manifests[0]) != stack_hash(manifests[1])
    with pytest.raises(ValueError, match="VCS origin"):
        capture_environment(receipts[0], [])
