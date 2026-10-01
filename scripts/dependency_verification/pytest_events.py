"""Flushed phase and collection journal for controlled pytest subprocesses."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest


def pytest_addoption(parser: Any) -> None:
    group = parser.getgroup("mountainash dependency verification")
    group.addoption("--ma-journal", action="store", required=True, help="append flushed pytest events to this JSONL file")
    group.addoption("--ma-requested", action="append", default=[], help="record an explicitly requested witness identity")
    group.addoption("--ma-attempt-id", default=None, help="allocated verification attempt identity")


class JournalPlugin:
    def __init__(self, path: Path, requested: tuple[str, ...], attempt_id: str | None = None) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._stream = path.open("a", encoding="utf-8")
        self._requested = requested
        self._attempt_id = attempt_id
        self._started: set[str] = set()
        self._completed: set[str] = set()
        self._traceback_paths: dict[tuple[str, str], tuple[str, ...]] = {}
        self._traceback_frames: dict[tuple[str, str], tuple[dict[str, object], ...]] = {}
        self._exception_types: dict[tuple[str, str], str] = {}
        self._strict_xpasses: set[tuple[str, str]] = set()

    def _write(self, event: dict[str, object]) -> None:
        event["attempt_id"] = self._attempt_id
        self._stream.write(json.dumps(event, sort_keys=True, ensure_ascii=False) + "\n")
        self._stream.flush()

    @pytest.hookimpl(tryfirst=True)
    def pytest_sessionstart(self, session: Any) -> None:
        self._write({"event": "session", "state": "started", "requested": self._requested})

    def pytest_collection_finish(self, session: Any) -> None:
        self._write({"event": "collection", "outcome": "completed", "items": [item.nodeid for item in session.items]})

    def pytest_collectreport(self, report: Any) -> None:
        if report.failed or report.skipped:
            self._write({"event": "collection", "nodeid": report.nodeid, "outcome": report.outcome, "longrepr": str(report.longrepr) if report.longrepr else None})

    def pytest_runtest_setup(self, item: Any) -> None:
        self._started.add(item.nodeid)
        self._write({"event": "started", "nodeid": item.nodeid})
        callspec = getattr(item, "callspec", None)
        params = getattr(callspec, "params", {})
        backend_parameters = {
            name: value
            for name, value in params.items()
            if name in {"backend", "backend_name"} and type(value) is str
        }
        if backend_parameters:
            self._write({"event": "case_metadata", "nodeid": item.nodeid, "backend_parameters": backend_parameters})

    def pytest_deselected(self, items: list[Any]) -> None:
        for item in items:
            callspec = getattr(item, "callspec", None)
            params = getattr(callspec, "params", {})
            backend_parameters = {
                name: value
                for name, value in params.items()
                if name in {"backend", "backend_name"} and type(value) is str
            }
            self._write({"event": "deselected", "nodeid": item.nodeid, "backend_parameters": backend_parameters})

    @pytest.hookimpl(hookwrapper=True, tryfirst=True)
    def pytest_runtest_makereport(self, item: Any, call: Any) -> Any:
        frames = tuple(
            {
                "path": str(Path(entry.path).resolve()),
                "lineno": int(entry.lineno) + 1,
                "function": str(entry.name),
            }
            for entry in call.excinfo.traceback
        ) if call.excinfo is not None else ()
        result = yield
        report = result.get_result()
        key = (item.nodeid, call.when)
        if frames:
            self._traceback_paths[key] = tuple(str(frame["path"]) for frame in frames)
            self._traceback_frames[key] = frames
            if call.excinfo is not None:
                self._exception_types[key] = call.excinfo.type.__name__
        if call.when == "call" and call.excinfo is None and report.outcome == "failed":
            marker = item.get_closest_marker("xfail")
            strict = bool(marker and marker.kwargs.get("strict", False)) or bool(item.config.getini("xfail_strict"))
            if strict:
                self._strict_xpasses.add(key)

    def pytest_runtest_logreport(self, report: Any) -> None:
        event: dict[str, object] = {
            "event": "report",
            "nodeid": report.nodeid,
            "phase": report.when,
            "outcome": report.outcome,
            "traceback_paths": self._traceback_paths.get((report.nodeid, report.when), ()),
            "traceback_frames": self._traceback_frames.get((report.nodeid, report.when), ()),
            "strict_xpass": (report.nodeid, report.when) in self._strict_xpasses,
        }
        if report.failed:
            event["longrepr"] = str(report.longrepr) if report.longrepr else None
            event["exception_type"] = self._exception_types.get((report.nodeid, report.when))
        wasxfail = getattr(report, "wasxfail", None)
        if wasxfail is not None:
            event["wasxfail"] = str(wasxfail)
        self._write(event)
        if report.when == "teardown":
            self._completed.add(report.nodeid)
            self._write({"event": "completed", "nodeid": report.nodeid})

    def pytest_keyboard_interrupt(self, excinfo: Any) -> None:
        self._write({"event": "interrupted", "error": str(excinfo.value)})

    def pytest_sessionfinish(self, session: Any, exitstatus: int) -> None:
        self._write({"event": "session", "state": "finished", "exitstatus": int(exitstatus), "started": sorted(self._started), "completed": sorted(self._completed)})
        self._stream.close()


@pytest.hookimpl(trylast=True)
def pytest_configure(config: Any) -> None:
    path = Path(config.getoption("--ma-journal"))
    requested = tuple(config.getoption("--ma-requested"))
    plugin = JournalPlugin(path, requested, config.getoption("--ma-attempt-id"))
    config.pluginmanager.register(plugin, "mountainash-dependency-journal")
