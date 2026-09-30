"""Released applicability boundaries and reproducible transition witnesses."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Callable

from packaging.version import InvalidVersion, Version

from mountainash.core.capabilities.applicability import (
    Applicability,
    ApplicabilityResult,
    CoordinateConstraint,
    Region,
    prepare_environment,
)
from mountainash.core.capabilities.bootstrap import load_all_capability_declarations
from mountainash.core.capabilities.capture import Environment, EnvironmentCoordinate
from mountainash.core.capabilities.catalogue import CatalogueQuery, InformationQuery, PolicyQuery
from mountainash.core.capabilities.identity import Dialect, FamilyWide
from mountainash.core.capabilities.registry import CapabilityRegistry


# These labels mirror tests/fixtures/backend_registry.py. Validate the concrete
# labels against that single test registry before emitting runnable pairs.
REGISTRY_SCOPE_MAP: dict[str, tuple[str, ...]] = {
    "polars": ("polars",),
    "polars-family": ("polars", "polars-lazy"),
    "narwhals-polars": ("narwhals-polars",),
    "narwhals-pandas": ("narwhals-pandas",),
    "narwhals-lazy": ("narwhals-lazy",),
    "narwhals-family": ("narwhals-polars", "narwhals-pandas", "narwhals-lazy"),
    "ibis-duckdb": ("ibis-duckdb",),
    "ibis-polars": ("ibis-polars",),
    "ibis-sqlite": ("ibis-sqlite",),
    "ibis-family": ("ibis-duckdb", "ibis-polars", "ibis-sqlite"),
    "pandas": ("pandas",),
}


@dataclass(frozen=True)
class EngineProvider:
    distribution: str
    observer: Callable[[], str]


def _duckdb_engine_version() -> str:
    import duckdb

    row = duckdb.sql("SELECT version()").fetchone()
    if not row or not isinstance(row[0], str):
        raise RuntimeError("DuckDB engine version query returned no text")
    return row[0]


ENGINE_PROVIDERS = {"duckdb": EngineProvider("duckdb", _duckdb_engine_version)}
_SIBLING_REPOSITORIES = {
    "mountainash-files": "https://github.com/mountainash-io/mountainash-files.git",
    "mountainash-transport": "https://github.com/mountainash-io/mountainash-transport.git",
    "mountainash-settings": "https://github.com/mountainash-io/mountainash-settings.git",
    "mountainash-auth-client": "https://github.com/mountainash-io/mountainash-auth-client.git",
}


def _canonical_bytes(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def _enum_value(value: Enum) -> dict[str, str]:
    return {"module": type(value).__module__, "qualname": type(value).__qualname__,
            "name": value.name, "value": str(value.value)}


def _value(value: object) -> object:
    """Encode selector operands by their declared immutable fields, never repr."""
    if value is None or type(value) in (str, int, float, bool):
        return value
    if isinstance(value, Enum):
        return _enum_value(value)
    if isinstance(value, tuple):
        return [_value(item) for item in value]
    if isinstance(value, frozenset):
        return sorted((_value(item) for item in value), key=_canonical_bytes)
    if hasattr(value, "clauses"):
        return {"type": type(value).__qualname__, "clauses": [
            {"path": clause.path, "op": _value(clause.op), "operand": _value(clause.operand)}
            for clause in value.clauses
        ]}
    if hasattr(value, "value") and type(getattr(value, "value")) in (str, int, float, bool):
        return {"type": type(value).__qualname__, "value": value.value}
    raise TypeError(f"unsupported immutable selector value: {type(value).__module__}.{type(value).__qualname__}")


def _scope(scope) -> dict:
    if isinstance(scope.applicability, FamilyWide):
        applicability = {"kind": "family", "name": None}
    elif isinstance(scope.applicability, Dialect):
        applicability = {"kind": "dialect", "name": scope.applicability.name}
    else:
        raise TypeError(f"unsupported capability scope: {type(scope.applicability).__name__}")
    return {"backend": scope.backend.value, "applicability": applicability}


def _local(key) -> dict:
    operation = key.operation
    selector = key.selector
    return {
        "operation": {"module": type(operation).__module__,
                      "qualname": type(operation).__qualname__,
                      "name": operation.name, "value": _value(operation.value)},
        "subject": key.subject,
        "selector": {"kind": selector.kind, "value": _value(selector.value)},
        "variant": key.variant,
    }


def _applicability(claim: Applicability) -> dict | None:
    if claim.regions is None:
        return None
    regions = []
    for region in claim.regions:
        constraints = []
        for constraint in sorted(region.constraints, key=lambda c: (c.kind, c.name, c.specifier or "", c.opaque_equal or "")):
            row = {"kind": constraint.kind, "name": constraint.name}
            if constraint.specifier is not None:
                row["specifier"] = constraint.specifier
            else:
                row["opaque_equal"] = constraint.opaque_equal
            constraints.append(row)
        region_id = hashlib.sha256(_canonical_bytes(constraints)).hexdigest()
        regions.append({"id": region_id, "constraints": constraints})
    regions.sort(key=lambda row: row["id"])
    return {"regions": regions}


def _revision() -> str:
    requested = os.environ.get("MA_VERIFICATION_SOURCE_REVISION")
    if requested:
        if re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", requested) is None:
            raise ValueError("MA_VERIFICATION_SOURCE_REVISION must be a full immutable commit SHA")
        return requested
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=Path(__file__).resolve().parents[2],
            check=True, capture_output=True, text=True,
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        raise RuntimeError("cannot determine immutable source revision") from exc
    revision = result.stdout.strip()
    if re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", revision) is None:
        raise RuntimeError("git returned an invalid source revision")
    return revision


def _record(namespace: str, key, assertion, source_revision: str) -> dict:
    scope = _scope(key.scope)
    local = _local(key.local)
    result = {
        "namespace": namespace,
        "scope": scope,
        "local": local,
        "applicability": _applicability(assertion.applicability),
        "source_revision": source_revision,
    }
    if namespace == "information":
        result["layer"] = assertion.layer.value
    identity = {k: result[k] for k in ("namespace", "scope", "local")}
    if namespace == "information":
        identity["layer"] = result["layer"]
    result["identity"] = identity
    result["identity_id"] = hashlib.sha256(_canonical_bytes(identity)).hexdigest()
    return result


def inventory() -> list[dict]:
    """Load and serialize both published catalogue namespaces at this revision."""
    load_all_capability_declarations()
    result = CapabilityRegistry.capture().search(CatalogueQuery(
        information=InformationQuery(), policies=PolicyQuery(),
    ))
    revision = _revision()
    records = [_record("information", item.key, item.assertion, revision)
               for item in (result.information or ())]
    records.extend(_record("policy", item.key, item.assertion, revision)
                   for item in (result.policies or ()))
    records.sort(key=lambda item: item["identity_id"])
    return records


def _release_scan(payload: dict) -> tuple[list[str], list[dict]]:
    """Split raw PyPI releases into stable eligible labels and explicit exclusions."""
    releases = payload.get("releases")
    if not isinstance(releases, dict):
        raise ValueError("PyPI JSON payload has no releases mapping")
    eligible: dict[Version, str] = {}
    excluded = []
    for label, files in releases.items():
        reason = None
        if not isinstance(label, str):
            continue
        try:
            version = Version(label)
        except InvalidVersion:
            reason = "invalid_version"
        else:
            if version.is_prerelease:
                reason = "prerelease"
            elif version.is_devrelease:
                reason = "development_release"
            elif not isinstance(files, list) or not files:
                reason = "no_files"
            elif not any(isinstance(file, dict) and not file.get("yanked", False) for file in files):
                reason = "all_files_yanked"
        if reason is not None:
            excluded.append({"release": label, "reason": reason})
            continue
        prior = eligible.get(version)
        if prior is None:
            eligible[version] = label
        elif label < prior:
            excluded.append({"release": prior, "reason": "duplicate_version"})
            eligible[version] = label
        else:
            excluded.append({"release": label, "reason": "duplicate_version"})
    excluded.sort(key=lambda item: (item["release"], item["reason"]))
    return [eligible[version] for version in sorted(eligible)], excluded


def eligible_releases(package: str, payload: dict) -> list[str]:
    """Return stable, file-backed PyPI releases without altering release labels."""
    return _release_scan(payload)[0]


def _pypi_inventory(package: str) -> dict:
    name = urllib.parse.quote(package, safe="")
    request = urllib.request.Request(f"https://pypi.org/pypi/{name}/json", headers={"Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=20) as response:
        releases, excluded = _release_scan(json.load(response))
    return {"status": "ok", "releases": releases, "excluded": excluded}




def _tag_inventory(repository: str) -> tuple[list[dict], list[dict]]:
    result = subprocess.run(
        ["git", "ls-remote", "--tags", repository],
        check=True,
        capture_output=True,
        text=True,
        timeout=20,
    )
    refs: dict[str, str] = {}
    for line in result.stdout.splitlines():
        sha, _, ref = line.partition("\t")
        if not sha or not ref.startswith("refs/tags/"):
            continue
        name = ref.removeprefix("refs/tags/")
        if name.endswith("^{}"):
            refs[name[:-3]] = sha
        else:
            refs.setdefault(name, sha)
    stable = {}
    excluded = []
    for tag, commit in refs.items():
        try:
            version = Version(tag.removeprefix("v"))
        except InvalidVersion:
            excluded.append({"release": tag, "reason": "invalid_version"})
            continue
        if version.is_prerelease:
            excluded.append({"release": tag, "reason": "prerelease"})
            continue
        if version.is_devrelease:
            excluded.append({"release": tag, "reason": "development_release"})
            continue
        prior = stable.get(version)
        candidate = {"version": tag, "tag": tag, "commit": commit}
        if prior is None:
            stable[version] = candidate
        elif tag < prior["tag"]:
            excluded.append({"release": prior["tag"], "reason": "duplicate_version"})
            stable[version] = candidate
        else:
            excluded.append({"release": tag, "reason": "duplicate_version"})
    releases = [stable[version] for version in sorted(stable)]
    excluded.sort(key=lambda item: (item["release"], item["reason"]))
    return releases, excluded


def discover_releases(records: list[dict]) -> dict:
    """Discover each PyPI distribution once and retain exclusions/failures per coordinate."""
    coordinates = sorted({(constraint["kind"], constraint["name"])
                          for record in records
                          for region in (record.get("applicability") or {}).get("regions", [])
                          for constraint in region["constraints"] if "specifier" in constraint})
    discovered = {}
    pypi_cache = {}

    def pypi(package: str) -> dict:
        if package not in pypi_cache:
            pypi_cache[package] = _pypi_inventory(package)
        return pypi_cache[package]

    for kind, name in coordinates:
        key = _coordinate_key(kind, name)
        try:
            if kind == "package" and name in _SIBLING_REPOSITORIES:
                rows, excluded = _tag_inventory(_SIBLING_REPOSITORIES[name])
                discovered[key] = {"status": "ok", "releases": rows, "excluded": excluded}
            elif kind == "package":
                discovered[key] = pypi(name)
            elif kind == "engine" and name == "duckdb":
                provider = ENGINE_PROVIDERS[name]
                distribution = pypi(provider.distribution)
                discovered[key] = {
                    "status": "provider_acquisition_required",
                    "reason": "engine_versions_require_observation_after_distribution_acquisition",
                    "distribution": provider.distribution,
                    "engine": name,
                    "distribution_candidates": distribution["releases"],
                    "releases": [],
                    "excluded": distribution["excluded"],
                }
            else:
                discovered[key] = {"status": "unsupported", "releases": [],
                                   "excluded": [], "reason": _unsupported_reason(kind, name)}
        except (OSError, urllib.error.URLError, subprocess.SubprocessError, ValueError) as exc:
            discovered[key] = {"status": "inconclusive", "releases": [], "excluded": [],
                               "reason": f"release_discovery_failed:{type(exc).__name__}"}
    return {"coordinates": discovered}

def _coordinate_key(kind: str, name: str) -> str:
    return f"{kind}:{name}"


def _release_rows(releases: dict, kind: str, name: str) -> tuple[list[str], str, str | None]:
    values = releases.get("coordinates", releases)
    entry = values.get(_coordinate_key(kind, name), values.get(name, []))
    if isinstance(entry, dict):
        rows = entry.get("releases", [])
        status, reason = entry.get("status", "ok"), entry.get("reason")
    else:
        rows, status, reason = entry, "ok", None
    versions = []
    for value in rows if isinstance(rows, list) else []:
        if kind == "engine":
            label = value.get("engine_version") if isinstance(value, dict) else None
        else:
            label = value.get("version") if isinstance(value, dict) else value
        if isinstance(label, str):
            try:
                version = Version(label.removeprefix("v"))
            except InvalidVersion:
                continue
            if version.is_prerelease or version.is_devrelease:
                continue
            versions.append((version, label))
    unique = {}
    for version, label in sorted(versions, key=lambda item: (item[0], item[1])):
        unique.setdefault(version, label)
    return [unique[v] for v in sorted(unique)], status, reason


def _claim(payload: dict | None) -> Applicability:
    if payload is None:
        return Applicability()
    regions = []
    for region in payload["regions"]:
        constraints = []
        for row in region["constraints"]:
            args = {key: row[key] for key in ("kind", "name")}
            if "specifier" in row:
                args["specifier"] = row["specifier"]
            else:
                args["opaque_equal"] = row["opaque_equal"]
            constraints.append(CoordinateConstraint(**args))
        regions.append(Region(tuple(constraints)))
    return Applicability(tuple(regions))
def deserialize_applicability(payload: dict | None) -> Applicability:
    """Reconstruct an authored claim through the public applicability model."""
    return _claim(payload)


def environment_from_dict(payload: dict) -> Environment:
    """Reconstruct an immutable captured environment."""
    return _environment_from_dict(payload)


def _environment_from_dict(payload: dict) -> Environment:
    return Environment(tuple(EnvironmentCoordinate(**row) for row in payload.get("coordinates", [])))

def _environment_payload(environment: Environment) -> dict:
    return {"coordinates": [
        {"kind": item.kind, "name": item.name, "version": item.version,
         "original_label": item.original_label}
        for item in environment.coordinates
    ]}


def prepare_serialized_environment(payload: dict):
    """Prepare an externally captured environment through the public matcher API."""
    return prepare_environment(_environment_from_dict(payload), frozenset())


def _match(claim: Applicability, environment: Environment) -> ApplicabilityResult:
    prepared = prepare_environment(environment, claim.requirements)
    return claim.prepare().match(prepared)


def adjacent_transitions(
    claim: Applicability,
    environment: Environment,
    coordinate: tuple[str, str],
    releases: list[str],
) -> list[tuple[str, str]]:
    """Evaluate every release in the fixed context; only adjacent definite flips qualify."""
    if type(claim) is not Applicability or type(environment) is not Environment:
        raise TypeError("boundary matching requires public Applicability and Environment values")
    kind, name = coordinate
    base = {(item.kind, item.name): item for item in environment.coordinates}
    versions = []
    for label in releases:
        try:
            version = Version(label)
        except (InvalidVersion, TypeError):
            # An unresolved raw tag cannot safely be ordered relative to its neighbors.
            return []
        versions.append((label, version))
    versions.sort(key=lambda item: (item[1], item[0]))
    results = []
    for label, version in versions:
        if version is None:
            results.append((label, ApplicabilityResult.INDETERMINATE))
            continue
        candidate = dict(base)
        candidate[kind, name] = EnvironmentCoordinate(kind, name, label)
        observed = Environment(tuple(candidate.values()))
        results.append((label, _match(claim, observed)))
    return [
        (left_label, right_label)
        for (left_label, left_result), (right_label, right_result) in zip(results, results[1:])
        if left_result is not ApplicabilityResult.INDETERMINATE
        and right_result is not ApplicabilityResult.INDETERMINATE
        and left_result is not right_result
    ]


def _scope_mapping(scope: dict) -> tuple[str, ...] | None:
    applicability = scope["applicability"]
    key = applicability["name"] if applicability["kind"] == "dialect" else f"{scope['backend']}-family"
    return REGISTRY_SCOPE_MAP.get(key)


def backends_for_scope(scope: str | dict) -> tuple[str, ...] | None:
    if isinstance(scope, str):
        return REGISTRY_SCOPE_MAP.get(scope)
    return _scope_mapping(scope)


def _validate_registry_mapping() -> None:
    from tests.fixtures.backend_registry import REGISTRY

    family_specs = {
        "polars-family": {"polars-eager", "polars-lazy"},
        "narwhals-family": {"narwhals"},
        "ibis-family": {"ibis"},
    }
    for key, families in family_specs.items():
        expected = {name for name, spec in REGISTRY.items() if spec.family in families}
        if set(REGISTRY_SCOPE_MAP[key]) != expected:
            raise RuntimeError(f"scope mapping {key!r} disagrees with the test backend registry")
    for label, expected_family in (
        ("polars", "polars-eager"),
        ("narwhals-polars", "narwhals"),
        ("narwhals-pandas", "narwhals"),
        ("narwhals-lazy", "narwhals"),
        ("ibis-duckdb", "ibis"),
        ("ibis-polars", "ibis"),
        ("ibis-sqlite", "ibis"),
    ):
        if REGISTRY_SCOPE_MAP[label] != (label,) or REGISTRY[label].family != expected_family:
            raise RuntimeError(f"scope mapping {label!r} disagrees with the test backend registry")
    if REGISTRY_SCOPE_MAP["pandas"] != ("pandas",) or REGISTRY["pandas"].family != "pandas":
        raise RuntimeError("pandas scope mapping disagrees with the test backend registry")


def _regions_for_record(record: dict) -> list[dict]:
    return (record.get("applicability") or {}).get("regions", [])




def _unsupported_reason(kind: str, name: str) -> str:
    if kind == "interpreter":
        return "interpreter_boundary_fixed_at_3.12"
    if kind == "engine" and name == "sqlite":
        return "externally_supplied_engine_has_no_release_provider"
    if kind in {"adapter", "platform"} or kind == "engine":
        return "unsupported_coordinate_variation"
    return "unsupported_coordinate_variation"


def plan_boundaries(
    records: list[dict],
    environment: Environment | None,
    releases: dict,
    source_revision: str,
    unavailable_reason: str | None = None,
) -> dict:
    """Account for every declaration/coordinate and propose only definite flips."""
    if re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", source_revision) is None:
        raise ValueError("source_revision must be a full immutable commit SHA")
    _validate_registry_mapping()
    declarations = sorted((dict(record) for record in records), key=lambda item: item["identity_id"])
    pairs = []
    revisions = {record.get("source_revision") for record in declarations}
    if revisions and revisions != {source_revision}:
        raise ValueError("boundary declarations and plan must share one source revision")
    dispositions = []
    considered = []
    for record in declarations:
        applicability = record.get("applicability")
        if applicability is None:
            dispositions.append({"identity_id": record["identity_id"], "reason": "unbounded_applicability"})
            continue
        constraints = sorted({(c["kind"], c["name"]) for region in _regions_for_record(record)
                              for c in region["constraints"]})
        for coordinate in constraints:
            kind, name = coordinate
            row = {"identity_id": record["identity_id"], "coordinate": {"kind": kind, "name": name}}
            coordinate_rows = [constraint for region in _regions_for_record(record)
                               for constraint in region["constraints"]
                               if (constraint["kind"], constraint["name"]) == coordinate]
            if not any("specifier" in constraint for constraint in coordinate_rows):
                row["candidate_releases"] = []
                considered.append(row)
                dispositions.append({**row, "reason": "opaque_coordinate_has_no_ordered_release_pair"})
                continue
            labels, discovery_status, discovery_reason = _release_rows(releases, kind, name)
            row["candidate_releases"] = labels
            considered.append(row)
            mapping = _scope_mapping(record["scope"])
            if mapping is None:
                dispositions.append({**row, "reason": "unsupported_scope_mapping"})
                continue
            release_entry = releases.get("coordinates", releases).get(_coordinate_key(kind, name), {})
            release_values = release_entry.get("releases", []) if isinstance(release_entry, dict) else []
            engine_rows = [
                item for item in release_values
                if isinstance(item, dict) and item.get("engine_version") and item.get("distribution_version")
            ] if kind == "engine" else []
            has_engine_observations = (
                bool(engine_rows)
                and {item["engine_version"] for item in engine_rows} == set(labels)
                and len(engine_rows) == len(release_values)
                and isinstance(release_entry, dict)
                and release_entry.get("acquisition_complete") is True
                and not release_entry.get("not_acquired")
                and not release_entry.get("acquisition_failures")
            )
            if discovery_status == "provider_acquisition_required" and not has_engine_observations:
                dispositions.append({**row, "reason": "engine_provider_acquisition_incomplete",
                                     "detail": {
                                         "not_acquired": release_entry.get("not_acquired", []),
                                         "acquisition_failures": release_entry.get("acquisition_failures", []),
                                     }})
                continue
            if discovery_status == "inconclusive":
                dispositions.append({**row, "reason": "release_discovery_inconclusive",
                                     "detail": discovery_reason})
                continue
            if discovery_status == "unsupported" or kind not in {"package", "engine"}:
                dispositions.append({**row, "reason": discovery_reason or _unsupported_reason(kind, name)})
                continue
            if not labels:
                dispositions.append({**row, "reason": "no_eligible_releases"})
                continue
            if environment is None:
                dispositions.append({**row, "reason": "reference_environment_unavailable",
                                     "detail": unavailable_reason})
                continue
            claim = _claim(applicability)
            if kind == "engine" and not has_engine_observations:
                dispositions.append({**row, "reason": "engine_provider_mapping_missing"})
                continue
            transitions = adjacent_transitions(claim, environment, coordinate, labels)
            if not transitions:
                dispositions.append({**row, "reason": "no_definite_adjacent_transition"})
                continue
            for left, right in transitions:
                pair_id_data = {"identity_id": record["identity_id"], "source_revision": source_revision,
                                "coordinate": {"kind": kind, "name": name}, "releases": [left, right]}
                pair_id = hashlib.sha256(_canonical_bytes(pair_id_data)).hexdigest()
                pair = {
                    "pair_id": pair_id,
                    "declaration": record["identity"],
                    "identity_id": record["identity_id"],
                    "source_revision": source_revision,
                    "applicability": applicability,
                    "coordinate": {"kind": kind, "name": name},
                    "releases": [left, right],
                    "inside_release": None,
                    "outside_release": None,
                    "backends": list(mapping),
                    "reference_environment": _environment_payload(environment),
                    "status": "proposed",
                    "solver_diff": [],
                }
                env_for_left = _with_coordinate(environment, coordinate, left)
                left_result = _match(claim, env_for_left)
                if left_result is ApplicabilityResult.APPLICABLE:
                    pair["inside_release"], pair["outside_release"] = left, right
                else:
                    pair["inside_release"], pair["outside_release"] = right, left
                inside_env = _with_coordinate(environment, coordinate, pair["inside_release"])
                outside_env = _with_coordinate(environment, coordinate, pair["outside_release"])
                pair["contributing_region_ids"] = [
                    region["id"] for region in _regions_for_record(record)
                    if _match(_claim({"regions": [region]}), inside_env) is ApplicabilityResult.APPLICABLE
                    and _match(_claim({"regions": [region]}), outside_env) is ApplicabilityResult.NOT_APPLICABLE
                ]
                if kind == "engine":
                    provider = ENGINE_PROVIDERS.get(name)
                    if provider is None:
                        dispositions.append({**row, "reason": _unsupported_reason(kind, name)})
                        continue
                    by_engine = {item["engine_version"]: item["distribution_version"] for item in engine_rows}
                    pair["provider"] = {"distribution": provider.distribution, "engine": name}
                    pair["distribution_overrides"] = {
                        "inside": {provider.distribution: by_engine[pair["inside_release"]]},
                        "outside": {provider.distribution: by_engine[pair["outside_release"]]},
                    }
                elif kind == "package" and name in _SIBLING_REPOSITORIES:
                    pair["provider"] = {"url": _SIBLING_REPOSITORIES[name]}
                    pair["source"] = "exact-tagged-commit"
                    pair["tagged_releases"] = [entry for entry in release_values
                                                if isinstance(entry, dict) and entry.get("version") in {left, right}]
                else:
                    pair["source"] = "reference-preferred-package-override"
                pairs.append(pair)
    return {
        "schema_version": 1,
        "status": "inconclusive" if environment is None else "ready",
        "source_revision": source_revision,
        "reference_environment_unavailable_reason": unavailable_reason if environment is None else None,
        "declarations": declarations,
        "discovered_coordinates": sorted(releases.get("coordinates", releases)),
        "release_discovery": releases.get("coordinates", releases),
        "candidates_considered": considered,
        "dispositions": dispositions,
        "pairs": pairs,
        "accounted_identity_ids": sorted({item["identity_id"] for item in declarations}),
    }

def _actual_required_match(pair: dict, payload: dict) -> tuple[bool, str | None]:
    coordinates = {(row.get("kind"), row.get("name")): row
                   for row in payload.get("coordinates", [])}
    if pair.get("applicability") is not None:
        try:
            claim = _claim(pair["applicability"])
            domain = claim.prepare()
            prepared = prepare_environment(_environment_from_dict(payload), domain.requirements)
        except (AssertionError, KeyError, TypeError, ValueError):
            return False, "required_observation_missing_or_invalid"
        for kind, name, requires_version in sorted(domain.requirements):
            observation = prepared.values.get((kind, name))
            if observation is None or (requires_version and observation.version is None):
                return False, "required_observation_missing_or_invalid"
    observations = pair.get("required_observations")
    if observations is None:
        single = pair.get("required_observation")
        observations = [single] if single is not None else []
    for observation in observations:
        key = (observation.get("kind"), observation.get("name"))
        actual = coordinates.get(key)
        if actual is None or actual.get("version") != observation.get("version"):
            return False, "required_observation_changed"
    return True, None


def _selected_coordinate_matches(pair: dict, side: str, payload: dict) -> bool:
    coordinate = pair["coordinate"]
    expected = pair[f"{side}_release"]
    actual = next((row.get("version") for row in payload.get("coordinates", [])
                   if (row.get("kind"), row.get("name")) == (coordinate["kind"], coordinate["name"])), None)
    if not isinstance(actual, str) or not isinstance(expected, str):
        return False
    try:
        return Version(actual.removeprefix("v")) == Version(expected.removeprefix("v"))
    except InvalidVersion:
        return actual == expected

def _with_coordinate(environment: Environment, coordinate: tuple[str, str], version: str) -> Environment:
    values = {(item.kind, item.name): item for item in environment.coordinates}
    original = values.get(coordinate)
    original_label = original.original_label if original else coordinate[1]
    values[coordinate] = EnvironmentCoordinate(coordinate[0], coordinate[1], version, original_label)
    return Environment(tuple(values.values()))


def _solver_diff(pair: dict, inside: dict, outside: dict) -> list[dict]:
    reference = {(row["kind"], row["name"]): row.get("version")
                 for row in pair.get("reference_environment", {}).get("coordinates", [])}
    changes = []
    for side, payload in (("inside", inside), ("outside", outside)):
        actual = {(row["kind"], row["name"]): row.get("version")
                  for row in payload.get("coordinates", [])}
        for kind, name in sorted(set(reference) | set(actual)):
            prior, current = reference.get((kind, name)), actual.get((kind, name))
            if prior != current:
                changes.append({"side": side, "kind": kind, "name": name,
                                "reference": prior, "actual": current})
    return changes


def reconcile_pair(pair: dict, inside: dict, outside: dict) -> dict:
    """Re-check exact observations and full public applicability after resolving both sides."""
    result = dict(pair)
    result["solver_diff"] = _solver_diff(pair, inside, outside)
    for side, payload in (("inside", inside), ("outside", outside)):
        ok, reason = _actual_required_match(pair, payload)
        if not ok:
            status = "setup_failure" if reason == "required_observation_missing_or_invalid" else "invalidated"
            result.update({"status": status, "reason": reason})
            return result
        if not _selected_coordinate_matches(pair, side, payload):
            result.update({"status": "invalidated", "reason": "selected_coordinate_version_mismatch"})
            return result
    try:
        claim = _claim(pair["applicability"])
        actual_inside = _match(claim, _environment_from_dict(inside))
        actual_outside = _match(claim, _environment_from_dict(outside))
    except (KeyError, TypeError, ValueError) as exc:
        result.update({"status": "setup_failure", "reason": f"actual_environment_invalid:{type(exc).__name__}"})
        return result
    result["actual_match"] = {"inside": actual_inside.value, "outside": actual_outside.value}
    if actual_inside is ApplicabilityResult.APPLICABLE and actual_outside is ApplicabilityResult.NOT_APPLICABLE:
        result.update({"status": "witnessed", "reason": None})
    elif actual_outside is ApplicabilityResult.APPLICABLE and actual_inside is ApplicabilityResult.NOT_APPLICABLE:
        result.update({"status": "witnessed", "reason": None, "actual_sides_reversed": True})
    else:
        result.update({"status": "invalidated", "reason": "actual_results_not_definite_opposites"})
    return result


def observe_engine(name: str, acquire: Callable[[], object] | None = None) -> EnvironmentCoordinate:
    """Capture the engine's own stable version string without distribution substitution."""
    provider = ENGINE_PROVIDERS.get(name)
    if provider is None:
        raise KeyError(f"no engine provider for {name!r}")
    raw = (acquire or provider.observer)()
    if isinstance(raw, tuple):
        raw = raw[-1]
    if not isinstance(raw, str) or not raw.strip():
        raise TypeError("engine observer must return the engine's version text")
    try:
        version = Version(raw)
    except InvalidVersion as exc:
        raise ValueError(f"engine provider returned an invalid version: {raw!r}") from exc
    if version.is_prerelease or version.is_devrelease:
        raise ValueError("engine provider returned a non-stable version")
    return EnvironmentCoordinate("engine", name, raw)


def acquire_engine_releases(
    name: str,
    distribution_candidates: list[str | dict],
    acquire_candidate: Callable[[str, str], str],
) -> dict:
    """Map isolated distribution acquisitions to observed engine versions.

    The callback must install the exact distribution candidate in an isolated
    environment and return that engine's `SELECT version()` result.
    """
    provider = ENGINE_PROVIDERS.get(name)
    if provider is None:
        raise KeyError(f"no engine provider for {name!r}")
    releases, failures = [], []
    for candidate in distribution_candidates:
        version = candidate.get("version") if isinstance(candidate, dict) else candidate
        if not isinstance(version, str):
            failures.append({"distribution_version": version, "reason": "invalid_distribution_candidate"})
            continue
        try:
            observed = observe_engine(name, lambda: acquire_candidate(provider.distribution, version))
        except Exception as exc:
            failures.append({
                "distribution_version": version,
                "reason": f"provider_acquisition_failed:{type(exc).__name__}",
            })
            continue
        releases.append({
            "engine_version": observed.version,
            "distribution_version": version,
        })
    releases.sort(key=lambda item: (Version(item["engine_version"]), item["distribution_version"]))
    not_acquired = [
        {"distribution_version": item["distribution_version"], "reason": item["reason"]}
        for item in failures
    ]
    return {
        "status": "provider_acquisition_required",
        "distribution": provider.distribution,
        "engine": name,
        "releases": releases,
        "not_acquired": not_acquired,
        "acquisition_failures": failures,
        "acquisition_complete": len(releases) == len(distribution_candidates) and not failures,
    }


def _write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_canonical_bytes(value) + b"\n")


def main(argv: list[str] | None = None) -> int:
    """Create an inventory or complete generated boundary manifest for a lane."""
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    inventory_parser = subparsers.add_parser("inventory")
    inventory_parser.add_argument("--output", type=Path, required=True)
    inventory_parser.add_argument("--source-revision")
    manifest_parser = subparsers.add_parser("manifest")
    manifest_parser.add_argument("--environment", type=Path)
    manifest_parser.add_argument("--output", type=Path, required=True)
    manifest_parser.add_argument("--source-revision")
    manifest_parser.add_argument("--releases", type=Path)
    manifest_parser.add_argument("--unavailable-reason")
    args = parser.parse_args(argv)
    if args.source_revision:
        if re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", args.source_revision) is None:
            parser.error("--source-revision must be a full immutable commit SHA")
        os.environ["MA_VERIFICATION_SOURCE_REVISION"] = args.source_revision
    records = inventory()
    if args.command == "inventory":
        _write_json(args.output, records)
        return 0
    if bool(args.environment) == bool(args.unavailable_reason):
        parser.error("provide exactly one of --environment or --unavailable-reason")
    environment = (
        _environment_from_dict(json.loads(args.environment.read_text()))
        if args.environment else None
    )
    release_data = json.loads(args.releases.read_text()) if args.releases else discover_releases(records)
    manifest = plan_boundaries(
        records, environment, release_data, args.source_revision or _revision(), args.unavailable_reason
    )
    _write_json(args.output, manifest)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
