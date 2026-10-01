"""Real-tool regression for immutable wheel hashes in PEP 751 installation."""

import base64
import csv
import hashlib
import io
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from scripts.dependency_verification.toolchain import ToolchainError, compile_lock, sync_lock


def _write_wheel(path: Path, value: str = "original") -> None:
    distribution = "wheel_hash_sentinel"
    version = "1.0"
    dist_info = f"{distribution}-{version}.dist-info"
    files = {
        "wheel_hash_sentinel/__init__.py": f"VALUE = {value!r}\n",
        f"{dist_info}/METADATA": (
            "Metadata-Version: 2.1\n"
            f"Name: {distribution}\n"
            f"Version: {version}\n\n"
        ),
        f"{dist_info}/WHEEL": (
            "Wheel-Version: 1.0\n"
            "Generator: dependency-verification-regression\n"
            "Root-Is-Purelib: true\n"
            "Tag: py3-none-any\n"
        ),
    }
    record = io.StringIO(newline="")
    writer = csv.writer(record, lineterminator="\n")
    for name, content in files.items():
        digest = hashlib.sha256(content.encode()).digest()
        encoded = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
        writer.writerow((name, f"sha256={encoded}", len(content.encode())))
    writer.writerow((f"{dist_info}/RECORD", "", ""))
    files[f"{dist_info}/RECORD"] = record.getvalue()
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as wheel:
        for name, content in files.items():
            wheel.writestr(name, content)


def test_sync_rejects_changed_wheel_bytes_before_the_package_is_importable(tmp_path):
    wheels = tmp_path / "wheels"
    wheels.mkdir()
    wheel = wheels / "wheel_hash_sentinel-1.0-py3-none-any.whl"
    _write_wheel(wheel)

    requirements = tmp_path / "requirements.in"
    requirements.write_text("wheel-hash-sentinel==1.0\n", encoding="utf-8")
    lock = tmp_path / "pylock.toml"
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    target = workspace / "target"
    subprocess.run([sys.executable, "-m", "venv", str(target)], check=True)
    target_python = target / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")

    compile_lock(
        requirements,
        lock,
        python=Path(sys.executable),
        mode="minimum",
        upgrades=(),
        preferences=None,
        indexes=(),
        find_links=(wheels,),
        constraints=None,
        offline=True,
        workspace=workspace,
    )
    with pytest.raises(ValueError):
        sync_lock(lock, python=Path(sys.executable), workspace=workspace)

    sync_lock(lock, python=target_python, workspace=workspace)
    baseline = subprocess.run(
        [str(target_python), "-c", "import wheel_hash_sentinel; print(wheel_hash_sentinel.VALUE)"],
        check=True,
        capture_output=True,
        text=True,
    )
    assert baseline.stdout.strip() == "original"
    _write_wheel(wheel, "tampered after lock creation")
    shutil.rmtree(workspace / ".uv-cache", ignore_errors=True)
    rejected_target = workspace / "rejected-target"
    subprocess.run([sys.executable, "-m", "venv", str(rejected_target)], check=True)
    rejected_python = rejected_target / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    with pytest.raises(ToolchainError):
        sync_lock(lock, python=rejected_python, workspace=workspace)
    result = subprocess.run(
        [str(rejected_python), "-c", "import importlib.util; print(importlib.util.find_spec('wheel_hash_sentinel'))"],
        check=True,
        capture_output=True,
        text=True,
    )
    assert result.stdout.strip() == "None"


def test_sync_retains_failed_target_interpreter_process_result(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    failing_python = workspace / "python-probe"
    failing_python.write_text(
        "#!/bin/sh\nprintf 'probe stdout\\n'\nprintf 'probe stderr\\n' >&2\nexit 17\n",
        encoding="utf-8",
    )
    failing_python.chmod(0o755)
    lock = tmp_path / "pylock.toml"
    lock.write_text("", encoding="utf-8")

    with pytest.raises(ToolchainError) as failure:
        sync_lock(lock, python=failing_python, workspace=workspace)

    assert failure.value.argv[0] == str(failing_python)
    assert failure.value.returncode == 17
    assert failure.value.stdout == "probe stdout\n"
    assert failure.value.stderr == "probe stderr\n"
    assert failure.value.log_directory is not None
    assert (failure.value.log_directory / "command.json").is_file()
