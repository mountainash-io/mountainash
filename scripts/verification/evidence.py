"""Observed verification identity, lock-permitted artifacts and retained replay."""

from __future__ import annotations

import copy
import hashlib
import html
import importlib.metadata
import json
import platform
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit
from urllib.request import urlopen


def canonical_bytes(value: dict) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def _normalized_manifest(manifest: dict) -> dict:
    value = copy.deepcopy(manifest)
    for key in ("coordinates", "distributions"):
        if key in value:
            value[key] = sorted(value[key], key=canonical_bytes)
    if "replay_limits" in value:
        value["replay_limits"] = sorted(set(value["replay_limits"]))
    return value


def stack_hash(manifest: dict) -> str:
    return hashlib.sha256(canonical_bytes(_normalized_manifest(manifest))).hexdigest()


def result_id(descriptor: dict, manifest_hash: str | None) -> str:
    return hashlib.sha256(canonical_bytes({"descriptor": descriptor, "stack_hash": manifest_hash})).hexdigest()


def _name(value: str) -> str:
    return re.sub(r"[-_.]+", "-", value).lower()


def _save(path: Path, value: dict) -> None:
    path.write_bytes(canonical_bytes(value) + b"\n")


def file_digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def capture_environment(selected: dict, coordinates: list[dict]) -> dict:
    """Run in the installed target interpreter; validate the selected receipt."""
    expected = {_name(row["name"]): row for row in selected.get("packages", [])}
    distributions = []
    limits = list(selected.get("replay_limits", []))
    seen = set()
    observed = list(coordinates)
    for distribution in importlib.metadata.distributions():
        name = _name(distribution.metadata["Name"])
        if name in seen:
            raise ValueError(f"duplicate installed distribution: {name}")
        seen.add(name)
        version = distribution.version
        receipt = expected.get(name)
        source = None
        if receipt is not None:
            if receipt.get("version") is not None and version != receipt["version"]:
                raise ValueError(f"installed version disagrees with lock: {name}: {version} != {receipt['version']}")
            source = receipt.get("source")
            direct_text = distribution.read_text("direct_url.json")
            direct = json.loads(direct_text) if direct_text else None
            if source and source.get("commit"):
                if (
                    not direct
                    or direct.get("url") != source["url"]
                    or direct.get("vcs_info", {}).get("commit_id") != source["commit"]
                    or direct.get("subdirectory") != source.get("subdirectory")
                ):
                    raise ValueError(f"installed VCS origin disagrees with lock: {name}")
            elif direct and source and source.get("sha256"):
                actual = direct.get("archive_info", {}).get("hashes", {}).get("sha256")
                if actual is not None and actual != source["sha256"]:
                    raise ValueError(f"installed archive disagrees with selected artifact: {name}")
        if source is None:
            limits.append(f"{name}: selected artifact provenance unavailable")
        distributions.append({"name": name, "version": version, "source": source})
        observed.append({"kind": "package", "name": name, "version": version,
                         "original_label": distribution.metadata["Name"]})
    missing = set(expected) - seen
    if missing:
        raise ValueError(f"locked distributions not installed: {', '.join(sorted(missing))}")
    observed.extend([
        {"kind": "interpreter", "name": "python", "version": platform.python_version()},
        {"kind": "interpreter", "name": "implementation", "version": platform.python_implementation()},
        {"kind": "platform", "name": "system", "version": platform.system()},
        {"kind": "platform", "name": "release", "version": platform.release()},
        {"kind": "platform", "name": "machine", "version": platform.machine()},
    ])
    unique = {}
    for coordinate in observed:
        coordinate = dict(coordinate, original_label=coordinate.get("original_label", coordinate["name"]))
        key = (coordinate["kind"], coordinate["name"])
        if key in unique and unique[key] != coordinate:
            raise ValueError(f"conflicting observations: {key}")
        unique[key] = coordinate
    return _normalized_manifest({
        "schema_version": 1, "coordinates": list(unique.values()),
        "distributions": distributions, "replay_limits": limits,
    })


def _tool_environment(output: Path) -> tuple[dict, str]:
    from scripts.verification.locks import installer_environment

    # These executables belong to the provisioned control interpreter, not the
    # untrusted dependency environment. Callers launch that interpreter explicitly.
    tool_dir = str(Path(sys.executable).parent)
    return installer_environment(output / "installer", tool_dir + ":/usr/bin:/bin"), str(Path(sys.executable))


def _run(command: list[str], environment: dict, log: Path) -> None:
    with log.open("w") as stream:
        result = subprocess.run(command, env=environment, stdout=stream, stderr=subprocess.STDOUT)
    if result.returncode:
        raise RuntimeError(f"command failed ({result.returncode}); see {log.name}")


def _artifact_url(artifact: dict, lock: Path) -> str:
    if "path" in artifact:
        return (lock.parent / artifact["path"]).resolve().as_uri()
    url = artifact["url"]
    parsed = urlsplit(url)
    if parsed.username is not None or parsed.password is not None or parsed.scheme not in {"https", "file"}:
        raise ValueError("artifact URL must be token-free HTTPS or a retained local file")
    return url


def _download(artifact: dict, lock: Path, output: Path) -> tuple[Path, str]:
    url = _artifact_url(artifact, lock)
    filename = artifact.get("name") or unquote(Path(urlsplit(url).path).name)
    if not filename or Path(filename).name != filename:
        raise ValueError("unsafe artifact filename")
    expected = artifact.get("hashes", {}).get("sha256")
    if not isinstance(expected, str) or re.fullmatch(r"[0-9a-f]{64}", expected) is None:
        raise ValueError(f"selected artifact lacks valid SHA-256: {filename}")
    destination = output / expected / filename
    destination.parent.mkdir(parents=True, exist_ok=True)
    with urlopen(url, timeout=120) as source, destination.open("wb") as target:
        shutil.copyfileobj(source, target)
    if file_digest(destination) != expected:
        destination.unlink()
        raise ValueError(f"artifact digest mismatch: {filename}")
    return destination, url


def select_artifacts(lock: Path, python: Path, output: Path, *, handoff: Path | None = None) -> dict:
    """Select only permitted files with pip, never resolve dependency versions."""
    from packaging.markers import Marker
    import tomli_w

    output.mkdir(parents=True, exist_ok=True)
    lock = lock.resolve()
    original = lock.read_bytes()
    document = tomllib.loads(original.decode())
    environment, control_python = _tool_environment(output)
    metadata = document.get("tool", {}).get("mountainash-verification", {})
    pins = json.loads(metadata.get("source_pins_json", "{}"))
    if pins:
        from scripts.verification.locks import configure_source_handoff

        environment = configure_source_handoff(handoff, output / "installer", pins, environment)
    marker_script = (
        "import json,os,platform,sys;"
        "print(json.dumps(dict(os_name=os.name,sys_platform=sys.platform,"
        "platform_machine=platform.machine(),platform_release=platform.release(),"
        "platform_system=platform.system(),platform_version=platform.version(),"
        "platform_python_implementation=platform.python_implementation(),"
        "python_version='.'.join(platform.python_version_tuple()[:2]),"
        "python_full_version=platform.python_version(),"
        "implementation_name=sys.implementation.name,"
        "implementation_version=platform.python_version())))"
    )
    markers = json.loads(subprocess.check_output([str(python), "-I", "-c", marker_script], env=environment))
    markers.update(extras=set(), dependency_groups={"verify", *document.get("default-groups", [])})
    chosen = []
    receipt = {"schema_version": 1, "packages": [], "replay_limits": []}
    for number, package in enumerate(document["packages"]):
        if package.get("marker") and not Marker(package["marker"]).evaluate(markers, context="lock_file"):
            continue
        row = copy.deepcopy(package)
        name = row["name"]
        if "directory" in row:
            raise ValueError(f"mutable directory cannot identify verification source: {name}")
        if "vcs" in row:
            vcs = row["vcs"]
            parsed = urlsplit(vcs.get("url", ""))
            if vcs.get("type") != "git" or parsed.scheme != "https" or parsed.username or parsed.password or not re.fullmatch(r"[0-9a-f]{40,64}", vcs["commit-id"]):
                raise ValueError(f"noncanonical VCS identity: {name}")
            source = {"url": vcs["url"], "commit": vcs["commit-id"]}
            if "subdirectory" in vcs:
                source["subdirectory"] = vcs["subdirectory"]
            receipt["packages"].append({
                "name": name, "version": row.get("version"),
                "source": source,
                "artifact": None,
            })
            receipt["replay_limits"].append(f"{name}: source build environment not captured; exact commit retained")
            chosen.append(row)
            continue
        candidates = [("wheels", item) for item in row.get("wheels", [])]
        candidates += [(key, row[key]) for key in ("sdist", "archive") if key in row]
        if not candidates:
            raise ValueError(f"lock contains no installable artifact: {name}")
        work = output / f"selection-{number}"
        work.mkdir()
        links = []
        by_url = {}
        for kind, artifact in candidates:
            url = _artifact_url(artifact, lock)
            by_url[url] = (kind, artifact)
            links.append(f'<a href="{html.escape(url, quote=True)}">{html.escape(Path(urlsplit(url).path).name)}</a>')
        page = work / "links.html"
        page.write_text("\n".join(links))
        report = work / "pip-report.json"
        requirement = f"{name}=={row['version']}" if row.get("version") else name
        if "archive" in row:
            requirement = f"{name} @ {_artifact_url(row['archive'], lock)}"
        _run([
            control_python, "-I", "-m", "pip", "--python", str(python),
            "install", "--dry-run", "--ignore-installed", "--no-deps",
            "--no-index", "--find-links", str(page), "--report", str(report), requirement,
        ], environment, work / "selection.log")
        installs = json.loads(report.read_text())["install"]
        if len(installs) != 1 or _name(installs[0]["metadata"]["name"]) != _name(name):
            raise ValueError(f"unexpected artifact selection for {name}")
        selected_url = installs[0]["download_info"]["url"]
        if selected_url not in by_url:
            raise ValueError(f"installer selected an artifact outside the lock: {name}")
        kind, artifact = by_url[selected_url]
        retained, canonical_url = _download(artifact, lock, output / "artifacts")
        for key in ("wheels", "sdist", "archive"):
            row.pop(key, None)
        narrowed = dict(artifact)
        # Frozen sync relocates the lock again; use the retained absolute file
        # URL and preserve its original source identity separately in the receipt.
        narrowed.pop("path", None)
        narrowed["url"] = retained.resolve().as_uri()
        row[kind] = [narrowed] if kind == "wheels" else narrowed
        receipt["packages"].append({
            "name": name, "version": installs[0]["metadata"]["version"],
            "source": {"url": canonical_url, "sha256": file_digest(retained)},
            "artifact": str(retained.relative_to(output)),
        })
        if kind != "wheels" and not retained.name.endswith(".whl"):
            receipt["replay_limits"].append(f"{name}: source build environment not captured")
        chosen.append(row)
    document["packages"] = chosen
    (output / "pylock.original.toml").write_bytes(original)
    effective = output / "pylock.effective.toml"
    effective.write_text(tomli_w.dumps(document))
    receipt.update(original_digest=hashlib.sha256(original).hexdigest(), effective_digest=file_digest(effective))
    _save(output / "selected-artifacts.json", receipt)
    (output / "requirements.txt").write_text("\n".join(
        f"{row['name']} @ git+{row['source']['url']}@{row['source']['commit']}"
        + (f"#subdirectory={quote(row['source']['subdirectory'], safe='/')}" if row["source"].get("subdirectory") else "")
        if row["source"].get("commit") else f"{row['name']}=={row['version']}"
        for row in receipt["packages"]
    ) + "\n")
    return receipt


def write_bundle(directory: Path, descriptor: dict, manifest: dict | None, outcomes: dict) -> dict:
    directory.mkdir(parents=True, exist_ok=True)
    _save(directory / "lane.json", descriptor)
    _save(directory / "outcomes.json", outcomes)
    digest = stack_hash(manifest) if manifest is not None else None
    if manifest is not None:
        _save(directory / "environment.json", _normalized_manifest(manifest))
    identity = result_id(descriptor, digest)
    suffix = f"-{descriptor['pair_id']}-{descriptor['side']}" if descriptor.get("pair_id") else ""
    name = f"evidence-{descriptor['lane']}-{digest or identity}-{descriptor.get('run_attempt', 1)}{suffix}"
    expected = ["lane.json", "environment.json", "outcomes.json", "events.jsonl", "junit.xml",
                "pylock.original.toml", "pylock.effective.toml", "requirements.txt", "selected-artifacts.json"]
    if descriptor["lane"] == "boundary":
        expected.append("boundary-manifest.json")
    files = {
        str(path.relative_to(directory)): file_digest(path)
        for path in sorted(directory.rglob("*"))
        if path.is_file() and path.name != "bundle.json" and not path.is_symlink()
        and not any(part in {"installer", "home", "uv-cache", "__pycache__"} for part in path.relative_to(directory).parts)
    }
    receipt = {
        "schema_version": 1, "artifact_name": name, "stack_hash": digest, "result_id": identity,
        "files": files, "missing_files": [name for name in expected if name not in files],
        "replay_limits": manifest.get("replay_limits", []) if manifest else ["environment unavailable"],
    }
    _save(directory / "bundle.json", receipt)
    return receipt


def replay(bundle: Path, output: Path) -> dict:
    """Replay retained wheels without resolving, then compare observed identity."""
    from scripts.verification.locks import apply_lock
    import tomli_w

    bundle = bundle.resolve()
    saved = json.loads((bundle / "bundle.json").read_text())
    if saved["stack_hash"] is None:
        raise ValueError("setup failure has no environment to replay")
    for relative, digest in saved["files"].items():
        path = (bundle / relative).resolve()
        if not path.is_relative_to(bundle) or not path.is_file() or file_digest(path) != digest:
            raise ValueError(f"missing or changed replay input: {relative}")
    selected = json.loads((bundle / "selected-artifacts.json").read_text())
    wheels = {}
    root_wheels = []
    for package in selected["packages"]:
        relative = package.get("artifact")
        if not relative or not relative.endswith(".whl"):
            raise ValueError(f"retained binary unavailable for exact replay: {package['name']}")
        wheel = (bundle / relative).resolve()
        if not wheel.is_relative_to(bundle) or file_digest(wheel) != package["source"]["sha256"]:
            raise ValueError(f"replay artifact mismatch: {package['name']}")
        if package.get("is_root"):
            root_wheels.append(str(wheel))
        else:
            wheels[_name(package["name"])] = wheel
    output.mkdir(parents=True, exist_ok=True)
    environment, control_python = _tool_environment(output)
    project = output / "project"
    retained_project = bundle / "replay-project"
    if not (retained_project / "pyproject.toml").is_file():
        raise ValueError("replay bundle lacks the effective verification project configuration")
    shutil.copytree(retained_project, project)
    locked = tomllib.loads((bundle / "pylock.effective.toml").read_text())
    for package in locked["packages"]:
        name = _name(package["name"])
        if name not in wheels:
            raise ValueError(f"effective lock package lacks retained replay wheel: {name}")
        wheel = wheels[name]
        for key in ("archive", "sdist", "directory", "vcs"):
            package.pop(key, None)
        package["wheels"] = [{"url": wheel.as_uri(), "hashes": {"sha256": file_digest(wheel)}}]
    replay_lock = output / "pylock.replay.toml"
    replay_lock.write_text(tomli_w.dumps(locked))
    descriptor = json.loads((bundle / "lane.json").read_text())
    target_python = apply_lock(project, descriptor.get("env_name", "verify"), replay_lock)
    if root_wheels:
        uv = str(Path(control_python).parent / "uv")
        _run([uv, "pip", "install", "--python", str(target_python), "--no-deps", "--no-index", *root_wheels],
             environment, output / "root-install.log")
    original = json.loads((bundle / "environment.json").read_text())
    coordinates = [row for row in original["coordinates"] if row["kind"] == "adapter"]
    script = (
        "import importlib.util,json,sqlite3;"
        f"s=importlib.util.spec_from_file_location('verification_capture',{str(Path(__file__).resolve())!r});"
        "m=importlib.util.module_from_spec(s);s.loader.exec_module(m);"
        f"c={coordinates!r};"
        f"engines={sorted(row['name'] for row in original['coordinates'] if row['kind'] == 'engine')!r};"
        "\nif 'sqlite' in engines:\n"
        " with sqlite3.connect(':memory:') as db:\n"
        "  c.append(dict(kind='engine',name='sqlite',version=db.execute('SELECT sqlite_version()').fetchone()[0]))"
        "\nif 'duckdb' in engines:\n import duckdb\n c.append(dict(kind='engine',name='duckdb',version=duckdb.sql('SELECT version()').fetchone()[0]))\n"
        f"print(json.dumps(m.capture_environment({selected!r},c)))"
    )
    actual = json.loads(subprocess.check_output([str(target_python), "-I", "-c", script], env=environment))
    _save(output / "environment.json", actual)
    comparison = {"expected_stack_hash": saved["stack_hash"], "actual_stack_hash": stack_hash(actual),
                  "equal": stack_hash(actual) == saved["stack_hash"], "replay_limits": actual["replay_limits"]}
    _save(output / "replay.json", comparison)
    return comparison
