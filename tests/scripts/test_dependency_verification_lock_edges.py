from __future__ import annotations

import hashlib
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from mountainash.core.capabilities.capture import CapturedAddress
from mountainash.core.capabilities.schema import InformationLayer
from scripts.dependency_verification.locks import compare_locks, validate_lock
from scripts.dependency_verification.requests import RunRequest


REVISION = "a" * 40


def _address(path: str) -> CapturedAddress:
    return CapturedAddress("https://example.invalid/project.git", path, path, revision=REVISION)


def _request(tmp_path: Path, **changes: object) -> RunRequest:
    values: dict[str, object] = dict(
        source=_address("src"), oracle=_address("oracle"), control=_address("control"),
        source_root=tmp_path / "source", oracle_root=tmp_path / "oracle", control_root=tmp_path / "control",
        modules=(), subjects=(), backends=(), layer=InformationLayer.NATIVE, mode="candidate",
        python=Path(os.sys.executable), extras=(), hatch_entries=(), hatch_environment="test",
        sources={}, indexes=("https://pypi.org/simple",), find_links=(), constraints=None, upgrades=(),
        witnesses=(), reference_lock=None, attempt_id="attempt-1", input_class="public",
        execution_boundary="operator-boundary-receipt",
    )
    values.update(changes)
    return RunRequest(**values)


def _wheel(path: Path, name: str = "edge-sentinel", version: str = "1.0") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"verified wheel bytes")
    return path


def _package(name: str, version: str, wheel: Path, **fields: object) -> dict[str, object]:
    return {
        "name": name,
        "version": version,
        **fields,
        "wheels": [{"url": wheel.as_uri(), "hashes": {"sha256": hashlib.sha256(wheel.read_bytes()).hexdigest()}}],
    }


def _lock(path: Path, *packages: dict[str, object], **metadata: object) -> Path:
    import tomli_w

    document = {"lock-version": "1.0", "created-by": "edge-test", "packages": list(packages), **metadata}
    path.write_bytes(tomli_w.dumps(document).encode("utf-8"))
    return path


def test_validate_lock_rejects_target_excluded_by_top_level_environments(tmp_path: Path) -> None:
    wheel = _wheel(tmp_path / "wheelhouse" / "edge_sentinel-1.0-py3-none-any.whl")
    request = _request(tmp_path, find_links=(wheel.parent,))
    lock = _lock(
        tmp_path / "pylock.toml", _package("edge-sentinel", "1.0", wheel),
        environments=["sys_platform == 'win32'"],
    )

    with pytest.raises(ValueError):
        validate_lock(lock, request)

    compatible = _lock(
        lock, _package("edge-sentinel", "1.0", wheel), environments=["python_version >= '3.12'"],
    )
    validate_lock(compatible, request)


def test_validate_lock_evaluates_requested_extras_and_default_groups_in_lock_context(tmp_path: Path) -> None:
    wheel = _wheel(tmp_path / "wheelhouse" / "edge_sentinel-1.0-py3-none-any.whl")
    request = _request(tmp_path, extras=("feature",), find_links=(wheel.parent,))
    lock = _lock(
        tmp_path / "pylock.toml",
        _package(
            "edge-sentinel", "1.0", wheel,
            marker="\"feature\" in extras and \"test\" in dependency_groups",
        ),
        **{"extras": ["feature"], "default-groups": ["test"]},
    )

    validate_lock(lock, request)


def test_compare_locks_preserves_marker_distinguished_records(tmp_path: Path) -> None:
    wheel = _wheel(tmp_path / "wheelhouse" / "edge_sentinel-1.0-py3-none-any.whl")
    linux = _package("edge-sentinel", "1.0", wheel, marker="sys_platform == 'linux'")
    windows = _package("edge-sentinel", "2.0", wheel, marker="sys_platform == 'win32'")
    before = _lock(tmp_path / "before.toml", linux, windows)
    after = _lock(tmp_path / "after.toml", windows, linux)

    assert compare_locks(before, after) == {"added": {}, "removed": {}, "changed": {}, "metadata": {}}


def test_compare_locks_reports_changes_in_marker_distinguished_records(tmp_path: Path) -> None:
    wheel = _wheel(tmp_path / "wheelhouse" / "edge_sentinel-1.0-py3-none-any.whl")
    before_linux = _package("edge-sentinel", "1.0", wheel, marker="sys_platform == 'linux'")
    before_windows = _package("edge-sentinel", "2.0", wheel, marker="sys_platform == 'win32'")
    after_linux = _package("edge-sentinel", "1.0", wheel, marker="sys_platform == 'linux'")
    after_windows = _package("edge-sentinel", "3.0", wheel, marker="sys_platform == 'win32'")
    before = _lock(tmp_path / "before.toml", before_linux, before_windows)
    after = _lock(tmp_path / "after.toml", after_windows, after_linux)

    difference = compare_locks(before, after)["changed"]["edge-sentinel"]["records"]

    assert {record["version"] for record in difference["before"]} == {"1.0", "2.0"}
    assert {record["version"] for record in difference["after"]} == {"1.0", "3.0"}


def test_validate_lock_rejects_unauthorized_pep751_package_index(tmp_path: Path) -> None:
    wheel = _wheel(tmp_path / "wheelhouse" / "edge_sentinel-1.0-py3-none-any.whl")
    request = _request(tmp_path, find_links=(wheel.parent,), indexes=("https://approved.example/simple",))
    lock = _lock(
        tmp_path / "pylock.toml",
        _package("edge-sentinel", "1.0", wheel, index="https://other.example/simple"),
    )

    with pytest.raises(ValueError):
        validate_lock(lock, request)

    approved = _lock(
        lock,
        _package("edge-sentinel", "1.0", wheel, index="https://approved.example/simple"),
    )
    validate_lock(approved, request)


def test_validate_lock_resolves_local_wheel_path_and_checks_its_hash(tmp_path: Path) -> None:
    wheel = _wheel(tmp_path / "wheelhouse" / "edge_sentinel-1.0-py3-none-any.whl")
    record = {
        "name": "edge-sentinel",
        "version": "1.0",
        "wheels": [{"path": "wheelhouse/edge_sentinel-1.0-py3-none-any.whl",
                    "hashes": {"sha256": hashlib.sha256(wheel.read_bytes()).hexdigest()}}],
    }
    lock = _lock(tmp_path / "pylock.toml", record)
    request = _request(tmp_path, find_links=(wheel.parent,))

    validate_lock(lock, request)

    record["wheels"] = [{"path": "wheelhouse/edge_sentinel-1.0-py3-none-any.whl", "hashes": {"sha256": "0" * 64}}]
    _lock(lock, record)
    with pytest.raises(ValueError):
        validate_lock(lock, request)


@pytest.fixture
def yanked_simple_index() -> str:
    filename = "yank_sentinel-1.0-py3-none-any.whl"
    stable_filename = "yank_sentinel-2.0-py3-none-any.whl"
    body = (
        f'<html><a href="https://files.example.invalid/{filename}" data-yanked="withdrawn">{filename}</a>'
        f'<a href="https://files.example.invalid/{stable_filename}">{stable_filename}</a></html>'
    ).encode()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, _format: str, *_args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/simple"
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


def test_validate_lock_rejects_yanked_wheel_from_configured_index_metadata(
    tmp_path: Path, yanked_simple_index: str,
) -> None:
    wheel_url = "https://files.example.invalid/yank_sentinel-1.0-py3-none-any.whl"
    package = {
        "name": "yank-sentinel",
        "version": "1.0",
        "index": yanked_simple_index,
        "wheels": [{"url": wheel_url, "hashes": {"sha256": "a" * 64}}],
    }
    lock = _lock(tmp_path / "pylock.toml", package)
    request = _request(tmp_path, indexes=(yanked_simple_index,))

    with pytest.raises(ValueError):
        validate_lock(lock, request)

    stable = {
        "name": "yank-sentinel",
        "version": "2.0",
        "index": yanked_simple_index,
        "wheels": [{"url": "https://files.example.invalid/yank_sentinel-2.0-py3-none-any.whl",
                    "hashes": {"sha256": "b" * 64}}],
    }
    validate_lock(_lock(lock, stable), request)


def test_reference_lock_validation_does_not_discover_yanked_index_metadata(tmp_path: Path) -> None:
    package = {
        "name": "yank-sentinel",
        "version": "1.0",
        "index": "http://127.0.0.1:1/simple",
        "wheels": [{"url": "https://files.example.invalid/yank_sentinel-1.0-py3-none-any.whl",
                    "hashes": {"sha256": "a" * 64}}],
    }
    lock = _lock(tmp_path / "pylock.toml", package)
    request = _request(tmp_path, mode="reference", indexes=("http://127.0.0.1:1/simple",))

    validate_lock(lock, request)
