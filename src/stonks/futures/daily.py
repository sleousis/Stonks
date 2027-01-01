"""The daily run of every paper futures book (REQ-LEAD-FUT-4).

After the close :func:`run_futures_books` marks each book on the day's
closing prices, then rolls or closes what is due, and sends the trader a
notice the same day for a roll that did not finish. Running the same day
again is safe: a mark at the same price moves nothing, a finished roll is
not due any more, and a failed one is tried again.

Prices are the contracts' daily bars in the lake, for that exact day. A due
contract with no price that day stays held and alerts. A halt on the
portfolio is respected: a stop of new positions closes what is due and
opens nothing, and a full stop leaves the contract held and alerts.

:func:`hold` puts a share of a book into one contract.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from stonks.core.futures import FuturesContract
from stonks.futures.ledger import (
    book_row,
    book_sessions,
    held_symbols,
    load_book,
    mark_sent,
    open_books,
    record_alert,
    save_book,
    unsent_alerts,
)
from stonks.futures.paper import (
    FillFailed,
    FuturesPaperBook,
    RollAlert,
    RollOutcome,
    roll_alert_event,
)
from stonks.futures.roll import is_due
from stonks.futures.settings import FuturesSettings
from stonks.logging import get_logger
from stonks.store.futures import load_contracts
from stonks.store.state import SqliteState

__all__ = ["FuturesRunSummary", "closes", "hold", "latest_closes", "run_futures_books"]

_log = get_logger("stonks.futures.daily")

#: The oldest close a trade by hand may use.
MAX_PRICE_AGE_DAYS = 5


@dataclass
class FuturesRunSummary:
    books: int = 0
    rolled: int = 0
    closed: int = 0
    #: Contracts whose roll did not finish, tried again at the next run.
    failed: int = 0
    #: Books that could not be worked at all.
    broken: int = 0
    alerts_sent: int = 0
    outcomes: list[RollOutcome] = field(default_factory=list)

    def as_dict(self) -> dict[str, int]:
        keys = ("books", "rolled", "closed", "failed", "broken", "alerts_sent")
        return {k: getattr(self, k) for k in keys}


def latest_closes(
    lake: Any, symbols: Iterable[str], day: date, max_age_days: int = 0
) -> dict[str, float]:
    """The newest close of each symbol, at most ``max_age_days`` before
    ``day`` and never after it. A symbol without one is left out."""
    names = sorted(set(symbols))
    if not names:
        return {}
    rows = lake.con.execute(
        f"SELECT ticker, arg_max(close, date) FROM {lake.prices_for(names)}"
        " WHERE ticker = ANY(?) AND date BETWEEN ? AND ? AND close > 0 GROUP BY ticker",
        [names, day - timedelta(days=max_age_days), day],
    ).fetchall()
    return {str(t): float(c) for t, c in rows if c is not None}


def closes(lake: Any, symbols: Iterable[str], day: date) -> dict[str, float]:
    """The closes of ``day`` itself."""
    return latest_closes(lake, symbols, day)


def _contracts(lake: Any, symbols: Iterable[str]) -> list[FuturesContract]:
    """The held contracts and every contract of the same roots."""
    names = sorted(set(symbols))
    if not names:
        return []
    roots = sorted({c.root for c in load_contracts(lake.con, symbols=names)})
    return [c for root in roots for c in load_contracts(lake.con, root=root)]


def _apply_halts(state: SqliteState, book: FuturesPaperBook, day: date) -> bool:
    """Put the portfolio's halts on ``book``. True when all trading is stopped."""
    from stonks.production.halts import active_halts

    owner = state.sql("SELECT owner_id FROM portfolios WHERE id = ?", [book.portfolio_id])
    halts = active_halts(
        state,
        day,
        portfolio_id=book.portfolio_id,
        user_id=str(owner[0]["owner_id"]) if owner else None,
    )
    if halts:
        book.may_open = False
    if not any(h.halt == "all" for h in halts):
        return False

    def stopped(symbol: str, quantity: int, price: float) -> float:
        raise FillFailed("trading is stopped")

    book.fill_hook = stopped
    return True


def _warm_calendars(contracts: Iterable[FuturesContract], day: date) -> None:
    """Build the exchange calendars before a write lock is taken."""
    book_sessions(contracts)(day, day + timedelta(days=1))


def _work(
    state: SqliteState,
    portfolio_id: str,
    contracts: list[FuturesContract],
    prices: Mapping[str, float],
    day: date,
    settings: FuturesSettings | None,
) -> list[RollOutcome]:
    with state.transaction():
        row = book_row(state, portfolio_id)
        if row is None or (row.last_day is not None and row.last_day > day):
            return []  # a late run of an old day never moves a newer book
        book = load_book(state, portfolio_id, contracts, settings)
        _apply_halts(state, book, day)
        book.mark(prices)
        outcomes = book.roll_due(day, prices)
        save_book(state, book, day)
    return outcomes


def run_futures_books(
    state: SqliteState,
    lake: Any,
    day: date,
    publish: Callable[[Any], Any],
    settings: FuturesSettings | None = None,
) -> FuturesRunSummary:
    """Mark and roll every book for ``day``. One bad book never stops the
    others, and its owner is told."""
    out = FuturesRunSummary()
    for pid in open_books(state):
        out.books += 1
        held: dict[str, int] = {}
        try:
            held = held_symbols(state, pid)
            contracts = _contracts(lake, held)
            prices = closes(lake, [c.symbol for c in contracts], day)
            _warm_calendars(contracts, day)
            outcomes = _work(state, pid, contracts, prices, day, settings)
        except Exception as exc:
            _log.error("futures.daily.book_failed", portfolio_id=pid, error=str(exc))
            out.broken += 1
            for symbol in held:
                text = "the book could not be worked, so its rolls were not checked"
                record_alert(state, RollAlert(day, symbol, text, pid))
            continue
        out.outcomes.extend(outcomes)
        out.rolled += sum(o.status == "rolled" for o in outcomes)
        out.closed += sum(o.status == "closed" for o in outcomes)
        out.failed += sum(o.status == "failed" for o in outcomes)
    for alert in unsent_alerts(state):
        try:
            publish(roll_alert_event(alert))
        except Exception as exc:  # the next run sends it
            _log.error("futures.daily.alert_failed", symbol=alert.symbol, error=str(exc))
            continue
        mark_sent(state, alert)
        out.alerts_sent += 1
    return out


def hold(
    state: SqliteState,
    lake: Any,
    portfolio_id: str,
    symbol: str,
    weight: float,
    day: date,
    settings: FuturesSettings | None = None,
) -> list[str]:
    """Put ``weight`` of the book (its full contract value, -1 to 1, 0
    closes) into ``symbol`` and nothing else, at the newest closing price.
    Returns the notes of the sizing."""
    cfg = settings or FuturesSettings()
    if not -1.0 <= weight <= 1.0:
        raise ValueError("a weight is between -1 and 1: futures are never held with leverage")
    row = book_row(state, portfolio_id)
    if row is None:
        raise ValueError("this portfolio has no paper futures book yet")
    if row.last_day is not None and row.last_day > day:
        raise ValueError(f"the book is already marked for {row.last_day.isoformat()}")
    contracts = {
        c.symbol: c for c in _contracts(lake, [symbol, *held_symbols(state, portfolio_id)])
    }
    front = contracts.get(symbol)
    if front is None:
        raise ValueError(f"no stored contract {symbol!r}")
    if not front.priceable:
        raise ValueError(f"{symbol} gets no price: it is missing {', '.join(front.missing())}")
    if front.currency != row.currency:
        raise ValueError(f"{symbol} trades in {front.currency} and the book is in {row.currency}")
    prices = latest_closes(lake, contracts, day, MAX_PRICE_AGE_DAYS)
    if symbol not in prices:
        raise ValueError(f"{symbol} has no price in the last {MAX_PRICE_AGE_DAYS} days")
    _warm_calendars(contracts.values(), day)
    with state.transaction():
        book = load_book(state, portfolio_id, contracts.values(), cfg)
        stopped = _apply_halts(state, book, day)
        if stopped or (weight and not book.may_open):
            raise ValueError("trading is stopped for this portfolio")
        if weight and is_due(front, day, cfg.roll_sessions, book.sessions_left):
            raise ValueError(
                f"{symbol} is within {cfg.roll_sessions} sessions of its last safe day. "
                "Choose a later contract"
            )
        book.mark(prices)
        sized = book.rebalance(day, prices, front, weight)
        save_book(state, book, day)
    notes = list(sized.notes)
    kept = sorted(s for s in book.positions if s != symbol)
    if kept:
        notes.append(f"{', '.join(kept)} has no price now, so it is still held")
    if weight and not book.positions.get(symbol):
        notes.append(f"the book is too small for one contract of {symbol} at that share")
    return notes
