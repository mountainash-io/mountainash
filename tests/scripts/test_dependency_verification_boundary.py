from __future__ import annotations

from mountainash.core.capabilities.applicability import (
    Applicability,
    ApplicabilityResult,
    CoordinateConstraint,
    Region,
    prepare_environment,
)
from mountainash.core.capabilities.capture import Environment, EnvironmentCoordinate
from scripts.dependency_verification.boundary import (
    ReleasedArtifact,
    definite_transition,
    eligible_releases,
    propose_release_pairs,
)


def test_find_links_artifact_must_match_the_varying_distribution(tmp_path) -> None:
    from scripts.dependency_verification.boundary import _from_file

    other = tmp_path / "other-99.0-py3-none-any.whl"
    other.touch()
    assert _from_file(other.name, other.as_uri(), distribution="demo") is None


def test_git_side_constraints_pin_verified_version_not_a_second_vcs_url(tmp_path) -> None:
    from packaging.requirements import Requirement
    from scripts.dependency_verification.boundary import _side_constraints

    artifact = ReleasedArtifact(
        "2.0", "https://example.invalid/demo.git", revision="a" * 40, subdirectory="pkg"
    )
    constraints = _side_constraints(tmp_path / "constraints.txt", "demo", artifact, None)
    requirement = Requirement(constraints.read_text().strip())

    assert requirement.url is None
    assert requirement.specifier.contains(artifact.version)

def test_pair_completeness_requires_both_complete_observed_runs_and_observations(tmp_path) -> None:
    import sys
    from pathlib import Path

    from mountainash.core.capabilities.capture import CapturedAddress
    from mountainash.core.capabilities.observations import ObservationCapture
    from mountainash.core.capabilities.schema import InformationLayer
    from scripts.dependency_verification.boundary import assess_pair
    from scripts.dependency_verification.bundle import RunReceipt
    from scripts.dependency_verification.requests import RunRequest
    from test_dependency_verification_replay import _declaration

    declaration = _declaration(">=2")
    address = CapturedAddress("fixture", "source.py", "case", artifact=b"fixture source")
    request = RunRequest(
        source=address, oracle=address, control=address,
        source_root=tmp_path, oracle_root=tmp_path, control_root=tmp_path,
        modules=(), subjects=(), backends=(), layer=InformationLayer.NATIVE, mode="reference",
        python=Path(sys.executable), extras=(), hatch_entries=(), hatch_environment="test",
        sources={}, indexes=(), find_links=(), constraints=None, upgrades=(), witnesses=(),
        reference_lock=None, attempt_id="boundary-pair", input_class="public",
        execution_boundary={"noncredentialed": True},
    )
    environment = _environment(**{"package:ibis": "1.0"})

    def receipt(complete: bool) -> RunReceipt:
        return RunReceipt(
            request=request, environment=environment, observations=ObservationCapture((), ()),
            artifacts=(), build_identities=(), stages=(), breadth={}, import_origins=(),
            process_exits=(), exit_status=0, complete=complete, manifest={},
            installation=None, limitations=(), root=tmp_path,
        )

    pair = assess_pair(receipt(True), receipt(False), declarations=(declaration,))

    assert pair["completeness"] == "incomplete"


    assert pair["transition_assessments"][0]["transition"] == "incomplete"

def test_source_acquisition_url_does_not_replace_authored_version_restrictions() -> None:
    from scripts.dependency_verification.boundary import _eligible_for_target

    metadata = {"python_full_version": "3.12.1", "tags": ()}
    authored = ("demo @ file:///prepared/demo.whl", "demo<2")
    assert _eligible_for_target(
        ReleasedArtifact("1.5", "git://authorized/demo"), metadata=metadata,
        requirements=authored, distribution="demo", extras=(),
    )
    assert not _eligible_for_target(
        ReleasedArtifact("2.0", "git://authorized/demo"), metadata=metadata,
        requirements=authored, distribution="demo", extras=(),
    )

def _environment(**coordinates: str) -> Environment:
    return Environment(tuple(
        EnvironmentCoordinate(*coordinate.split(":", 1), version)
        for coordinate, version in coordinates.items()
    ))


def _version(name: str, specifier: str) -> CoordinateConstraint:
    kind, coordinate = name.split(":", 1)
    return CoordinateConstraint(kind, coordinate, specifier=specifier)


def _match(claim: Applicability, environment: Environment) -> ApplicabilityResult:
    return claim.prepare().match(prepare_environment(environment, claim.requirements))


def test_compound_and_excluded_regions_use_full_native_union_matching() -> None:
    claim = Applicability((
        Region((_version("package:demo", ">=2"), _version("engine:duckdb", ">=1.0"))),
        Region((_version("package:demo", "<1"),)),
    ))

    assert _match(claim, _environment(**{"package:demo": "2.0", "engine:duckdb": "1.0"})) is ApplicabilityResult.APPLICABLE
    assert _match(claim, _environment(**{"package:demo": "1.5", "engine:duckdb": "1.0"})) is ApplicabilityResult.NOT_APPLICABLE
    assert _match(claim, _environment(**{"package:demo": "2.0"})) is ApplicabilityResult.INDETERMINATE


def test_exact_release_and_overlapping_union_do_not_create_duplicate_points() -> None:
    exact = Applicability((Region((_version("package:demo", "==2.0"),)),))
    overlap = Applicability((
        Region((_version("package:demo", ">=1"),)),
        Region((_version("package:demo", ">=2"),)),
    ))

    assert _match(exact, _environment(**{"package:demo": "2.0"})) is ApplicabilityResult.APPLICABLE
    assert _match(exact, _environment(**{"package:demo": "2.0.1"})) is ApplicabilityResult.NOT_APPLICABLE
    assert definite_transition(
        overlap, _environment(**{"package:demo": "1.0"}), _environment(**{"package:demo": "2.0"})
    ) is False


def test_release_discovery_keeps_stable_only_eligible_releases_in_pep440_order() -> None:
    artifacts = (
        ReleasedArtifact("2.0rc1", "index://demo/2.0rc1"),
        ReleasedArtifact("1.8", "index://demo/1.8"),
        ReleasedArtifact("2.0", "index://demo/2.0"),
        ReleasedArtifact("1.9", "index://demo/1.9", yanked=True),
    )

    assert eligible_releases(artifacts) == (artifacts[1], artifacts[2])


def test_solver_destroyed_transition_is_rejected_from_actual_observations() -> None:
    claim = Applicability((Region((_version("package:demo", ">=2"),)),))
    releases = (ReleasedArtifact("1.0", "index://demo/1.0"), ReleasedArtifact("2.0", "index://demo/2.0"))
    fixed = _environment(**{"package:demo": "1.0", "package:other": "5.0"})

    assert definite_transition(claim, fixed, _environment(**{"package:demo": "2.0", "package:other": "5.0"})) is True
    # The resolved pair must be re-evaluated from what was actually installed,
    # not trusted from the release proposal or the package pin.
    resolved_left = _environment(**{"package:demo": "2.1", "package:other": "5.0"})
    resolved_right = _environment(**{"package:demo": "2.2", "package:other": "5.0"})
    assert propose_release_pairs(claim, ("package", "demo"), releases, fixed) == ((releases[0], releases[1]),)
    assert definite_transition(claim, resolved_left, resolved_right) is False
