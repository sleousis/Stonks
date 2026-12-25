"""Fills from stored trades and quotes (REQ-LEAD-TICK-4).

:class:`TickFillModel` stands in front of the bar fill model of an intraday
backtest. For one order in one bar it uses, in this order:

1. **trades**: the stored trades of that bar. The order takes them as they
   came, at most ``max_participation`` of each (all of it without a cap), so
   it never fills more than was traded. A limit takes only trades within it: a
   limit the market already met pays what was traded, one that waited pays its
   limit. A stop takes the trades from the one that reached it.
2. **quotes**: the middle of the last stored quote before the bar, at most a
   minute old.
3. **bars**: the bar model's own rule.

A stored quote also gives the half spread the order pays, in place of the cost
model's guess for the asset class (``FillDecision.half_spread_bps``). Nothing
is charged twice: a trade's price has no spread of its own in it, because
trades happen on both sides.

Only days that are over are used, so a backtest never shows today's live
prices of the data vendor to somebody else (LEAD7). Trades whose prices are
not on the bar's scale (a split since they were stored) are left alone, and
the bar fills the order.

Seconds and ticks never reach a strategy: it decides on bars of one minute or
longer (LEAD19).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal, Protocol

import numpy as np

from stonks.backtest.fill_settings import MarketStatsSpec
from stonks.backtest.fills import BarQuote, FillDecision, FillModel
from stonks.core.timeutil import day_start
from stonks.core.timing import timed
from stonks.core.types import Fill, Order
from stonks.logging import get_logger

_log = get_logger("stonks.backtest.tick_fills")

FillSource = Literal["trades", "quotes", "bars"]

#: A quote older than this says nothing about the price now.
MAX_QUOTE_AGE = timedelta(seconds=60)
#: How far outside the bar's low and high a trade price may lie.
SCALE_TOLERANCE = 0.05
#: The bar model said the order came too late, whatever was traded.
_TOO_LATE = ("gap", "session_end")
_DUST = 1e-9


class TickStore(Protocol):
    """What this needs of :class:`stonks.raw_trades.store.RawTradeStore`."""

    def days(self) -> list[date]: ...

    def trades(self, ticker: str, start: datetime, end: datetime) -> Any: ...

    def quotes(self, ticker: str, start: datetime, end: datetime) -> Any: ...


@dataclass(frozen=True)
class _Day:
    """One ticker's stored day, times as microseconds since 1970."""

    day: date
    at: np.ndarray
    price: np.ndarray
    size: np.ndarray
    quote_at: np.ndarray
    bid: np.ndarray
    ask: np.ndarray


_NONE = np.empty(0)


def _micros(when: datetime) -> int:
    aware = when if when.tzinfo is not None else when.replace(tzinfo=UTC)
    return int((aware - datetime(1970, 1, 1, tzinfo=UTC)) / timedelta(microseconds=1))


class StoredTicks:
    """Reads the store a day at a time. A backtest moves forward, so each
    ticker's last day is kept in memory and nothing else."""

    def __init__(self, store: TickStore, *, before: date) -> None:
        self._store = store
        self._days = {d for d in store.days() if d < before}
        self._last: dict[str, _Day] = {}

    @property
    def empty(self) -> bool:
        return not self._days

    def trades(self, ticker: str, start: datetime, end: datetime) -> tuple[np.ndarray, np.ndarray]:
        """Prices and sizes in ``[start, end)``, oldest first."""
        parts = []
        day = start.date()
        while day <= (end - timedelta(microseconds=1)).date():
            held = self._day(ticker, day)
            if held is not None:
                lo, hi = np.searchsorted(held.at, [_micros(start), _micros(end)], side="left")
                parts.append((held.price[lo:hi], held.size[lo:hi]))
            day += timedelta(days=1)
        if not parts:
            return _NONE, _NONE
        if len(parts) == 1:
            return parts[0]
        return np.concatenate([p for p, _ in parts]), np.concatenate([s for _, s in parts])

    def quote_before(self, ticker: str, when: datetime) -> tuple[float, float] | None:
        """The last bid and ask at or before ``when``, or ``None`` when there
        is none, it is old or it is crossed."""
        held = self._day(ticker, when.date())
        if held is None or not len(held.quote_at):
            return None
        now = _micros(when)
        i = int(np.searchsorted(held.quote_at, now, side="right")) - 1
        if i < 0 or now - held.quote_at[i] > MAX_QUOTE_AGE / timedelta(microseconds=1):
            return None
        bid, ask = float(held.bid[i]), float(held.ask[i])
        return (bid, ask) if 0 < bid <= ask else None

    def _day(self, ticker: str, day: date) -> _Day | None:
        if day not in self._days:
            return None
        held = self._last.get(ticker)
        if held is None or held.day != day:
            held = self._last[ticker] = self._read(ticker, day)
        return held

    @timed("reading")
    def _read(self, ticker: str, day: date) -> _Day:
        start = day_start(day)
        end = start + timedelta(days=1)
        try:
            trades = self._store.trades(ticker, start, end)
            quotes = self._store.quotes(ticker, start, end)
        except Exception as exc:  # a day removed or half written: the bars still fill
            _log.warning("tick_fills.day_unreadable", ticker=ticker, day=str(day), error=str(exc))
            return _Day(day, _NONE, _NONE, _NONE, _NONE, _NONE, _NONE)

        def times(frame: Any) -> np.ndarray:
            return frame["timestamp"].to_numpy("datetime64[us]").astype("int64")

        def floats(frame: Any, name: str) -> np.ndarray:
            return frame[name].to_numpy("float64")

        return _Day(
            day,
            times(trades),
            floats(trades, "price"),
            floats(trades, "size"),
            times(quotes) if len(quotes) else _NONE,
            floats(quotes, "bid") if len(quotes) else _NONE,
            floats(quotes, "ask") if len(quotes) else _NONE,
        )


class TickFillModel:
    """See the module doc. One instance serves one backtest."""

    def __init__(self, bars: FillModel, ticks: StoredTicks) -> None:
        self._bars = bars
        self._ticks = ticks
        settings = getattr(bars, "settings", None)
        self._share: float | None = getattr(settings, "max_participation", None)
        self._by_adv = getattr(settings, "participation_basis", "bar_volume") == "adv"
        self._carry: bool = getattr(settings, "carry_unfilled", True)
        #: Where each order's price came from, by client id.
        self._sources: dict[str, FillSource] = {}
        self._off_scale: set[str] = set()

    @property
    def market_stats_spec(self) -> MarketStatsSpec | None:
        return getattr(self._bars, "market_stats_spec", None)

    def source_of(self, client_id: str) -> FillSource:
        return self._sources.get(client_id, "bars")

    def decide(self, order: Order, quote: BarQuote) -> FillDecision:
        self._sources.pop(order.client_id, None)  # an order may try again on a later bar
        by_bar = self._bars.decide(order, quote)
        if quote.start is None or not quote.bar_days or by_bar.reason in _TOO_LATE:
            return by_bar
        end = quote.start + timedelta(days=quote.bar_days)
        book = self._ticks.quote_before(order.ticker, quote.start)
        spread = _half_spread_bps(book)
        prices, sizes = self._ticks.trades(order.ticker, quote.start, end)
        if len(prices) and self._on_scale(order.ticker, prices, quote):
            self._sources[order.client_id] = "trades"
            return self._take(order, quote, prices, sizes, spread)
        if book is not None and by_bar.price is not None and by_bar.quantity > 0:
            middle = (book[0] + book[1]) / 2.0
            if self._on_scale(order.ticker, np.array([middle]), quote):
                self._sources[order.client_id] = "quotes"
                price = middle if order.order_type == "market" else by_bar.price
                return FillDecision(
                    by_bar.quantity, price, by_bar.carry, by_bar.reason, half_spread_bps=spread
                )
        return by_bar

    def _take(
        self,
        order: Order,
        quote: BarQuote,
        prices: np.ndarray,
        sizes: np.ndarray,
        spread: float | None,
    ) -> FillDecision:
        """Walk the bar's trades until the order is done."""
        paid, reason = _eligible(order, prices)
        if paid is None:
            return FillDecision.none(reason or "not_triggered")
        share = 1.0 if self._share is None or self._by_adv else self._share
        open_to_us = np.where(np.isnan(paid), 0.0, sizes * share)
        want = order.quantity
        if self._share is not None and self._by_adv and quote.adv is not None:
            want = min(want, self._share * quote.adv)
        before = np.concatenate([[0.0], np.cumsum(open_to_us)[:-1]])
        taken = np.clip(want - before, 0.0, open_to_us)
        quantity = float(taken.sum())
        if quantity <= 0:
            return FillDecision.none("participation", carry=order.quantity if self._carry else 0.0)
        filled = taken > 0
        price = float(np.dot(taken[filled], paid[filled]) / quantity)
        rest = order.quantity - quantity
        if rest <= _DUST * order.quantity:
            return FillDecision(order.quantity, price, half_spread_bps=spread)
        return FillDecision(
            quantity,
            price,
            carry=rest if self._carry else 0.0,
            reason="participation",
            half_spread_bps=spread,
        )

    def _on_scale(self, ticker: str, prices: np.ndarray, quote: BarQuote) -> bool:
        """Whether these prices belong to this bar. A split between the day
        the trades were stored and the day the bars were loaded moves one of
        them by a multiple."""
        low = min(quote.open, quote.low if quote.low is not None else quote.open)
        high = max(quote.open, quote.high if quote.high is not None else quote.open)
        typical = float(np.median(prices))
        if low * (1 - SCALE_TOLERANCE) <= typical <= high * (1 + SCALE_TOLERANCE):
            return True
        if ticker not in self._off_scale:
            self._off_scale.add(ticker)
            _log.warning("tick_fills.off_scale", ticker=ticker, typical=typical, low=low, high=high)
        return False


def _half_spread_bps(book: tuple[float, float] | None) -> float | None:
    if book is None:
        return None
    bid, ask = book
    return (ask - bid) / (ask + bid) * 10_000.0


def _eligible(order: Order, prices: np.ndarray) -> tuple[np.ndarray | None, str | None]:
    """What the order would pay in each trade, NaN where it cannot take part."""
    buy = order.side == "buy"
    kind = order.order_type
    if kind == "market":
        return prices, None
    paid = prices.copy()
    if kind in ("stop", "stop_limit"):
        stop = getattr(order, "stop_price", None)
        if stop is None and kind == "stop":
            stop = order.limit_price
        if stop is None:
            return None, "missing_stop_price"
        reached = np.flatnonzero(prices >= stop if buy else prices <= stop)
        if not len(reached):
            return None, "stop_not_triggered"
        paid[: reached[0]] = np.nan
        if kind == "stop":
            return paid, None
        first = int(reached[0])
    else:
        first = 0
    limit = order.limit_price
    if limit is None:
        return None, "missing_limit_price"
    within = prices <= limit if buy else prices >= limit
    within[:first] = False
    if not within.any():
        return None, "limit_not_reached"
    # met at once: it takes what is offered until the market leaves the limit.
    # after that it waits, and a waiting limit is filled at its own price.
    at_once = np.zeros(len(prices), dtype=bool)
    at_once[first:] = np.logical_and.accumulate(within[first:])
    paid = np.where(at_once, prices, limit)
    paid[~within] = np.nan
    return paid, None


# ---- what a result says about its fills -------------------------------------------


@dataclass(frozen=True)
class BarOnlyResult:
    """The same backtest with every fill taken from the bars."""

    final_return: float
    sharpe: float
    max_drawdown: float
    n_trades: int
    costs_paid: float


@dataclass(frozen=True)
class FillSources:
    """How many fills came from trades, quotes and bars."""

    trades: int
    quotes: int
    bars: int
    bar_only: BarOnlyResult

    @property
    def total(self) -> int:
        return self.trades + self.quotes + self.bars

    def share(self, source: FillSource) -> float | None:
        """Part of the fills that used ``source`` (``None`` without a fill)."""
        return getattr(self, source) / self.total if self.total else None


def count_sources(
    model: TickFillModel, fills: Iterable[Fill], bar_only: BarOnlyResult
) -> FillSources:
    counts: dict[FillSource, int] = {"trades": 0, "quotes": 0, "bars": 0}
    for fill in fills:
        counts[model.source_of(fill.order_client_id)] += 1
    return FillSources(**counts, bar_only=bar_only)
