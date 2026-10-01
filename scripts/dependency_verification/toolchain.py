"""Thin, no-fallback command boundary for uv's PEP 751 lock workflow."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import urlsplit


_CREDENTIAL_URL = re.compile(r"(://)[^/@\s]+@")


class ToolchainError(RuntimeError):
    """A failed toolchain process with its original result and retained logs."""

    def __init__(
        self,
        argv: tuple[str, ...],
        returncode: int | None,
        stdout: str,
        stderr: str,
        *,
        log_directory: Path | None = None,
    ) -> None:
        self.argv = argv
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr
        self.log_directory = log_directory
        status = "could not be started" if returncode is None else f"exited with status {returncode}"
        detail = stderr.strip() or stdout.strip()
        where = f"; logs: {log_directory}" if log_directory is not None else ""
        super().__init__(f"{Path(argv[0]).name} {status}: {detail}{where}")


def _redact(text: str) -> str:
    return _CREDENTIAL_URL.sub(r"\1[REDACTED]@", text)


def _validate_indexes(indexes: tuple[str, ...]) -> None:
    for index in indexes:
        parsed = urlsplit(index)
        if parsed.username is not None or parsed.password is not None:
            raise ValueError("index URLs must not contain credentials")
        if not parsed.scheme or not parsed.netloc:
            raise ValueError(f"index must be an absolute URL: {index!r}")


def _command_environment(workspace: Path) -> dict[str, str]:
    home = workspace / ".toolchain-home"
    temp = workspace / ".toolchain-tmp"
    home.mkdir(parents=True, exist_ok=True)
    temp.mkdir(parents=True, exist_ok=True)
    cache = workspace / ".uv-cache"
    return {
        "PATH": os.defpath,
        "HOME": str(home),
        "TMPDIR": str(temp),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "UV_CACHE_DIR": str(cache),
        "UV_NO_CONFIG": "1",
        "UV_NO_PYTHON_DOWNLOADS": "1",
        "UV_KEYRING_PROVIDER": "disabled",
    }


def _run_process(
    argv: tuple[str, ...],
    *,
    workspace: Path,
    operation: str,
) -> subprocess.CompletedProcess[str]:
    workspace.mkdir(parents=True, exist_ok=True)
    log_directory = Path(tempfile.mkdtemp(prefix=f"toolchain-{operation}-", dir=workspace))
    try:
        result = subprocess.run(
            argv,
            cwd=workspace,
            env=_command_environment(workspace),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except OSError as error:
        stderr = _redact(str(error))
        (log_directory / "stderr.txt").write_text(stderr, encoding="utf-8")
        (log_directory / "stdout.txt").write_text("", encoding="utf-8")
        (log_directory / "command.json").write_text(
            json.dumps({"argv": [_redact(arg) for arg in argv], "returncode": None}, indent=2)
            + "\n",
            encoding="utf-8",
        )
        raise ToolchainError(argv, None, "", stderr, log_directory=log_directory) from error

    stdout, stderr = _redact(result.stdout), _redact(result.stderr)
    (log_directory / "stdout.txt").write_text(stdout, encoding="utf-8")
    (log_directory / "stderr.txt").write_text(stderr, encoding="utf-8")
    (log_directory / "command.json").write_text(
        json.dumps(
            {"argv": [_redact(arg) for arg in argv], "returncode": result.returncode},
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    if result.returncode:
        raise ToolchainError(argv, result.returncode, stdout, stderr, log_directory=log_directory)
    return result


def _run_uv(
    args: list[str],
    *,
    workspace: Path,
    operation: str,
    offline: bool,
) -> subprocess.CompletedProcess[str]:
    workspace.mkdir(parents=True, exist_ok=True)
    uv = shutil.which("uv") or "uv"
    argv = (uv, "--no-config", "--cache-dir", str(workspace / ".uv-cache"), *args)
    if offline:
        argv = (*argv, "--offline")
    return _run_process(argv, workspace=workspace, operation=operation)


def _compile_arguments(
    requirements: Path,
    output: Path,
    *,
    python: Path,
    mode: str,
    upgrades: tuple[str, ...],
    indexes: tuple[str, ...],
    find_links: tuple[Path, ...],
    constraints: Path | None,
) -> list[str]:
    if mode not in {"reference", "minimum", "candidate", "boundary"}:
        raise ValueError(f"unsupported lock mode: {mode!r}")
    _validate_indexes(indexes)
    args = [
        "pip", "compile", str(requirements), "--format", "pylock.toml",
        "--python", str(python), "--prerelease", "disallow", "--no-build",
        "--output-file", str(output),
    ]
    if mode == "minimum":
        args.extend(("--resolution", "lowest-direct"))
    elif mode in {"candidate", "boundary"}:
        args.extend(("--resolution", "highest"))
    if indexes:
        args.extend(("--index-url", indexes[0]))
        for index in indexes[1:]:
            args.extend(("--extra-index-url", index))
    else:
        args.append("--no-index")
    for path in find_links:
        args.extend(("--find-links", str(path)))
    if constraints is not None:
        args.extend(("--constraint", str(constraints)))
    for package in upgrades:
        args.extend(("--upgrade-package", package))
    return args


def compile_lock(
    requirements: Path,
    output: Path,
    *,
    python: Path,
    mode: str,
    upgrades: tuple[str, ...],
    preferences: Path | None,
    indexes: tuple[str, ...],
    find_links: tuple[Path, ...],
    constraints: Path | None,
    offline: bool,
    workspace: Path,
) -> Path:
    """Compile requirements directly to a PEP 751 lock with explicit inputs."""
    workspace = workspace.resolve()
    workspace.mkdir(parents=True, exist_ok=True)
    requirements = requirements.resolve()
    output = output.resolve()
    python = Path(os.path.abspath(python))
    if not requirements.is_file():
        raise FileNotFoundError(requirements)
    if not python.is_file():
        raise FileNotFoundError(python)
    resolved_find_links = tuple(path.resolve() for path in find_links)
    resolved_constraints = constraints.resolve() if constraints is not None else None
    if resolved_constraints is not None and not resolved_constraints.is_file():
        raise FileNotFoundError(resolved_constraints)
    if preferences is not None and not preferences.is_file():
        raise FileNotFoundError(preferences.resolve())

    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="compile-", dir=workspace) as temp_directory:
        staged = Path(temp_directory) / "pylock.compiled.toml"
        if preferences is not None:
            shutil.copyfile(preferences.resolve(), staged)
        args = _compile_arguments(
            requirements,
            staged,
            python=python,
            mode=mode,
            upgrades=upgrades,
            indexes=indexes,
            find_links=resolved_find_links,
            constraints=resolved_constraints,
        )
        _run_uv(args, workspace=workspace, operation="compile", offline=offline)
        if not staged.is_file():
            raise RuntimeError("uv succeeded without producing the requested PEP 751 lock")
        fd, temporary_output = tempfile.mkstemp(prefix=f".{output.name}.", suffix=".tmp", dir=output.parent)
        os.close(fd)
        try:
            shutil.copyfile(staged, temporary_output)
            os.replace(temporary_output, output)
        finally:
            Path(temporary_output).unlink(missing_ok=True)
    return output


def sync_lock(lock: Path, *, python: Path, workspace: Path) -> None:
    """Install a lock into the explicit interpreter, requiring hashes and no builds."""
    lock = lock.resolve()
    python = Path(os.path.abspath(python))
    workspace = workspace.resolve()
    workspace.mkdir(parents=True, exist_ok=True)
    if not lock.is_file():
        raise FileNotFoundError(lock)
    if not python.is_file():
        raise FileNotFoundError(python)
    target_identity = _run_process(
        (
            str(python),
            "-c",
            "import json, sys; print(json.dumps([sys.prefix, sys.base_prefix]))",
        ),
        workspace=workspace,
        operation="target-interpreter",
    )
    prefix, base_prefix = (Path(value).resolve() for value in json.loads(target_identity.stdout))
    if prefix == base_prefix or not prefix.is_relative_to(workspace):
        raise ValueError("sync target must be a virtual environment located inside the workspace")
    _run_uv(
        [
            "pip", "sync", str(lock), "--python", str(python),
            "--require-hashes", "--no-build",
        ],
        workspace=workspace,
        operation="sync",
        offline=True,
    )
