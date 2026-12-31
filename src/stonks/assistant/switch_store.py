"""``assistant_model_switches``: every model switch with its phase times
(CHAT-MODEL-2, -36). Written by the model slot only. A write that fails is
logged and never stops a switch: the slot keeps its own copy in memory."""

from __future__ import annotations

import json
import statistics
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

from stonks.core.clock import SYSTEM_CLOCK
from stonks.logging import get_logger
from stonks.store.state import SqliteState

_log = get_logger("stonks.assistant.switch_store")

SwitchStatus = Literal[
    "waiting", "unloading", "loading", "warming", "ready", "failed", "cancelled", "interrupted"
]
SwitchReason = Literal["pick", "turn", "warm", "fallback", "admin", "scheduled"]
Placement = Literal["gpu", "partial", "cpu"]

#: A switch in one of these is still running or waiting.
OPEN: frozenset[str] = frozenset({"waiting", "unloading", "loading", "warming"})
#: A switch in one of these has ended.
ENDED: frozenset[str] = frozenset({"ready", "failed", "cancelled", "interrupted"})

StateFactory = Callable[[], AbstractContextManager[SqliteState]]


def _iso(value: datetime | None) -> str | None:
    return None if value is None else value.astimezone(UTC).isoformat()


def _parse(value: str | None) -> datetime | None:
    return None if not value else datetime.fromisoformat(value)


@dataclass
class SwitchRecord:
    """One switch. ``to_model`` is the endpoint's model name; ``""`` means
    unload everything (an admin action)."""

    id: str
    requester_id: str | None
    reason: SwitchReason
    from_model: str | None
    to_model: str
    status: SwitchStatus
    created_at: datetime
    phases: dict[str, datetime] = field(default_factory=dict[str, datetime])
    load_seconds: float | None = None
    placement: Placement | None = None
    error_code: str | None = None
    error: str | None = None
    error_detail: str | None = None
    finished_at: datetime | None = None
    #: When the slot tries again by itself (the server did not answer).
    retry_at: datetime | None = None
    #: What an admin should do, e.g. ``Run: ollama pull ...``.
    admin_hint: str | None = None
    #: A line for the chat beside the phase, e.g. "Gemma 4 12B was
    #: unloaded. Going back takes about 9 s" on a cancel's way back.
    notice: str | None = None

    @property
    def open(self) -> bool:
        return self.status in OPEN


class SwitchStore:
    def __init__(self, state_factory: StateFactory) -> None:
        self._state = state_factory

    def save(self, rec: SwitchRecord) -> None:
        """Insert or update ``rec``. Never raises."""
        try:
            with self._state() as state, state.transaction():
                state.execute(
                    "INSERT INTO assistant_model_switches (id, requester_id, reason, from_model,"
                    " to_model, status, phases_json, load_seconds, placement, error_code, error,"
                    " error_detail, created_at, finished_at)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
                    " ON CONFLICT (id) DO UPDATE SET status = excluded.status,"
                    " phases_json = excluded.phases_json, load_seconds = excluded.load_seconds,"
                    " placement = excluded.placement, error_code = excluded.error_code,"
                    " error = excluded.error, error_detail = excluded.error_detail,"
                    " finished_at = excluded.finished_at",
                    [
                        rec.id,
                        rec.requester_id,
                        rec.reason,
                        rec.from_model,
                        rec.to_model,
                        rec.status,
                        json.dumps({k: _iso(v) for k, v in rec.phases.items()}),
                        rec.load_seconds,
                        rec.placement,
                        rec.error_code,
                        rec.error,
                        rec.error_detail,
                        _iso(rec.created_at),
                        _iso(rec.finished_at),
                    ],
                )
        except Exception as exc:
            _log.warning("assistant.switch_save_failed", switch_id=rec.id, error=str(exc))

    def get(self, switch_id: str) -> SwitchRecord | None:
        with self._state() as state:
            row = state.execute(
                "SELECT * FROM assistant_model_switches WHERE id = ?", [switch_id]
            ).fetchone()
        return None if row is None else _record(row)

    def recent(
        self,
        *,
        requester_id: str | None = None,
        since: datetime | None = None,
        limit: int = 50,
    ) -> list[SwitchRecord]:
        sql = "SELECT * FROM assistant_model_switches WHERE 1 = 1"
        args: list[Any] = []
        if requester_id is not None:
            sql += " AND requester_id = ?"
            args.append(requester_id)
        if since is not None:
            sql += " AND created_at >= ?"
            args.append(_iso(since))
        sql += " ORDER BY created_at DESC, id DESC LIMIT ?"
        args.append(limit)
        with self._state() as state:
            rows = state.execute(sql, args).fetchall()
        return [_record(r) for r in rows]

    def load_history(self, last: int) -> dict[str, list[float]]:
        """The last ``last`` load times per model of switches that ended ready
        with a load, oldest first."""
        out: dict[str, list[float]] = {}
        with self._state() as state:
            rows = state.execute(
                "SELECT to_model, load_seconds FROM assistant_model_switches"
                " WHERE status = 'ready' AND load_seconds IS NOT NULL AND to_model != ''"
                " ORDER BY created_at DESC"
            ).fetchall()
        for model, seconds in rows:
            seen = out.setdefault(str(model), [])
            if len(seen) < last:
                seen.append(float(seconds))
        return {k: list(reversed(v)) for k, v in out.items()}

    def interrupt_open(self, now: datetime) -> list[SwitchRecord]:
        """Mark every switch a previous process left open as interrupted
        (CHAT-MODEL-22)."""
        with self._state() as state:
            rows = state.execute(
                "SELECT * FROM assistant_model_switches WHERE status IN"
                " ('waiting', 'unloading', 'loading', 'warming')"
            ).fetchall()
        out: list[SwitchRecord] = []
        for row in rows:
            rec = _record(row)
            rec.status = "interrupted"
            rec.phases["interrupted"] = now
            rec.finished_at = now
            rec.error_code = "interrupted"
            rec.error = f"The switch to {rec.to_model or 'no model'} was interrupted by a restart"
            self.save(rec)
            out.append(rec)
        return out

    def summary(self, since: datetime) -> dict[str, Any]:
        """Counts by outcome and the failure reasons since ``since``."""
        with self._state() as state:
            rows = state.execute(
                "SELECT status, error_code, COUNT(*) FROM assistant_model_switches"
                " WHERE created_at >= ? GROUP BY status, error_code",
                [_iso(since)],
            ).fetchall()
        by_status: dict[str, int] = {}
        failures: dict[str, int] = {}
        for status, code, n in rows:
            by_status[str(status)] = by_status.get(str(status), 0) + int(n)
            if status == "failed":
                failures[str(code or "unknown")] = failures.get(str(code or "unknown"), 0) + int(n)
        return {"by_status": by_status, "failures": failures}


def median(values: list[float]) -> float | None:
    return statistics.median(values) if values else None


def _record(row: Any) -> SwitchRecord:
    phases_raw = json.loads(row["phases_json"] or "{}")
    return SwitchRecord(
        id=row["id"],
        requester_id=row["requester_id"],
        reason=row["reason"],
        from_model=row["from_model"],
        to_model=row["to_model"],
        status=row["status"],
        created_at=_parse(row["created_at"]) or SYSTEM_CLOCK.now(),
        phases={k: v for k, v in ((k, _parse(v)) for k, v in phases_raw.items()) if v},
        load_seconds=row["load_seconds"],
        placement=row["placement"],
        error_code=row["error_code"],
        error=row["error"],
        error_detail=row["error_detail"],
        finished_at=_parse(row["finished_at"]),
    )
