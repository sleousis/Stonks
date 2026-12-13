"""The API availability readings (``slo_api_slots``, state migration 097)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

__all__ = ["SLOT", "SloStore", "slot_of"]

#: One row covers this much of a session.
SLOT = timedelta(minutes=5)


def slot_of(when: datetime) -> datetime:
    when = when.astimezone(UTC)
    return when.replace(minute=when.minute - when.minute % 5, second=0, microsecond=0)


def _key(when: datetime) -> str:
    return when.astimezone(UTC).isoformat(timespec="minutes")


class SloStore:
    def __init__(self, state: Any) -> None:
        self._state = state

    def record(self, when: datetime, *, ok: bool) -> None:
        self._state.execute(
            "INSERT INTO slo_api_slots (slot, ok, failed) VALUES (?, ?, ?)"
            " ON CONFLICT (slot) DO UPDATE SET ok = ok + excluded.ok,"
            " failed = failed + excluded.failed",
            [_key(slot_of(when)), int(ok), int(not ok)],
        )

    def first(self) -> datetime | None:
        """The first slot, None before the API ever answered."""
        found = self._state.sql("SELECT MIN(slot) AS m FROM slo_api_slots")[0]["m"]
        return datetime.fromisoformat(found) if found else None

    def between(self, start: datetime, end: datetime) -> dict[datetime, tuple[int, int]]:
        rows = self._state.sql(
            "SELECT slot, ok, failed FROM slo_api_slots WHERE slot >= ? AND slot < ?",
            [_key(start), _key(end)],
        )
        return {datetime.fromisoformat(r["slot"]): (int(r["ok"]), int(r["failed"])) for r in rows}
