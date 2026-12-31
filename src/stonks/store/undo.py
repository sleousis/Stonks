"""Undo for a delete (REQ-UX-SAFE-9).

A delete that offers Undo calls :func:`delete_for_undo` instead of its own
``DELETE``. It copies the row, and every row the delete takes with it
through ``ON DELETE CASCADE``, into ``undo_deletes`` in the caller's
transaction. :func:`restore` puts them all back with the same ids, so a
price alert keeps its history and a watchlist keeps the alerts that watch
it. The foreign keys say which tables follow, so a new child table needs no
change here.

The copy lives for :data:`UNDO_FOR`. That is longer than the toast, which a
person may hold open, and short enough that a delete is still a delete.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import timedelta
from typing import Any

from stonks.core.clock import SYSTEM_CLOCK, Clock
from stonks.store.state import SqliteState

#: How long a deleted item can be put back.
UNDO_FOR = timedelta(minutes=15)


class NothingToRestore(LookupError):
    """No deleted item with this id, or its time is over."""


class CannotRestore(ValueError):
    """Something new stands in its place (the same name, say), or what it
    belonged to is gone."""


def _iso(when: Any) -> str:
    return when.isoformat(timespec="seconds")


def _children(state: SqliteState) -> dict[str, list[tuple[str, str, str]]]:
    """Parent table to its cascading children: ``(table, column, parent column)``."""
    out: dict[str, list[tuple[str, str, str]]] = {}
    rows = state.sql(
        'SELECT m.name AS child, f."table" AS parent, f."from" AS col, f."to" AS ref'
        " FROM sqlite_master m, pragma_foreign_key_list(m.name) f"
        " WHERE m.type = 'table' AND f.on_delete = 'CASCADE'"
        " ORDER BY m.name, f.id, f.seq"
    )
    for r in rows:
        out.setdefault(r["parent"], []).append((r["child"], r["col"], r["ref"] or r["col"]))
    return out


def _collect(state: SqliteState, table: str, column: str, value: object) -> list[dict[str, Any]]:
    """The rows of ``table`` and all that cascade from them, parents first."""
    children = _children(state)
    found: list[dict[str, Any]] = []
    seen: set[tuple[str, int]] = set()
    todo = [(table, column, value)]
    while todo:
        name, col, val = todo.pop(0)
        rows = state.sql(f'SELECT rowid AS _undo_rowid, * FROM "{name}" WHERE "{col}" = ?', [val])
        fresh = []
        for row in rows:
            data = dict(row)
            key = (name, data.pop("_undo_rowid"))
            if key in seen:
                continue
            seen.add(key)
            fresh.append(data)
        if not fresh:
            continue
        found.append({"table": name, "rows": fresh})
        for child, child_col, ref in children.get(name, ()):
            todo.extend((child, child_col, data[ref]) for data in fresh)
    return found


def delete_for_undo(
    state: SqliteState,
    user_id: str,
    kind: str,
    item_id: str,
    *,
    table: str,
    column: str = "id",
    clock: Clock = SYSTEM_CLOCK,
) -> None:
    """Delete ``table`` row ``item_id`` and keep a copy for :data:`UNDO_FOR`.
    Call it inside the transaction that checked who owns the row."""
    now = clock.now()
    state.execute("DELETE FROM undo_deletes WHERE expires_at <= ?", [_iso(now)])
    kept = _collect(state, table, column, item_id)
    state.execute(
        "INSERT OR REPLACE INTO undo_deletes"
        " (user_id, kind, item_id, rows_json, deleted_at, expires_at) VALUES (?, ?, ?, ?, ?, ?)",
        [user_id, kind, item_id, json.dumps(kept), _iso(now), _iso(now + UNDO_FOR)],
    )
    state.execute(f'DELETE FROM "{table}" WHERE "{column}" = ?', [item_id])


def restore(
    state: SqliteState,
    user_id: str,
    kind: str,
    item_id: str,
    *,
    clock: Clock = SYSTEM_CLOCK,
) -> None:
    """Put a deleted item back as it was, once. Call it inside a transaction."""
    found = state.sql(
        "SELECT rows_json FROM undo_deletes"
        " WHERE user_id = ? AND kind = ? AND item_id = ? AND expires_at > ?",
        [user_id, kind, item_id, _iso(clock.now())],
    )
    if not found:
        raise NothingToRestore(item_id)
    try:
        for part in json.loads(found[0]["rows_json"]):
            for row in part["rows"]:
                cols = ", ".join(f'"{c}"' for c in row)
                marks = ", ".join("?" for _ in row)
                state.execute(
                    f'INSERT INTO "{part["table"]}" ({cols}) VALUES ({marks})', list(row.values())
                )
    except sqlite3.IntegrityError as exc:
        raise CannotRestore(str(exc)) from exc
    state.execute(
        "DELETE FROM undo_deletes WHERE user_id = ? AND kind = ? AND item_id = ?",
        [user_id, kind, item_id],
    )
