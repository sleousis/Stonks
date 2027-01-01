"""Past P&L days restated by a late split or dividend (REQ-PORT-PNL-19).

A simulated book is brought to a split or a dividend the night its row
reaches the lake. When that is after the ex-date, the snapshots from the
ex-date to the day before marked too few shares or missed the cash, and the
booking would show as a gain of its own day. :func:`restate_late_events`
adds what each of those days was short of.

The restatement lives in its own append-only table, ``pnl_restatements``.
The snapshots stay as they were written, because the next run reads the
book's cash and shares from the newest one. The P&L reads both
(:func:`snapshot_changes`). A restatement counts for the snapshot it was
made for: when a rerun writes that day again, the new snapshot already
holds the event.

A book at a real broker needs none of this. Its snapshots are the account
as the broker gave it.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

from stonks.backtest.corporate_actions import CorporateActionRecord
from stonks.core.corporate_actions import Split
from stonks.production.corporate_actions import (
    CorporateActionPlan,
    HandledEvents,
    PlannedAction,
    added_shares,
)
from stonks.production.ledger import ledger_filter
from stonks.store.bars import prices_relation
from stonks.store.state import SqliteState

__all__ = [
    "LateEvent",
    "has_restatements",
    "late_events",
    "restate_late_events",
    "snapshot_changes",
]

TABLE = "pnl_restatements"


@dataclass(frozen=True)
class _Day:
    """The newest snapshot of one day, with what was added to it before."""

    day: date
    snapshot_id: int
    positions: dict[str, float]
    value: float


def has_restatements(state: SqliteState) -> bool:
    """Whether migration 184 was applied."""
    return bool(state.sql("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", [TABLE]))


def snapshot_changes(state: SqliteState, portfolio_id: str) -> dict[int, float]:
    """What the restatements add to each snapshot's value, by snapshot id."""
    if not has_restatements(state):
        return {}
    rows = state.sql(
        f"SELECT snapshot_id, SUM(new_value - previous_value) AS change FROM {TABLE}"
        " WHERE portfolio_id = ? GROUP BY snapshot_id",
        [portfolio_id],
    )
    return {int(r["snapshot_id"]): float(r["change"]) for r in rows}


@dataclass(frozen=True)
class LateEvent:
    """What one late split or dividend added to one snapshot."""

    cause: str
    ticker: str
    ex_date: date
    change: float


def late_events(state: SqliteState, snapshot_id: int) -> tuple[LateEvent, ...]:
    """The late events added to the snapshot, in the order they were booked."""
    if not has_restatements(state):
        return ()
    rows = state.sql(
        f"SELECT cause, ticker, event_date, new_value - previous_value AS change FROM {TABLE}"
        " WHERE snapshot_id = ? ORDER BY id",
        [snapshot_id],
    )
    return tuple(
        LateEvent(r["cause"], r["ticker"], date.fromisoformat(r["event_date"]), float(r["change"]))
        for r in rows
    )


def restate_late_events(
    state: SqliteState,
    lake: Any,
    plan: CorporateActionPlan,
    records: Sequence[CorporateActionRecord],
    *,
    handled: HandledEvents,
    portfolio_id: str,
    tick_id: str,
    as_of: date,
    now: str,
) -> int:
    """Restate the days from each late event's ex-date to the day before
    ``as_of``. Call it in the transaction that books the plan, before the
    run's own snapshot. ``handled`` is the ledger before this run. Returns
    how many rows it wrote."""
    late = [p for p in plan.due if p.base_quantity is not None and p.event.ex_date < as_of]
    if not late or not has_restatements(state):
        return 0
    booked = {(r.ticker, r.timestamp.date(), r.kind): r for r in records}
    days = _days(state, portfolio_id, min(p.event.ex_date for p in late), as_of)
    closes = _closes(lake, sorted({p.event.ticker for p in late}), as_of) if days else {}
    values = {d.day: d.value for d in days}
    written = 0
    for planned in late:
        event = planned.event
        kind = "split" if isinstance(event, Split) else "dividend"
        record = booked.get((event.ticker, event.ex_date, kind))
        if record is None:  # nothing was held, so nothing was booked
            continue
        for d in days:
            if d.day < event.ex_date:
                continue
            change = _change(planned, record, d, handled, closes.get(event.ticker, []))
            if change is None or abs(change) < 1e-9:
                continue
            previous = values[d.day]
            values[d.day] = previous + change
            state.execute(
                f"INSERT INTO {TABLE} (portfolio_id, as_of, snapshot_id, previous_value,"
                " new_value, cause, ticker, event_date, tick_id, recorded_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    portfolio_id,
                    d.day.isoformat(),
                    d.snapshot_id,
                    previous,
                    values[d.day],
                    kind,
                    event.ticker,
                    event.ex_date.isoformat(),
                    tick_id,
                    now,
                ],
            )
            written += 1
    return written


def _change(
    planned: PlannedAction,
    record: CorporateActionRecord,
    day: _Day,
    handled: HandledEvents,
    closes: Sequence[tuple[date, float]],
) -> float | None:
    """What ``day`` was short of, ``None`` for a split with no close by then."""
    event = planned.event
    if not isinstance(event, Split):
        return record.cash_delta
    close = next((price for on, price in reversed(closes) if on <= day.day), None)
    if close is None:
        return None
    held = day.positions.get(event.ticker, 0.0)
    return added_shares(event, planned.base_quantity or 0.0, held, handled, day.day) * close


def _days(state: SqliteState, portfolio_id: str, first: date, as_of: date) -> list[_Day]:
    """The newest snapshot of each day from ``first`` to before ``as_of``."""
    where, params = ledger_filter(state, "portfolio_snapshots", portfolio_id)
    rows = state.sql(
        f"SELECT id, as_of, positions_json, total_value FROM portfolio_snapshots WHERE {where}"
        " AND as_of >= ? AND as_of < ? ORDER BY id",
        [*params, first.isoformat(), as_of.isoformat()],
    )
    before = snapshot_changes(state, portfolio_id)
    newest: dict[date, _Day] = {}
    for r in rows:
        day = date.fromisoformat(r["as_of"])
        newest[day] = _Day(
            day,
            int(r["id"]),
            json.loads(r["positions_json"] or "{}"),
            float(r["total_value"]) + before.get(int(r["id"]), 0.0),
        )
    return [newest[day] for day in sorted(newest)]


def _closes(lake: Any, tickers: Sequence[str], as_of: date) -> dict[str, list[tuple[date, float]]]:
    """The raw daily closes known at ``as_of``, oldest first."""
    df = lake.sql(
        f"SELECT ticker, date, close FROM {prices_relation(lake, tickers)}"
        " WHERE ticker = ANY(?) AND date < ? AND close IS NOT NULL ORDER BY ticker, date",
        [list(tickers), as_of],
    )
    out: dict[str, list[tuple[date, float]]] = {}
    for row in df.itertuples(index=False):
        day = row.date.date() if hasattr(row.date, "date") else row.date
        out.setdefault(row.ticker, []).append((day, float(row.close)))
    return out
