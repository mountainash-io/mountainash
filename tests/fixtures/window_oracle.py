"""Independent oracle for window ordering: rows in window order, written without any backend."""

from __future__ import annotations

from typing import Any, Sequence


def window_order(data: dict[str, list[Any]], keys: Sequence[tuple[str, bool, bool]]) -> list[int]:
    """Row indices of ``data`` in window order.

    ``keys`` are ``(column, descending, nulls_last)`` in priority order. A null key sorts after the other
    values when ``nulls_last`` (before them otherwise), in either direction; rows tied on every key keep
    their physical order.
    """

    def sort_key(row: int) -> tuple:
        out: list[Any] = []
        for column, descending, nulls_last in keys:
            value = data[column][row]
            is_null = value is None
            out.append(is_null if nulls_last else not is_null)
            out.append(0 if is_null else (-value if descending else value))
        return tuple(out)

    return sorted(range(len(data["id"])), key=sort_key)


def rank_composite_order(data: dict[str, list[Any]], keys: Sequence[tuple[str, bool]]) -> list[int]:
    """Row indices of ``data`` in the window order of a composite that holds a rank function (backlog 376).

    ``keys`` are ``(column, descending)`` in priority order. Rows whose keys are all null sort after every
    other row; among the rest a null key sorts before the present values, in either direction. Rows tied on
    every key keep their physical order.
    """

    def sort_key(row: int) -> tuple:
        out: list[Any] = [all(data[column][row] is None for column, _ in keys)]
        for column, descending in keys:
            value = data[column][row]
            out.append(value is not None)
            out.append(0 if value is None else (-value if descending else value))
        return tuple(out)

    return sorted(range(len(data["id"])), key=sort_key)
