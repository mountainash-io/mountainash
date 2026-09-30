"""Run one isolated dependency-verification lane and retain partial evidence."""
from __future__ import annotations

import argparse
import copy
import hashlib
import importlib.metadata
import importlib.util
import json
import os
import re
import platform
import email.parser
import zipfile
import subprocess
import sys
import tempfile
import tomllib
import traceback
import uuid
from pathlib import Path
from typing import Any

_STAGE_NAMES = ("resolve", "install", "import_smoke", "plugin_check")
_CONTROL = Path(__file__).resolve().parents[2]


def _json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(value, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def _digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _stage(stages: dict, name: str, status: str, reason: str | None = None) -> None:
    stages[name] = {"status": status, "reason": reason}


def _record_error(output: Path, stage: str, exc: BaseException) -> None:
    with (output / "runner-errors.jsonl").open("a", encoding="utf-8") as stream:
        stream.write(json.dumps({"stage": stage, "type": type(exc).__name__, "reason": str(exc)}, sort_keys=True) + "\n")
        stream.flush()
        os.fsync(stream.fileno())


def _clean_environment(output: Path) -> dict[str, str]:
    """Build an explicit local execution environment without inherited credentials."""
    env = {
        "PATH": os.pathsep.join((str(Path(sys.executable).absolute().parent), "/usr/bin", "/bin")),
        "HOME": str((output / "home").resolve()),
        "XDG_CACHE_HOME": str((output / "home" / ".cache").resolve()),
        "PYTHONNOUSERSITE": "1",
        "PIP_DISABLE_PIP_VERSION_CHECK": "1",
        "PIP_NO_INPUT": "1",
        "PIP_CONFIG_FILE": os.devnull,
        "UV_NO_PROGRESS": "1",
        "UV_NO_CONFIG": "1",
        "UV_PYTHON_DOWNLOADS": "never",
        "UV_CACHE_DIR": str((output / "uv-cache").resolve()),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": str((output / "home" / "gitconfig").resolve()),
        "GIT_TERMINAL_PROMPT": "0",
        "CI": "1",
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
    }
    Path(env["HOME"]).mkdir(parents=True, exist_ok=True)
    return env


def _load_control_module(name: str):
    if str(_CONTROL) not in sys.path:
        sys.path.insert(0, str(_CONTROL))
    return __import__(f"scripts.verification.{name}", fromlist=[name])


def _validate_descriptor(descriptor: dict, source: Path) -> None:
    if descriptor.get("schema_version") != 1:
        raise ValueError("descriptor schema_version must be 1")
    required = ("lane", "source_revision", "oracle_revision", "control_revision",
                "verification_revision", "run_id", "run_attempt", "python", "scope", "lock_source")
    missing = [key for key in required if key not in descriptor]
    if missing:
        raise ValueError(f"descriptor missing required fields: {', '.join(missing)}")
    if descriptor["lane"] not in {"reference", "minimum", "candidate", "boundary"}:
        raise ValueError("unsupported lane")
    if not isinstance(descriptor["run_attempt"], int) or descriptor["run_attempt"] < 1:
        raise ValueError("run_attempt must be a positive integer")
    if not source.is_dir():
        raise ValueError(f"source checkout does not exist: {source}")
    if descriptor["scope"] != "full" and not (
        isinstance(descriptor["scope"], list) and descriptor["scope"]
        and all(isinstance(label, str) and label for label in descriptor["scope"])
    ):
        raise ValueError("scope must be 'full' or a non-empty list of backend labels")
    lock = descriptor["lock_source"]
    if not isinstance(lock, dict) or not isinstance(lock.get("path"), str):
        raise ValueError("lock_source.path is required")
    lock_path = Path(lock["path"]).resolve()
    effective_lock = Path(lock.get("effective_path", lock["path"])).resolve()
    if not lock_path.is_file() or not effective_lock.is_file():
        raise ValueError("recorded original/effective lock path does not exist")
    if not lock.get("blob_sha") or not lock.get("original_digest") or not lock.get("effective_digest"):
        raise ValueError("lock_source requires blob_sha, original_digest and effective_digest")
    if _digest(lock_path) != lock["original_digest"]:
        raise ValueError("recorded lock original digest does not match")
    if _digest(effective_lock) != lock["effective_digest"]:
        raise ValueError("recorded effective lock digest does not match")
    if _git_revision(source) != descriptor["source_revision"]:
        raise ValueError("source checkout revision differs from descriptor")
    oracle_path = Path(descriptor.get("oracle_path", source)).resolve()
    if _git_revision(oracle_path) != descriptor["oracle_revision"]:
        raise ValueError("oracle checkout revision differs from descriptor")
    project = Path(descriptor.get("verification_path", lock_path.parent)).resolve()
    if _git_revision(project) != descriptor["verification_revision"]:
        raise ValueError("verification checkout revision differs from descriptor")
    if _git_revision(_CONTROL) != descriptor["control_revision"]:
        raise ValueError("control checkout revision differs from descriptor")
    blob = subprocess.run(
        ["git", "-C", str(project), "hash-object", str(lock_path)],
        check=True, capture_output=True, text=True,
    ).stdout.strip()
    if blob != lock["blob_sha"]:
        raise ValueError("recorded lock blob SHA does not match")


def _source_pins(project: Path, env_name: str, supplied: dict | None) -> dict:
    locks = _load_control_module("locks")
    pyproject = tomllib.loads((project / "pyproject.toml").read_text(encoding="utf-8"))
    hatch_path = project / "hatch.toml"
    hatch = tomllib.loads(hatch_path.read_text(encoding="utf-8")) if hatch_path.exists() else {}
    envs = dict(pyproject.get("tool", {}).get("hatch", {}).get("envs", {}))
    envs.update(hatch.get("envs", {}))
    selected = locks._effective_env(envs, env_name)
    return locks._source_pins(selected, supplied)


def _verify_handoff(descriptor: dict, pins: dict) -> Path | None:
    handoff = descriptor.get("source_handoff")
    if handoff is None:
        if pins:
            raise ValueError("locked sibling sources require a verified source_handoff")
        return None
    if not isinstance(handoff, dict) or not isinstance(handoff.get("path"), str):
        raise ValueError("source_handoff must contain a directory path")
    path = Path(handoff["path"]).resolve()
    manifest_path = path / "manifest.json"
    if not manifest_path.is_file() or _digest(manifest_path) != handoff.get("manifest_sha256"):
        raise ValueError("source handoff manifest digest does not match")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("schema_version") != 1 or handoff.get("run_id") != descriptor.get("run_id"):
        raise ValueError("source handoff schema/run binding does not match")
    if handoff.get("source_revision") != descriptor.get("source_revision"):
        raise ValueError("source handoff source binding does not match")
    return path


def _load_plugin(plugin_path: Path):
    unique = "ma_verification_outcomes_" + uuid.uuid4().hex
    spec = importlib.util.spec_from_file_location(unique, plugin_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load outcome plugin from {plugin_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[unique] = module
    spec.loader.exec_module(module)
    if not callable(getattr(module, "finalize_events", None)):
        raise RuntimeError("trusted outcome plugin has no finalize_events")
    return module


def _build_root_wheel(source: Path, output: Path, env: dict) -> Path:
    wheel_dir = output / "source-wheel"
    wheel_dir.mkdir(parents=True, exist_ok=True)
    log = output / "source-wheel-build.log"
    command = ["uv", "build", "--wheel", "--out-dir", str(wheel_dir), str(source)]
    with log.open("w", encoding="utf-8") as stream:
        result = subprocess.run(command, cwd=source, env=env, stdout=stream, stderr=subprocess.STDOUT)
    if result.returncode:
        raise RuntimeError(f"root wheel build failed ({result.returncode}); see {log.name}")
    wheels = sorted(wheel_dir.glob("*.whl"))
    if len(wheels) != 1:
        raise RuntimeError(f"root wheel build produced {len(wheels)} wheels")
    wheel = wheels[0]
    shutil.copy2(wheel, output / wheel.name)
    receipt = {"name": wheel.name, "path": wheel.name, "sha256": _digest(wheel),
               "source_revision": None, "build_command": command, "build_log": log.name}
    try:
        receipt["source_revision"] = _git_revision(source)
    except Exception:
        pass
    _json(output / "source-wheel.json", receipt)
    return wheel


def _git_revision(path: Path) -> str:
    result = subprocess.run(["git", "-C", str(path), "rev-parse", "HEAD"],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True)
    return result.stdout.strip()


def _install_root_wheel(wheel: Path, python: Path, source: Path, output: Path, env: dict) -> dict:
    log = output / "source-wheel-install.log"
    command = ["uv", "pip", "install", "--python", str(python), "--no-deps", str(wheel)]
    with log.open("w", encoding="utf-8") as stream:
        result = subprocess.run(command, cwd=output, env=env, stdout=stream, stderr=subprocess.STDOUT)
    if result.returncode:
        raise RuntimeError(f"root wheel install failed ({result.returncode}); see {log.name}")
    with zipfile.ZipFile(wheel) as archive:
        metadata_paths = [name for name in archive.namelist() if name.endswith(".dist-info/METADATA")]
        if len(metadata_paths) != 1:
            raise RuntimeError("source wheel must contain exactly one distribution metadata file")
        metadata = email.parser.BytesParser().parsebytes(archive.read(metadata_paths[0]))
    source_project = tomllib.loads((output / "source-project.toml").read_text(encoding="utf-8"))
    expected = source_project.get("project", {})
    project_name = expected.get("name")
    name = metadata.get("Name")
    version = metadata.get("Version")
    normalized = lambda value: value.lower().replace("_", "-").replace(".", "-")
    if not project_name or not name or not version or normalized(name) != normalized(project_name):
        raise RuntimeError("source wheel distribution metadata does not match project name")
    script = (
        "import importlib.metadata as m,json,sys;"
        f"d=m.distribution({name!r});"
        "import mountainash;"
        "print(json.dumps({'name':d.metadata['Name'],'version':d.version,'origin':mountainash.__file__,"
        "'metadata_root':str(d.locate_file('')),'files':[str(item) for item in (d.files or [])]}))"
    )
    observed = json.loads(subprocess.check_output([str(python), "-I", "-c", script], cwd=output, env=env, text=True))
    if normalized(observed["name"]) != normalized(project_name) or observed["version"] != version:
        raise RuntimeError("installed Mountainash distribution metadata does not match source wheel")
    origin = Path(observed["origin"]).resolve()
    metadata_root = Path(observed["metadata_root"]).resolve()
    if origin.is_relative_to(source.resolve()) or not origin.is_relative_to(metadata_root):
        raise RuntimeError("Mountainash import did not resolve to the installed source wheel")
    relative_origin = origin.relative_to(metadata_root).as_posix()
    if relative_origin not in observed["files"]:
        raise RuntimeError("installed distribution metadata does not own the imported Mountainash module")
    receipt = {**observed, "wheel": wheel.name, "wheel_sha256": _digest(wheel), "install_command": command}
    _json(output / "source-install.json", receipt)
    return receipt


def _run_import_smokes(python: Path, source: Path, scope: Any, output: Path, env: dict) -> list[str]:
    labels = [
        "polars", "polars-lazy", "pandas", "narwhals-polars", "narwhals-pandas",
        "ibis-duckdb", "ibis-polars", "ibis-sqlite", "narwhals-lazy",
    ] if scope == "full" else list(scope)
    allowed = {
        "polars", "polars-lazy", "pandas", "narwhals-polars", "narwhals-pandas",
        "ibis-duckdb", "ibis-polars", "ibis-sqlite", "narwhals-lazy",
    }
    unknown = sorted(set(labels) - allowed)
    if unknown:
        raise ValueError(f"unknown verification backend labels: {', '.join(unknown)}")
    script = r'''
import json,sys
labels=json.loads(sys.argv[1]); rows=[]
for label in labels:
    if label in {"polars","polars-lazy"}:
        import polars as pl
        relation=pl.DataFrame({"value":[1,2]})
        if label.endswith("lazy"): relation=relation.lazy()
        values=relation.collect()["value"].to_list() if label.endswith("lazy") else relation["value"].to_list()
    elif label == "pandas":
        import pandas as pd
        relation=pd.DataFrame({"value":[1,2]})
        values=list(relation["value"])
    elif label in {"narwhals-polars","narwhals-lazy"}:
        import narwhals as nw
        import polars as pl
        native=pl.DataFrame({"value":[1,2]})
        if label.endswith("lazy"): native=native.lazy()
        relation=nw.from_native(native)
        result=relation.select("value").to_native()
        values=result.collect()["value"].to_list() if label.endswith("lazy") else result["value"].to_list()
    elif label == "narwhals-pandas":
        import narwhals as nw
        import pandas as pd
        relation=nw.from_native(pd.DataFrame({"value":[1,2]}), eager_only=True)
        values=list(relation.select("value").to_native()["value"])
    elif label == "ibis-duckdb":
        import ibis
        relation=ibis.duckdb.connect(":memory:").create_table("verification_smoke", {"value":[1,2]})
        values=list(relation.execute()["value"])
    elif label == "ibis-polars":
        import ibis
        import polars as pl
        relation=ibis.polars.connect().create_table("verification_smoke", pl.DataFrame({"value":[1,2]}))
        values=list(relation.execute()["value"])
    elif label == "ibis-sqlite":
        import ibis
        relation=ibis.sqlite.connect(":memory:").create_table("verification_smoke", {"value":[1,2]})
        values=list(relation.execute()["value"])
    else:
        raise ValueError("unknown backend "+label)
    if values != [1,2]: raise AssertionError(f"{label} relation returned {values!r}")
    rows.append(label)
print(json.dumps(rows))
'''
    log = output / "import-smoke.log"
    with log.open("w", encoding="utf-8") as stream:
        result = subprocess.run(
            [str(python), "-c", script, json.dumps(labels)], cwd=source, env=env,
            stdout=stream, stderr=subprocess.STDOUT,
        )
    if result.returncode:
        raise RuntimeError(f"scoped backend import/relation smoke failed ({result.returncode}); see {log.name}")
    values = json.loads(log.read_text(encoding="utf-8").splitlines()[-1])
    _json(output / "import-smoke.json", {"backends": values, "scope": scope})
    return values


def _run_target(descriptor_path: Path, source: Path, output: Path, selected: dict,
                coordinates: list[dict], distribution_receipt: dict) -> int:
    descriptor = json.loads(descriptor_path.read_text(encoding="utf-8"))
    env = _clean_environment(output)
    python = Path(descriptor["environment_python"])
    oracle_root = Path(descriptor.get("oracle_path", str(source))).resolve()
    if not oracle_root.is_dir():
        raise FileNotFoundError(f"oracle checkout not found: {oracle_root}")
    env["MA_BACKEND_SCOPE"] = "full" if descriptor["scope"] == "full" else ",".join(descriptor["scope"])
    plugin_path = _CONTROL / "tests" / "plugins" / "outcome_classes.py"
    plugin = _load_plugin(plugin_path)
    environment_script = (
        "import json,platform,importlib.metadata as m;"
        "print(json.dumps({'python':platform.python_version(),'distributions':"
        "{d.metadata['Name'].lower().replace('_','-'):d.version for d in m.distributions()}}))"
    )
    observed = json.loads(subprocess.check_output(
        [str(python), "-I", "-c", environment_script], cwd=output, env=env, text=True
    ))
    _json(output / "installed-distributions.json", observed)
    normalized_name = distribution_receipt["name"].lower().replace("_", "-")
    if distribution_receipt["version"] != observed["distributions"].get(normalized_name):
        raise RuntimeError("installed source distribution was not observed in selected interpreter")
    if coordinates:
        coordinates = list(coordinates)
    _json(output / "child-input.json", {"selected": selected, "coordinates": coordinates})
    import pytest
    _json(output / "verification-setup.json", descriptor.get("verification_setup", {"required_failures": []}))
    args = ["-p", "pytest_timeout", "--timeout", "300",
            "-c", str(oracle_root / "pytest.ini"), "--rootdir", str(oracle_root),
            "--verification-output", str(output / "events.jsonl"),
            "--verification-oracle-root", str(oracle_root),
            "--verification-setup", str(output / "verification-setup.json"),
            "--junitxml", str(output / "junit.xml")]
    if descriptor["scope"] != "full":
        args.extend(["--verification-backends", ",".join(descriptor["scope"])])
    args.append(str(oracle_root / "tests"))
    sys.path[:] = [
        entry for entry in sys.path
        if not Path(entry or os.curdir).resolve().is_relative_to(_CONTROL)
    ]
    previous_cwd = Path.cwd()
    try:
        os.chdir(oracle_root)
        status = pytest.main(args, plugins=[plugin])
        exit_status = int(status)
        interrupted = None
    except KeyboardInterrupt:
        exit_status = 2
        interrupted = "keyboard_interrupt"
    finally:
        os.chdir(previous_cwd)
    events = _read_events(output / "events.jsonl")
    outcomes = plugin.finalize_events(events, exit_status, interrupted)
    outcomes.update({
        "stages": json.loads((output / "stages.json").read_text(encoding="utf-8")),
        "pytest_exit_status": outcomes.get("exit_status", exit_status),
        "complete": not bool(outcomes.get("incomplete", True) or interrupted),
    })
    _json(output / "outcomes.json", outcomes)
    _json(output / "pytest-status.json", {
        "pytest_exit_status": outcomes["pytest_exit_status"], "interrupted": interrupted,
    })
    return exit_status


def _child_main(descriptor_path: Path, source: Path, output: Path) -> int:
    descriptor = json.loads(descriptor_path.read_text(encoding="utf-8"))
    selected = json.loads((output / "selected-artifacts.json").read_text(encoding="utf-8"))
    coordinates = json.loads((output / "coordinates.json").read_text(encoding="utf-8"))
    receipt = json.loads((output / "source-install.json").read_text(encoding="utf-8"))
    try:
        return _run_target(descriptor_path, source, output, selected, coordinates, receipt)
    except KeyboardInterrupt:
        _json(output / "pytest-status.json", {"pytest_exit_status": None, "interrupted": "keyboard_interrupt"})
        raise


def _generate_boundary_plan(source: Path, descriptor: dict, output: Path, env: dict, tool_path: str) -> dict:
    if not isinstance(descriptor.get("reference_environment"), dict):
        raise ValueError("boundary lane requires a captured reference_environment")
    request = output / "boundary-request.json"
    _json(request, descriptor)
    script = r'''
import copy,json,os,subprocess,sys,tempfile
from pathlib import Path
source=Path(sys.argv[1]); control=Path(sys.argv[2]); request=Path(sys.argv[3]); tool_path=sys.argv[4]
sys.path[:0]=[str(control),str(source/"src")]
descriptor=json.loads(request.read_text())
os.environ["MA_VERIFICATION_SOURCE_REVISION"]=descriptor["source_revision"]
from scripts.verification import boundaries
inventory=boundaries.inventory()
ref=descriptor.get("declaration_ref")
coordinate=descriptor.get("coordinate")
if not isinstance(ref,dict) or not isinstance(coordinate,dict):
    raise ValueError("boundary descriptor requires complete declaration_ref and coordinate")
record=next((row for row in inventory if row["identity"]==ref or row["identity_id"]==ref.get("identity_id")),None)
if record is None: raise ValueError("requested boundary declaration is absent from source catalogue")
if coordinate.get("kind") not in {"package","engine"} or not coordinate.get("name"):
    raise ValueError("boundary coordinate must identify a supported package or engine")
discovery_record=copy.deepcopy(record)
if discovery_record.get("applicability") is not None:
    regions=[]
    for region in discovery_record["applicability"]["regions"]:
        constraints=[row for row in region["constraints"]
                     if row["kind"]==coordinate["kind"] and row["name"]==coordinate["name"]]
        if constraints: regions.append({"id":region["id"],"constraints":constraints})
    discovery_record["applicability"]={"regions":regions}
releases=boundaries.discover_releases([discovery_record])
if coordinate["kind"]=="engine":
    key=f'{coordinate["kind"]}:{coordinate["name"]}'
    entry=releases["coordinates"].get(key,{})
    candidates=entry.get("distribution_candidates",[])
    if entry.get("status")=="provider_acquisition_required" and candidates:
        def acquire_candidate(distribution, version):
            with tempfile.TemporaryDirectory(prefix="ma-engine-provider-") as temporary:
                root=Path(temporary)/"env"
                python=root/("Scripts/python.exe" if os.name=="nt" else "bin/python")
                uv=__import__("shutil").which("uv",path=tool_path)
                if not uv: raise FileNotFoundError("trusted uv executable unavailable")
                provider_env=dict(os.environ,UV_CACHE_DIR=str(Path(request.parent)/"uv-cache"))
                subprocess.run([uv,"venv","--python",sys.executable,str(root)],env=provider_env,
                               stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True,timeout=300)
                subprocess.run([uv,"pip","install","--python",str(python),"--no-deps","--only-binary=:all:",
                                f"{distribution}=={version}"],env=provider_env,
                               stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True,timeout=300)
                result=subprocess.check_output(
                    [str(python),"-I","-c","import duckdb; print(duckdb.sql('SELECT version()').fetchone()[0])"],
                    env=provider_env,stderr=subprocess.DEVNULL,text=True,timeout=60)
                return result.strip()
        acquired=boundaries.acquire_engine_releases(coordinate["name"],candidates,acquire_candidate)
        releases["coordinates"][key]={**entry,**acquired,"excluded":entry.get("excluded",[])}
environment=boundaries.environment_from_dict(descriptor["reference_environment"])
plan=boundaries.plan_boundaries([record],environment,releases,descriptor["source_revision"])
print(json.dumps({"inventory":inventory,"record":record,"releases":releases,"plan":plan},sort_keys=True))
'''
    log = output / "boundary-discovery.log"
    with log.open("w", encoding="utf-8") as stream:
        result = subprocess.run(
            [sys.executable, "-c", script, str(source), str(_CONTROL), str(request), tool_path],
            cwd=output, env=env, stdout=stream, stderr=subprocess.STDOUT,
        )
    if result.returncode:
        raise RuntimeError(f"boundary inventory/discovery failed ({result.returncode}); see {log.name}")
    generated = json.loads(log.read_text(encoding="utf-8").splitlines()[-1])
    manifest = {
        "schema_version": 1, "source_revision": descriptor["source_revision"],
        "declarations": generated["inventory"], "requested_declaration": generated["record"],
        "requested_coordinate": descriptor["coordinate"], "releases": generated["releases"],
        "requested_plan": generated["plan"],
    }
    _json(output / "boundary-manifest.json", manifest)
    return manifest

def _materialize_preplanned_boundary(source_revision: str, descriptor: dict, output: Path) -> dict:
    pair = descriptor.get("boundary_pair")
    if not isinstance(pair, dict) or pair.get("pair_id") != descriptor.get("pair_id"):
        raise ValueError("preplanned boundary descriptor must carry its exact complete pair")
    if pair.get("source_revision") != source_revision:
        raise ValueError("preplanned boundary pair belongs to a different source revision")
    if pair.get("reference_environment") != descriptor.get("reference_environment"):
        raise ValueError("preplanned boundary reference environment differs from its pair")
    manifest = {
        "schema_version": 1,
        "source_revision": source_revision,
        "declarations": [{
            "identity": pair.get("declaration"),
            "identity_id": pair.get("identity_id"),
            "source_revision": pair.get("source_revision"),
        }],
        "requested_declaration": pair.get("declaration"),
        "requested_coordinate": pair.get("coordinate"),
        "releases": {"coordinates": {}},
        "requested_plan": {
            "schema_version": 1,
            "source_revision": source_revision,
            "declarations": [pair.get("declaration")],
            "pairs": [pair],
            "dispositions": [],
            "candidates_considered": [],
        },
    }
    _json(output / "boundary-manifest.json", manifest)
    return manifest



def run_requested_lane(descriptor: dict, descriptor_path: Path, source: Path, output: Path, stages: dict) -> None:
    evidence = _load_control_module("evidence")
    locks = _load_control_module("locks")
    env_name = descriptor.get("env_name", "verify")
    lock = Path(descriptor["lock_source"].get("effective_path", descriptor["lock_source"]["path"])).resolve()
    if not (source / "pyproject.toml").is_file():
        raise FileNotFoundError(f"source project configuration not found: {source}")
    project = output / "installer" / "verification-project"
    project.mkdir(parents=True, exist_ok=True)
    for config_name in ("pyproject.toml", "hatch.toml"):
        config = source / config_name
        if config.is_file():
            shutil.copy2(config, project / config_name)
    replay_project = output / "replay-project"
    replay_project.mkdir(parents=True, exist_ok=True)
    for config_name in ("pyproject.toml", "hatch.toml"):
        config = project / config_name
        if config.is_file():
            shutil.copy2(config, replay_project / config_name)
    pins = _source_pins(source, env_name, descriptor.get("source_pins"))
    handoff_path = _verify_handoff(descriptor, pins)
    tool_path = os.pathsep.join((str(Path(sys.executable).absolute().parent), "/usr/bin", "/bin"))
    env = locks.installer_environment(output / "installer", tool_path)
    install_pins = dict(pins)
    if descriptor["lane"] == "boundary":
        _json(output / "base-effective-inputs.json", locks.effective_inputs(project, env_name, pins, tool_path=tool_path))
        if descriptor.get("boundary_pair") is not None:
            manifest = _materialize_preplanned_boundary(descriptor["source_revision"], descriptor, output)
        else:
            manifest = _generate_boundary_plan(source, descriptor, output, env, tool_path)
        plan = manifest["requested_plan"]
        pair_id = descriptor.get("pair_id")
        pairs = [pair for pair in plan["pairs"] if pair["pair_id"] == pair_id]
        if not pairs:
            statuses = manifest["releases"].get("coordinates", {}).values()
            unavailable = any(row.get("status") == "inconclusive" for row in statuses)
            reason = "requested boundary discovery unavailable" if unavailable else "requested boundary pair is absent"
            _stage(stages, "resolve", "inconclusive" if unavailable else "failed", reason)
            _json(output / "stages.json", stages)
            raise ValueError(reason)
        pair = pairs[0]
        side = descriptor.get("side")
        if side not in {"inside", "outside"}:
            raise ValueError("boundary descriptor requires inside/outside side")
        release = pair[f"{side}_release"]
        coordinate = pair["coordinate"]
        constraints: dict[str, str] = {}
        boundary_source_pins: dict[str, dict[str, str]] = {}
        if coordinate["kind"] == "engine":
            overrides = pair.get("distribution_overrides", {}).get(side)
            if isinstance(overrides, dict) and {"distribution", "version"} <= overrides.keys():
                overrides = {overrides["distribution"]: overrides["version"]}
            if not isinstance(overrides, dict) or not overrides:
                raise ValueError("engine boundary has no verified distribution override")
            constraints.update({name: str(version) for name, version in overrides.items()})
        elif pair.get("source") == "exact-tagged-commit":
            tagged = next(
                (row for row in pair.get("tagged_releases", [])
                 if row.get("version") == release and row.get("commit")),
                None,
            )
            if not tagged:
                raise ValueError("sibling boundary release has no exact tagged commit")
            normalized_name = coordinate["name"].lower().replace("_", "-").replace(".", "-")
            repository = locks._SIBLINGS.get(normalized_name)
            if not repository:
                raise ValueError("sibling boundary source URL is not in the trusted allowlist")
            boundary_source_pins[normalized_name] = {"url": repository, "commit": tagged["commit"]}
            constraints[normalized_name] = release.removeprefix("v")
        else:
            constraints[coordinate["name"]] = str(release)
        if pair.get("source") == "exact-tagged-commit" and descriptor.get("boundary_pair") is not None:
            supplied_pin = pins.get(normalized_name)
            if supplied_pin != boundary_source_pins[normalized_name]:
                raise ValueError("side source handoff pin does not match the exact Task4 tagged pair")
        install_pins.update(boundary_source_pins)
        _json(output / "effective-inputs.json", locks.effective_inputs(project, env_name, install_pins, tool_path=tool_path))
        generated_lock = output / f"pylock-boundary-{pair_id}-{side}.toml"
        generated_receipt = locks.generate_lock(
            project, env_name, "boundary", generated_lock,
            source_handoff=handoff_path, tool_path=tool_path,
            constraints=constraints, source_pins=install_pins,
        )
        lock = generated_lock
        _json(output / "boundary-lock.json", {
            **generated_receipt, "path": str(lock), "sha256": _digest(lock),
            "base_lock_sha256": descriptor["lock_source"]["original_digest"],
        })
        _json(output / "requested-boundary.json", {
            "pair_id": pair_id, "side": side, "pair": pair,
            "actual_match": descriptor.get("actual_match"),
            "solver_diff": descriptor.get("solver_diff"),
        })
        _stage(stages, "resolve", "ok")
        _json(output / "stages.json", stages)
    else:
        _stage(stages, "resolve", "not_run", "ordinary lanes use their recorded immutable lock")
        _json(output / "stages.json", stages)

        requested_python = str(descriptor["python"])
        lock_metadata = tomllib.loads(lock.read_text(encoding="utf-8"))["tool"]["mountainash-verification"]
        if requested_python != str(lock_metadata["python"]):
            raise ValueError("descriptor Python target differs from recorded lock target")
        python_command = shutil.which(f"python{requested_python}", path=tool_path)
        uv = shutil.which("uv", path=tool_path)
        if not python_command or not uv:
            raise RuntimeError(f"provisioned Python {requested_python} or uv is unavailable")
        selection_env = output / "installer" / "artifact-selection"
        subprocess.run([uv, "venv", "--python", python_command, str(selection_env)],
                       cwd=output, env=env, check=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        selection_python = selection_env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        selected = evidence.select_artifacts(lock, selection_python, output, handoff=handoff_path)
        python = locks.apply_lock(
            project, env_name, output / "pylock.effective.toml",
            source_handoff=handoff_path, tool_path=tool_path, source_pins=install_pins,
        )
        (output / "source-project.toml").write_bytes((source / "pyproject.toml").read_bytes())
        source_wheel = _build_root_wheel(source, output, env)
        root_entry = _install_root_wheel(source_wheel, python, source, output, env)
        root_entry["source_revision"] = descriptor["source_revision"]
        source_receipt = json.loads((output / "source-install.json").read_text(encoding="utf-8"))
        source_receipt["source_revision"] = descriptor["source_revision"]
        source_receipt["origin"] = str(Path(source_receipt["origin"]).resolve())
        _json(output / "source-install.json", source_receipt)
        selected["packages"].append({
            "name": root_entry["name"], "version": root_entry["version"],
            "source": {"url": f"source-wheel://{source_wheel.name}", "sha256": root_entry["wheel_sha256"]},
            "artifact": source_wheel.name, "is_root": True,
        })
        _json(output / "selected-artifacts.json", selected)
        _stage(stages, "install", "ok")
        _json(output / "stages.json", stages)

        selected_backends = _run_import_smokes(python, source, descriptor["scope"], output, env)
        coordinates = _capture_coordinates(python, selected_backends, selected, source, output, env)
        _json(output / "coordinates.json", coordinates)
        observation_source = Path(descriptor.get("oracle_path", str(source))).resolve()
        observation_count = _require_observations(
            python, observation_source, selected_backends, coordinates, descriptor["source_revision"], output, env
        )
        _json(output / "required-observations.json", {"checked_declarations": observation_count})
        _stage(stages, "import_smoke", "ok")
        _json(output / "stages.json", stages)

        plugin = _CONTROL / "tests" / "plugins" / "outcome_classes.py"
        if not plugin.is_file():
            raise FileNotFoundError("trusted outcome plugin is unavailable")
        _verify_plugins(python, plugin, output, source, env, descriptor.get("required_plugins", []))
        _stage(stages, "plugin_check", "ok")
        _json(output / "stages.json", stages)
        child_descriptor = {**descriptor, "environment_python": str(python)}
        _json(output / "child-descriptor.json", child_descriptor)
        command = [
            str(python), str(Path(__file__).resolve()), "--child", "--descriptor",
            str(output / "child-descriptor.json"), "--source", str(source), "--output", str(output),
        ]
        child_env = dict(env)
        child_env["MA_BACKEND_SCOPE"] = (
            "full" if descriptor["scope"] == "full" else ",".join(descriptor["scope"])
        )
        log = output / "child-run.log"
        with log.open("w", encoding="utf-8") as stream:
            child = subprocess.run(command, cwd=source, env=child_env, stdout=stream, stderr=subprocess.STDOUT)
        _json(output / "child-process.json", {"command": command, "returncode": child.returncode})
        if child.returncode and not (output / "outcomes.json").is_file():
            raise RuntimeError(f"target child failed before finalizing outcomes ({child.returncode}); see {log.name}")


def _capture_coordinates(python: Path, backends: list[str], selected: dict, source: Path, output: Path, env: dict) -> list[dict]:
    script = r'''
import importlib.metadata as m,json,platform,sqlite3
rows=[]
for d in m.distributions():
    n=d.metadata.get("Name")
    if n: rows.append({"kind":"package","name":n,"version":d.version})
rows.extend([
 {"kind":"interpreter","name":"python","version":platform.python_version()},
 {"kind":"interpreter","name":"implementation","version":platform.python_implementation()},
 {"kind":"platform","name":"system","version":platform.system()},
 {"kind":"platform","name":"release","version":platform.release()},
 {"kind":"platform","name":"machine","version":platform.machine()},
 {"kind":"engine","name":"sqlite","version":sqlite3.sqlite_version},
])
try:
 import duckdb
 rows.append({"kind":"engine","name":"duckdb","version":duckdb.sql("SELECT version()").fetchone()[0]})
except ImportError: pass
print(json.dumps(rows))
'''
    return json.loads(subprocess.check_output([str(python), "-I", "-c", script], cwd=source, env=env, text=True))


def _require_observations(python: Path, source: Path, backends: list[str], coordinates: list[dict],
                         source_revision: str, output: Path, env: dict) -> int:
    fixture = source / "tests" / "fixtures" / "capability_observations.py"
    if not fixture.is_file():
        raise RuntimeError("target capability observation checker is unavailable")
    script = r'''
import importlib.util,json,sys
from pathlib import Path
control=Path(sys.argv[0]); fixture=Path(sys.argv[1])
sys.path.insert(0,str(control))
from scripts.verification import boundaries
spec=importlib.util.spec_from_file_location("ma_capability_observation_checker",fixture)
checker=importlib.util.module_from_spec(spec);spec.loader.exec_module(checker)
inventory=boundaries.inventory()
selected=json.loads(sys.argv[2])
families={("polars" if label.startswith("polars") else
           "narwhals" if label.startswith("narwhals") else
           "ibis" if label.startswith("ibis") else label)
          for label in selected}
env=boundaries.environment_from_dict({"coordinates":json.loads(sys.argv[3])})
checked=0
for record in inventory:
    backend=str(record["scope"]["backend"]).lower()
    if backend not in families: continue
    claim=boundaries.deserialize_applicability(record.get("applicability"))
    checker.require_observations(claim,env)
    checked+=1
print(json.dumps({"checked":checked,"source_revision":sys.argv[4]}))
'''
    child_env = dict(env, MA_VERIFICATION_SOURCE_REVISION=source_revision)
    command = [
        str(python), "-c", script, str(_CONTROL), str(fixture), json.dumps(backends),
        json.dumps(coordinates), source_revision,
    ]
    log = output / "observation-check.log"
    with log.open("w", encoding="utf-8") as stream:
        result = subprocess.run(command, cwd=source, env=child_env, stdout=stream, stderr=subprocess.STDOUT)
    if result.returncode:
        raise RuntimeError(f"required capability observations are unavailable ({result.returncode}); see {log.name}")
    return int(json.loads(log.read_text(encoding="utf-8").splitlines()[-1])["checked"])




def _verify_plugins(python: Path, plugin_path: Path, output: Path, source: Path, env: dict,
                    required_plugins: list[str]) -> None:
    script = r'''
import importlib.util,json,sys
from _pytest.config import PytestPluginManager
pm=PytestPluginManager()
pm.import_plugin("pytest_timeout")
if pm.get_plugin("pytest_timeout") is None: raise RuntimeError("pytest-timeout is not active")
for name in json.loads(sys.argv[1]):
    pm.import_plugin(name)
spec=importlib.util.spec_from_file_location("ma_probe_outcome",sys.argv[0])
mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)
if not callable(getattr(mod,"finalize_events",None)): raise RuntimeError("outcome plugin is not active")
if not any(callable(getattr(mod,name,None)) for name in ("pytest_runtest_logreport","pytest_sessionfinish")):
    raise RuntimeError("outcome plugin exposes no pytest event hooks")
print(json.dumps({"timeout":True,"outcome":True,"required_plugins":json.loads(sys.argv[1])}))
'''
    log = output / "plugin-check.log"
    with log.open("w", encoding="utf-8") as stream:
        result = subprocess.run(
            [str(python), "-c", script, str(plugin_path), json.dumps(required_plugins)],
            cwd=source, env=env, stdout=stream, stderr=subprocess.STDOUT,
        )
    if result.returncode:
        raise RuntimeError(f"required pytest plugins are not active ({result.returncode}); see {log.name}")
    _json(output / "plugin-check.json", json.loads(log.read_text(encoding="utf-8").splitlines()[-1]))


def _failure_stage(stages: dict, descriptor: dict) -> str | None:
    if descriptor.get("lane") == "boundary" and stages["resolve"]["status"] == "not_run":
        return "resolve"
    for name in ("install", "import_smoke", "plugin_check"):
        if stages[name]["status"] == "not_run":
            return name
    return None


def _read_events(path: Path) -> list[dict]:
    events = []
    if not path.is_file():
        return events
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(item, dict):
                events.append(item)
    return events


def finalize_available_bundle(output: Path, descriptor: dict, stages: dict, error: BaseException | None = None) -> None:
    if error is not None:
        stage = _failure_stage(stages, descriptor)
        if stage:
            _stage(stages, stage, "failed", f"{type(error).__name__}: {error}")
        _record_error(output, stage or "pytest", error)
    _json(output / "stages.json", stages)
    outcomes_path = output / "outcomes.json"
    if outcomes_path.exists():
        outcomes = json.loads(outcomes_path.read_text(encoding="utf-8"))
    else:
        events = _read_events(output / "events.jsonl")
        status_path = output / "pytest-status.json"
        status_record = json.loads(status_path.read_text(encoding="utf-8")) if status_path.is_file() else {}
        process_record_path = output / "child-process.json"
        process_record = json.loads(process_record_path.read_text(encoding="utf-8")) if process_record_path.is_file() else {}
        interrupted = status_record.get("interrupted")
        pytest_status = status_record.get("pytest_exit_status")
        if pytest_status is None and (error is not None or process_record.get("returncode", 0) != 0):
            interrupted = interrupted or "pytest_process_interrupted"
        try:
            plugin_path = _CONTROL / "tests" / "plugins" / "outcome_classes.py"
            plugin = _load_plugin(plugin_path)
            outcomes = plugin.finalize_events(events, pytest_status, interrupted)
            pytest_status = outcomes.get("exit_status", pytest_status)
        except Exception as exc:
            _record_error(output, "partial_outcome_recovery", exc)
            outcomes = {
                "schema_version": 1, "outcomes": {}, "totals": {}, "exclusions": [],
                "configuration_errors": [], "exit_status": pytest_status,
                "incomplete": True, "interrupted": interrupted,
            }
        outcomes["complete"] = not bool(outcomes.get("incomplete", True) or interrupted)
        outcomes["pytest_exit_status"] = pytest_status
        outcomes["interruption_reason"] = interrupted
        _json(outcomes_path, outcomes)
    outcomes["stages"] = stages
    _json(outcomes_path, outcomes)
    evidence = _load_control_module("evidence")
    manifest = None
    try:
        if (output / "selected-artifacts.json").is_file() and (output / "coordinates.json").is_file():
            selected = json.loads((output / "selected-artifacts.json").read_text(encoding="utf-8"))
            coordinates = json.loads((output / "coordinates.json").read_text(encoding="utf-8"))
            child_descriptor = output / "child-descriptor.json"
            python_path = Path(json.loads(child_descriptor.read_text()).get("environment_python", "")) if child_descriptor.is_file() else None
            if python_path and python_path.is_file():
                script = (
                    "import json,sys;sys.path.insert(0," + repr(str(_CONTROL)) +
                    ");from scripts.verification.evidence import capture_environment;print(json.dumps(capture_environment("
                    + repr(selected) + "," + repr(coordinates) + ")))"
                )
                env = _clean_environment(output)
                manifest = json.loads(subprocess.check_output(
                    [str(python_path), "-I", "-c", script], cwd=output, env=env, text=True
                ))
                _json(output / "environment.json", manifest)
    except Exception as exc:
        _record_error(output, "finalize", exc)
    for transient in ("installer", "uv-cache", "home", "source-wheel"):
        shutil.rmtree(output / transient, ignore_errors=True)
    try:
        if all(key in descriptor for key in ("lane", "source_revision", "run_id", "run_attempt")):
            evidence.write_bundle(output, descriptor, manifest, outcomes)
        else:
            raise ValueError("insufficient immutable descriptor identity to finalize evidence bundle")
    except Exception as exc:
        _record_error(output, "finalize_bundle", exc)
        _json(output / "bundle-finalization-error.json", {"type": type(exc).__name__, "reason": str(exc)})


def _run_boundary_batch(args: argparse.Namespace, batch: dict, source: Path, output: Path) -> int:
    output.mkdir(parents=True, exist_ok=True)
    _json(output / "batch-request.json", {
        "schema_version": batch.get("schema_version"),
        "run_id": batch.get("run_id"),
        "run_attempt": batch.get("run_attempt"),
        "source_revision": batch.get("source_revision"),
        "pair_ids": [pair.get("pair_id") for pair in batch.get("pairs", []) if isinstance(pair, dict)],
    })
    result_path = output / "boundary-batch-result.json"
    results = []
    aggregate_code = 0
    try:
        pairs = batch.get("pairs")
        if not isinstance(pairs, list):
            raise ValueError("boundary batch must contain a Task4 pair list")
        if not pairs:
            _json(result_path, {
                "schema_version": 1, "run_id": batch.get("run_id"),
                "run_attempt": batch.get("run_attempt"), "source_revision": batch.get("source_revision"),
                "status": "unpairable", "reason": batch.get("boundary_disposition"),
                "pairs": [], "returncode": 0,
            })
            return 0
        pair_handoffs = batch.get("pair_handoffs", {})
        descriptor_dir = output / "batch-descriptors"
        descriptor_dir.mkdir(parents=True, exist_ok=True)
        for pair in pairs:
            if not isinstance(pair, dict) or not isinstance(pair.get("pair_id"), str):
                raise ValueError("boundary batch contains an invalid Task4 pair")
            pair_id = pair["pair_id"]
            if re.fullmatch(r"[0-9a-f]{64}", pair_id) is None:
                raise ValueError("boundary pair_id must be a full lowercase SHA-256")
            pair_result = {"pair_id": pair_id, "sides": {}}
            handoffs = pair_handoffs.get(pair_id, {})
            for side in ("inside", "outside"):
                handoff_data = handoffs.get(side, {})
                side_descriptor = copy.deepcopy(batch)
                for key in ("pairs", "pair_handoffs"):
                    side_descriptor.pop(key, None)
                lock_source = dict(side_descriptor["lock_source"])
                if "path" not in lock_source and isinstance(lock_source.get("lock_path"), str):
                    lock_source["path"] = lock_source["lock_path"]
                side_descriptor["lock_source"] = lock_source
                side_descriptor["lane"] = "boundary"
                side_descriptor["pair_id"] = pair_id
                side_descriptor["side"] = side
                side_descriptor["boundary_pair"] = copy.deepcopy(pair)
                side_descriptor["reference_environment"] = copy.deepcopy(pair["reference_environment"])
                side_descriptor["scope"] = list(pair.get("backends", batch.get("scope", [])))
                side_descriptor["python"] = str(batch["python"])
                side_descriptor["env_name"] = str(lock_source.get("env_name", batch.get("env_name", "verify")))
                side_descriptor["source_pins"] = copy.deepcopy(handoff_data.get("source_pins", {}))
                source_handoff = handoff_data.get("source_handoff", batch.get("source_handoff"))
                if source_handoff is not None:
                    side_descriptor["source_handoff"] = copy.deepcopy(source_handoff)
                elif side_descriptor["source_pins"]:
                    raise ValueError(f"boundary side {pair_id}/{side} has pins but no source_handoff")
                side_out = output / "pairs" / pair_id / side
                descriptor_path = descriptor_dir / f"{pair_id}-{side}.json"
                _json(descriptor_path, side_descriptor)
                command = [
                    sys.executable, str(Path(__file__).resolve()), "--descriptor", str(descriptor_path),
                    "--source", str(source), "--output", str(side_out),
                ]
                log = side_out / "batch-runner.log"
                log.parent.mkdir(parents=True, exist_ok=True)
                child_env = _clean_environment(side_out)
                try:
                    with log.open("w", encoding="utf-8") as stream:
                        child = subprocess.run(command, cwd=source, env=child_env,
                                               stdout=stream, stderr=subprocess.STDOUT)
                    code = child.returncode
                except KeyboardInterrupt:
                    code = 130
                    aggregate_code = 130
                side_row = {
                    "descriptor": str(descriptor_path.relative_to(output)),
                    "output": str(side_out.relative_to(output)),
                    "command": command,
                    "returncode": code,
                    "pytest_exit_status": None,
                    "environment_available": (side_out / "environment.json").is_file(),
                }
                outcomes_path = side_out / "outcomes.json"
                if outcomes_path.is_file():
                    side_row["pytest_exit_status"] = json.loads(outcomes_path.read_text()).get("pytest_exit_status")
                pair_result["sides"][side] = side_row
                if code and not aggregate_code:
                    aggregate_code = code
            inside_path = output / "pairs" / pair_id / "inside" / "environment.json"
            outside_path = output / "pairs" / pair_id / "outside" / "environment.json"
            if inside_path.is_file() and outside_path.is_file():
                boundaries = _load_control_module("boundaries")
                inside = json.loads(inside_path.read_text(encoding="utf-8"))
                outside = json.loads(outside_path.read_text(encoding="utf-8"))
                pair_result["reconciliation"] = boundaries.reconcile_pair(pair, inside, outside)
            else:
                pair_result["reconciliation"] = {
                    "status": "blocked_execution",
                    "reason": "both actual side environments are required for reconciliation",
                    "solver_diff": [],
                }
                if not aggregate_code:
                    aggregate_code = 1
            results.append(pair_result)
            _json(result_path, {
                "schema_version": 1, "run_id": batch["run_id"],
                "run_attempt": batch["run_attempt"], "source_revision": batch["source_revision"],
                "pairs": results, "returncode": aggregate_code,
            })
    except BaseException as exc:
        if isinstance(exc, KeyboardInterrupt):
            aggregate_code = 130
        else:
            aggregate_code = 1
        results.append({"status": "blocked_execution", "error_type": type(exc).__name__, "reason": str(exc)})
        _record_error(output, "boundary_batch", exc)
    _json(result_path, {
        "schema_version": 1, "run_id": batch.get("run_id"),
        "run_attempt": batch.get("run_attempt"), "source_revision": batch.get("source_revision"),
        "pairs": results, "returncode": aggregate_code,
    })
    return aggregate_code


def _outer_main(args: argparse.Namespace) -> int:
    output = Path(args.output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    descriptor_path = Path(args.descriptor).resolve()
    source = Path(args.source).resolve()
    stages = {name: {"status": "not_run", "reason": None} for name in _STAGE_NAMES}
    requested = {"schema_version": 1, "descriptor_path": str(descriptor_path), "source": str(source),
                 "output": str(output), "received_descriptor_sha256": _digest(descriptor_path) if descriptor_path.is_file() else None}
    _json(output / "requested-inputs.json", requested)
    _json(output / "stages.json", stages)
    descriptor = {}
    error = None
    try:
        descriptor = json.loads(descriptor_path.read_text(encoding="utf-8"))
        _json(output / "requested-descriptor.json", descriptor)
        _validate_descriptor(descriptor, source)
        run_requested_lane(descriptor, descriptor_path, source, output, stages)
        outcomes = json.loads((output / "outcomes.json").read_text(encoding="utf-8"))
        pytest_status = outcomes.get("pytest_exit_status")
        totals = outcomes.get("totals", {})
        disqualifying = {"fail", "setup_failure", "inconclusive", "unexpected_improvement"}
        qualifying = (
            pytest_status == 0
            and outcomes.get("complete") is True
            and totals.get("pass", 0) > 0
            and not any(totals.get(name, 0) for name in disqualifying)
            and not outcomes.get("configuration_errors")
            and all(stages[name]["status"] == "ok" for name in ("install", "import_smoke", "plugin_check"))
        )
        if qualifying:
            return 0
        return int(pytest_status) if isinstance(pytest_status, int) and pytest_status != 0 else 1
    except KeyboardInterrupt as exc:
        error = exc
        _record_error(output, "interrupted", exc)
        return 130
    except BaseException as exc:
        error = exc
        _record_error(output, "runner", exc)
        return 1
    finally:
        finalize_available_bundle(output, descriptor, stages, error)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--descriptor", type=Path)
    parser.add_argument("--source", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--replay", type=Path)
    parser.add_argument("--child", action="store_true")
    args = parser.parse_args(argv)
    if args.replay:
        output = args.output.resolve()
        output.mkdir(parents=True, exist_ok=True)
        _json(output / "requested-inputs.json", {
            "mode": "replay", "bundle": str(args.replay.resolve()), "output": str(output),
        })
        try:
            evidence = _load_control_module("evidence")
            result = evidence.replay(args.replay, output)
            _json(output / "replay-result.json", result)
            return 0 if result.get("equal") else 1
        except BaseException as exc:
            _record_error(output, "replay", exc)
            _json(output / "replay-result.json", {"equal": False, "type": type(exc).__name__, "reason": str(exc)})
            return 1
    if not args.descriptor:
        parser.error("--descriptor is required unless --replay is used")
    if args.child:
        if not args.source:
            parser.error("--source is required with --child")
        try:
            return _child_main(args.descriptor.resolve(), args.source.resolve(), args.output.resolve())
        except KeyboardInterrupt:
            return 130
    if not args.source:
        parser.error("--source is required unless --replay is used")
    descriptor = json.loads(args.descriptor.read_text(encoding="utf-8"))
    if isinstance(descriptor.get("pairs"), list):
        return _run_boundary_batch(args, descriptor, args.source.resolve(), args.output.resolve())
    return _outer_main(args)


if __name__ == "__main__":
    raise SystemExit(main())
