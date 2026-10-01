"""Canonical identity distinguishes actual environment transitions."""

from mountainash.core.capabilities.capture import Environment, EnvironmentCoordinate


def test_environment_identity_ignores_order_but_retains_artifact_and_engine_changes():
    from scripts.dependency_verification.bundle import environment_identity

    coordinates = (
        EnvironmentCoordinate("package", "example", "1.0"),
        EnvironmentCoordinate("engine", "duckdb", "1.2"),
    )
    artifacts = (("example", "1.0", "a" * 64), ("dependency", "2.0", "b" * 64))
    original = environment_identity(Environment(coordinates), artifacts=artifacts)
    reordered = environment_identity(Environment(tuple(reversed(coordinates))), artifacts=tuple(reversed(artifacts)))
    changed_artifact = environment_identity(
        Environment(coordinates), artifacts=(("example", "1.0", "c" * 64), artifacts[1])
    )
    changed_engine = environment_identity(
        Environment((coordinates[0], EnvironmentCoordinate("engine", "duckdb", "1.3"))),
        artifacts=artifacts,
    )
    assert original == reordered
    assert original != changed_artifact
    assert original != changed_engine


def test_relocated_bundle_retains_failure_and_rejects_tampered_evidence(tmp_path):
    import hashlib
    import shutil
    import sys
    from dataclasses import replace
    from pathlib import Path

    import pytest

    from mountainash.core.capabilities.capture import CapturedAddress
    from mountainash.core.capabilities.observations import ObservationCapture
    from mountainash.core.capabilities.schema import InformationLayer
    from scripts.dependency_verification.bundle import RunReceipt, compare_runs, load_run, write_run
    from scripts.dependency_verification.requests import RunRequest

    root = tmp_path / "original"
    root.mkdir()
    evidence = root / "stderr.txt"
    evidence.write_text("setup failed before witnesses")
    address = CapturedAddress("fixture", "source.py", "case", artifact=b"fixture source")
    request = RunRequest(
        source=address, oracle=address, control=address,
        source_root=root / "source", oracle_root=root / "oracle", control_root=root / "control",
        modules=(), subjects=(), backends=(), layer=InformationLayer.NATIVE, mode="reference",
        python=Path(sys.executable), extras=(), hatch_entries=(), hatch_environment="test",
        sources={}, indexes=(), find_links=(), constraints=None, upgrades=(), witnesses=(),
        reference_lock=None, attempt_id="failed-attempt", input_class="public",
        execution_boundary={"noncredentialed": True},
    )
    receipt = RunReceipt(
        request=request, environment=None, observations=ObservationCapture((), ()),
        artifacts=(), build_identities=(), stages=({"stage": "setup", "status": "failed"},),
        breadth={}, import_origins=(), process_exits=({"returncode": 17},),
        exit_status=17, complete=False,
        manifest={"stderr.txt": hashlib.sha256(evidence.read_bytes()).hexdigest()},
        installation=None, limitations=(), root=root,
    )
    before = replace(receipt, build_identities=("first", "second"))
    after = replace(receipt, build_identities=("second", "first"))
    assert not compare_runs(before, after)["build_identities_changed"]
    write_run(receipt, root)
    moved = tmp_path / "relocated"
    shutil.copytree(root, moved)
    loaded = load_run(moved)
    assert loaded.exit_status == 17
    assert loaded.environment is None
    assert loaded.run_id is None
    assert not loaded.complete
    (moved / "stderr.txt").write_text("success")
    with pytest.raises(ValueError):
        load_run(moved)


def test_cli_compare_exposes_changed_bytes_at_same_version(tmp_path):
    import json
    import os
    import subprocess
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    paths = []
    for label, digest in (("before", "a" * 64), ("after", "b" * 64)):
        path = tmp_path / f"pylock.{label}.toml"
        path.write_text(
            'lock-version = "1.0"\ncreated-by = "verifier-test"\n[[packages]]\nname = "example"\nversion = "1.0"\n'
            '[[packages.wheels]]\nurl = "https://example.invalid/example-1.0-py3-none-any.whl"\n'
            f'hashes = {{sha256 = "{digest}"}}\n'
        )
        paths.append(path)
    result = subprocess.run(
        [sys.executable, "-m", "scripts.dependency_verification", "compare", *map(str, paths)],
        cwd=root, env={**os.environ, "PYTHONPATH": str(root / "src")},
        capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stderr
    difference = json.loads(result.stdout)
    assert set(difference["changed"]) == {"example"}
    assert "wheels" in difference["changed"]["example"]
    assert "version" not in difference["changed"]["example"]
