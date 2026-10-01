"""Replay must consume only validated retained evidence and keep reassessments append-only."""

from dataclasses import replace
import hashlib
import json
import shutil
import sys
import subprocess

import tomllib

from pathlib import Path


from mountainash.core.capabilities.applicability import Applicability, CoordinateConstraint, Region
from mountainash.core.capabilities.capture import CapturedAddress, CapturedAssertion, Environment, EnvironmentCoordinate
from mountainash.core.capabilities.declarations import (
    CapabilityInformation,
    CapabilityKey,
    Domain,
    FactSource,
    QualifiedInformation,
    QualifiedInformationKey,
    Selector,
)
from mountainash.core.capabilities.identity import BackendIdentity, Dialect, Scope
from mountainash.core.capabilities.observations import (
    ObservationCapture,
    ObservationOutcome,
    PointObservation,
    assess_observation,
)
from mountainash.core.capabilities.schema import CapabilityLevel, InformationLayer
from mountainash.core.constants import CONST_BACKEND
from mountainash.expressions.core.expression_system.function_keys.enums import FKEY_SUBSTRAIT_SCALAR_STRING as FK_STR
from scripts.dependency_verification.bundle import RunReceipt, write_run
from scripts.dependency_verification.requests import RunRequest


def _address(name: str) -> CapturedAddress:
    return CapturedAddress("fixture", "case.py", name, artifact=name.encode())


def _bundle(
    root: Path,
    *,
    wheel: bytes = b"wheel bytes",
    observations: ObservationCapture | None = None,
    execution_boundary: dict[str, object] | None = None,
) -> Path:
    root.mkdir(parents=True)
    wheel_path = root / "retained" / "sample-1.0-py3-none-any.whl"
    wheel_path.parent.mkdir()
    wheel_path.write_bytes(wheel)
    request = RunRequest(
        source=_address("source"), oracle=_address("oracle"), control=_address("control"),
        source_root=root / "source", oracle_root=root / "oracle", control_root=root / "control",
        modules=(), subjects=(), backends=(), layer=InformationLayer.NATIVE, mode="reference",
        python=Path(sys.executable), extras=(), hatch_entries=(), hatch_environment="test",
        sources={}, indexes=(), find_links=(), constraints=None, upgrades=(), witnesses=(),
        reference_lock=None, attempt_id="attempt-original", input_class="public",
        execution_boundary=execution_boundary or {"noncredentialed": True},
    )
    artifacts = (("sample", "1.0", hashlib.sha256(wheel).hexdigest()),)
    manifest = {"retained/sample-1.0-py3-none-any.whl": hashlib.sha256(wheel).hexdigest()}
    installation = root / "installation.json"
    installation.write_text("{}\n")
    manifest["installation.json"] = hashlib.sha256(installation.read_bytes()).hexdigest()
    receipt = RunReceipt(
        request=request, environment=Environment((EnvironmentCoordinate("package", "sample", "1.0"),)),
        observations=observations or ObservationCapture((), ()), artifacts=artifacts, build_identities=(),
        stages=(), breadth={}, import_origins=(), process_exits=(), exit_status=0, complete=True,
        manifest=manifest, installation="installation.json", limitations=(), root=root,
    )
    return write_run(receipt, root)


def _real_capsule_bundle(root: Path, *, boundary: dict[str, object]):
    from test_dependency_verification_sources import _project, _request
    from scripts.dependency_verification.runner import _retain_installation
    from scripts.dependency_verification.sources import materialize_lock, prepare_sources

    project = root / "project"
    revision = _project(project)
    request = _request(project, revision, sources={})
    workspace = root / "prepared"
    prepared = prepare_sources(request, workspace)
    import tomli_w

    lock = root / "empty.pylock.toml"
    lock.write_text(
        tomli_w.dumps({"lock-version": "1.0", "created-by": "verifier-test", "packages": []}),
        encoding="utf-8",
    )
    frozen = materialize_lock(lock, prepared, workspace)

    bundle = _bundle(root / "bundle")
    run_path = bundle
    from scripts.dependency_verification.bundle import load_run

    original = load_run(run_path.parent)
    installation_root = run_path.parent / "installation"
    retained = _retain_installation(frozen, installation_root)
    manifest = {
        **original.manifest,
        "installation/installation.json": hashlib.sha256(retained.manifest_path.read_bytes()).hexdigest(),
    }
    installation_record = json.loads(retained.manifest_path.read_text(encoding="utf-8"))
    manifest.update({
        f"installation/{relative}": digest
        for relative, digest in installation_record["files"].items()
    })
    changed_request = replace(original.request, execution_boundary=boundary)
    from scripts.dependency_verification.bundle import write_run

    return write_run(
        replace(
            original,
            request=changed_request,
            installation="installation/installation.json",
            manifest=manifest,
        ),
        run_path.parent,
    )


def _declaration(specifier: str) -> CapturedAssertion:
    address = _address(specifier)
    local = CapabilityKey(FK_STR.CENTER, "length", Selector())
    scope = Scope(CONST_BACKEND.IBIS, Dialect("ibis-duckdb"))
    key = QualifiedInformationKey(scope, local, InformationLayer.NATIVE)
    assertion = CapabilityInformation(
        local, InformationLayer.NATIVE, CapabilityLevel.LITERAL_ONLY, "captured declaration",
        applicability=Applicability((Region((CoordinateConstraint("package", "ibis", specifier=specifier),)),)),
    )
    from mountainash.core.capabilities.capture import SourceOrigin

    record = QualifiedInformation(
        key, assertion, (SourceOrigin("fixture.case", scope, FactSource.SUBSTRAIT, Domain.STRING, "claim", address),)
    )
    return CapturedAssertion("capability", key, record, address)



def test_missing_and_tampered_retained_wheels_are_unavailable_without_repair(tmp_path):
    from scripts.dependency_verification.replay import replay

    for name, tamper in (("missing", "missing"), ("tampered", "tampered"), ("symlink", "symlink")):
        original = _bundle(tmp_path / f"source-{name}")
        root = tmp_path / f"moved-{name}"
        shutil.copytree(original.parent, root)
        wheel = root / "retained" / "sample-1.0-py3-none-any.whl"
        if tamper == "missing":
            wheel.unlink()
        elif tamper == "tampered":
            wheel.write_bytes(b"different bytes")
        else:
            outside = tmp_path / "outside.whl"
            outside.write_bytes(b"wheel bytes")
            wheel.unlink()
            wheel.symlink_to(outside)
        result = replay(root, tmp_path / f"out-{name}", python=Path(sys.executable))
        assert result.status == "unavailable"
        assert "retained/sample-1.0-py3-none-any.whl" in result.reason


def test_reassessment_preserves_original_observation_and_both_declarations(tmp_path):
    from scripts.dependency_verification.replay import reassess

    old = _declaration("==11")
    new = _declaration("==12")
    observation = PointObservation(
        "attempt-original/case", (old.key,), BackendIdentity(CONST_BACKEND.IBIS, "ibis-duckdb"),
        InformationLayer.NATIVE, "call", _address("source"), _address("oracle"),
        Environment((EnvironmentCoordinate("package", "ibis", "11.2"),)), ObservationOutcome.PASS,
        (_address("result"),),
    )
    repeated = replace(
        observation, observation_id="attempt-repeat/case", outcome=ObservationOutcome.FAIL,
        evidence_refs=(_address("repeat-result"),),
    )
    original_assessment = assess_observation(observation, old, assessed_by=_address("old assessor"))
    repeated_assessment = assess_observation(repeated, old, assessed_by=_address("old assessor"))
    history = ObservationCapture((observation, repeated), (original_assessment, repeated_assessment))
    bundle = _bundle(tmp_path / "original", observations=history)
    original_bytes = bundle.read_bytes()

    revised = reassess(
        bundle.parent, new, assessed_by=_address("new assessor"), output=tmp_path / "reassessment.json"
    )
    from mountainash.core.capabilities.capture_codec import decode_capture

    assert revised.for_declaration(old) == (observation, repeated)
    assert revised.for_declaration(new) == (observation, repeated)
    assert revised.assessments[:2] == history.assessments
    retained = decode_capture((tmp_path / "reassessment.json").read_bytes()).value
    assert retained == revised
    assert bundle.read_bytes() == original_bytes
    assert revised.observations == history.observations
    assert revised.assessments[-1].kind == "reassessment"
    assert revised.assessments[-1].applicability.value == "not_applicable"


def test_unsupported_bundle_schema_is_not_treated_as_replayable(tmp_path):
    from scripts.dependency_verification.replay import replay

    root = tmp_path / "unsupported"
    run_path = _bundle(root)
    record = json.loads(run_path.read_text())
    record["schema_version"] = 999
    encoded = json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode() + b"\n"
    run_path.write_bytes(encoded)
    run_path.with_name("run.json.sha256").write_text(hashlib.sha256(encoded).hexdigest() + "\n")

    result = replay(root, tmp_path / "out", python=Path(sys.executable))

    assert result.status == "unavailable"
    assert "unsupported" in result.reason.lower()


def test_execution_boundary_is_validated_before_target_execution(tmp_path):
    from scripts.dependency_verification.replay import replay

    run_path = _real_capsule_bundle(
        tmp_path / "invalid-boundary",
        boundary={"noncredentialed": True},
    )
    output = tmp_path / "out-invalid-boundary"

    result = replay(run_path.parent, output, python=Path(sys.executable))

    assert result.status == "unavailable"
    assert "execution boundary" in result.reason.lower()
    assert not output.exists()





def test_rebuild_uses_valid_relative_effective_lock_and_manifest_only_capsule(tmp_path):
    from scripts.dependency_verification.bundle import load_run, retained_path
    from scripts.dependency_verification.replay import _rebuild_installation, _target_python
    from scripts.dependency_verification.sources import load_installation
    from scripts.dependency_verification.toolchain import sync_lock

    run_path = _real_capsule_bundle(
        tmp_path / "rebuild",
        boundary={
            "noncredentialed": True,
            "network_isolated": False,
            "description": "test operator boundary",
        },
    )
    original = load_run(run_path.parent)
    frozen = load_installation(
        retained_path(original.root, original.installation),
        python=Path(sys.executable),
    )
    (frozen.manifest_path.parent / "unlisted.txt").write_text("not retained", encoding="utf-8")

    workspace = tmp_path / "rebuild-workspace"
    derived = _rebuild_installation(frozen, workspace, Path(sys.executable))

    capsule = derived.manifest_path.parent
    assert not (capsule / "unlisted.txt").exists()
    manifest = json.loads(derived.manifest_path.read_text(encoding="utf-8"))
    effective_lock = capsule / manifest["effective_lock"]["path"]
    assert effective_lock.name == "pylock.rebuilt.toml"
    lock = tomllib.loads(effective_lock.read_text(encoding="utf-8"))
    for package in lock["packages"]:
        wheel = package["wheels"][0]
        assert "path" in wheel
        assert "url" not in wheel
        assert (effective_lock.parent / wheel["path"]).is_file()

    target_workspace = tmp_path / "target-workspace"
    target_python = _target_python(Path(sys.executable), target_workspace)
    sync_lock(derived.effective_lock, python=target_python, workspace=target_workspace)
    inspected = subprocess.run(
        (
            str(target_python),
            "-c",
            "from importlib.metadata import version; print(version('verifier-root'))",
        ),
        check=True,
        capture_output=True,
        text=True,
    )
    assert inspected.stdout.strip() == "1.0"
def test_bundle_retained_path_escape_is_unavailable(tmp_path):
    from scripts.dependency_verification.replay import replay

    root = tmp_path / "escaping"
    run_path = _bundle(root)
    record = json.loads(run_path.read_text())
    record["manifest"]["../outside"] = hashlib.sha256(b"outside").hexdigest()
    encoded = json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode() + b"\n"
    run_path.write_bytes(encoded)
    run_path.with_name("run.json.sha256").write_text(hashlib.sha256(encoded).hexdigest() + "\n")

    result = replay(root, tmp_path / "out", python=Path(sys.executable))

    assert result.status == "unavailable"
    assert "outside" in result.reason


def test_unsupported_native_history_authority_is_unavailable(tmp_path):
    from scripts.dependency_verification.replay import replay

    root = tmp_path / "unknown-authority"
    run_path = _bundle(root)
    record = json.loads(run_path.read_text())
    record["native"]["payload"]["items"][1]["type"] = "removed.package.HistoricalEvidence"
    encoded = json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode() + b"\n"
    run_path.write_bytes(encoded)
    run_path.with_name("run.json.sha256").write_text(hashlib.sha256(encoded).hexdigest() + "\n")

    result = replay(root, tmp_path / "out-unknown", python=Path(sys.executable))

    assert result.status == "unavailable"
    assert "unsupported" in result.reason.lower()
    assert run_path.is_file()


def test_execution_boundary_is_validated_before_retained_installation(tmp_path):
    from scripts.dependency_verification.replay import replay

    root = tmp_path / "invalid-boundary"
    _bundle(root, execution_boundary={"noncredentialed": True})

    result = replay(root, tmp_path / "out-invalid-boundary", python=Path(sys.executable))

    assert result.status == "unavailable"
    assert "execution boundary" in result.reason.lower()
