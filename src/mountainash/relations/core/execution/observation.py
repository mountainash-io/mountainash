"""Logical execution observation (item 375).

An execution event is one evaluation of a plan on a backend, recorded where
Mountainash makes it happen:

* ``source_prepare``: ``materialize_native`` with a forcing purpose
  (validation source, DAG canonical, logical terminal).
* ``result_fetch``: a terminal producing data from its compiled plan.
* ``transfer``: exporting a compiled subtree to move it to another location.
* ``diagnostic_view``: a diagnostic Polars view forcing a lazy/deferred value.

Eager backends (pandas, eager Narwhals) evaluate while compiling; that
evaluation is attributed to the terminal, preparation or transfer that
compiled it, so they count like lazy backends. A terminal that hands its
plan back unexecuted (Ibis ``collect()``/``to_ibis()``,
``to_narwhals(as_lazy=True)``) records nothing.

Counts are logical: one event may be several native statements (an Ibis
owned copy is DDL plus insert). Schema/metadata introspection and statements
issued internally by Ibis or the database are not counted.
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


def is_unexecuted(value: Any) -> bool:
    """Whether *value* is a plan not yet executed: a Polars/Narwhals lazy frame
    or an Ibis table."""
    from mountainash.core.types import is_ibis_table, is_narwhals_lazyframe, is_polars_lazyframe

    return is_polars_lazyframe(value) or is_narwhals_lazyframe(value) or is_ibis_table(value)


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
