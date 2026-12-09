"""Logical execution observation (item 375).

An execution event is recorded exactly when Mountainash forces a backend to
produce data:

* ``source_prepare``: ``materialize_native`` with a forcing purpose
  (validation source, DAG canonical, logical terminal).
* ``result_fetch``: a terminal turning a lazy/deferred result into data.
* ``transfer``: moving a lazy/deferred subtree to another location.
* ``diagnostic_view``: a diagnostic Polars view forcing its source.

Counts are logical: one event may be several native statements (an Ibis
owned copy is DDL plus insert). Schema/metadata introspection and statements
issued internally by Ibis or the database are not counted. Ibis ``collect()``
returns a deferred table and records nothing.
"""
from __future__ import annotations

import logging
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Iterator

if TYPE_CHECKING:
    from mountainash.core.constants import CONST_BACKEND

KINDS = ("source_prepare", "result_fetch", "transfer", "diagnostic_view")

_log = logging.getLogger("mountainash.relations.execution")
_active: ContextVar[tuple["ExecutionObservation", ...]] = ContextVar(
    "mountainash_execution_observers", default=()
)
_terminal_egress: ContextVar[bool] = ContextVar("mountainash_terminal_egress", default=False)


@dataclass(frozen=True)
class ExecutionEvent:
    kind: str
    family: "CONST_BACKEND"
    dialect: str | None


class ExecutionObservation:
    """Events recorded while this collector was active, in order."""

    __slots__ = ("_events",)

    def __init__(self) -> None:
        self._events: list[ExecutionEvent] = []

    @property
    def events(self) -> tuple[ExecutionEvent, ...]:
        return tuple(self._events)

    @property
    def counts(self) -> dict[str, int]:
        counts = dict.fromkeys(KINDS, 0)
        for event in self._events:
            counts[event.kind] += 1
        return counts

    @property
    def total(self) -> int:
        return len(self._events)


def record(kind: str, family: "CONST_BACKEND", dialect: str | None) -> None:
    _log.debug("execution kind=%s family=%s dialect=%s", kind, family, dialect)
    observers = _active.get()
    if observers:
        event = ExecutionEvent(kind, family, dialect)
        for observer in observers:
            observer._events.append(event)


def record_if_forced(
    kind: str, value: Any, family: "CONST_BACKEND", dialect: str | None, *, deferred_executes: bool,
) -> None:
    """Record *kind* iff producing data from *value* executes a backend.

    ``deferred_executes`` is False for terminals that hand back an Ibis table
    still deferred (``collect``, ``to_ibis``): no query runs there.
    """
    from mountainash.core.types import is_ibis_table, is_narwhals_lazyframe, is_polars_lazyframe

    if is_polars_lazyframe(value) or is_narwhals_lazyframe(value) or (
        deferred_executes and is_ibis_table(value)
    ):
        record(kind, family, dialect)


@contextmanager
def observe_executions() -> Iterator[ExecutionObservation]:
    """Collect the logical executions performed inside the block."""
    observation = ExecutionObservation()
    token = _active.set((*_active.get(), observation))
    try:
        yield observation
    finally:
        _active.reset(token)


@contextmanager
def terminal_egress() -> Iterator[None]:
    """Mark a terminal's own egress move: the terminal records it as
    ``result_fetch``, so the transport must not also record ``transfer``."""
    token = _terminal_egress.set(True)
    try:
        yield
    finally:
        _terminal_egress.reset(token)


def in_terminal_egress() -> bool:
    return _terminal_egress.get()
