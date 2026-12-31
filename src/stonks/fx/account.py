"""One account currency for a simulated book (REQ-LAB-DATA-15, REQ-PORT-CON-19).

A backtest keeps its cash, its values and its costs in one currency, in the
major unit: 10,000 means 10,000 pounds, never 10,000 pence. The lake keeps
each price as it was quoted, so :class:`AccountMoney` turns quotes into
account money in two steps:

1. the quote's minor unit into the major one (:class:`~stonks.fx.units.MoneyUnits`),
2. the instrument's currency into the account's, at the rate known then.

It is the view a live book has (:class:`~stonks.fx.book.BookFx`), made for
any day of a run, with the same rules: a ticker with no rate, or with one too
old, opens nothing and its currency is named, and a holding is still valued
at the latest rate there is.

Which rate a bar reads
----------------------
A stored rate is its day's close, so nobody knows it before the day ends (P12).

- At a bar's **close** the rate of the day the bar ends on is known, which is
  what a trading run reads on that day (:meth:`AccountMoney.at_close`).
- At a bar's **open** only the day before is (:meth:`AccountMoney.at_open`).
- An intraday bar ends before its day does, so both read the day before.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Iterable, Mapping
from datetime import date, datetime, timedelta
from typing import Any

import numpy as np
import pandas as pd

from stonks.core.interval import Interval, decision_reach
from stonks.core.timeutil import as_datetime
from stonks.fx.book import BookFx, book_fx
from stonks.fx.freshness import pair_problem
from stonks.fx.rates import FxRates, load_fx_rates, normalize_currency
from stonks.fx.units import PRICE_COLUMNS, MoneyUnits, money_units

__all__ = ["AccountMoney", "account_currency", "gaps_message", "load_account_money", "rate_gaps"]

_ONE_DAY = timedelta(days=1)


def account_currency(currencies: Mapping[str, str], requested: str | None = None) -> str | None:
    """The currency a book of these tickers is kept in: the one asked for,
    else the one most of them trade in (the first by name on a tie). ``None``
    when nothing says."""
    if requested:
        return normalize_currency(requested)[0]
    counts = Counter(currencies.values())
    return min(counts, key=lambda c: (-counts[c], c)) if counts else None


class AccountMoney:
    """Turns quotes into the account's ``currency`` (see the module doc).

    ``converts`` is false when every ticker trades in it already: then only
    the minor unit is handled and no rate is ever read. A ticker with no
    stored currency is taken to be in the account's."""

    def __init__(
        self,
        currency: str | None = None,
        units: MoneyUnits | None = None,
        rates: FxRates | None = None,
        interval: Interval = Interval.DAY_1,
        *,
        sure: bool = True,
    ) -> None:
        self.currency = currency
        #: Off when a ticker has no stored currency and none was asked for:
        #: the book works, but nobody should be told what its money is.
        self.sure = sure
        self.units = units if units is not None else MoneyUnits()
        self.rates = rates if rates is not None else FxRates([])
        self.foreign: dict[str, str] = {
            t: c for t, c in self.units.currencies.items() if currency and c != currency
        }
        self._interval = interval
        #: The views of the last days asked for: a run walks forward.
        self._views: dict[date, BookFx] = {}

    @property
    def converts(self) -> bool:
        return bool(self.foreign)

    @property
    def label(self) -> str | None:
        """The currency to write next to an amount, or ``None``."""
        return self.currency if self.sure else None

    def at_close(self, stamp: date) -> BookFx | None:
        """The rates known at the close of the bar stamped ``stamp``, or
        ``None`` when nothing converts."""
        return self._view(self._close_day(stamp)) if self.foreign else None

    def at_open(self, stamp: date) -> BookFx | None:
        """The rates known at the open of the bar stamped ``stamp``."""
        return self._view(_day(stamp) - _ONE_DAY) if self.foreign else None

    def factors(self, ticker: str, stamps: Iterable[date]) -> np.ndarray:
        """What the lake's price of ``ticker`` is multiplied by to be account
        money at the close of each bar in ``stamps``; ``NaN`` while no rate
        is known."""
        scale = self.units.scale(ticker)
        stamps = list(stamps)
        source = self.foreign.get(ticker)
        if source is None or self.currency is None:
            return np.full(len(stamps), scale)
        rates = (self.rates.rate(source, self.currency, self._close_day(s)) for s in stamps)
        return np.array([math.nan if r is None else r * scale for r in rates], dtype=float)

    def bars_in_account(self, bars: pd.DataFrame) -> pd.DataFrame:
        """A copy of ``bars`` (``ticker``, ``timestamp`` and prices as the
        lake keeps them) in account money, each row at its own close."""
        out = self.units.bars_in_major(bars)
        columns = [c for c in PRICE_COLUMNS if c in out.columns]
        for ticker in self.foreign:
            rows = out.index[(out["ticker"] == ticker).to_numpy()]
            if not len(rows):
                continue
            if out is bars:
                out = bars.copy()
            rate = self.factors(ticker, out.loc[rows, "timestamp"]) / self.units.scale(ticker)
            out[columns] = out[columns].astype(float)
            out.loc[rows, columns] = out.loc[rows, columns].mul(rate, axis=0)
        return out

    def _close_day(self, stamp: date) -> date:
        if self._interval.is_intraday:
            return _day(stamp) - _ONE_DAY
        end = decision_reach(as_datetime(stamp), self._interval)
        return (end - _ONE_DAY).date()

    def _view(self, day: date) -> BookFx:
        view = self._views.get(day)
        if view is None:
            assert self.currency is not None
            found = book_fx(self.foreign, self.foreign, self.currency, self.rates, day)
            assert found is not None  # a currency and rates are always given
            if len(self._views) > 8:
                self._views.clear()
            view = self._views[day] = found
        return view


def load_account_money(
    lake: Any,
    universe: Iterable[str],
    *,
    currency: str | None = None,
    also: Iterable[str] = (),
    end: date | None = None,
    interval: Interval = Interval.DAY_1,
) -> AccountMoney:
    """The :class:`AccountMoney` of a run over ``universe``, read from the
    lake. ``also`` names tickers the run prices but does not trade, such as
    its benchmark. ``currency`` is the one asked for
    (:func:`account_currency`). Rates after ``end`` are never read."""
    names = list(dict.fromkeys(universe))
    others = [t for t in dict.fromkeys(also) if t not in set(names)]
    if not callable(getattr(lake, "sql", None)):
        return AccountMoney(currency=account_currency({}, currency), interval=interval)
    units = money_units(lake, [*names, *others])
    traded = {t: c for t, c in units.currencies.items() if t in set(names)}
    account = account_currency(traded, currency)
    foreign = {c for c in units.currencies.values() if account and c != account}
    rates = None
    if foreign and account:
        rates = load_fx_rates(lake, {*foreign, account}, end=_day(end) if end else None)
    sure = bool(currency) or all(t in units.currencies for t in names)
    return AccountMoney(account, units, rates, interval, sure=sure)


#: A window may start this many days before the first rate (a holiday).
_LATE_DAYS = 7
#: The most trading days of a window that may lack a fresh rate.
_MOST_STALE = 0.10


def rate_gaps(money: AccountMoney, start: date, end: date) -> dict[str, str]:
    """``{currency: why}`` for each currency of the basket whose rates do not
    cover ``start`` to ``end``: a run would skip buys it should make, so it
    is refused. The words name the pair."""
    first, last = _day(start), _day(end)
    account = money.currency
    out: dict[str, str] = {}
    if account is None:
        return out
    days = [first + timedelta(days=i) for i in range((last - first).days + 1)]
    trading = [d for d in days if d.weekday() < 5]
    for code in sorted(set(money.foreign.values())):
        if money.rates.rate(code, account, first + timedelta(days=_LATE_DAYS)) is None:
            out[code] = f"no {code} to {account} rate near {first.isoformat()}"
            continue
        old = sum(pair_problem(money.rates, code, account, d) is not None for d in trading)
        if old > _LATE_DAYS and old > _MOST_STALE * len(trading):
            out[code] = f"no fresh {code} to {account} rate on {old} of {len(trading)} trading days"
    return out


def gaps_message(money: AccountMoney, gaps: Mapping[str, str], start: date) -> str:
    """What is missing and what to do about it, for the person who asked."""
    pairs = ",".join(f"{code}{money.currency}" for code in gaps)
    since = (_day(start) - timedelta(days=_LATE_DAYS)).isoformat()
    return (
        f"This test keeps its money in {money.currency}, but there is "
        f"{' and '.join(gaps.values())}. Pick tickers that trade in {money.currency}, or ask "
        f"your admin to load the exchange rates (stonks ingest fx --pairs {pairs} --since {since})."
    )


def _day(value: date) -> date:
    return value.date() if isinstance(value, datetime) else value
