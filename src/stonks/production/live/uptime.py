"""Gateway uptime per submit window (REQ-EXEC-STAGE-6, design section 1).

A gate counts the share of submit windows in which the broker gateway was
connected, logged in and on the right account. The ``broker_health`` job
probes every gateway every few minutes. Each probe taken inside a submit
window (from ``window_minutes`` before the next open up to the open) adds
one check to that session's row for every portfolio of the gateway, in
``live_submit_window_checks`` (state migration 091). A window is up when it
has at least one check and every check found the gateway answering with no
fault (login refused, wrong account, competing session). A window with no
check is not counted: the job did not run, so nothing is known.

This module is the only writer of the table.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING

from stonks.production.live.settings import SubmitSettings
from stonks.store.state import SqliteState

if TYPE_CHECKING:
    from stonks.production.broker_health import GatewayTarget, ProbeResult

TABLE = "live_submit_window_checks"


@dataclass(frozen=True)
class WindowUptime:
    #: Submit windows with at least one health check.
    windows: int
    #: ... of which every check found the gateway up.
    up: int

    @property
    def share(self) -> float | None:
        """``up`` over ``windows`` (``None``: no window checked yet)."""
        return self.up / self.windows if self.windows else None


def recorded(state: SqliteState) -> bool:
    """The state DB carries the table (migration 091)."""
    rows = state.sql("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", [TABLE])
    return bool(rows)


def window_session(now: datetime, settings: SubmitSettings) -> date | None:
    """The session whose submit window ``now`` falls in, or ``None`` outside
    every window (the window runs from ``window_minutes`` before the open
    up to the open)."""
    from stonks.scheduling.calendar import get_calendar

    when = now.astimezone(UTC)
    session = get_calendar(settings.calendar).next_session(when.date() - timedelta(days=1))
    opens = session.open - timedelta(minutes=settings.window_minutes)
    return session.date if opens <= when <= session.open else None


def record_window_check(
    state: SqliteState,
    target: GatewayTarget,
    result: ProbeResult,
    now: datetime,
    settings: SubmitSettings,
) -> date | None:
    """Count one health check for each portfolio of ``target`` when ``now``
    is inside a submit window. Returns the window's session, or ``None``
    when nothing was recorded."""
    session = window_session(now, settings)
    if session is None or not target.portfolios or not recorded(state):
        return None
    ok = int(result.connected and result.fault is None)
    stamp = now.astimezone(UTC).isoformat(timespec="seconds")
    fault = None if ok else (result.fault or "not_connected")
    for portfolio_id in target.portfolios:
        state.execute(
            f"INSERT INTO {TABLE} (portfolio_id, gateway, session_date, checks, ok_checks,"
            " last_fault, first_check_at, last_check_at) VALUES (?, ?, ?, 1, ?, ?, ?, ?)"
            " ON CONFLICT (portfolio_id, gateway, session_date) DO UPDATE SET"
            " checks = checks + 1, ok_checks = ok_checks + excluded.ok_checks,"
            " last_fault = COALESCE(excluded.last_fault, last_fault),"
            " last_check_at = excluded.last_check_at",
            [portfolio_id, target.name, session.isoformat(), ok, fault, stamp, stamp],
        )
    return session


def window_uptime(
    state: SqliteState,
    portfolio_id: str,
    *,
    since: date | None = None,
    until: date | None = None,
) -> WindowUptime:
    """The portfolio's submit windows from ``since`` to ``until`` (both
    included). A window served by two gateways is up only when both were."""
    if not recorded(state):
        return WindowUptime(0, 0)
    rows = state.sql(
        "SELECT session_date, MIN(CASE WHEN checks > 0 AND ok_checks = checks THEN 1 ELSE 0 END)"
        f" AS up FROM {TABLE} WHERE portfolio_id = ? AND session_date >= ? AND session_date <= ?"
        " GROUP BY session_date",
        [
            portfolio_id,
            since.isoformat() if since else "0000-00-00",
            until.isoformat() if until else "9999-12-31",
        ],
    )
    return WindowUptime(windows=len(rows), up=sum(int(r["up"]) for r in rows))
