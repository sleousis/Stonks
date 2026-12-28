"""Replay a finished session and compare (REQ-LEAD-INTRA-5, P21).

After the close the day's recorded minutes go through the same decision
step the backtest runs, minute by minute, and every decision is compared
with the one the engine logged (:mod:`stonks.engine.session_log`). What the
book held and which strategy owned its exit come from the log at each
minute, so real fills are taken as given: only decisions and orders are
compared, never prices.

A ticker that missed minutes when the engine decided is left out for that
minute: the engine knew it and opened nothing (REQ-LEAD-LIVE-10). Also
checked is that the day's orders in the ledger are the ones the engine
says it sent.

The result is one row per portfolio and day in ``intraday_sessions``. The
owner hears about a difference once.
"""

from __future__ import annotations

import json
import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Literal, cast

import pandas as pd

from stonks.core.clock import SYSTEM_CLOCK, Clock
from stonks.core.interval import Interval
from stonks.core.stream import StreamBar
from stonks.core.types import Portfolio
from stonks.engine.driver import BarClose
from stonks.engine.session_log import LoggedDecision, LoggedRun, logged_portfolios
from stonks.engine.step import DecisionStep, StepDecision
from stonks.logging import get_logger
from stonks.production.rules._intraday import IntradayContext
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState

_log = get_logger("stonks.engine.parity")

CheckStatus = Literal["waiting", "same", "differs", "not_checked"]
#: The most differences a row keeps and a message names.
KEPT = 50
#: A session counts as finished when it was traded from its first half hour
#: to its last quarter.
LATEST_START = timedelta(minutes=30)
EARLIEST_END = timedelta(minutes=15)


@dataclass(frozen=True)
class Difference:
    portfolio_id: str
    at: datetime
    ticker: str
    #: What the engine did and what the replay does, as signed quantities.
    engine: float
    replay: float

    @property
    def words(self) -> str:
        when = f"{self.at.astimezone(UTC):%H:%M} UTC"
        return f"{when} {self.ticker}: {_deed(self.engine)}, the replay {_deed(self.replay)}"


def _deed(quantity: float) -> str:
    if not quantity:
        return "no order"
    return f"{'buy' if quantity > 0 else 'sell'} {abs(quantity):g}"


def _signed(orders: Iterable[tuple[str, str, float]]) -> dict[str, float]:
    out: dict[str, float] = {}
    for ticker, side, quantity in orders:
        out[ticker] = out.get(ticker, 0.0) + (quantity if side == "buy" else -quantity)
    return {t: q for t, q in out.items() if q}


def session_closes(
    lake: DuckDBLake, tickers: Sequence[str], interval: Interval, day: date
) -> dict[datetime, tuple[StreamBar, ...]]:
    """The recorded bars of ``day`` by the time they closed (UTC)."""
    start = datetime.combine(day, time())
    step = interval.to_timedelta()
    found: dict[datetime, list[StreamBar]] = {}
    for ticker in sorted(tickers):
        frame = lake.get_bars(ticker, interval, start, start + timedelta(days=1))
        for row in frame.to_dict("records"):
            if not math.isfinite(float(row["close"])):
                continue
            stamp = cast(pd.Timestamp, pd.Timestamp(row["timestamp"]))
            at = stamp.to_pydatetime().replace(tzinfo=UTC)
            bar = StreamBar(
                ticker,
                at,
                interval,
                float(row["open"]),
                float(row["high"]),
                float(row["low"]),
                float(row["close"]),
                round(float(row["volume"])),
                source="recording",
            )
            found.setdefault(at + step, []).append(bar)
    return {at: tuple(bars) for at, bars in sorted(found.items())}


class _Replay:
    """One run's decision step, fed with the log's holdings."""

    def __init__(self, run: LoggedRun, lake: DuckDBLake, strategies: Mapping[str, Any]) -> None:
        self.run = run
        self.portfolios = {b.id: Portfolio(cash=0.0) for b in run.books}
        self.equity: dict[str, list[tuple[datetime, float]]] = {b.id: [] for b in run.books}
        self.sent: dict[str, list[datetime]] = {b.id: [] for b in run.books}
        self.contexts: dict[str, IntradayContext] = {}
        self.logged: dict[tuple[datetime, str], LoggedDecision] = {
            (d.at, d.book_id): d for d in run.decisions
        }
        self.step = DecisionStep(
            strategies,
            run.books,
            lake,
            universe=run.universe,
            portfolio=self.portfolios.__getitem__,
            interval=Interval.parse(run.interval),
            threshold=run.threshold,
            stale_after=None if run.stale_after is None else timedelta(seconds=run.stale_after),
            intraday=lambda book_id, _at: self.contexts.get(book_id),
            listed=run.listed,
        )

    def decide(self, event: BarClose) -> list[StepDecision]:
        last_bar = {
            **self.step.last_bar_at,
            **{b.ticker: self.step.price_time(b, event.at) for b in event.bars},
        }
        for book in self.run.books:
            seen = self.logged.get((event.at, book.id))
            if seen is not None:
                self.portfolios[book.id] = seen.portfolio
                self.step.take_over(book.id, seen.portfolio.positions, seen.owner)
                self.equity[book.id] += seen.equity
                self.sent[book.id] += seen.sent_at
            self.contexts[book.id] = IntradayContext(
                now=event.at,
                equity_marks=tuple(self.equity[book.id]),
                last_bar_at=last_bar,
                sent_at=tuple(self.sent[book.id]),
                stream_stale=seen.stale if seen is not None else False,
            )
        return self.step.on_bar_close(event)


def replay_run(
    run: LoggedRun, lake: DuckDBLake, strategies: Mapping[str, Any], day: date
) -> list[Difference]:
    """Where the replay of ``run`` over the recorded minutes differs."""
    if not run.decisions:
        return []
    interval = Interval.parse(run.interval)
    portfolio_of = {b.id: str(b.portfolio_id) for b in run.books}
    replay = _Replay(run, lake, strategies)
    first, last = run.decisions[0].at, run.decisions[-1].at
    closes = session_closes(lake, run.universe, interval, day)
    # a minute the engine decided on that is not in the recording still counts
    times = sorted({at for at in closes if first <= at <= last} | {d.at for d in run.decisions})
    out: list[Difference] = []
    for sequence, at in enumerate(times, start=1):
        event = BarClose(at=at, interval=interval, bars=closes.get(at, ()), sequence=sequence)
        for decision in replay.decide(event):
            seen = replay.logged.get((at, decision.book_id))
            mine = _signed((o.ticker, str(o.side), float(o.quantity)) for o in decision.orders)
            theirs = _signed((o.ticker, o.side, o.quantity) for o in seen.orders) if seen else {}
            skip = seen.marked if seen is not None else frozenset[str]()
            for ticker in sorted({*mine, *theirs} - skip):
                a, b = theirs.get(ticker, 0.0), mine.get(ticker, 0.0)
                if not math.isclose(a, b, rel_tol=1e-6, abs_tol=1e-6):
                    out.append(Difference(portfolio_of[decision.book_id], at, ticker, a, b))
    return out


def ledger_differences(
    state: SqliteState, runs: Sequence[LoggedRun], portfolio_id: str, day: date
) -> list[str]:
    """The day's engine orders in the ledger against those the log sent. An
    order the broker refused was decided too, so its row is no difference."""
    from stonks.production.intraday_tca import is_intraday_order

    books = {b.id for r in runs for b in r.books if b.portfolio_id == portfolio_id}
    mine = [d for r in runs for d in r.decisions if d.book_id in books]
    sent = {c for d in mine for c in d.sent}
    refused = {c for d in mine for c in d.refused}
    rows = state.sql(
        "SELECT * FROM orders WHERE portfolio_id = ? AND substr(decided_at, 1, 10) = ?",
        [portfolio_id, day.isoformat()],
    )
    known = {str(r["client_id"]) for r in rows if is_intraday_order(dict(r))}
    out = [f"order {c} was sent and is not in the ledger" for c in sorted(sent - known)]
    out += [
        f"order {c} is in the ledger and in no decision" for c in sorted(known - sent - refused)
    ]
    return out


def bars_ready(lake: DuckDBLake, runs: Sequence[LoggedRun], day: date) -> bool:
    """Whether the recording reaches the last minute the engine decided on."""
    decisions = [d.at for r in runs for d in r.decisions]
    if not decisions:
        return False
    run = runs[-1]
    closes = session_closes(lake, run.universe, Interval.parse(run.interval), day)
    return bool(closes) and max(closes) >= max(decisions)


# ---- the row and the message -------------------------------------------------------------


def record_sessions(
    state: SqliteState,
    runs: Sequence[LoggedRun],
    day: date,
    window: tuple[datetime, datetime] | None,
    *,
    real_money: Iterable[str] = (),
) -> list[str]:
    """One ``waiting`` row per portfolio the day's runs traded. Returns the
    portfolios."""
    at_risk = set(real_money)
    portfolios = logged_portfolios(runs)
    for pid in portfolios:
        books = {b.id for r in runs for b in r.books if b.portfolio_id == pid}
        mine = [d for r in runs for d in r.decisions if d.book_id in books]
        sent = sorted({c for d in mine for c in d.sent})
        finished = bool(
            mine
            and window is not None
            and mine[0].at <= window[0] + LATEST_START
            and mine[-1].at >= window[1] - EARLIEST_END
        )
        filled = 0
        for i in range(0, len(sent), 500):
            chunk = sent[i : i + 500]
            marks = ",".join("?" for _ in chunk)
            filled += int(
                state.sql(
                    f"SELECT COUNT(DISTINCT order_client_id) AS n FROM fills"
                    f" WHERE order_client_id IN ({marks})",
                    chunk,
                )[0]["n"]
            )
        state.execute(
            "INSERT INTO intraday_sessions (portfolio_id, day, run_id, paper, finished, decisions,"
            " orders, filled_orders, check_status) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'waiting')"
            " ON CONFLICT (portfolio_id, day) DO UPDATE SET run_id = excluded.run_id,"
            " paper = MIN(paper, excluded.paper), finished = excluded.finished,"
            " decisions = excluded.decisions, orders = excluded.orders,"
            " filled_orders = excluded.filled_orders, check_status = 'waiting',"
            " check_json = '[]', checked_at = NULL",
            [
                pid,
                day.isoformat(),
                runs[-1].run_id,
                int(pid not in at_risk),
                int(finished),
                len(mine),
                len(sent),
                filled,
            ],
        )
    return portfolios


def save_check(
    state: SqliteState,
    portfolio_id: str,
    day: date,
    status: CheckStatus,
    details: Sequence[str],
    *,
    clock: Clock = SYSTEM_CLOCK,
) -> None:
    state.execute(
        "UPDATE intraday_sessions SET check_status = ?, check_json = ?, checked_at = ?"
        " WHERE portfolio_id = ? AND day = ?",
        [
            status,
            json.dumps(list(details)[:KEPT]),
            clock.now().astimezone(UTC).isoformat(),
            portfolio_id,
            day.isoformat(),
        ],
    )


def check_day(
    state: SqliteState,
    lake: DuckDBLake,
    runs: Sequence[LoggedRun],
    day: date,
    strategies: Mapping[str, Any],
    *,
    clock: Clock = SYSTEM_CLOCK,
    publish: Any = None,
) -> dict[str, CheckStatus]:
    """Replay the day and write each portfolio's result. The owner of a
    portfolio with a difference gets one message."""
    found = [d for run in runs for d in replay_run(run, lake, strategies, day)]
    out: dict[str, CheckStatus] = {}
    for pid in logged_portfolios(runs):
        details = [d.words for d in found if d.portfolio_id == pid]
        details += ledger_differences(state, runs, pid, day)
        status: CheckStatus = "differs" if details else "same"
        save_check(state, pid, day, status, details, clock=clock)
        out[pid] = status
        if details:
            _log.warning("parity.differs", portfolio_id=pid, day=day.isoformat(), n=len(details))
            notify_difference(state, pid, day, details, publish=publish)
    return out


def notify_difference(
    state: SqliteState,
    portfolio_id: str,
    day: date,
    details: Sequence[str],
    *,
    publish: Any = None,
) -> None:
    """Tell the owner that the day's replay decided something else."""
    from stonks.notify.events import Audience, Event
    from stonks.notify.router import configured_router

    rows = state.sql("SELECT name FROM portfolios WHERE id = ?", [portfolio_id])
    name = rows[0]["name"] if rows else portfolio_id
    more = f" and {len(details) - 1} more" if len(details) > 1 else ""
    event = Event(
        category="risk",
        level="warning",
        title=f"{name}: the replay of {day.isoformat()} decided something else",
        body=(
            "After the close the day's prices went through the same strategy again. First"
            f" difference: {details[0]}{more}. Look at the day before you let it go on."
        ),
        audience=Audience.owner_of(portfolio_id),
        dedupe_key=f"intraday-parity:{portfolio_id}:{day.isoformat()}",
        deep_link="/portfolios",
        portfolio_id=portfolio_id,
    )
    try:
        (publish or configured_router(state).publish)(event)
    except Exception as exc:  # the row says it either way
        _log.error("parity.alert_failed", portfolio_id=portfolio_id, error=str(exc))
