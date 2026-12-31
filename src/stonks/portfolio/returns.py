"""Daily returns: the one reader behind the covariance constructors
(roadmap 9.5.1), the risk figures of Insights and the page of what moves
together (REQ-BOOKS-TOG-2).

``hrp``, ``erc`` and ``mean_variance_costs`` size a book from a covariance
of past returns. The tick and the backtest build that history here, once
per decision, and hand it to the pipeline on the ``MarketView``:

- :func:`returns_lookback`: how many daily rows the book's constructor reads
  (its ``lookback`` setting), or ``None`` when it reads none (then nothing
  is loaded and the book behaves as before).
- :func:`market_history`: daily returns of adjusted closes and the decision
  bar's volume per ticker, read through a point-in-time view of the lake
  (P12). The view clamps every bar to the decision, so no row after
  ``as_of`` is ever read, even by mistake.

Reads that only describe the past, and decide nothing, use:

- :func:`adjusted_closes` and :func:`daily_returns`: closes of many tickers
  between two days, and their day-to-day moves.
- :func:`shared_returns`: returns over the days every name has a price, with
  a reason for each name that has to stay out.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Literal, cast

import numpy as np
import pandas as pd

from stonks.core.interval import Interval
from stonks.portfolio.settings import ConstructionSettings

__all__ = [
    "MIN_SHARED_DAYS",
    "LeftOut",
    "LeftOutReason",
    "MarketHistory",
    "SharedReturns",
    "adjusted_closes",
    "daily_returns",
    "market_history",
    "returns_lookback",
    "shared_returns",
]

#: Fewest daily returns a likeness or a share of risk is worked out from,
#: about two months. Under it the 95% range of a pair is wider than 0.6.
MIN_SHARED_DAYS = 40
#: Calendar days a name's last price may trail the newest one. Past it the
#: name has stopped trading and would end the shared period for everybody. A
#: first price this close to the period's start is a weekend or a holiday.
MAX_TRAIL_DAYS = 10


@dataclass(frozen=True)
class MarketHistory:
    """``returns``: daily simple returns, one column per ticker (sorted), at
    most ``lookback`` rows ending at the decision; ``None`` when no ticker has
    two bars. ``volumes``: the last visible daily volume per ticker."""

    returns: pd.DataFrame | None = None
    volumes: dict[str, float] = field(default_factory=dict)


def returns_lookback(construction: ConstructionSettings) -> int | None:
    """Daily return rows the book's constructor reads (``None``: none)."""
    if construction.is_single_winner:
        return None
    return construction.build().returns_lookback()


def market_history(view: Any, tickers: Iterable[str], *, lookback: int) -> MarketHistory:
    """Returns and volumes of ``tickers`` as known at ``view``'s decision.

    ``view`` is a :class:`~stonks.store.pit.PointInTimeLake`: its daily bars
    stop at the last one complete at the decision. Closes are the adjusted
    ones (``adj_close``, raw ``close`` where it is missing), so a split or a
    dividend is not read as a return."""
    columns: dict[str, pd.Series] = {}
    volumes: dict[str, float] = {}
    for ticker in sorted(set(tickers)):
        bars = view.get_bars(ticker, Interval.DAY_1, None, None)
        if bars is None or bars.empty:
            continue
        bars = bars.tail(lookback + 1)
        volume = bars["volume"].iloc[-1]
        if volume is not None and not pd.isna(volume) and math.isfinite(float(volume)):
            volumes[ticker] = float(volume)
        close = bars["close"].astype(float)
        adj = bars["adj_close"].astype(float)
        closes = adj.where(adj.notna() & (adj > 0), close).to_numpy()
        index = pd.DatetimeIndex(pd.to_datetime(bars["timestamp"]).dt.normalize())
        series = pd.Series(closes, index=index).pct_change().iloc[1:]
        series = series[np.isfinite(series.to_numpy())]
        if not series.empty:
            columns[ticker] = series
    if not columns:
        return MarketHistory(volumes=volumes)
    frame = pd.DataFrame(columns).sort_index().tail(lookback)
    return MarketHistory(returns=frame, volumes=volumes)


# ---- reads that describe the past ----------------------------------------------------


def adjusted_closes(lake: Any, tickers: Iterable[str], start: date, end: date) -> pd.DataFrame:
    """Daily closes of ``tickers`` from ``start`` to ``end``, both included:
    one column per ticker with a price, one row per day any of them has one.
    Adjusted for splits and dividends (raw where a row has no adjusted
    close), in the unit the lake quotes."""
    from stonks.store.newest_bars import read_between

    names = sorted(set(tickers))
    if not names:
        return pd.DataFrame()
    df = read_between(
        lake,
        names,
        start,
        end,
        lambda relation, some: lake.sql(
            "SELECT ticker, date, COALESCE(adj_close, close) AS px"
            f" FROM {relation}"
            " WHERE ticker = ANY(?) AND date >= ? AND date <= ? ORDER BY date",
            [some, start, end],
        ),
    )
    if df.empty:
        return pd.DataFrame()
    wide = df.pivot_table(index="date", columns="ticker", values="px", aggfunc="last")
    wide.index = pd.to_datetime(wide.index)
    return wide.sort_index()


def daily_returns(closes: pd.DataFrame) -> pd.DataFrame:
    """Simple returns from one row of ``closes`` to the next. A day without a
    price gives no return: nothing is carried forward."""
    return closes.pct_change(fill_method=None).iloc[1:] if not closes.empty else closes


LeftOutReason = Literal["no_prices", "short_history", "starts_late", "stopped", "few_shared_days"]


@dataclass(frozen=True)
class LeftOut:
    """Why a name has no figures: a fact and its numbers, never a guess."""

    reason: LeftOutReason
    #: Daily returns the name has in the period, and the fewest that count.
    days: int = 0
    needed: int = MIN_SHARED_DAYS
    first_day: date | None = None
    last_day: date | None = None


@dataclass(frozen=True)
class SharedReturns:
    """Daily returns over the days every kept name has a price (no gaps)."""

    returns: pd.DataFrame
    #: The first and last close behind them.
    first_day: date | None = None
    last_day: date | None = None
    left_out: Mapping[str, LeftOut] = field(default_factory=dict)
    #: Kept names whose later start makes the period begin where it does.
    limited_by: tuple[str, ...] = ()


def shared_returns(
    closes: pd.DataFrame, *, asked: Sequence[str] | None = None, min_days: int = MIN_SHARED_DAYS
) -> SharedReturns:
    """Returns of ``closes`` between the days all names share, so every
    column covers the same stretch of time: a coin's weekend counts into
    Monday, as a share's does.

    A name stays out, with its reason, when it has no price (``asked`` names
    those the lake knows nothing of), under ``min_days`` returns, a start past
    the middle of the period, or a last price over ten days behind the rest.
    If the others still share too few days, the name that costs the most
    shared days goes next."""
    # Any: the pandas stubs type every column pick as a frame or a series
    frame = cast(Any, closes.where(closes > 0).dropna(how="all") if not closes.empty else closes)
    out = {
        str(name): LeftOut("no_prices", needed=min_days)
        for name in (asked if asked is not None else closes.columns)
        if name not in frame.columns or not frame[name].notna().any()
    }
    names = sorted(str(c) for c in frame.columns if frame[c].notna().any())
    if not names:
        return SharedReturns(pd.DataFrame(), left_out=out)
    first = {n: frame[n].first_valid_index() for n in names}
    last = {n: frame[n].last_valid_index() for n in names}
    newest = max(last.values())
    middle = frame.index[0] + (newest - frame.index[0]) / 2
    kept: list[str] = []
    for name in names:
        reason: LeftOutReason | None = None
        if (newest - last[name]).days > MAX_TRAIL_DAYS:
            reason = "stopped"
        elif int(frame[name].count()) - 1 < min_days:
            reason = "short_history"
        elif first[name] > middle:
            reason = "starts_late"
        if reason is None:
            kept.append(name)
        else:
            out[name] = _left_out(frame[name], reason, min_days)
    while kept and int(frame[kept].notna().all(axis=1).sum()) - 1 < min_days:
        worst = _costliest(frame[kept])
        kept.remove(worst)
        out[worst] = _left_out(frame[worst], "few_shared_days", min_days)
    if not kept:
        return SharedReturns(pd.DataFrame(), left_out=out)
    rows = frame[kept].dropna()
    begins = max(first[n] for n in kept)
    late = (begins - frame.index[0]).days > MAX_TRAIL_DAYS
    return SharedReturns(
        returns=daily_returns(rows),
        first_day=rows.index[0].date(),
        last_day=rows.index[-1].date(),
        left_out=out,
        limited_by=tuple(n for n in kept if late and first[n] == begins),
    )


def _left_out(series: pd.Series, reason: LeftOutReason, needed: int) -> LeftOut:
    days = cast(Any, series.dropna().index)
    return LeftOut(reason, len(days) - 1, needed, days[0].date(), days[-1].date())


def _costliest(frame: pd.DataFrame) -> str:
    """The column whose removal leaves the most complete rows. A tie goes to
    the one with the most gaps."""
    gaps = frame.isna().to_numpy()
    per_row = gaps.sum(axis=1)
    gained = (gaps & (per_row == 1)[:, None]).sum(axis=0)
    order = np.lexsort((gaps.sum(axis=0), gained))
    return str(frame.columns[order[-1]])
