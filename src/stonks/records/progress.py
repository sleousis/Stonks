"""How far a record is from a full year (REQ-LEAD-PROOF-1).

A full record has 252 real-money sessions, each sealed or marked as a gap,
at least 99% of them reconciled with the broker and every month checked
against its statement. Nothing here judges the result: a losing year is as
full as a winning one.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date

from stonks.production.live.stages import REAL_MONEY
from stonks.records.restores import lost_sessions
from stonks.records.seal import Record, effective_facts, list_entries
from stonks.store.state import SqliteState

FULL_SESSIONS = 252
RECONCILED_PCT = 99.0

#: The market's sessions between two days, both included.
SessionDays = Callable[[date, date], Sequence[date]]


@dataclass(frozen=True)
class RecordProgress:
    #: Sealed sessions with real money, and how many a full record has.
    sessions: int
    sessions_needed: int
    #: Market sessions since the first one that no entry covers, with the
    #: ones a restore from a backup lost (REQ-LEAD-SEAL-6).
    gaps: tuple[str, ...]
    #: ``(session, day it was rebuilt)`` of the sessions sealed again after
    #: a restore lost them.
    rebuilt: tuple[tuple[str, str], ...]
    #: Sessions the broker check found nothing unexplained in.
    reconciled: int
    reconciled_pct: float | None
    reconciled_needed_pct: float
    #: Full months of the record, and those checked against a statement.
    months: tuple[str, ...]
    months_checked: tuple[str, ...]

    @property
    def full(self) -> bool:
        return (
            self.sessions >= self.sessions_needed
            and self.reconciled_pct is not None
            and self.reconciled_pct >= self.reconciled_needed_pct
            and set(self.months) == set(self.months_checked)
        )


def market_days(ticker: str) -> SessionDays:
    """The sessions of the market ``ticker`` trades on (a record's
    comparison index)."""
    from stonks.scheduling.calendar import calendar_for_ticker

    calendar = calendar_for_ticker(ticker)
    return lambda start, end: [s.date for s in calendar.sessions(start, end)]


def record_progress(
    state: SqliteState, record: Record, *, session_days: SessionDays | None = None
) -> RecordProgress:
    entries = list_entries(state, record.id)
    facts = effective_facts(entries)
    real = sorted(day for day, f in facts.items() if f["stage"] in REAL_MONEY)
    gaps: list[str] = []
    if real and session_days is not None:
        first, last = date.fromisoformat(real[0]), date.fromisoformat(real[-1])
        gaps = [d.isoformat() for d in session_days(first, last) if d.isoformat() not in facts]
    if real:
        lost = (d.isoformat() for d in lost_sessions(state, record))
        gaps = sorted({*gaps, *(d for d in lost if d > real[0] and d not in facts)})
    matched = _reconciled(state, record.portfolio_id) & set(real)
    months = sorted({day[:7] for day in real})[:-1]  # the newest month is still running
    checked = _checked_months(state, record.portfolio_id) & set(months)
    return RecordProgress(
        sessions=len(real),
        sessions_needed=FULL_SESSIONS,
        gaps=tuple(gaps),
        rebuilt=tuple(
            (e.session, str(e.private["rebuilt_on"]))
            for e in entries
            if e.kind == "session" and e.private.get("rebuilt_on")
        ),
        reconciled=len(matched),
        reconciled_pct=round(100.0 * len(matched) / len(real), 2) if real else None,
        reconciled_needed_pct=RECONCILED_PCT,
        months=tuple(months),
        months_checked=tuple(sorted(checked)),
    )


def _reconciled(state: SqliteState, portfolio_id: str) -> set[str]:
    return {
        str(r["session_date"])
        for r in state.sql(
            "SELECT session_date FROM live_gate_days WHERE portfolio_id = ? AND drift_items = 0",
            [portfolio_id],
        )
    }


def _checked_months(state: SqliteState, portfolio_id: str) -> set[str]:
    """Months the broker's statement agrees with (REQ-LEAD-SEAL-7). An
    install without that check has none."""
    if not state.sql(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'broker_month_checks'"
    ):
        return set()
    latest: dict[str, str] = {}
    for r in state.sql(
        "SELECT month, status FROM broker_month_checks WHERE portfolio_id = ? ORDER BY id",
        [portfolio_id],
    ):
        latest[r["month"]] = r["status"]
    return {month for month, status in latest.items() if status == "checked"}
