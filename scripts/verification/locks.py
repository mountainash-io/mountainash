"""Isolated generation and frozen application of dependency verification locks."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from packaging.markers import default_environment
from packaging.requirements import Requirement


_SCHEMA_VERSION = 1
_MODES = {"reference", "minimum", "candidate", "boundary", "sync"}
def _trusted_siblings() -> dict[str, str]:
    """Read only active name/org pairs from the trusted, static checkout config."""
    config = Path(__file__).resolve().parents[2] / ".github" / "config" / "mountainash_dependencies.yml"
    if not config.is_file():
        raise RuntimeError(f"trusted sibling allowlist is unavailable: {config}")
    siblings: dict[str, str] = {}
    name = None
    for line in config.read_text(encoding="utf-8").splitlines():
        if line.lstrip().startswith("#"):
            continue
        match = re.fullmatch(r"\s*-\s+name:\s*([A-Za-z0-9-]+)\s*", line)
        if match:
            name = match.group(1)
            continue
        match = re.fullmatch(r"\s+org-name:\s*([A-Za-z0-9-]+)\s*", line)
        if match and name is not None:
            siblings[name] = f"https://github.com/{match.group(1)}/{name}.git"
            name = None
    if name is not None or not siblings:
        raise RuntimeError("trusted sibling allowlist is malformed or empty")
    return siblings


_SIBLINGS = _trusted_siblings()
_RECEIPT_HEADER = "[tool.mountainash-verification]"


def _canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _toml(path: Path) -> dict[str, Any]:
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ValueError(f"cannot read TOML configuration {path}: {exc}") from exc


def _project_configs(project: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    pyproject = _toml(project / "pyproject.toml")
    hatch_path = project / "hatch.toml"
    hatch = _toml(hatch_path) if hatch_path.exists() else {}
    return pyproject, hatch


def _hatch_envs(pyproject: dict[str, Any], hatch: dict[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for configured in (pyproject.get("tool", {}).get("hatch", {}).get("envs", {}), hatch.get("envs", {})):
        for name, options in configured.items():
            previous = result.get(name, {})
            merged = {**previous, **options}
            if isinstance(previous.get("sources"), dict) and isinstance(options.get("sources"), dict):
                merged["sources"] = {**previous["sources"], **options["sources"]}
            result[name] = merged
    return result


def _effective_env(envs: dict[str, Any], name: str) -> dict[str, Any]:
    base_name = name
    matrix = re.search(r"\.py(\d+\.\d+)$", name)
    if name not in envs and matrix:
        base_name = name[:matrix.start()]
    if base_name not in envs:
        raise ValueError(f"Hatch environment {name!r} is not configured")
    env = dict(envs[base_name])
    current_name = base_name
    template_name = env.get("template")
    seen = {base_name}
    while template_name:
        if template_name == current_name:
            break
        if template_name in seen or template_name not in envs:
            raise ValueError(f"invalid Hatch template chain for {name!r}")
        seen.add(template_name)
        parent = envs[template_name]
        merged = dict(parent)
        merged.update(env)
        env = merged
        current_name = template_name
        template_name = parent.get("template")
    if matrix:
        env["python"] = matrix.group(1)
    return env


def _source_pins(env: dict[str, Any], supplied: dict[str, Any] | None = None) -> dict[str, dict[str, str]]:
    pins: dict[str, dict[str, str]] = {}
    for name, source in env.get("sources", {}).items():
        normalized = name.lower().replace("_", "-").replace(".", "-")
        if isinstance(source, str):
            match = re.fullmatch(r"git\+(.+)@([0-9a-fA-F]{40,64})", source)
            if match:
                pins[normalized] = {"url": match.group(1), "commit": match.group(2).lower()}
        elif isinstance(source, dict) and "git" in source:
            revision = str(source.get("rev", ""))
            pins[normalized] = {"url": str(source["git"]), "commit": revision.lower()}
    for name, pin in (supplied or {}).items():
        normalized = str(name).lower().replace("_", "-").replace(".", "-")
        if not isinstance(pin, dict) or not {"url", "commit"}.issubset(pin):
            raise ValueError(f"source pin for {name!r} must contain url and commit")
        pins[normalized] = {"url": str(pin["url"]), "commit": str(pin["commit"]).lower()}
    for name, pin in pins.items():
        _validate_source(name, pin["url"], pin["commit"])
    return dict(sorted(pins.items()))
def _all_source_pins(
    pyproject: dict[str, Any], env: dict[str, Any], supplied: dict[str, Any] | None = None
) -> dict[str, dict[str, str]]:
    return _source_pins(env, supplied)


def _active_sibling_requirements(
    expanded_requirements: str, pins: dict[str, dict[str, str]], python_target: str
) -> set[str]:
    environment = default_environment()
    environment["python_version"] = python_target
    environment["python_full_version"] = f"{python_target}.0"
    active: set[str] = set()
    for line in expanded_requirements.splitlines():
        if not line.strip():
            continue
        requirement = Requirement(line)
        name = requirement.name.lower().replace("_", "-").replace(".", "-")
        if name not in _SIBLINGS or (
            requirement.marker is not None and not requirement.marker.evaluate(environment)
        ):
            continue
        active.add(name)
        if requirement.url is None:
            continue
        match = re.fullmatch(r"git\+(https://[^@?#]+)@([0-9a-fA-F]{40}|[0-9a-fA-F]{64})", requirement.url)
        if match is None:
            raise ValueError(f"active sibling {name!r} uses an unsupported or unpinned direct source")
        url, commit = match.groups()
        _validate_source(name, url, commit.lower())
        if pins.get(name) != {"url": url, "commit": commit.lower()}:
            raise ValueError(f"active sibling direct source for {name!r} does not match its verified pin")
    return active


def _validate_source(name: str, url: str, commit: str) -> None:
    if name not in _SIBLINGS:
        raise ValueError(f"source {name!r} is not in the sibling allowlist")
    parsed = urlsplit(url)
    canonical = _SIBLINGS[name]
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError(f"credential-bearing or noncanonical source URL rejected for {name}")
    if url.rstrip("/") != canonical or parsed.scheme != "https":
        raise ValueError(f"source URL for {name} is not the allowlisted canonical URL")
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", commit):
        raise ValueError(f"source commit for {name} must be a full immutable Git object ID")


def installer_environment(workspace: Path, tool_path: str) -> dict[str, str]:
    """Return a credential-free, configuration-free installer subprocess environment."""
    workspace = workspace.resolve()
    home = workspace / "home"
    home.mkdir(parents=True, exist_ok=True)
    return {
        "PATH": tool_path,
        "HOME": str(home),
        "LANG": "C.UTF-8",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": str(workspace / "gitconfig"),
        "GIT_TERMINAL_PROMPT": "0",
        "UV_CACHE_DIR": str(workspace / "uv-cache"),
        "UV_NO_CONFIG": "1",
        "UV_PYTHON_DOWNLOADS": "never",
        "PIP_CONFIG_FILE": os.devnull,
    }


def _run(argv: list[str], *, cwd: Path, env: dict[str, str], stage: str) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(argv, cwd=cwd, env=env, text=True, capture_output=True, check=False)
    if result.returncode:
        detail = "\n".join(text.strip() for text in (result.stdout, result.stderr) if text.strip())
        raise RuntimeError(f"{stage} failed ({result.returncode}): {detail}")
    return result


def _tool_version(tool: str, cwd: Path, env: dict[str, str]) -> str:
    result = _run([tool, "--version"], cwd=cwd, env=env, stage=f"{tool} version capture")
    return result.stdout.strip() or result.stderr.strip()

def _expanded_requirements(project: Path, env_name: str, env: dict[str, str], workspace: Path) -> str:
    # Hatch's CLI dependency display omits dependency groups; the locker includes
    # them in environment.dependencies_complex. Read that same resolved API without
    # creating the environment or executing project code.
    python = shutil.which("python", path=env["PATH"])
    if python is None:
        raise RuntimeError("trusted Python is unavailable for Hatch dependency expansion")
    script = """
import os
import sys
from hatch.cli.application import Application
from hatch.project.core import Project
from hatch.utils.dep import get_normalized_dependencies
from hatch.utils.fs import Path as HatchPath

app = Application(lambda *args, **kwargs: None, verbosity=0, enable_color=False, interactive=False)
if not app.config_file.path.is_file():
    app.config_file.restore()
app.config_file.load()
app.data_dir = HatchPath(os.environ["HOME"]) / ".hatch" / "data"
app.cache_dir = HatchPath(os.environ["HOME"]) / ".cache"
app.env = sys.argv[2]
app.project = Project(HatchPath(sys.argv[1]))
app.project.set_app(app)
environment = app.project.get_environment(app.env)
print("\\n".join(map(str, get_normalized_dependencies(environment.dependencies_complex))))
"""
    result = _run(
        [python, "-c", script, str(project), env_name],
        cwd=project,
        env=env,
        stage="Hatch effective-requirement expansion",
    )
    return result.stdout


def _generate_with_hatch_locker(
    project: Path,
    env_name: str,
    requirements: list[str],
    output: Path,
    upgrade: bool,
    env: dict[str, str],
) -> list[list[str]]:
    python = shutil.which("python", path=env["PATH"])
    if python is None:
        raise RuntimeError("trusted Python is unavailable for Hatch lock generation")
    command_log = output.parent / "hatch-locker-commands.json"
    script = """
import json
import os
import sys
from hatch.cli.application import Application
from hatch.env.lock import get_locker_plugin_class
from hatch.project.core import Project
from hatch.utils.fs import Path as HatchPath

app = Application(lambda *args, **kwargs: None, verbosity=0, enable_color=False, interactive=False)
if not app.config_file.path.is_file():
    app.config_file.restore()
app.config_file.load()
app.data_dir = HatchPath(os.environ["HOME"]) / ".hatch" / "data"
app.cache_dir = HatchPath(os.environ["HOME"]) / ".cache"
app.env = sys.argv[2]
app.project = Project(HatchPath(sys.argv[1]))
app.project.set_app(app)
environment = app.project.get_environment(app.env)
locker = get_locker_plugin_class(app.project, environment)
commands = []
check_command = environment.platform.check_command
def capture(command, *args, **kwargs):
    commands.append([str(part) for part in command])
    return check_command(command, *args, **kwargs)
environment.platform.check_command = capture
locker.generate(
    environment,
    json.loads(sys.argv[4]),
    HatchPath(sys.argv[3]),
    upgrade=sys.argv[5] == "true",
    layered=False,
    lock_extras=(),
    lock_groups=(),
)
with open(sys.argv[6], "w", encoding="utf-8") as stream:
    json.dump(commands, stream)
"""
    _run(
        [
            python, "-c", script, str(project), env_name, str(output),
            json.dumps(requirements), "true" if upgrade else "false", str(command_log),
        ],
        cwd=project,
        env=env,
        stage=f"Hatch {env_name} locker generation",
    )
    return json.loads(command_log.read_text(encoding="utf-8"))


def _toml_value(value: Any) -> str:
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=True)
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    raise ValueError(f"unsupported Hatch source value type: {type(value).__name__}")


def _write_source_pins(project: Path, env_name: str, pins: dict[str, dict[str, str]]) -> None:
    """Write exact caller-selected pins while retaining other Hatch sources."""
    if not pins:
        return
    base_name = re.sub(r"\.py\d+\.\d+$", "", env_name)
    pyproject, hatch = _project_configs(project)
    configured_env = _effective_env(_hatch_envs(pyproject, hatch), env_name)
    sources = {
        name: source for name, source in configured_env.get("sources", {}).items()
        if name.lower().replace("_", "-").replace(".", "-") not in pins
    }
    path = project / "hatch.toml"
    existing = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    header = f"[envs.{base_name}.sources]"
    lines = []
    skipping = False
    for line in existing:
        if line.startswith("[") and line.endswith("]"):
            skipping = line == header
        if not skipping:
            lines.append(line)
    if lines and lines[-1].strip():
        lines.append("")
    lines.append(header)
    for name, source in sorted(sources.items()):
        if isinstance(source, dict):
            rendered = "{ " + ", ".join(f"{key} = {_toml_value(value)}" for key, value in sorted(source.items())) + " }"
        else:
            rendered = _toml_value(source)
        lines.append(f"{name} = {rendered}")
    for name, pin in sorted(pins.items()):
        _validate_source(name, pin["url"], pin["commit"])
        lines.append(f'{name} = {{ git = "{pin["url"]}", rev = "{pin["commit"]}" }}')
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _expanded_inputs(project: Path, env_name: str, pins: dict[str, dict[str, str]], workspace: Path,
                     tool_path: str) -> tuple[str, dict[str, str]]:
    scratch = workspace / "project"
    scratch.mkdir(parents=True, exist_ok=True)
    _copy_project_inputs(project, scratch)
    _write_source_pins(scratch, env_name, pins)
    clean_env = installer_environment(workspace, tool_path)
    return _expanded_requirements(scratch, env_name, clean_env, workspace), clean_env


def _effective_config(
    project: Path,
    env_name: str,
    pins: dict[str, dict[str, str]],
    mode: str,
    expanded_requirements: str,
) -> dict[str, Any]:
    pyproject, hatch = _project_configs(project)
    envs = _hatch_envs(pyproject, hatch)
    env = _effective_env(envs, env_name)
    metadata = pyproject.get("project", {})
    groups = pyproject.get("dependency-groups", {})
    selected_groups = env.get("dependency-groups", [])
    extras = env.get("features", [])
    matrix = re.search(r"\.py(\d+\.\d+)$", env_name)
    selected = {
        "name": metadata.get("name"),
        "requires_python": metadata.get("requires-python"),
        "dependencies": metadata.get("dependencies", []),
        "optional_dependencies": {key: metadata.get("optional-dependencies", {}).get(key) for key in sorted(extras)},
        "dependency_groups": {key: groups.get(key) for key in selected_groups},
        "effective_env": env,
        "source_pins": pins,
        "python_target": matrix.group(1) if matrix else env.get("python", "3.12"),
        "mode": mode,
        "expanded_requirements": expanded_requirements,
    }
    return selected

def effective_inputs(
    project: Path, env_name: str, source_pins: dict, *, tool_path: str | None = None
) -> dict:
    """Fingerprint Hatch-expanded requirements and all effective resolution inputs."""
    project = project.resolve()
    if not project.is_dir():
        raise ValueError(f"project directory does not exist: {project}")
    if not env_name.startswith("verify"):
        raise ValueError(f"not a verification environment: {env_name}")
    pyproject, hatch = _project_configs(project)
    env = _effective_env(_hatch_envs(pyproject, hatch), env_name)
    pins = _all_source_pins(pyproject, env, source_pins)
    with tempfile.TemporaryDirectory(prefix="mountainash-inputs-") as temporary:
        workspace = Path(temporary)
        requirements, _ = _expanded_inputs(project, env_name, pins, workspace, _trusted_tool_path(tool_path))
        config = _effective_config(project, env_name, pins, "reference", requirements)
        _active_sibling_requirements(requirements, pins, str(config["python_target"]))
    config["boundary_constraints"] = {}
    return {
        "inputs_sha256": _sha256(_canonical(config)),
        "python": str(config["python_target"]),
        "mode": "reference",
        "source_pins": pins,
        "effective": config,
    }
def _receipt(lock_data: bytes) -> dict[str, Any]:
    try:
        parsed = tomllib.loads(lock_data.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise ValueError(f"invalid PEP 751 lock: {exc}") from exc
    receipt = parsed.get("tool", {}).get("mountainash-verification")
    if not isinstance(receipt, dict) or receipt.get("schema_version") != _SCHEMA_VERSION:
        raise ValueError("lock is missing a supported verification input receipt")
    return receipt


def _validate_lock_sources(
    lock_data: bytes,
    pins: dict[str, dict[str, str]],
    active_siblings: set[str],
    python_target: str,
) -> None:
    try:
        lock = tomllib.loads(lock_data.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise ValueError(f"invalid PEP 751 lock: {exc}") from exc
    packages = lock.get("packages")
    if not isinstance(packages, list):
        raise ValueError("verification lock has no PEP 751 package records")
    environment = default_environment()
    environment["python_version"] = python_target
    environment["python_full_version"] = f"{python_target}.0"
    counts: dict[str, int] = {}
    for package in packages:
        if not isinstance(package, dict):
            raise ValueError("verification lock contains an invalid package record")
        name = str(package.get("name", "")).lower().replace("_", "-").replace(".", "-")
        if name not in _SIBLINGS:
            continue
        marker = package.get("marker")
        if isinstance(marker, str) and not Requirement(f"marker-probe; {marker}").marker.evaluate(environment):
            continue
        vcs = package.get("vcs")
        pin = pins.get(name)
        if isinstance(vcs, dict):
            if pin is None:
                raise ValueError(f"verification lock contains an unpinned sibling VCS source: {name}")
            if vcs.get("type") != "git" or vcs.get("url") != pin["url"] or str(vcs.get("commit-id", "")).lower() != pin["commit"]:
                raise ValueError(f"verification lock sibling VCS source does not match its pin: {name}")
        elif pin is not None:
            raise ValueError(f"configured sibling source is not locked as VCS: {name}")
        elif name in active_siblings:
            raise ValueError(f"active sibling has no verified source pin: {name}")
        if name in active_siblings:
            counts[name] = counts.get(name, 0) + 1
            if counts[name] > 1:
                raise ValueError(f"verification lock contains duplicate active sibling records: {name}")
    missing = sorted(name for name in active_siblings if counts.get(name, 0) != 1)
    if missing:
        raise ValueError(f"verification lock is missing active sibling source records: {', '.join(missing)}")


def _toml_quote(value: str) -> str:
    return json.dumps(value, ensure_ascii=True)


def _append_receipt(lock_data: bytes, metadata: dict[str, Any]) -> bytes:
    try:
        current = tomllib.loads(lock_data.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise ValueError(f"resolver did not produce a valid PEP 751 lock: {exc}") from exc
    if "tool" in current and "mountainash-verification" in current["tool"]:
        raise ValueError("resolver output already contains a verification receipt")
    text = lock_data.decode("utf-8").rstrip() + "\n\n" + _RECEIPT_HEADER + "\n"
    for key in ("schema_version", "inputs_sha256", "python", "python_full", "mode", "hatch_version", "uv_version"):
        value = metadata[key]
        text += f"{key} = {value if isinstance(value, int) else _toml_quote(str(value))}\n"
    text += f"source_pins_json = {_toml_quote(json.dumps(metadata['source_pins'], sort_keys=True, separators=(',', ':')))}\n"
    text += f"effective_inputs_json = {_toml_quote(json.dumps(metadata['effective_inputs'], sort_keys=True, separators=(',', ':')))}\n"
    text += f"commands_json = {_toml_quote(json.dumps(metadata['commands'], sort_keys=True, separators=(',', ':')))}\n"
    return text.encode("utf-8")
def configure_source_handoff(
    handoff: Path | None, workspace: Path, pins: dict[str, dict[str, str]], env: dict[str, str]
) -> dict[str, str]:
    """Verify staged bundles and configure exact canonical-URL-to-mirror rewrites."""
    destination = workspace / "source-handoff"
    if handoff is not None:
        handoff = handoff.resolve()
        if not handoff.is_dir() or any(path.is_symlink() for path in handoff.rglob("*")):
            raise ValueError("source handoff must be a real directory without symlinks")
        shutil.copytree(handoff, destination)
    manifest_path = destination / "manifest.json"
    if not manifest_path.is_file():
        if pins:
            raise ValueError("required sibling sources have no verified Git bundle handoff")
        return env
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict):
        raise ValueError("invalid sibling-source handoff manifest")
    sources = manifest.get("sources")
    if manifest.get("schema_version") != 1 or not isinstance(sources, list):
        raise ValueError("invalid sibling-source handoff manifest")
    names = [item.get("name") for item in sources if isinstance(item, dict)]
    if len(names) != len(sources) or len(names) != len(set(names)):
        raise ValueError("source handoff contains malformed or duplicate source entries")
    if set(names) != set(pins):
        raise ValueError("sibling-source handoff does not match exact requested source set")
    allowed_files = {"manifest.json"}
    lines = []
    for name, pin in pins.items():
        _validate_source(name, pin["url"], pin["commit"])
        item = next(source for source in sources if source["name"] == name)
        if item.get("url") != pin["url"] or item.get("commit") != pin["commit"]:
            raise ValueError(f"staged source handoff does not match requested {name} pin")
        bundle_name = item.get("bundle")
        if not isinstance(bundle_name, str) or Path(bundle_name).name != bundle_name or not bundle_name.endswith(".bundle"):
            raise ValueError(f"invalid bundle path for {name}")
        allowed_files.add(bundle_name)
        bundle = destination / bundle_name
        if bundle.is_symlink() or not bundle.is_file() or _sha256(bundle.read_bytes()) != item.get("bundle_sha256"):
            raise ValueError(f"staged source bundle digest mismatch for {name}")
        mirror = workspace / "mirrors" / f"{name}.git"
        mirror.parent.mkdir(parents=True, exist_ok=True)
        _run(["git", "clone", "--bare", str(bundle), str(mirror)], cwd=workspace, env=env, stage=f"{name} bundle restore")
        _run(
            ["git", "--git-dir", str(mirror), "cat-file", "-e", f"{pin['commit']}^{{commit}}"],
            cwd=workspace, env=env, stage=f"{name} commit verification",
        )
        lines.extend((f'[url "{mirror.as_uri()}"]', f"    insteadOf = {pin['url']}"))
    if {path.name for path in destination.iterdir()} != allowed_files:
        raise ValueError("source handoff contains unmanifested files")
    (workspace / "gitconfig").write_text("\n".join(lines) + "\n", encoding="utf-8")
    env["GIT_CONFIG_GLOBAL"] = str(workspace / "gitconfig")
    return env


def _effective_lock_name(project: Path, env_name: str, env: dict[str, str]) -> str:
    python = shutil.which("python", path=env["PATH"])
    if python is None:
        raise RuntimeError("trusted Python is unavailable for Hatch lock filename resolution")
    script = """
import os
import sys
from hatch.cli.application import Application
from hatch.env.lock import resolve_lockfile_path
from hatch.project.core import Project
from hatch.utils.fs import Path as HatchPath

app = Application(lambda *args, **kwargs: None, verbosity=0, enable_color=False, interactive=False)
if not app.config_file.path.is_file():
    app.config_file.restore()
app.config_file.load()
app.data_dir = HatchPath(os.environ["HOME"]) / ".hatch" / "data"
app.cache_dir = HatchPath(os.environ["HOME"]) / ".cache"
app.env = sys.argv[2]
app.project = Project(HatchPath(sys.argv[1]))
app.project.set_app(app)
environment = app.project.get_environment(app.env)
path = resolve_lockfile_path(environment)
print(path.relative_to(environment.root).as_posix())
"""
    result = _run(
        [python, "-c", script, str(project), env_name],
        cwd=project,
        env=env,
        stage="Hatch resolved lock filename",
    )
    value = result.stdout.strip()
    name = Path(value)
    if not value or name.is_absolute() or ".." in name.parts or not name.name.startswith("pylock."):
        raise ValueError(f"Hatch resolved an invalid PEP 751 lock filename for {env_name!r}: {value!r}")
    return name.as_posix()

def _trusted_tool_path(tool_path: str | None) -> str:
    if tool_path:
        return tool_path
    return os.pathsep.join((str(Path(sys.executable).absolute().parent), "/usr/bin", "/bin"))


def _environment_path(env: dict[str, Any], project: Path, env_name: str) -> Path:
    configured = env.get("path")
    if not isinstance(configured, str) or not configured:
        raise ValueError(f"Hatch environment {env_name!r} has no configured path")
    scratch = project.resolve()
    rendered = configured.replace("{root}", str(scratch)).replace("{env_name}", env_name)
    if "{matrix:python}" in rendered:
        match = re.search(r"\.py(\d+\.\d+)$", env_name)
        if not match:
            raise ValueError(f"matrix Python value is unavailable for {env_name}")
        rendered = rendered.replace("{matrix:python}", match.group(1))
    path = Path(rendered)
    if not path.is_absolute():
        path = scratch / path
    path = path.resolve()
    try:
        path.relative_to(scratch)
    except ValueError as exc:
        raise ValueError(f"Hatch environment {env_name!r} path escapes its scratch project") from exc
    if path == scratch:
        raise ValueError(f"Hatch environment {env_name!r} path cannot be the scratch project root")
    return path


def _write_scratch_environment_options(
    project: Path, env_name: str, path: Path, uv_path: str, *, skip_install: bool = False
) -> None:
    """Set concrete tool paths and optional install suppression in the effective template table."""
    pyproject, hatch = _project_configs(project)
    envs = _hatch_envs(pyproject, hatch)
    table_name = re.sub(r"\.py\d+\.\d+$", "", env_name)
    while True:
        env = envs.get(table_name)
        if not isinstance(env, dict):
            raise ValueError(f"Hatch template {table_name!r} is not configured")
        template = env.get("template")
        if not template or template == table_name:
            break
        table_name = template

    candidates = [
        (project / "pyproject.toml", f"[tool.hatch.envs.{table_name}]"),
        (project / "hatch.toml", f"[envs.{table_name}]"),
    ]
    tables: list[tuple[Path, str, int, int, bool]] = []
    for config_path, header in candidates:
        if not config_path.is_file():
            continue
        lines = config_path.read_text(encoding="utf-8").splitlines()
        start = next((i for i, line in enumerate(lines) if line.strip() == header), None)
        if start is None:
            continue
        end = next(
            (i for i in range(start + 1, len(lines)) if lines[i].strip().startswith("[")),
            len(lines),
        )
        has_settings = any(re.match(r"\s*(path|uv-path)\s*=", line) for line in lines[start + 1:end])
        tables.append((config_path, header, start, end, has_settings))
    if not tables:
        raise ValueError(f"Hatch template table for {table_name!r} is unavailable")
    targets = [table for table in tables if table[4]]
    if not targets:
        targets = [next((table for table in reversed(tables) if table[0].name == "hatch.toml"), tables[0])]
    for config_path, header, start, end, _ in targets:
        lines = config_path.read_text(encoding="utf-8").splitlines()
        section = [
            line for line in lines[start + 1:end]
            if not re.match(r"\s*(path|uv-path)\s*=", line)
            and not (skip_install and re.match(r"\s*skip-install\s*=", line))
        ]
        updates = [f"path = {json.dumps(str(path))}", f"uv-path = {json.dumps(uv_path)}"]
        if skip_install:
            updates.append("skip-install = true")
        lines[start + 1:end] = [*updates, *section]
        config_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _copy_project_inputs(project: Path, scratch: Path) -> None:
    for name in ("pyproject.toml", "hatch.toml"):
        source = project / name
        if source.exists():
            shutil.copy2(source, scratch / name)



def generate_lock(
    project: Path,
    env_name: str,
    mode: str,
    output: Path,
    *,
    source_handoff: Path | None = None,
    tool_path: str | None = None,
    constraints: dict[str, str] | None = None,
    source_pins: dict[str, dict[str, str]] | None = None,
) -> dict:
    """Resolve one configured lane in scratch and write a receipt-bound PEP 751 lock."""
    if mode not in _MODES:
        raise ValueError(f"unsupported lock mode {mode!r}")
    if mode != "boundary" and constraints:
        raise ValueError("solver constraints are accepted only for boundary lanes")
    project, output = project.resolve(), output.resolve()
    pyproject, hatch = _project_configs(project)
    envs = _hatch_envs(pyproject, hatch)
    env_config = _effective_env(envs, env_name)
    pins = _all_source_pins(pyproject, env_config, source_pins)
    boundary_constraints = dict(sorted((constraints or {}).items()))
    trusted_path = _trusted_tool_path(tool_path)
    with tempfile.TemporaryDirectory(prefix="mountainash-lock-") as temporary:
        workspace = Path(temporary)
        scratch = workspace / "project"
        scratch.mkdir()
        _copy_project_inputs(project, scratch)
        _write_source_pins(scratch, env_name, pins)
        clean_env = installer_environment(workspace, trusted_path)
        configure_source_handoff(source_handoff, workspace, pins, clean_env)
        if mode == "boundary":
            if not boundary_constraints:
                raise ValueError("boundary resolution requires one explicit coordinate constraint")
            constraint_file = scratch / "boundary-constraints.txt"
            constraint_file.write_text(
                "".join(f"{name}=={version}\n" for name, version in boundary_constraints.items()),
                encoding="utf-8",
            )
            clean_env["UV_CONSTRAINT"] = str(constraint_file)
        hatch_version = _tool_version("hatch", scratch, clean_env)
        uv_version = _tool_version("uv", scratch, clean_env)
        requirements = _expanded_requirements(scratch, env_name, clean_env, workspace)
        effective = _effective_config(project, env_name, pins, mode, requirements)
        active_siblings = _active_sibling_requirements(
            requirements, pins, str(effective["python_target"])
        )
        effective["boundary_constraints"] = boundary_constraints
        metadata_input = _sha256(_canonical(effective))
        (scratch / "effective-requirements.in").write_text(requirements, encoding="utf-8")
        lock_name = _effective_lock_name(scratch, env_name, clean_env)
        compile_argv: list[str] = []
        if mode == "minimum":
            compile_argv = [
                "uv", "pip", "compile", "effective-requirements.in",
                "--resolution", "lowest-direct",
                "--python-version", str(effective["python_target"]),
                "--generate-hashes", "--output-file", lock_name,
            ]
            _run(compile_argv, cwd=scratch, env=clean_env, stage="lowest-direct compilation")
        else:
            resolver_lock_name = "pylock.resolved.toml"
            if mode == "sync":
                existing = project / lock_name
                if existing.is_file():
                    shutil.copy2(existing, scratch / resolver_lock_name)
            elif mode == "boundary":
                reference = project / "pylock.verify.toml"
                if not reference.is_file():
                    raise ValueError("boundary resolution requires the reference pylock.verify.toml")
                shutil.copy2(reference, scratch / resolver_lock_name)
            target_python = str(effective["python_target"])
            python_command = shutil.which(f"python{target_python}", path=trusted_path)
            uv_command = shutil.which("uv", path=trusted_path)
            if python_command is None or uv_command is None:
                raise RuntimeError("trusted Python and uv are required for Hatch lock generation")
            venv = _environment_path(env_config, scratch, env_name)
            _write_scratch_environment_options(scratch, env_name, venv, uv_command)
            venv.parent.mkdir(parents=True, exist_ok=True)
            _run(
                [python_command, "-m", "venv", "--without-pip", str(venv)],
                cwd=scratch, env=clean_env, stage="empty Hatch lock environment creation",
            )
            commands = _generate_with_hatch_locker(
                scratch, env_name, requirements.splitlines(), scratch / resolver_lock_name, mode == "candidate", clean_env
            )
            shutil.copy2(scratch / resolver_lock_name, scratch / lock_name)
        staged_lock = scratch / lock_name
        if not staged_lock.is_file():
            raise RuntimeError(f"resolver did not create configured PEP 751 lock {lock_name}")
        raw_lock = staged_lock.read_bytes()
        try:
            parsed_lock = tomllib.loads(raw_lock.decode("utf-8"))
        except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
            raise RuntimeError(f"resolver output is not a PEP 751 TOML lock: {exc}") from exc
        if not isinstance(parsed_lock.get("packages"), list):
            raise RuntimeError("resolver output does not contain PEP 751 package records")
        target_python = str(effective["python_target"])
        _validate_lock_sources(raw_lock, pins, active_siblings, str(effective["python_target"]))
        python_command = shutil.which(f"python{target_python}", path=trusted_path)
        if not python_command:
            raise RuntimeError(f"provisioned Python {target_python} is unavailable")
        python_info = _run(
            [python_command, "-c", "import sys; print(sys.executable); print('.'.join(map(str, sys.version_info[:3])))"],
            cwd=scratch, env=clean_env, stage="Python version capture",
        ).stdout.splitlines()
        if len(python_info) != 2:
            raise RuntimeError("could not capture the provisioned full Python version")
        if mode == "minimum":
            commands = [compile_argv]
        metadata = {
            "schema_version": _SCHEMA_VERSION,
            "inputs_sha256": metadata_input,
            "python": target_python,
            "python_full": python_info[1],
            "mode": mode,
            "hatch_version": hatch_version,
            "uv_version": uv_version,
            "source_pins": pins,
            "effective_inputs": effective,
            "commands": commands,
        }
        final_bytes = _append_receipt(raw_lock, metadata)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(final_bytes)
        retained_requirements = output.with_name(output.name + ".in")
        retained_requirements.write_text(requirements, encoding="utf-8")
        return {
            **metadata,
            "output": str(output),
            "lock_sha256": _sha256(final_bytes),
            "requirements": str(retained_requirements),
        }
def apply_lock(
    project: Path,
    env_name: str,
    lock: Path,
    *,
    source_handoff: Path | None = None,
    tool_path: str | None = None,
    source_pins: dict[str, dict[str, str]] | None = None,
) -> Path:
    """Create an isolated environment by syncing only the caller-supplied frozen lock."""
    project, lock = project.resolve(), lock.resolve()
    if not lock.is_file():
        raise ValueError(f"verification lock does not exist: {lock}")
    pyproject, hatch = _project_configs(project)
    envs = _hatch_envs(pyproject, hatch)
    env_config = _effective_env(envs, env_name)
    supplied = lock.read_bytes()
    before_digest = _sha256(supplied)
    receipt = _receipt(supplied)
    pins = _all_source_pins(pyproject, env_config, source_pins)
    saved_effective = json.loads(receipt.get("effective_inputs_json", "{}"))
    boundary_constraints = saved_effective.get("boundary_constraints", {})
    trusted_path = _trusted_tool_path(tool_path)
    with tempfile.TemporaryDirectory(prefix="mountainash-validate-") as temporary:
        validation_workspace = Path(temporary)
        expanded, _ = _expanded_inputs(project, env_name, pins, validation_workspace, trusted_path)
        current = _effective_config(project, env_name, pins, str(receipt.get("mode", "reference")), expanded)
    current["boundary_constraints"] = boundary_constraints
    if receipt.get("inputs_sha256") != _sha256(_canonical(current)):
        raise ValueError("stale verification lock: effective dependency inputs do not match receipt")
    if json.loads(receipt.get("source_pins_json", "{}")) != pins:
        raise ValueError("stale verification lock: requested source pins do not match receipt")
    active_siblings = _active_sibling_requirements(expanded, pins, str(current["python_target"]))
    _validate_lock_sources(supplied, pins, active_siblings, str(current["python_target"]))
    lock_name: str
    requested_python = str(receipt.get("python", ""))
    full_python = str(receipt.get("python_full", ""))
    if not requested_python or not full_python:
        raise ValueError("verification lock receipt omits requested full Python version")
    env_root = project / ".verification-envs"
    env_root.mkdir(parents=True, exist_ok=True)
    container = Path(tempfile.mkdtemp(prefix=f".apply-{env_name}-", dir=env_root))
    workspace = container / "workspace"
    workspace.mkdir()
    scratch = workspace / "project"
    scratch.mkdir()
    try:
        _copy_project_inputs(project, scratch)
        clean_env = installer_environment(workspace, trusted_path)
        lock_name = _effective_lock_name(scratch, env_name, clean_env)
        venv = _environment_path(env_config, scratch, env_name)
        uv_command = shutil.which("uv", path=trusted_path)
        if uv_command is None:
            raise RuntimeError("trusted uv is unavailable for frozen sync")
        _write_scratch_environment_options(scratch, env_name, venv, uv_command, skip_install=True)
        staged_lock = scratch / lock_name
        configure_source_handoff(source_handoff, workspace, pins, clean_env)
        staged_lock.parent.mkdir(parents=True, exist_ok=True)
        staged_lock.write_bytes(supplied)
        interpreter_command = shutil.which(f"python{requested_python}", path=trusted_path)
        if interpreter_command is None:
            raise RuntimeError(f"requested Python {requested_python} is not provisioned")
        python_info = _run(
            [interpreter_command, "-c", "import sys; print(sys.executable); print('.'.join(map(str, sys.version_info[:3])))"],
            cwd=scratch, env=clean_env, stage="requested Python discovery",
        ).stdout.splitlines()
        if len(python_info) != 2 or python_info[1] != full_python:
            raise RuntimeError(f"provisioned Python does not match recorded full version {full_python}")
        venv.parent.mkdir(parents=True, exist_ok=True)
        _run(
            [python_info[0], "-m", "venv", "--without-pip", str(venv)],
            cwd=scratch, env=clean_env, stage="isolated venv creation",
        )
        _run(["hatch", "-e", env_name, "dep", "sync"], cwd=scratch, env=clean_env, stage="frozen dependency sync")
        returned = venv / "bin" / "python"
        if not returned.is_file():
            returned = venv / "Scripts" / "python.exe"
        if not returned.is_file():
            raise RuntimeError("frozen sync completed without the configured environment interpreter")
        if _sha256(lock.read_bytes()) != before_digest or _sha256(staged_lock.read_bytes()) != before_digest:
            raise RuntimeError("frozen sync modified a supplied or staged lock")
        return returned
    except Exception:
        shutil.rmtree(container, ignore_errors=True)
        raise


def stage_sibling_sources(
    pins: dict,
    output: Path,
    *,
    git_askpass: Path | None = None,
    token_environment: str | None = None,
) -> dict:
    """Fetch allowlisted exact Git commits and export credential-free Git bundles."""
    normalized = _source_pins({}, pins)
    if not normalized:
        raise ValueError("at least one exact sibling source pin is required")
    if (git_askpass is None) != (token_environment is None):
        raise ValueError("credentialed source fetch requires both a trusted askpass helper and token variable name")
    if git_askpass is not None:
        git_askpass = git_askpass.resolve()
        if not git_askpass.is_file() or not os.access(git_askpass, os.X_OK):
            raise ValueError("Git askpass helper must be an executable trusted file")
    output = output.resolve()
    if output.exists():
        raise ValueError(f"source handoff output already exists: {output}")
    output.mkdir(parents=True, mode=0o700)
    sources = []
    try:
        fetch_home = output / ".fetch-home"
        fetch_home.mkdir(mode=0o700)
        environment = {
            "PATH": os.defpath,
            "HOME": str(fetch_home),
            "LANG": "C.UTF-8",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_TERMINAL_PROMPT": "0",
        }
        fetch_environment = dict(environment)
        if git_askpass is not None:
            token = os.environ.get(token_environment or "")
            if not token:
                raise ValueError(f"required scoped Git credential environment variable {token_environment!r} is absent")
            fetch_environment["GIT_ASKPASS"] = str(git_askpass)
            fetch_environment[token_environment] = token
        for name, pin in normalized.items():
            bare = output / f".{name}.git"
            bundle_name = f"{name}.bundle"
            _run(["git", "init", "--bare", "--template=/dev/null", str(bare)], cwd=output, env=environment, stage=f"{name} isolated repository init")
            _run(
                ["git", "--git-dir", str(bare), "-c", "core.hooksPath=/dev/null",
                 "-c", "credential.helper=", "-c", "protocol.file.allow=never",
                 "fetch", "--no-recurse-submodules", "--no-tags", pin["url"], pin["commit"]],
                cwd=output, env=fetch_environment, stage=f"{name} exact commit fetch",
            )
            tree = _run(
                ["git", "--git-dir", str(bare), "ls-tree", "-r", pin["commit"]],
                cwd=output, env=environment, stage=f"{name} source tree inspection",
            ).stdout
            if any(line.startswith("160000 commit ") for line in tree.splitlines()):
                raise ValueError(f"{name} commit contains gitlinks; stage its submodules through the trusted source allowlist")
            _run(
                ["git", "--git-dir", str(bare), "update-ref", "refs/heads/staged", pin["commit"]],
                cwd=output, env=environment, stage=f"{name} commit pin",
            )
            bundle = output / bundle_name
            _run(
                ["git", "--git-dir", str(bare), "bundle", "create", str(bundle), "refs/heads/staged"],
                cwd=output, env=environment, stage=f"{name} bundle export",
            )
            sources.append({
                "name": name, "url": pin["url"], "commit": pin["commit"],
                "bundle": bundle_name, "bundle_sha256": _sha256(bundle.read_bytes()),
            })
            shutil.rmtree(bare)
        shutil.rmtree(fetch_home)
        manifest = {"schema_version": 1, "sources": sources}
        manifest_path = output / "manifest.json"
        manifest_path.write_text(json.dumps(manifest, sort_keys=True, indent=2) + "\n", encoding="utf-8")
        if any(secret in manifest_path.read_text(encoding="utf-8") for secret in ("token", "password", "@")):
            raise ValueError("source manifest contains credential-like content")
        return manifest
    except Exception:
        shutil.rmtree(output, ignore_errors=True)
        raise

def _stage_cli() -> int:
    parser = argparse.ArgumentParser(prog="python -m scripts.verification.locks")
    commands = parser.add_subparsers(dest="command", required=True)
    stage = commands.add_parser("stage-siblings")
    stage.add_argument("--pins", type=Path, required=True)
    stage.add_argument("--output", type=Path, required=True)
    stage.add_argument("--git-askpass", type=Path)
    stage.add_argument("--token-environment")
    generate = commands.add_parser("generate-lock")
    generate.add_argument("--project", type=Path, required=True)
    generate.add_argument("--environment", required=True)
    generate.add_argument("--mode", choices=sorted(_MODES), required=True)
    generate.add_argument("--output", type=Path, required=True)
    generate.add_argument("--source-handoff", type=Path)
    generate.add_argument("--tool-path")
    generate.add_argument("--constraints-json", type=Path)
    generate.add_argument("--source-pins-json", type=Path)
    apply = commands.add_parser("apply-lock")
    apply.add_argument("--project", type=Path, required=True)
    apply.add_argument("--environment", required=True)
    apply.add_argument("--lock", type=Path, required=True)
    apply.add_argument("--source-handoff", type=Path)
    apply.add_argument("--tool-path")
    apply.add_argument("--source-pins-json", type=Path)
    args = parser.parse_args()
    source_pins_path = getattr(args, "source_pins_json", None)
    source_pins = json.loads(source_pins_path.read_text(encoding="utf-8")) if source_pins_path else None
    if args.command == "stage-siblings":
        pins = json.loads(args.pins.read_text(encoding="utf-8"))
        result = stage_sibling_sources(
            pins, args.output, git_askpass=args.git_askpass, token_environment=args.token_environment
        )
        print(json.dumps(result, sort_keys=True))
    elif args.command == "generate-lock":
        constraints = json.loads(args.constraints_json.read_text(encoding="utf-8")) if args.constraints_json else None
        result = generate_lock(
            args.project, args.environment, args.mode, args.output,
            source_handoff=args.source_handoff, tool_path=args.tool_path, constraints=constraints,
            source_pins=source_pins,
        )
        print(json.dumps(result, sort_keys=True))
    else:
        interpreter = apply_lock(
            args.project, args.environment, args.lock,
            source_handoff=args.source_handoff, tool_path=args.tool_path, source_pins=source_pins,
        )
        print(str(interpreter))
    return 0


if __name__ == "__main__":
    raise SystemExit(_stage_cli())
