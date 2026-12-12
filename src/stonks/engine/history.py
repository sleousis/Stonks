"""The engine history (REQ-ADV-IMON-12).

One ``engine_events`` row (state migration 091) per engine start, stop,
crash, crash limit, flatten and halt, with the time, the actor and the
reason. The admin reads it in the console (``GET /api/engine/history``).
The table is append-only.

- The engine process writes ``start``, ``stop``, ``crash``,
  ``crash_limit``, ``flatten`` and the ``halt`` rows it trips itself.
- The API, the CLI and the scheduler write ``start_request`` and
  ``stop_request`` with the person or job that asked.
- Stopping one engine book writes a ``halt`` row with the person.

:meth:`EngineHistory.record` never raises into the engine: a history row
is evidence, not a gate. A state DB older than migration 091 records
nothing.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal, get_args

from stonks.core.clock import SYSTEM_CLOCK, Clock
from stonks.logging import get_logger
from stonks.store.state import SqliteState

_log = get_logger("stonks.engine.history")

TABLE = "engine_events"

EngineEventKind = Literal[
    "start",
    "stop",
    "start_request",
    "stop_request",
    "crash",
    "crash_limit",
    "flatten",
    "halt",
]
EVENT_KINDS: tuple[str, ...] = get_args(EngineEventKind)

#: The actor of rows the engine process writes on its own.
ENGINE_ACTOR = "service:engine"


def _iso(when: datetime) -> str:
    """UTC to the second, so rows sort and compare as text."""
    if when.tzinfo is not None:
        when = when.astimezone(UTC)
    return when.replace(tzinfo=UTC).isoformat(timespec="seconds")


@dataclass(frozen=True)
class EngineEvent:
    id: int
    at: str
    kind: str
    actor: str
    reason: str
    run_id: str | None
    book_id: str | None
    portfolio_id: str | None
    details: dict[str, Any]

    @classmethod
    def from_row(cls, row: Any) -> EngineEvent:
        try:
            details = json.loads(row["details_json"] or "{}")
        except ValueError:
            details = {}
        return cls(
            id=int(row["id"]),
            at=str(row["at"]),
            kind=str(row["kind"]),
            actor=str(row["actor"]),
            reason=str(row["reason"] or ""),
            run_id=row["run_id"],
            book_id=row["book_id"],
            portfolio_id=row["portfolio_id"],
            details=details if isinstance(details, dict) else {},
        )


class EngineHistory:
    """Reads and appends ``engine_events``."""

    def __init__(self, state: SqliteState, *, clock: Clock = SYSTEM_CLOCK) -> None:
        self.state = state
        self.clock = clock

    def available(self) -> bool:
        rows = self.state.sql(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", [TABLE]
        )
        return bool(rows)

    def record(
        self,
        kind: EngineEventKind,
        *,
        actor: str,
        reason: str = "",
        run_id: str | None = None,
        book_id: str | None = None,
        portfolio_id: str | None = None,
        details: Mapping[str, Any] | None = None,
        at: datetime | None = None,
    ) -> int | None:
        """Append one row and return its id. Never raises: a failed write
        is logged and returns ``None``."""
        if kind not in EVENT_KINDS:
            raise ValueError(f"unknown engine event kind {kind!r}")
        try:
            cur = self.state.execute(
                f"INSERT INTO {TABLE} (at, kind, actor, reason, run_id, book_id,"
                " portfolio_id, details_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    _iso(at) if at is not None else _iso(self.clock.now()),
                    kind,
                    actor.strip() or ENGINE_ACTOR,
                    reason[:500],
                    run_id,
                    book_id,
                    portfolio_id,
                    json.dumps(dict(details or {}), default=str, sort_keys=True),
                ],
            )
        except Exception as exc:  # the history never stops the engine
            _log.warning("engine.history_write_failed", kind=kind, error=str(exc))
            return None
        return int(cur.lastrowid) if cur.lastrowid is not None else None

    def list(
        self,
        *,
        limit: int = 100,
        kinds: tuple[str, ...] = (),
        before_id: int | None = None,
    ) -> list[EngineEvent]:
        """Newest first. ``before_id``: rows older than that id (paging)."""
        if not self.available():
            return []
        where: list[str] = []
        params: list[Any] = []
        if kinds:
            where.append(f"kind IN ({','.join('?' for _ in kinds)})")
            params.extend(kinds)
        if before_id is not None:
            where.append("id < ?")
            params.append(before_id)
        sql = f"SELECT * FROM {TABLE}"
        if where:
            sql += " WHERE " + " AND ".join(where)
        rows = self.state.sql(sql + " ORDER BY id DESC LIMIT ?", [*params, limit])
        return [EngineEvent.from_row(r) for r in rows]

    def count_since(self, kind: EngineEventKind, since: datetime) -> int:
        """Rows of ``kind`` at or after ``since``."""
        if not self.available():
            return 0
        rows = self.state.sql(
            f"SELECT COUNT(*) AS n FROM {TABLE} WHERE kind = ? AND at >= ?",
            [kind, _iso(since)],
        )
        return int(rows[0]["n"]) if rows else 0
