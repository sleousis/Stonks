"""Daily P&L from portfolio snapshots (roadmap 2.5c), behind ``stonks pnl``.

Both the real portfolio and a shadow strategy's virtual portfolio are keyed
by the tick's trading date (``as_of``), so their rows line up day for day:

- real: one portfolio's (``portfolio_id``, default the default portfolio;
  its broker-sync snapshots included) last ``portfolio_snapshots`` row per ``as_of`` (a same-day
  rerun supersedes the earlier run). Rows written before ``as_of`` existed
  fall back to the UTC date of ``taken_at``;
- shadow: ``shadow_portfolio_snapshots`` already has one row per ``as_of``.

``daily_change`` / ``daily_return`` compare a row with the previous row and
``days_elapsed`` says how many calendar days apart they are. When more than
``max_gap_days`` (default 4, a long weekend) separate the two, the daily
fields are left ``None``: a return over missed ticks is not a daily return.

Returns and drawdown are measured from inception (the first snapshot) even
when ``since`` trims the displayed window, so a row's numbers don't change
with the window you ask for.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING

from stonks.accounts.models import DEFAULT_PORTFOLIO_ID
from stonks.core.instruments import market_of
from stonks.production.ledger import ledger_filter
from stonks.production.pnl_restate import has_restatements, snapshot_changes
from stonks.scheduling.calendar import business_days_between
from stonks.store.state import SqliteState

if TYPE_CHECKING:
    from stonks.insights.returns import Flow

DEFAULT_MAX_GAP_DAYS = 4

#: The market the daily run follows: figures with no tickers of their own
#: (cash alone, a test book) are judged on its days.
_RUN_MARKET = "US"


def stale_as_of(day: date, today: date, tickers: Iterable[str] = ()) -> bool:
    """True when the newest price behind a P&L figure, dated ``day``, is
    older than one trading day on ``today``: a whole trading day passed
    between them (REQ-PORT-PNL-13). ``tickers`` are the ones the figure
    covers. One exchange that traded is enough, and an exchange holiday is
    no trading day. Weekends never count, for crypto either, so Friday's
    figure read on Monday is fresh."""
    markets = {market_of(t) for t in tickers} or {_RUN_MARKET}
    after = day + timedelta(days=1)
    return any(business_days_between(m, after, today) > 0 for m in markets)


def old_price_day(state: SqliteState, portfolio_id: str, now: datetime) -> date | None:
    """The oldest price day behind the latest value of a book, when one of
    its positions has missed more than a session (REQ-DATA-LOSS-4). ``None``
    when every price is fresh, or nobody can tell. A daily run values a
    position at its last known price, so the snapshot's own day hides it.

    Read from the run that wrote the snapshot (its ``bar_sessions``), never
    from the lake. A broker-sync snapshot is valued by the broker."""
    from stonks.scheduling.calendar import last_closed_session

    where, params = ledger_filter(state, "portfolio_snapshots", portfolio_id)
    rows = state.sql(
        "SELECT s.positions_json, s.source, t.summary_json FROM"
        f" (SELECT * FROM portfolio_snapshots WHERE {where} ORDER BY id DESC LIMIT 1) s"
        " LEFT JOIN tick_runs t ON t.id = s.tick_id",
        params,
    )
    if not rows or rows[0]["source"] == "sync" or not rows[0]["summary_json"]:
        return None
    try:
        positions = json.loads(rows[0]["positions_json"] or "{}")
        summary = json.loads(rows[0]["summary_json"])
        books = summary.get("portfolios")
        book = books.get(portfolio_id) if isinstance(books, dict) else summary
        sessions = {
            date.fromisoformat(day): tickers
            for day, tickers in ((book or {}).get("bar_sessions") or {}).items()
        }
    except (ValueError, AttributeError):
        return None
    held = {t for t, quantity in positions.items() if abs(float(quantity or 0.0)) > 1e-12}
    for day in sorted(sessions):
        for ticker in held.intersection(sessions[day]):
            if not stale_as_of(day, _utc_day(now), [ticker]):
                continue
            due = last_closed_session(ticker, None, now - timedelta(days=1))
            if due is not None and day < due:
                return day
    return None


def _utc_day(now: datetime) -> date:
    return now.astimezone(UTC).date()


@dataclass(frozen=True)
class PnlCorrection:
    """One change to a past day's value (REQ-PORT-PNL-19): a newer snapshot
    now counts, or a late split or dividend was added to the one there is.
    That day and the day after recompute."""

    day: date
    previous_value: float
    new_value: float
    #: ``tick``, ``sync`` or ``import``: which writer changed the day.
    source: str
    tick_id: str | None
    recorded_at: str
    #: Why, when it is known: ``split`` or ``dividend``, with its ticker and
    #: ex-date. ``None`` for a snapshot written again.
    cause: str | None = None
    ticker: str | None = None
    event_date: date | None = None

    @property
    def change(self) -> float:
        return self.new_value - self.previous_value


def load_corrections(
    state: SqliteState, portfolio_id: str, *, since: date | None = None
) -> list[PnlCorrection]:
    """The portfolio's recorded corrections, oldest first (none before
    migration 109), with the restatements of late splits and dividends."""
    if not state.sql(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'pnl_corrections'"
    ):
        return []
    restated: list[PnlCorrection] = []
    if has_restatements(state):
        restated = [
            PnlCorrection(
                day=date.fromisoformat(r["as_of"]),
                previous_value=float(r["previous_value"]),
                new_value=float(r["new_value"]),
                source="tick",
                tick_id=r["tick_id"],
                recorded_at=r["recorded_at"],
                cause=r["cause"],
                ticker=r["ticker"],
                event_date=date.fromisoformat(r["event_date"]),
            )
            for r in state.sql(
                "SELECT * FROM pnl_restatements WHERE portfolio_id = ? AND as_of >= ? ORDER BY id",
                [portfolio_id, since.isoformat() if since else ""],
            )
        ]
    rows = state.sql(
        "SELECT as_of, previous_value, new_value, source, tick_id, recorded_at"
        " FROM pnl_corrections WHERE portfolio_id = ? AND as_of >= ? ORDER BY id",
        [portfolio_id, since.isoformat() if since else ""],
    )
    corrected = [
        PnlCorrection(
            day=date.fromisoformat(r["as_of"]),
            previous_value=float(r["previous_value"]),
            new_value=float(r["new_value"]),
            source=r["source"],
            tick_id=r["tick_id"],
            recorded_at=r["recorded_at"],
        )
        for r in rows
    ]
    return sorted([*corrected, *restated], key=lambda c: _utc(c.recorded_at))


@dataclass(frozen=True)
class PnlRow:
    day: date
    total_value: float
    daily_change: float | None
    daily_return: float | None
    cumulative_return: float | None
    drawdown: float  # <= 0, relative to the running peak
    days_elapsed: int | None = None  # calendar days since the previous row


def daily_pnl(
    points: Sequence[tuple[date, float]],
    since: date | None = None,
    *,
    max_gap_days: int = DEFAULT_MAX_GAP_DAYS,
) -> list[PnlRow]:
    rows: list[PnlRow] = []
    if not points:
        return rows
    base = points[0][1]
    peak = float("-inf")
    prev: tuple[date, float] | None = None
    for day, value in points:
        peak = max(peak, value)
        elapsed = None if prev is None else (day - prev[0]).days
        # Only compare with a previous row inside the gap limit.
        prev_value = (
            prev[1]
            if prev is not None and elapsed is not None and elapsed <= max_gap_days
            else None
        )
        change = None if prev_value is None else value - prev_value
        daily_return = None if not prev_value else value / prev_value - 1
        cumulative = None if base == 0 else value / base - 1
        drawdown = 0.0 if peak <= 0 else min(value / peak - 1, 0.0)
        rows.append(
            PnlRow(
                day=day,
                total_value=value,
                daily_change=change,
                daily_return=daily_return,
                cumulative_return=cumulative,
                drawdown=drawdown,
                days_elapsed=elapsed,
            )
        )
        prev = (day, value)
    if since is not None:
        rows = [r for r in rows if r.day >= since]
    return rows


@dataclass(frozen=True)
class DayChange:
    """The headline "value and change on the day" of a book: its last daily
    row against the one before, with the deposits and withdrawals between
    them taken out, so new money is never a gain. The one source for every
    page that shows a book's day change (Today, Dashboard, Insights), so they
    never differ."""

    day: date
    value: float
    #: ``None`` with a single row or across a gap (see :func:`daily_pnl`).
    previous_day: date | None
    change: float | None
    change_pct: float | None
    #: Deposits less withdrawals after ``previous_day``, not in ``change``.
    net_flows: float = 0.0


def day_change(rows: Sequence[PnlRow], flows: Sequence[Flow] | None = ()) -> DayChange | None:
    """The day change of the last of ``rows`` (``None`` without rows), with
    ``flows`` taken out. A flow lands at the start of its day, as in
    :func:`stonks.insights.returns.twr`, so the percent is the day's
    time-weighted return. ``flows=None`` says one has no exchange rate: the
    change is then unknown, never a guess."""
    if not rows:
        return None
    last = rows[-1]
    previous, change, pct, moved = None, last.daily_change, None, 0.0
    if change is not None and last.days_elapsed is not None:
        previous = date.fromordinal(last.day.toordinal() - last.days_elapsed)
        if flows is None:
            change = None
        else:
            inside = [f for f in flows if previous < f.day <= last.day]
            moved = sum(f.amount for f in inside if f.confirmed)
            pct = last.daily_return
            if inside:
                # cash nobody confirmed as a deposit yet is no gain either
                came = sum(f.amount for f in inside)
                base = last.total_value - change + came
                change -= came
                pct = change / base if base > 0 else None
    return DayChange(
        day=last.day,
        value=last.total_value,
        previous_day=previous,
        change=change,
        change_pct=pct,
        net_flows=moved,
    )


def load_pnl(
    state: SqliteState,
    since: date | None = None,
    strategy_id: str | None = None,
    *,
    portfolio_id: str = DEFAULT_PORTFOLIO_ID,
) -> list[PnlRow]:
    """``portfolio_id``'s P&L, or a shadow strategy's virtual P&L when
    ``strategy_id`` is given."""
    if strategy_id is not None:
        rows = state.sql(
            "SELECT as_of, total_value FROM shadow_portfolio_snapshots "
            "WHERE strategy_id = ? ORDER BY as_of",
            [strategy_id],
        )
        points = [(date.fromisoformat(r["as_of"]), float(r["total_value"])) for r in rows]
        return daily_pnl(points, since=since)

    where, params = ledger_filter(state, "portfolio_snapshots", portfolio_id)
    rows = state.sql(
        "SELECT id, as_of, taken_at, total_value FROM portfolio_snapshots"
        f" WHERE {where} ORDER BY id",
        params,
    )
    # what a late split or dividend adds to the days before it was booked
    late = snapshot_changes(state, portfolio_id)
    by_day: dict[date, float] = {}
    for r in rows:
        # Later ids win: a same-as_of rerun supersedes the earlier run.
        by_day[_snapshot_day(r["as_of"], r["taken_at"])] = float(r["total_value"]) + late.get(
            int(r["id"]), 0.0
        )
    points = sorted(by_day.items())
    return daily_pnl(points, since=since)


def _snapshot_day(as_of: str | None, taken_at: str) -> date:
    if as_of:
        return date.fromisoformat(as_of)
    return _utc(taken_at).date()


def _utc(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)
