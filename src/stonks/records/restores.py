"""What a restore from a backup did to a sealed record (REQ-LEAD-SEAL-6).

A backup may be a day old, so a restore can lose sessions that were
sealed. Nobody can seal them again as if nothing happened:

- the restore writes one row per record (:func:`note_restore`), with the
  last session the restored record still holds;
- each session the restore lost shows as a gap (:func:`lost_sessions`), and
  the next sealed entry names it (``missing_before``);
- when the ledger holds such a session again, it can be sealed, and only
  as an entry that says the day it was rebuilt (``rebuilt_on``).

A session counts as lost when the market had closed it by the time of the
restore and the restored record does not hold it. The session of the day
of the restore itself is a normal one when it closes later.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING

from stonks.logging import get_logger
from stonks.scheduling.calendar import (
    CalendarRangeError,
    MarketCalendar,
    UnknownCalendarError,
    calendar_for_ticker,
)
from stonks.store.state import SqliteState

if TYPE_CHECKING:
    from stonks.records.seal import Record

_log = get_logger("stonks.records.restores")
_DAY = timedelta(days=1)


def _calendar(record: Record) -> MarketCalendar | None:
    """The market of the record's comparison index, or ``None``."""
    try:
        return calendar_for_ticker(record.benchmark)
    except (UnknownCalendarError, ValueError):
        return None


def market_sessions(record: Record, start: date, end: date) -> list[date]:
    """The market's sessions from ``start`` to ``end``, both included.
    Empty when no calendar knows the market or the days."""
    calendar = _calendar(record)
    if calendar is None or start > end:
        return []
    try:
        return [s.date for s in calendar.sessions(start, end)]
    except CalendarRangeError:
        return []


def _table(state: SqliteState) -> bool:
    return bool(
        state.sql("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'record_restores'")
    )


def note_restore(state: SqliteState, *, backup_id: str, now: datetime) -> int:
    """Write the restore on every declared record and return how many."""
    from stonks.records.seal import list_records

    if not _table(state):
        return 0
    noted = list_records(state)
    for record in noted:
        last = state.sql(
            "SELECT MAX(session) AS s FROM record_private WHERE record_id = ? AND kind = 'session'",
            [record.id],
        )[0]["s"]
        state.execute(
            "INSERT INTO record_restores (record_id, backup_id, last_session, restored_at)"
            " VALUES (?, ?, ?, ?)",
            [record.id, backup_id, last, now.astimezone(UTC).isoformat(timespec="seconds")],
        )
    if noted:
        _log.warning("record.restored", backup_id=backup_id, records=len(noted))
    return len(noted)


def _restores(state: SqliteState, record_id: str) -> list[tuple[date | None, datetime]]:
    """``(last session kept, when)`` of each restore, oldest first."""
    if not _table(state):
        return []
    return [
        (
            date.fromisoformat(r["last_session"]) if r["last_session"] else None,
            datetime.fromisoformat(r["restored_at"]).astimezone(UTC),
        )
        for r in state.sql(
            "SELECT last_session, restored_at FROM record_restores WHERE record_id = ? ORDER BY id",
            [record_id],
        )
    ]


def was_lost(state: SqliteState, record: Record, day: date) -> bool:
    """A restore lost ``day``: the record it brought back ends before it,
    and the session was over when the restore ran."""
    restores = [
        when
        for last, when in _restores(state, record.id)
        if day >= record.start_date and (last is None or day > last)
    ]
    if not restores:
        return False
    calendar = _calendar(record)
    try:
        session = calendar.session(day) if calendar is not None else None
    except CalendarRangeError:
        session = None
    if session is not None:
        return any(session.close <= when for when in restores)
    return any(day < when.date() for when in restores)


def lost_sessions(state: SqliteState, record: Record) -> list[date]:
    """Every market session a restore lost, sealed again since or not."""
    found: set[date] = set()
    for last, when in _restores(state, record.id):
        first = max(record.start_date, last + _DAY) if last else record.start_date
        found |= {d for d in market_sessions(record, first, when.date()) if d not in found}
    return sorted(d for d in found if was_lost(state, record, d))
