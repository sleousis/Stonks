"""When the backup from before an upgrade may go (REQ-OPS-DEP-16).

The deployer holds the backup of every update (:mod:`stonks.autodeploy.holds`).
The hold is lifted once the new version ran through one full trading day of
health runs: a session of the NYSE calendar that opened after the update, in
which no health run failed from the open on, up to and including the first
one after the close. Health runs are the scheduler's ``health`` jobs in
``scheduled_runs``. A later update does not restart the wait, because it
contains the one before it.

Every place that prunes local backups asks :func:`held_for_upgrades` first.
Without a deploy home nothing is held.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from stonks.autodeploy.holds import held_backups, lift_hold
from stonks.logging import get_logger
from stonks.scheduling.calendar import (
    CalendarRangeError,
    MarketCalendar,
    Session,
    get_calendar,
)
from stonks.store.state import SqliteState

_log = get_logger("stonks.ops.upgrade_hold")

#: The calendar the daily loop runs on (``stonks.scheduling.config``).
CALENDAR = "XNYS"
#: The first health run after the close must come within a day.
_AFTER_CLOSE = timedelta(hours=24)


def clean_trading_day(
    state: SqliteState, calendar: MarketCalendar, *, since: datetime, now: datetime
) -> date | None:
    """The first trading day after ``since`` whose health runs all passed."""
    try:
        sessions = calendar.sessions(since.astimezone(UTC).date(), now.astimezone(UTC).date())
    except CalendarRangeError:
        return None
    runs = [
        (datetime.fromisoformat(row["started_at"]), row["status"])
        for row in state.sql(
            "SELECT started_at, status FROM scheduled_runs WHERE action = 'health'"
            " AND started_at >= ? AND status IN ('succeeded', 'failed') ORDER BY started_at",
            [since.astimezone(UTC).isoformat(timespec="microseconds")],
        )
    ]
    runs = [(at if at.tzinfo else at.replace(tzinfo=UTC), status) for at, status in runs]
    for session in sessions:
        if session.open >= since and _clean(session, runs):
            return session.date
    return None


def _clean(session: Session, runs: list[tuple[datetime, str]]) -> bool:
    for at, status in runs:
        if at < session.open:
            continue
        if at > session.close + _AFTER_CLOSE or status != "succeeded":
            return False
        if at >= session.close:
            return True
    return False


def held_for_upgrades(
    settings: Any, *, now: datetime | None = None, calendar: MarketCalendar | None = None
) -> set[str]:
    """The backup ids retention must keep, after lifting every hold whose
    upgrade passed its trading day. Never raises: when the health runs
    cannot be read, every hold stays."""
    configured = str(settings.deploy.home).strip()
    if not configured:
        return set()
    home = Path(configured).expanduser()
    held = {h.backup_id: h for h in held_backups(home)}
    if not held:
        return set()
    at = now or datetime.now(UTC)
    try:
        days = calendar or get_calendar(CALENDAR)
        with SqliteState(settings.state.path) as state:
            for backup in list(held.values()):
                day = clean_trading_day(state, days, since=backup.upgraded_at, now=at)
                if day is None:
                    continue
                lift_hold(home, backup.backup_id, day)
                del held[backup.backup_id]
                _log.info("upgrade_hold.lifted", backup_id=backup.backup_id, day=day.isoformat())
    except Exception as exc:
        _log.warning("upgrade_hold.unreadable", error=str(exc))
    return set(held)
