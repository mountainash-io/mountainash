"""A frozen installation cannot be attributed to another captured source."""

from dataclasses import replace

from scripts.dependency_verification.runner import run
from scripts.dependency_verification.sources import materialize_lock, prepare_sources
from tests.scripts.test_dependency_verification_sources import _project, _request


def test_different_source_identity_is_rejected_before_installation(tmp_path):
    project = tmp_path / "project"
    revision = _project(project)
    request = _request(project, revision, sources={})
    workspace = tmp_path / "prepared"
    sources = prepare_sources(request, workspace)
    lock = tmp_path / "pylock.toml"
    lock.write_text('lock-version = "1.0"\ncreated-by = "verifier-test"\npackages = []\n')
    installation = materialize_lock(lock, sources, workspace)

    different = replace(
        request,
        source=replace(request.source, revision="f" * 40),
        attempt_id="different-source",
    )
    receipt = run(different, installation.original_lock, tmp_path / "run", prepared=installation)
    assert not receipt.complete
    assert receipt.installation is None
    assert receipt.artifacts == ()
    assert receipt.environment is None
