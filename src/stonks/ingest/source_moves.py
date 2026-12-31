"""Moving a ticker's daily prices to another source for good
(REQ-DATA-LOSS-6; the plan for losing a vendor is ``docs/vendor-loss.md``).

``[ingest.fallback]`` only fills in for a ticker whose fetch failed that day.
A *move* is lasting: from then on the pipeline asks the new source for the
ticker's daily bars, whichever job runs, and the backfill leaves the ticker
alone. Before it starts, :func:`compare` holds the new source's closes
against the stored ones on the last :data:`SESSIONS` days both have. One
close further apart than :data:`LIMIT` after adjustments, or too few shared
days to tell, holds the move until an admin decides.

A move changes no real-money rule: real money still opens only on bars of
``[production.live] price_sources`` (``production/price_loss.py``).
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

import pandas as pd

from stonks.core.interval import Interval
from stonks.core.progress import counted
from stonks.store.state import SqliteState

if TYPE_CHECKING:
    from stonks.store.lake import DuckDBLake

MoveStatus = Literal["held", "active", "refused", "ended"]
Decision = Literal["approve", "refuse", "end"]

#: Shared sessions a comparison needs.
SESSIONS = 60
#: The most one close may differ, after adjustments.
LIMIT = 0.005
#: Calendar days asked for: 60 sessions, holidays and a late source included.
WINDOW_DAYS = 120

#: Decision -> (the status it needs, the status it gives).
_STEPS: dict[Decision, tuple[MoveStatus, MoveStatus]] = {
    "approve": ("held", "active"),
    "refuse": ("held", "refused"),
    "end": ("active", "ended"),
}


class MoveError(ValueError):
    """The move is not possible as asked, in plain words."""


@dataclass(frozen=True)
class Comparison:
    sessions: int
    differing: int
    worst_gap: float | None
    worst_day: date | None

    @property
    def agrees(self) -> bool:
        return self.sessions >= SESSIONS and self.differing == 0

    @property
    def detail(self) -> str:
        if self.worst_gap is None:
            return "the two sources share no session, so nothing could be compared"
        worst = f"the largest difference is {self.worst_gap:.2%} on {self.worst_day}"
        if self.sessions < SESSIONS:
            return (
                f"the two sources share only {counted(self.sessions, 'session')} of the"
                f" {SESSIONS} needed, and {worst}"
            )
        if self.differing:
            return f"{self.differing} of {self.sessions} closes differ by over {LIMIT:.1%}: {worst}"
        return f"all {self.sessions} closes agree within {LIMIT:.1%}: {worst}"


@dataclass(frozen=True)
class SourceMove:
    id: int
    ticker: str
    from_source: str
    to_source: str
    status: MoveStatus
    sessions: int
    differing: int
    worst_gap: float | None
    worst_day: str | None
    detail: str
    reason: str
    requested_by: str
    requested_at: str
    decided_by: str | None
    decided_at: str | None
    decide_reason: str | None


# ---- the comparison ------------------------------------------------------------------------


_Close = tuple[float, float | None]


def _closes(rows: Iterable[tuple[Any, Any, Any]]) -> dict[date, _Close]:
    """``day -> (close, adjusted close)`` of the rows with a usable close."""
    out: dict[date, _Close] = {}
    for day, close, adj in rows:
        if pd.isna(close) or float(close) <= 0:
            continue
        good = not pd.isna(adj) and float(adj) > 0
        out[date.fromisoformat(str(day)[:10])] = (float(close), float(adj) if good else None)
    return out


def compare(stored: dict[date, _Close], other: dict[date, _Close]) -> Comparison:
    """The newest :data:`SESSIONS` days both hold. Adjusted closes are
    compared, or the plain ones on a day either source gives none."""
    days = sorted(stored.keys() & other.keys())[-SESSIONS:]
    gaps: list[tuple[float, date]] = []
    for day in days:
        (close_a, adj_a), (close_b, adj_b) = stored[day], other[day]
        a, b = (close_a, close_b) if adj_a is None or adj_b is None else (adj_a, adj_b)
        gaps.append((abs(b - a) / a, day))
    worst = max(gaps, default=None)
    return Comparison(
        sessions=len(days),
        differing=sum(1 for gap, _ in gaps if gap > LIMIT),
        worst_gap=worst[0] if worst else None,
        worst_day=worst[1] if worst else None,
    )


def compare_with_source(lake: DuckDBLake, source: Any, ticker: str, today: date) -> Comparison:
    """The stored daily bars of ``ticker`` against what ``source`` gives. A
    failed fetch raises the source's own error."""
    since = today - timedelta(days=WINDOW_DAYS)
    end = datetime.combine(today, datetime.min.time())
    bars = lake.get_bars(ticker, Interval.DAY_1, datetime.combine(since, datetime.min.time()), end)
    if bars.empty:
        raise MoveError(f"{ticker} has no stored daily price to compare with")
    stored = _closes(zip(bars["timestamp"], bars["close"], bars["adj_close"], strict=True))
    rows = source.fetch_prices(ticker, since=since, until=today)
    return compare(stored, _closes((r.date, r.close, r.adj_close) for r in rows))


# ---- the record ----------------------------------------------------------------------------


def list_moves(state: SqliteState) -> list[SourceMove]:
    """Every move, newest first."""
    return [SourceMove(**dict(r)) for r in state.sql("SELECT * FROM source_moves ORDER BY id DESC")]


def get_move(state: SqliteState, move_id: int) -> SourceMove | None:
    rows = state.sql("SELECT * FROM source_moves WHERE id = ?", [move_id])
    return SourceMove(**dict(rows[0])) if rows else None


def open_move(state: SqliteState, ticker: str) -> SourceMove | None:
    rows = state.sql(
        "SELECT * FROM source_moves WHERE ticker = ? AND status IN ('held', 'active')", [ticker]
    )
    return SourceMove(**dict(rows[0])) if rows else None


def _loaded(state: SqliteState, move_id: int) -> SourceMove:
    move = get_move(state, move_id)
    if move is None:
        raise MoveError(f"no source move {move_id}")
    return move


def record_move(
    state: SqliteState,
    ticker: str,
    from_source: str,
    to_source: str,
    found: Comparison,
    *,
    actor: str,
    reason: str,
    now: datetime,
) -> SourceMove:
    """Start the move, or hold it when ``found`` does not agree."""
    if (before := open_move(state, ticker)) is not None:
        raise MoveError(f"{ticker} already has an open move to {before.to_source}")
    try:
        cur = state.execute(
            "INSERT INTO source_moves (ticker, from_source, to_source, status, sessions,"
            " differing, worst_gap, worst_day, detail, reason, requested_by, requested_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                ticker,
                from_source,
                to_source,
                "active" if found.agrees else "held",
                found.sessions,
                found.differing,
                found.worst_gap,
                found.worst_day.isoformat() if found.worst_day else None,
                found.detail,
                reason,
                actor,
                now.astimezone(UTC).isoformat(),
            ],
        )
    except sqlite3.IntegrityError as exc:  # asked twice at the same time
        raise MoveError(f"{ticker} already has an open move") from exc
    return _loaded(state, int(cur.lastrowid or 0))


def decide_move(
    state: SqliteState,
    move_id: int,
    decision: Decision,
    *,
    actor: str,
    reason: str,
    now: datetime,
) -> SourceMove:
    """Approve or refuse a held move, or end an active one: the ticker then
    goes back to the source it came from."""
    needs, gives = _STEPS[decision]
    move = _loaded(state, move_id)
    cur = state.execute(
        "UPDATE source_moves SET status = ?, decided_by = ?, decided_at = ?, decide_reason = ?"
        " WHERE id = ? AND status = ?",
        [gives, actor, now.astimezone(UTC).isoformat(), reason, move_id, needs],
    )
    if cur.rowcount != 1:
        raise MoveError(f"move {move_id} is {move.status}, so it cannot be {gives} now")
    return _loaded(state, move_id)


def moved_tickers(state_path: str | Path, from_source: str) -> dict[str, str]:
    """``ticker -> new source`` of the moves in force away from
    ``from_source``. An install without a state database has none."""
    if not Path(state_path).exists():
        return {}
    with SqliteState(state_path) as state:
        if not state.sql(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'source_moves'"
        ):
            return {}
        rows = state.sql(
            "SELECT ticker, to_source FROM source_moves"
            " WHERE status = 'active' AND from_source = ?",
            [from_source],
        )
    return {str(r["ticker"]): str(r["to_source"]) for r in rows}
