"""Verification locks reject stale inputs and never serialize credentialed URLs."""

from __future__ import annotations

from pathlib import Path

import json

import pytest

from scripts.verification.locks import apply_lock, stage_sibling_sources


def _minimal_project(root: Path) -> None:
    root.mkdir(parents=True)
    (root / "pyproject.toml").write_text(
        """[project]
name = "lock-fixture"
version = "1.0"
requires-python = ">=3.12"
dependencies = ["probe>=1.0"]

[dependency-groups]
verify = ["pytest==8.3.5"]

[tool.hatch.envs.verify]
installer = "uv"
locked = true
dependency-groups = ["verify"]
lock-filename = "pylock.verify.toml"
"""
    )
    (root / "hatch.toml").write_text(
        """[envs.verify.sources]
mountainash-files = { git = "https://github.com/mountainash-io/mountainash-files.git", rev = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa" }
"""
    )


def _lock_with_receipt(path: Path, effective: dict) -> bytes:
    """Build a minimal PEP 751 lock carrying the public receipt contract."""
    receipt = (
        "[tool.mountainash-verification]\n"
        "schema_version = 1\n"
        f'inputs_sha256 = "{effective["inputs_sha256"]}"\n'
        f'python = "{effective["python"]}"\n'
        f'mode = "{effective["mode"]}"\n'
    )
    source_pins = json.dumps(effective["source_pins"], sort_keys=True, separators=(",", ":"))
    receipt += f"source_pins_json = {json.dumps(source_pins)}\n"
    data = ("lock-version = \"1.0\"\ncreated-by = \"uv\"\n" + receipt).encode()
    path.write_bytes(data)
    return data


def _lock_with_packages(path: Path, effective: dict, packages: list[tuple[str, str, str]]) -> bytes:
    data = _lock_with_receipt(path, effective).decode()
    for name, url, commit in packages:
        data += (
            "\n[[packages]]\n"
            f"name = {json.dumps(name)}\n"
            'version = "1.0"\n'
            "[packages.vcs]\n"
            'type = "git"\n'
            f"url = {json.dumps(url)}\n"
            f"commit-id = {json.dumps(commit)}\n"
        )
    path.write_text(data, encoding="utf-8")
    return data.encode()


@pytest.mark.parametrize("changed_input", ["verify-requirement", "source-commit"])
def test_apply_lock_rejects_old_receipt_before_installer_and_preserves_bytes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, changed_input: str
):
    project = tmp_path / "project"
    _minimal_project(project)
    from scripts.verification import locks

    monkeypatch.setattr(locks, "_expanded_requirements", lambda *args: "probe>=1.0\n")
    original = locks.effective_inputs(project, "verify", {})
    lock = project / "pylock.verify.toml"
    supplied_bytes = _lock_with_receipt(lock, original)

    pyproject = project / "pyproject.toml"
    hatch_config = project / "hatch.toml"
    if changed_input == "verify-requirement":
        pyproject.write_text(pyproject.read_text().replace("pytest==8.3.5", "pytest==8.3.4"))
    else:
        hatch_config.write_text(
            hatch_config.read_text().replace("a" * 40, "b" * 40)
        )

    installer_calls = []

    def reject_installer_invocation(command, *args, **kwargs):
        argv = [str(part) for part in command]
        installer_calls.append(argv)
        pytest.fail(f"stale lock was rejected only after subprocess launch: {argv}")

    monkeypatch.setattr(locks.subprocess, "run", reject_installer_invocation)
    with pytest.raises(ValueError, match="(stale|input|receipt|source)"):
        apply_lock(project, "verify", lock)
    assert installer_calls == []
    assert lock.read_bytes() == supplied_bytes


def test_sibling_source_credentials_are_rejected_before_handoff_serialization(tmp_path: Path):
    output = tmp_path / "handoff"
    pins = {
        "mountainash-files": {
            "url": "https://build-token:super-secret@git.example.invalid/org/mountainash-files.git",
            "commit": "a" * 40,
        }
    }

    with pytest.raises(ValueError, match="(credential|token|URL)"):
        stage_sibling_sources(pins, output)
    assert not output.exists()
    assert b"super-secret" not in b"".join(p.read_bytes() for p in tmp_path.rglob("*") if p.is_file())

def _write_probe_wheel(directory: Path, version: str) -> None:
    import zipfile

    directory.mkdir(parents=True, exist_ok=True)
    wheel = directory / f"probe-{version}-py3-none-any.whl"
    dist_info = f"probe-{version}.dist-info"
    with zipfile.ZipFile(wheel, "w") as archive:
        archive.writestr("probe/__init__.py", f"__version__ = {version!r}\n")
        archive.writestr(
            f"{dist_info}/METADATA",
            f"Metadata-Version: 2.1\nName: probe\nVersion: {version}\n\n",
        )
        archive.writestr(
            f"{dist_info}/WHEEL",
            "Wheel-Version: 1.0\nGenerator: lock-regression\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
        )
        archive.writestr(f"{dist_info}/RECORD", "")


@pytest.mark.parametrize("ambient_override", ["UV_CONSTRAINT", "UV_OVERRIDE"])
def test_minimum_lock_ignores_ambient_uv_pins_and_selects_lowest_direct(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ambient_override: str
):
    import tomllib

    from scripts.verification import locks

    project = tmp_path / "project"
    _minimal_project(project)
    import os
    import shutil
    import sys

    tool_directories = [str(Path(sys.executable).absolute().parent)]
    for tool in ("hatch", "uv"):
        executable = shutil.which(tool)
        if executable is None:
            raise AssertionError(f"lock regression requires trusted {tool} executable")
        tool_directories.append(str(Path(executable).parent))
    tool_path = os.pathsep.join((*dict.fromkeys(tool_directories), "/usr/bin", "/bin"))
    pyproject = project / "pyproject.toml"
    pyproject.write_text(
        pyproject.read_text().replace('verify = ["pytest==8.3.5"]', "verify = []")
    )
    (project / "hatch.toml").unlink()
    index = tmp_path / "simple"
    probe_index = index / "probe"
    probe_index.mkdir(parents=True)
    for version in ("1.0", "2.0"):
        _write_probe_wheel(probe_index, version)
    (probe_index / "index.html").write_text(
        "".join(
            f'<a href="probe-{version}-py3-none-any.whl">probe {version}</a>\n'
            for version in ("1.0", "2.0")
        ),
        encoding="utf-8",
    )
    pins = tmp_path / f"{ambient_override.lower()}.txt"
    pins.write_text("probe==2.0\n", encoding="utf-8")
    monkeypatch.setenv(ambient_override, str(pins))
    real_run = locks._run

    def run_against_local_index(argv, *, cwd, env, stage):
        if stage == "lowest-direct compilation":
            env = {**env, "UV_INDEX_URL": index.as_uri()}
        return real_run(argv, cwd=cwd, env=env, stage=stage)

    monkeypatch.setattr(locks, "_run", run_against_local_index)
    output = tmp_path / f"{ambient_override.lower()}-minimum.toml"
    locks.generate_lock(project, "verify", "minimum", output, tool_path=tool_path)
    parsed = tomllib.loads(output.read_text(encoding="utf-8"))
    selected = {
        package["name"].lower().replace("_", "-"): package["version"]
        for package in parsed["packages"]
        if package.get("name", "").lower().replace("_", "-") == "probe"
    }
    assert selected == {"probe": "1.0"}


@pytest.mark.parametrize(
    "requirement",
    [
        "mountainash-files[cli] @ git+https://attacker.invalid/mountainash-files.git@"
        + "b" * 40
        + " ; python_version >= '3.12'",
        "mountainash-files[cli] @ https://github.com/mountainash-io/mountainash-files.git",
        "mountainash-files @ git+https://github.com/mountainash-io/mountainash-files.git@"
        + "b" * 40,
    ],
)
def test_direct_sibling_references_cannot_override_or_bypass_pins(tmp_path: Path, requirement: str):
    from scripts.verification import locks

    project = tmp_path / "project"
    _minimal_project(project)
    pyproject = project / "pyproject.toml"
    pyproject.write_text(pyproject.read_text().replace("probe>=1.0", requirement))
    pyproject_data, hatch_data = locks._project_configs(project)
    env = locks._effective_env(locks._hatch_envs(pyproject_data, hatch_data), "verify")
    pins = locks._all_source_pins(pyproject_data, env)

    with pytest.raises(ValueError, match="(source|direct|Git|pin)"):
        locks._active_sibling_requirements(requirement, pins, "3.12")


def test_matching_direct_sibling_reference_preserves_configured_pin(tmp_path: Path):
    from scripts.verification import locks

    project = tmp_path / "project"
    _minimal_project(project)
    requirement = (
        "mountainash-files[cli] @ git+https://github.com/mountainash-io/"
        "mountainash-files.git@" + "a" * 40 + " ; python_version >= '3.12'"
    )
    pyproject = project / "pyproject.toml"
    pyproject.write_text(pyproject.read_text().replace("probe>=1.0", requirement))
    pyproject_data, hatch_data = locks._project_configs(project)
    env = locks._effective_env(locks._hatch_envs(pyproject_data, hatch_data), "verify")
    pins = locks._all_source_pins(pyproject_data, env)

    active = locks._active_sibling_requirements(requirement, pins, "3.12")
    assert active == {"mountainash-files"}
    assert pins["mountainash-files"] == {
        "url": "https://github.com/mountainash-io/mountainash-files.git",
        "commit": "a" * 40,
    }

@pytest.mark.parametrize(
    "records",
    [
        [],
        [("mountainash-files", "https://attacker.invalid/mountainash-files.git", "a" * 40)],
        [("mountainash-files", "https://github.com/mountainash-io/mountainash-files.git", "b" * 40)],
        [
            ("mountainash-files", "https://github.com/mountainash-io/mountainash-files.git", "a" * 40),
    active = locks._active_sibling_requirements(requirement, pins, "3.12")
    assert active == {"mountainash-files"}
    ],
    ids=["missing", "noncanonical-url", "wrong-commit", "duplicate", "unpinned-sibling"],
)
def test_apply_lock_rejects_missing_or_unexpected_sibling_vcs_records(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, records: list[tuple[str, str, str]]
):
    from scripts.verification import locks

    project = tmp_path / "project"
    _minimal_project(project)
    pyproject = project / "pyproject.toml"
    pyproject.write_text(pyproject.read_text().replace("probe>=1.0", "mountainash-files>=1.0"))
    monkeypatch.setattr(locks, "_expanded_inputs", lambda *args: ("mountainash-files>=1.0\n", "3.12.0"))
    effective = locks.effective_inputs(project, "verify", {})
    lock = project / "pylock.verify.toml"
    supplied = _lock_with_packages(lock, effective, records)
    monkeypatch.setattr(
        locks.subprocess,
        "run",
        lambda *args, **kwargs: pytest.fail("invalid sibling lock launched a subprocess"),
    )

    with pytest.raises(ValueError, match="(source|package|VCS|sibling)"):
        apply_lock(project, "verify", lock)
    assert lock.read_bytes() == supplied


@pytest.mark.parametrize("authored_path", ["/tmp/outside-verify", "{root}/../outside-verify"])
def test_environment_path_never_escapes_scratch_project(tmp_path: Path, authored_path: str):
    from scripts.verification.locks import _environment_path

    project = tmp_path / "scratch"
    project.mkdir()

    with pytest.raises(ValueError, match="(scratch|inside|path)"):
        _environment_path({"path": authored_path}, project, "verify")
