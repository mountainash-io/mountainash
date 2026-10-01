"""Native applicability boundary planning over ordinary resolved runs."""

from __future__ import annotations

import hashlib
import html
import json
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, replace
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from packaging.markers import default_environment
from packaging.requirements import Requirement
from packaging.tags import Tag, parse_tag
from packaging.utils import canonicalize_name, parse_wheel_filename, parse_sdist_filename
from packaging.version import InvalidVersion, Version

from mountainash.core.capabilities.applicability import Applicability, ApplicabilityResult, prepare_environment
from mountainash.core.capabilities.capture import CapturedAddress, CapturedAssertion, Environment, EnvironmentCoordinate
from mountainash.core.capabilities.capture_codec import decode_capture, encode_capture
from mountainash.core.capabilities.catalogue import CatalogueCapture, CatalogueQuery, InformationQuery, PolicyQuery
from mountainash.core.capabilities.declarations import (
    CapabilityKey,
    QualifiedCapabilityKey,
    QualifiedInformation,
    QualifiedInformationKey,
    QualifiedPolicy,
)
from mountainash.core.capabilities.identity import Dialect, FamilyWide, Scope
from mountainash.core.constants import CONST_BACKEND
from scripts.dependency_verification.bundle import RunReceipt
from scripts.dependency_verification.requests import RunRequest, SourceInput, target_metadata


@dataclass(frozen=True)
class ReleasedArtifact:
    """Raw, immutable release identity from a configured source."""
    version: str
    source: str
    filename: str | None = None
    yanked: bool = False
    requires_python: str | None = None
    wheel_tags: frozenset[Tag] | None = None
    excluded_reason: str | None = None
    revision: str | None = None
    subdirectory: str | None = None
    observed_version: str | None = None
    sha256: str | None = None
    resolution_version: str | None = None

    def __post_init__(self) -> None:
        if not self.version or not self.source:
            raise ValueError("released artifact requires raw version and source identity")
        Version(self.version)


@dataclass(frozen=True)
class BoundaryProposal:
    pair_id: str
    declaration: CapturedAssertion
    coordinate: tuple[str, str]
    left: ReleasedArtifact
    right: ReleasedArtifact
    comparison_environment: Environment
    disposition: str = "proposed"


@dataclass(frozen=True)
class ComparisonBinding:
    reference_lock: str
    reference_lock_sha256: str
    installation_manifest: str
    installation_manifest_sha256: str
    selected_artifacts: tuple[tuple[str, str, str], ...]
    target_python: str
    target_version: str
    target_tags: tuple[str, ...]
    source_revision: str | None
    build_identities: tuple[str, ...] = ()


@dataclass(frozen=True)
class BoundaryPlan:
    declarations: tuple[CapturedAssertion, ...]
    dispositions: tuple[dict[str, Any], ...]
    releases: tuple[dict[str, Any], ...]
    exclusions: tuple[dict[str, Any], ...]
    proposals: tuple[BoundaryProposal, ...]
    discovery_failures: tuple[dict[str, str], ...]
    comparison_environment: Environment | None
    comparison_binding: ComparisonBinding | None = None
    comparison_failure: str | None = None

@dataclass(frozen=True)
class BoundarySide:
    pair_id: str
    side: str
    artifact: ReleasedArtifact
    lock: Path | None
    installation: Path | None
    error: str | None
    request: RunRequest | None = None


def definite_transition(claim: Applicability, left_environment: Environment, right_environment: Environment) -> bool:
    """True only for opposite definite outcomes of the native full matcher."""
    requirements = claim.requirements
    prepared = claim.prepare()
    left = prepared.match(prepare_environment(left_environment, requirements))
    right = prepared.match(prepare_environment(right_environment, requirements))
    return {left, right} == {ApplicabilityResult.APPLICABLE, ApplicabilityResult.NOT_APPLICABLE}


def eligible_releases(releases: tuple[ReleasedArtifact, ...]) -> tuple[ReleasedArtifact, ...]:
    """Stable, non-yanked, non-excluded releases ordered by PEP 440."""
    eligible = sorted(
        (item for item in releases if not item.yanked and not item.excluded_reason and not Version(item.version).is_prerelease),
        key=lambda item: (Version(item.version), item.version, item.source),
    )
    distinct: list[ReleasedArtifact] = []
    seen: set[Version] = set()
    for item in eligible:
        parsed = Version(item.version)
        if parsed not in seen:
            seen.add(parsed)
            distinct.append(item)
    return tuple(distinct)


def propose_release_pairs(
    claim: Applicability,
    coordinate: tuple[str, str],
    releases: tuple[ReleasedArtifact, ...],
    environment: Environment,
) -> tuple[tuple[ReleasedArtifact, ReleasedArtifact], ...]:
    """Use native full-region matching over each consecutive stable release pair."""
    candidates = eligible_releases(releases)
    pairs = []
    for left, right in zip(candidates, candidates[1:]):
        sides = []
        for artifact in (left, right):
            coordinates = [item for item in environment.coordinates if (item.kind, item.name) != coordinate]
            coordinates.append(EnvironmentCoordinate(
                coordinate[0], coordinate[1], artifact.observed_version or artifact.version
            ))
            sides.append(Environment(tuple(coordinates)))
        if definite_transition(claim, sides[0], sides[1]):
            pairs.append((left, right))
    return tuple(pairs)
class _LinkParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.links: list[tuple[str, bool, str | None]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() == "a":
            values = dict(attrs)
            if values.get("href"):
                self.links.append((values["href"], "data-yanked" in values, values.get("data-requires-python")))


def _from_file(
    filename: str,
    source: str,
    *,
    distribution: str,
    yanked: bool = False,
    requires_python: str | None = None,
    sha256: str | None = None,
) -> ReleasedArtifact | None:
    try:
        try:
            parsed_distribution, version, _, tags = parse_wheel_filename(filename)
            wheel_tags = frozenset(tags)
        except (InvalidVersion, ValueError):
            parsed_distribution, version = parse_sdist_filename(filename)
            wheel_tags = None
    except (InvalidVersion, ValueError):
        return None
    if canonicalize_name(str(parsed_distribution)) != canonicalize_name(distribution):
        return None
    if sha256 is None:
        fragment = urllib.parse.parse_qs(urllib.parse.urlsplit(source).fragment)
        sha256 = next(iter(fragment.get("sha256", ())), None)
    if sha256 is None and urllib.parse.urlsplit(source).scheme == "file":
        try:
            from urllib.request import url2pathname
            sha256 = hashlib.sha256(Path(url2pathname(urllib.parse.urlsplit(source).path)).read_bytes()).hexdigest()
        except OSError:
            pass
    return ReleasedArtifact(str(version), source, filename, yanked, requires_python, wheel_tags, sha256=sha256)


def _index_project_url(index: str, distribution: str) -> str:
    return urllib.parse.urljoin(index.rstrip("/") + "/", f"{urllib.parse.quote(canonicalize_name(distribution))}/")


def discover_releases(index: str, distribution: str) -> tuple[ReleasedArtifact, ...]:
    """Read configured PEP 691 JSON or PEP 503 HTML project listings."""
    url = _index_project_url(index, distribution)
    request = urllib.request.Request(url, headers={"Accept": "application/vnd.pypi.simple.v1+json, text/html;q=0.9"})
    with urllib.request.urlopen(request, timeout=30) as response:
        content_type, payload, page_url = response.headers.get_content_type(), response.read(), response.geturl()
    found: list[ReleasedArtifact] = []
    if content_type in {"application/vnd.pypi.simple.v1+json", "application/json"}:
        for item in json.loads(payload).get("files", ()):
            if not isinstance(item, dict) or not isinstance(item.get("filename"), str) or not isinstance(item.get("url"), str):
                continue
            hashes = item.get("hashes", {})
            digest = hashes.get("sha256") if isinstance(hashes, dict) else None
            artifact = _from_file(
                item["filename"], urllib.parse.urljoin(page_url, item["url"]),
                distribution=distribution, yanked=bool(item.get("yanked")),
                requires_python=item.get("requires-python"), sha256=digest,
            )
            if artifact:
                found.append(artifact)
    else:
        parser = _LinkParser()
        parser.feed(payload.decode("utf-8", errors="replace"))
        for href, yanked, requires_python in parser.links:
            filename = urllib.parse.unquote(urllib.parse.urlsplit(href).path.rsplit("/", 1)[-1])
            artifact = _from_file(
                filename, urllib.parse.urljoin(page_url, href), distribution=distribution,
                yanked=yanked, requires_python=requires_python,
            )
            if artifact:
                found.append(artifact)
    return tuple(found)


def discover_git_releases(source: SourceInput) -> tuple[ReleasedArtifact, ...]:
    """Discover stable PEP 440 tags and bind each to its immutable commit."""
    if source.kind != "git" or source.repository is None:
        return ()
    result = subprocess.run(
        ["git", "ls-remote", "--tags", source.repository], capture_output=True, text=True, check=False,
    )
    if result.returncode:
        raise RuntimeError(f"git tag discovery failed ({result.returncode}): {result.stderr.strip()}")
    refs: dict[str, str] = {}
    for line in result.stdout.splitlines():
        commit, sep, ref = line.partition("\t")
        if not sep or ref.endswith("^{}"):
            if sep:
                refs[ref[:-3]] = commit
            continue
        refs[ref] = commit
    artifacts = []
    for ref, commit in refs.items():
        tag = ref.removeprefix("refs/tags/")
        version_text = tag[1:] if tag.startswith("v") else tag
        try:
            version = Version(version_text)
        except InvalidVersion:
            continue
        artifacts.append(ReleasedArtifact(str(version), source.repository + "#" + ref, tag,
                                          excluded_reason="prerelease" if version.is_prerelease else None,
                                          revision=commit, subdirectory=source.subdirectory))
    return tuple(artifacts)


def _target_scopes(request: RunRequest, catalogue: CatalogueCapture) -> frozenset[Scope]:
    scopes: set[Scope] = set()
    for backend in request.backends:
        if hasattr(backend, "family"):
            scopes.add(Scope(backend.family, FamilyWide()))
            if backend.dialect is not None:
                scopes.add(Scope(backend.family, Dialect(backend.dialect)))
        elif type(backend) is CONST_BACKEND:
            scopes.add(Scope(backend, FamilyWide()))
    if not scopes:
        scopes.update(catalogue.scopes)
    return frozenset(scopes.intersection(catalogue.scopes))


def _selected_declarations(request: RunRequest, catalogue: CatalogueCapture) -> tuple[CapturedAssertion, ...]:
    result = catalogue.search(CatalogueQuery(
        information=InformationQuery(), policies=PolicyQuery(),
        scopes=_target_scopes(request, catalogue),
    ))
    key_subjects = {
        subject for subject in request.subjects
        if type(subject) in (CapabilityKey, QualifiedCapabilityKey, QualifiedInformationKey)
    }
    operations = set()
    for subject in request.subjects:
        operation = getattr(subject, "operation", None)
        if operation is not None:
            operations.add(operation)
        operations.update(getattr(subject, "operations", ()))
    records: list[QualifiedInformation | QualifiedPolicy] = [*(result.information or ()), *(result.policies or ())]
    captures = []
    for record in records:
        key_match = record.key in key_subjects or record.key.local in key_subjects
        if (key_subjects or operations) and not key_match and record.key.local.operation not in operations:
            continue
        if request.modules and not any(
            origin.module in request.modules or any(origin.module.startswith(module + ".") for module in request.modules)
            for origin in record.origins
        ):
            continue
        addresses = []
        for origin in record.origins:
            address = origin.captured
            if address is None:
                module = sys.modules.get(origin.module)
                filename = getattr(module, "__file__", None)
                if filename is None:
                    raise ValueError(f"declaration source is unavailable: {origin.module}:{origin.entry}")
                address = CapturedAddress(
                    origin.module.split(".")[0], origin.module.replace(".", "/") + ".py",
                    origin.entry, artifact=Path(filename).read_bytes(),
                )
            addresses.append(address)
        if not addresses:
            raise ValueError(f"declaration has no captured source: {record.key!r}")
        captures.append(CapturedAssertion(
            "capability", record.key, record, addresses[0], tuple(addresses[1:])
        ))
    return tuple(captures)


def _claim(declaration: CapturedAssertion) -> Applicability:
    return declaration.payload.assertion.applicability


def _observed(environment: Environment, coordinate: tuple[str, str]) -> str | None:
    return next((item.version for item in environment.coordinates if (item.kind, item.name) == coordinate), None)


def _eligible_for_target(
    item: ReleasedArtifact,
    *,
    metadata: dict[str, Any],
    requirements: tuple[str, ...],
    distribution: str,
    extras: tuple[str, ...],
) -> bool:
    if item.yanked or item.excluded_reason:
        return False
    if item.requires_python:
        from packaging.specifiers import SpecifierSet
        if not SpecifierSet(item.requires_python).contains(str(metadata["python_full_version"]), prereleases=True):
            return False
    if item.wheel_tags is not None:
        tags = {Tag(*value.split("-", 2)) for value in metadata["tags"]}
        if not tags.intersection(item.wheel_tags):
            return False
    markers = {**default_environment(), **{key: str(metadata[key]) for key in default_environment() if key in metadata}}
    for text in requirements:
        req = Requirement(text)
        if canonicalize_name(req.name) != distribution:
            continue
        if req.marker and not any(req.marker.evaluate({**markers, "extra": extra}) for extra in ("", *extras)):
            continue
        if req.specifier and not req.specifier.contains(item.version, prereleases=True):
            return False
    return True


def _pair_id(
    declaration: CapturedAssertion,
    coordinate: tuple[str, str],
    environment: Environment,
    left: ReleasedArtifact,
    right: ReleasedArtifact,
    binding: ComparisonBinding | None,
) -> str:
    binding_identity = None if binding is None else (
        binding.reference_lock, binding.reference_lock_sha256, binding.installation_manifest,
        binding.installation_manifest_sha256, binding.selected_artifacts, binding.target_python,
        binding.target_version, binding.target_tags, binding.source_revision, binding.build_identities,
    )
    sides = tuple(
        (
            item.version, item.observed_version, item.resolution_version, item.source,
            item.revision, item.subdirectory, item.sha256,
        )
        for item in (left, right)
    )
    return hashlib.sha256(encode_capture(
        (declaration, coordinate, environment, binding_identity, sides), authority=declaration.address,
    )).hexdigest()


def _observe_distribution_candidate(
    request: RunRequest,
    distribution: str,
    artifact: ReleasedArtifact,
    output: Path,
) -> Environment:
    """Resolve, install and query an exact candidate in a disposable target venv."""
    import os
    import tempfile
    from scripts.dependency_verification.locks import resolve
    from scripts.dependency_verification.sources import load_installation
    from scripts.dependency_verification.toolchain import sync_lock
    from scripts.dependency_verification.worker import observe_environment

    output.mkdir(parents=True, exist_ok=True)
    target = target_metadata(request.python, workspace=output)
    target_identity = (str(request.python.resolve()), tuple(sorted(
        (key, tuple(value) if key == "tags" else str(value)) for key, value in target.items()
    )))
    identity = encode_capture(
        (distribution, artifact.version, artifact.source, artifact.revision, artifact.subdirectory,
         artifact.sha256, target_identity),
        authority=request.control,
    )
    candidate_dir = output / "candidate-observations" / hashlib.sha256(identity).hexdigest()
    candidate_dir.mkdir(parents=True, exist_ok=True)
    capture_path = candidate_dir / "engine-environment.capture"
    if capture_path.is_file():
        decoded = decode_capture(capture_path.read_bytes())
        if decoded.authority != request.control or type(decoded.value) is not Environment:
            raise ValueError("cached engine candidate observation has an invalid native authority or payload")
        return decoded.value
    constraint = _side_constraints(candidate_dir / "constraint.txt", distribution, artifact, request.constraints)
    sources = dict(request.sources)
    source = sources.get(distribution)
    if artifact.revision is not None and source is not None and source.kind == "git":
        sources[distribution] = _checkout_git_release(source, artifact, candidate_dir / "source")
    candidate_request = replace(request, mode="candidate", upgrades=(), constraints=constraint, sources=sources)
    resolve(candidate_request, candidate_dir)
    frozen = load_installation(candidate_dir / "installation.json")
    with tempfile.TemporaryDirectory(prefix="engine-candidate-", dir=output) as temporary:
        root = Path(temporary)
        environment_root = root / "environment"
        subprocess.run(
            [str(request.python), "-m", "venv", "--without-pip", str(environment_root)],
            capture_output=True, text=True, check=True,
        )
        python = environment_root / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        sync_lock(frozen.effective_lock, python=python, workspace=root)
        environment = observe_environment(request, python=python, output=root / "observation")
    capture_path.write_bytes(encode_capture(environment, authority=request.control))
    return environment


def _comparison_binding(request: RunRequest, manifest: Path | None) -> ComparisonBinding | None:
    if manifest is None:
        return None
    from scripts.dependency_verification.sources import load_installation

    manifest = manifest.resolve(strict=True)
    frozen = load_installation(manifest)
    reference = request.reference_lock
    if reference is None or not reference.is_file():
        raise ValueError("comparison lock is unavailable")
    if hashlib.sha256(reference.read_bytes()).hexdigest() != frozen.original_lock_sha256:
        raise ValueError("prepared comparison installation is not bound to the supplied lock bytes")
    if frozen.target_python.resolve() != request.python.resolve():
        raise ValueError("comparison installation targets a different interpreter")
    if not any(
        item.repository == request.source.repository and item.revision == request.source.revision
        for item in frozen.source_provenance
    ):
        raise ValueError("comparison installation binds a different source revision")
    artifacts = [(frozen.root_wheel.name, frozen.root_wheel.version, frozen.root_wheel.sha256)]
    artifacts.extend((name, wheel.version, wheel.sha256) for name, wheel in frozen.selected_wheels.items())
    provenance = tuple(sorted(
        f"{item.distribution}:{item.repository or item.locator}:{item.revision or item.source_sha256}:{item.wheel_sha256}"
        for item in frozen.source_provenance
    ))
    build_ids = tuple(sorted(
        f"{item.distribution}:{item.backend}:{item.build_lock_sha256}:"
        + ",".join(sorted(wheel.sha256 for wheel in item.selected_artifacts))
        for item in frozen.build_provenance
    ))
    return ComparisonBinding(
        str(reference.resolve()), hashlib.sha256(reference.read_bytes()).hexdigest(),
        str(manifest), hashlib.sha256(manifest.read_bytes()).hexdigest(),
        tuple(sorted(artifacts)), str(frozen.target_python), frozen.target_version, frozen.target_tags,
        request.source.revision, tuple(sorted((*provenance, *build_ids))),
    )


def plan_boundaries(request: RunRequest, catalogue: CatalogueCapture, environment: Environment, output: Path,
                    *, requirements: tuple[str, ...] = (),
                    comparison_installation: Path | None = None) -> BoundaryPlan:
    """Capture complete native declarations and retain realizable release proposals."""
    if request.mode != "boundary" or request.reference_lock is None:
        raise ValueError("boundary planning requires boundary mode and a supplied comparison lock")
    if type(environment) is not Environment:
        raise TypeError("boundary planning requires an observed comparison Environment")
    comparison_binding = _comparison_binding(request, comparison_installation)
    if comparison_binding is None:
        raise ValueError("boundary planning requires the retained comparison installation manifest")
    output.mkdir(parents=True, exist_ok=True)
    declarations = _selected_declarations(request, catalogue)
    metadata = target_metadata(request.python, workspace=output)
    exclusions: list[dict[str, Any]] = []
    failures: list[dict[str, str]] = []
    dispositions: list[dict[str, Any]] = []
    proposals: list[BoundaryProposal] = []
    records: list[dict[str, Any]] = []
    release_cache: dict[tuple[str, str], tuple[ReleasedArtifact, ...]] = {}

    engine_observations: dict[str, Environment] = {}
    def releases_for(kind: str, name: str) -> tuple[ReleasedArtifact, ...]:
        cache_key = kind, name
        if cache_key in release_cache:
            return release_cache[cache_key]
        source = request.sources.get(name)
        discovered: list[ReleasedArtifact] = []
        if source is not None and source.kind == "git":
            try:
                discovered.extend(discover_git_releases(source))
            except (OSError, urllib.error.URLError, ValueError, RuntimeError, json.JSONDecodeError) as error:
                failures.append({"coordinate": f"{kind}:{name}", "source": source.repository or "",
                                 "error": f"{type(error).__name__}: {error}"})
        else:
            for index in request.indexes:
                try:
                    discovered.extend(discover_releases(index, name))
                except (OSError, urllib.error.URLError, ValueError, RuntimeError, json.JSONDecodeError) as error:
                    failures.append({"coordinate": f"{kind}:{name}", "source": index,
                                     "error": f"{type(error).__name__}: {error}"})
            if source is not None and source.kind in {"wheel", "archive"} and source.path.is_file():
                artifact = _from_file(
                    source.path.name, source.path.resolve().as_uri(), distribution=name,
                )
                if artifact is not None:
                    discovered.append(artifact)
        for link in request.find_links:
            try:
                paths = sorted(link.iterdir()) if link.is_dir() else (link,) if link.is_file() else ()
                for path in paths:
                    if path.is_file() and (artifact := _from_file(
                        path.name, path.resolve().as_uri(), distribution=name,
                    )) is not None:
                        discovered.append(artifact)
            except (OSError, ValueError) as error:
                failures.append({"coordinate": f"{kind}:{name}", "source": str(link),
                                 "error": f"{type(error).__name__}: {error}"})
        if not discovered and not request.indexes and not request.find_links and source is None:
            failures.append({"coordinate": f"{kind}:{name}", "source": "none",
                             "error": "no configured release index or authorized source"})
        release_cache[cache_key] = tuple(discovered)
        return release_cache[cache_key]

    for declaration in declarations:
        claim = _claim(declaration)
        if claim.regions is None:
            dispositions.append({"declaration": declaration, "status": "unbounded", "regions": None})
            continue
        missing = [(kind, name) for kind, name, needs_version in claim.requirements
                   if needs_version and _observed(environment, (kind, name)) is None]
        if missing:
            dispositions.append({"declaration": declaration, "status": "missing_comparison_coordinates", "coordinates": tuple(sorted(missing))})
            continue
        requirements_coordinates = sorted({(kind, name) for kind, name, _ in claim.requirements})
        supported = False
        for kind, name in requirements_coordinates:
            distribution = name
            if kind == "engine":
                if name != "duckdb":
                    dispositions.append({"declaration": declaration, "coordinate": (kind, name), "status": "unsupported_variation"})
                    continue
                distribution = "duckdb"
            elif kind != "package":
                dispositions.append({"declaration": declaration, "coordinate": (kind, name), "status": "unsupported_variation"})
                continue
            source = request.sources.get(distribution)
            if source is not None and source.kind not in {"git", "wheel", "archive"}:
                dispositions.append({"declaration": declaration, "coordinate": (kind, name), "status": "unsupported_variation"})
                continue
            supported = True
            all_releases = releases_for(kind, distribution)
            accepted: list[ReleasedArtifact] = []
            for artifact in all_releases:
                reason = "yanked" if artifact.yanked else "prerelease" if Version(artifact.version).is_prerelease else None
                if reason is None and not _eligible_for_target(
                    artifact, metadata=metadata, requirements=requirements,
                    distribution=distribution, extras=request.extras,
                ):
                    reason = "not_eligible_for_target_or_authored_requirement"
                item = replace(artifact, excluded_reason=reason)
                if reason is None and kind == "engine":
                    try:
                        candidate_key = hashlib.sha256(encode_capture(
                            (distribution, item.version, item.source, item.revision, item.sha256,
                             str(request.python), tuple(metadata["tags"])), authority=request.control,
                        )).hexdigest()
                        candidate_env = engine_observations.get(candidate_key)
                        if candidate_env is None:
                            candidate_env = _observe_distribution_candidate(
                                request, distribution, item, output / "engine-observations"
                            )
                            engine_observations[candidate_key] = candidate_env
                        engine_version = _observed(candidate_env, ("engine", name))
                        if engine_version is None:
                            reason = "candidate_observation_missing_engine_version"
                        else:
                            item = replace(item, observed_version=engine_version, resolution_version=item.version)
                    except Exception as error:
                        reason = "candidate_observation_failed"
                        failures.append({"coordinate": f"{kind}:{name}", "version": item.version,
                                         "source": item.source, "error": f"{type(error).__name__}: {error}"})
                record = {
                    "coordinate": (kind, name), "version": item.version, "observed_version": item.observed_version,
                    "source": item.source, "filename": item.filename, "revision": item.revision,
                    "sha256": item.sha256, "yanked": item.yanked, "eligible": reason is None, "exclusion": reason,
                    "target": tuple((key, tuple(value) if key == "tags" else str(value)) for key, value in sorted(metadata.items())),
                    "authored_requirements": requirements, "extras": request.extras,
                }
                records.append(record)
                if reason:
                    exclusions.append({**record, "reason": reason})
                else:
                    accepted.append(item)
            for left, right in propose_release_pairs(claim, (kind, name), tuple(accepted), environment):
                proposals.append(BoundaryProposal(
                    _pair_id(declaration, (kind, name), environment, left, right, comparison_binding),
                    declaration, (kind, name), left, right, environment,
                ))
        if not supported:
            dispositions.append({"declaration": declaration, "status": "no_supported_varying_coordinate"})
        elif not any(proposal.declaration == declaration for proposal in proposals):
            dispositions.append({"declaration": declaration, "status": "no_realizable_adjacent_pair"})
    return BoundaryPlan(declarations, tuple(dispositions), tuple(records), tuple(exclusions),
                        tuple(proposals), tuple(failures), environment, comparison_binding)


def _side_constraints(path: Path, distribution: str, artifact: ReleasedArtifact, inherited: Path | None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    inherited_text = inherited.read_text(encoding="utf-8") if inherited is not None else ""
    version = artifact.resolution_version or artifact.version
    requirement = f"{distribution}=={version}"
    path.write_text(inherited_text.rstrip() + ("\n" if inherited_text.strip() else "") + requirement + "\n", encoding="utf-8")
    return path


def _checkout_git_release(source: SourceInput, artifact: ReleasedArtifact, destination: Path) -> SourceInput:
    destination.parent.mkdir(parents=True, exist_ok=True)
    result = subprocess.run(
        ["git", "clone", "--no-checkout", "--filter=blob:none", source.repository or "", str(destination)],
        capture_output=True, text=True, check=False,
    )
    if result.returncode:
        raise RuntimeError(f"git release checkout failed ({result.returncode}): {result.stderr.strip()}")
    result = subprocess.run(
        ["git", "-C", str(destination), "checkout", "--detach", artifact.revision or ""],
        capture_output=True, text=True, check=False,
    )
    if result.returncode:
        raise RuntimeError(f"git release checkout failed ({result.returncode}): {result.stderr.strip()}")
    return replace(source, path=destination, revision=artifact.revision, subdirectory=artifact.subdirectory)


def resolve_boundary_sides(plan: BoundaryPlan, request: RunRequest, output: Path) -> tuple[BoundarySide, ...]:
    """Resolve each proposed side separately using ordinary atomic lock resolution."""
    from scripts.dependency_verification.locks import resolve

    output.mkdir(parents=True, exist_ok=True)
    results: list[BoundarySide] = []
    for proposal in plan.proposals:
        distribution = "duckdb" if proposal.coordinate[0] == "engine" else proposal.coordinate[1]
        for side, artifact in (("left", proposal.left), ("right", proposal.right)):
            side_dir = output / proposal.pair_id / side
            side_dir.mkdir(parents=True, exist_ok=True)
            side_request: RunRequest | None = None
            try:
                constraints = _side_constraints(
                    side_dir / "boundary-constraint.txt", distribution, artifact, request.constraints
                )
                sources = dict(request.sources)
                source = sources.get(distribution)
                if artifact.revision is not None and source is not None and source.kind == "git":
                    sources[distribution] = _checkout_git_release(source, artifact, side_dir / "source")
                side_request = replace(
                    request, mode="candidate", upgrades=(), constraints=constraints,
                    reference_lock=request.reference_lock, sources=sources,
                )
                receipt = resolve(side_request, side_dir)
                results.append(BoundarySide(
                    proposal.pair_id, side, artifact, receipt.runtime_lock,
                    side_dir / "installation.json", None, side_request,
                ))
            except Exception as error:
                results.append(BoundarySide(
                    proposal.pair_id, side, artifact, None, None,
                    f"{type(error).__name__}: {error}", side_request,
                ))
    return tuple(results)


def prepare_comparison_environment(request: RunRequest, output: Path) -> tuple[Environment, Path]:
    """Prepare the supplied lock as an ordinary reference input and observe only installed state."""
    import subprocess
    import tempfile
    from scripts.dependency_verification.locks import resolve
    from scripts.dependency_verification.sources import load_installation
    from scripts.dependency_verification.toolchain import sync_lock
    from scripts.dependency_verification.worker import observe_environment

    if request.mode != "boundary" or request.reference_lock is None or not request.reference_lock.is_file():
        raise ValueError("boundary comparison requires a supplied existing reference lock")
    comparison_request = replace(request, mode="reference")
    resolved = resolve(comparison_request, output / "comparison-input")
    manifest = output / "comparison-input" / "installation.json"
    frozen = load_installation(manifest)
    with tempfile.TemporaryDirectory(prefix="boundary-env-", dir=output) as temporary:
        env_path = Path(temporary) / "environment"
        subprocess.run([str(request.python), "-m", "venv", "--without-pip", str(env_path)],
                       check=True, capture_output=True, text=True)
        python = env_path / ("Scripts/python.exe" if __import__("os").name == "nt" else "bin/python")
        sync_lock(frozen.effective_lock, python=python, workspace=Path(temporary))
        environment = observe_environment(request, python=python, output=Path(temporary) / "observation")
    return environment, Path(manifest)


def assess_pair(
    left: RunReceipt,
    right: RunReceipt,
    *,
    declarations: tuple[CapturedAssertion, ...] | None = None,
) -> dict[str, Any]:
    """Reassess full applicability from actual observed pair environments."""
    if (
        left.request.source != right.request.source
        or left.request.oracle != right.request.oracle
        or left.request.control != right.request.control
    ):
        raise ValueError("boundary pair runs must share captured source, oracle and control context")
    selected = set(declarations) if declarations is not None else {
        assessment.declaration
        for receipt in (left, right)
        for assessment in receipt.observations.assessments
    }
    assessments = []
    for declaration in sorted(selected, key=lambda item: (item.family, repr(item.key))):
        claim = _claim(declaration)
        missing = []
        if not left.observations.for_declaration(declaration):
            missing.append(("left", "required_observation", "declaration"))
        if not right.observations.for_declaration(declaration):
            missing.append(("right", "required_observation", "declaration"))
        for kind, name, needs_version in claim.requirements:
            if needs_version and (left.environment is None or _observed(left.environment, (kind, name)) is None):
                missing.append(("left", kind, name))
            if needs_version and (right.environment is None or _observed(right.environment, (kind, name)) is None):
                missing.append(("right", kind, name))
        if not left.complete or not right.complete or left.environment is None or right.environment is None or missing:
            transition = "incomplete"
        else:
            before = claim.prepare().match(prepare_environment(left.environment, claim.requirements))
            after = claim.prepare().match(prepare_environment(right.environment, claim.requirements))
            transition = (
                "witnessed"
                if {before, after} == {ApplicabilityResult.APPLICABLE, ApplicabilityResult.NOT_APPLICABLE}
                else "not_witnessed"
            )
        assessments.append({"declaration": declaration, "transition": transition, "missing_coordinates": tuple(missing)})
    return {
        "left_run_id": left.run_id,
        "right_run_id": right.run_id,
        "completeness": (
            "complete"
            if left.complete and right.complete and left.environment is not None and right.environment is not None
            and bool(assessments) and all(item["transition"] != "incomplete" for item in assessments)
            else "incomplete"
        ),
        "transition_assessments": tuple(assessments),
        "test_outcomes": {"left": left.exit_status, "right": right.exit_status},
    }
def failed_comparison_plan(
    request: RunRequest,
    catalogue: CatalogueCapture,
    error: BaseException,
) -> BoundaryPlan:
    """Retain affected declarations when supplied-lock preparation or observation fails."""
    declarations = _selected_declarations(request, catalogue)
    reason = f"{type(error).__name__}: {error}"
    dispositions = tuple(
        {"declaration": declaration, "status": "comparison_preparation_failed", "reason": reason}
        for declaration in declarations
    )
    return BoundaryPlan(declarations, dispositions, (), (), (), (), None, None, reason)
