"""Shared helpers for strategy examples.

Re-exports the cross-layer timeutil helpers under a strategy-local namespace
so strategy examples import from a single obvious module rather than
reaching into ``core`` directly, and hosts :func:`get_last_n_bars`, the
bar-count history fetch every lookback-based strategy uses.

Price basis
-----------
Every bar accessor takes ``basis``: ``"adjusted"`` (the default, for
signals) back-adjusts OHLC and volume for splits and dividends **as of**
the read's cutoff, using only events effective on or before it (see
``stonks.features.price_adjustment``); ``"raw"`` returns what the market
quoted. The latest bar as of the cutoff is identical in both, so adjusted
levels line up with the raw prices orders fill at. A ticker with no
corporate-action data (and ``adj_close`` equal to ``close``) reads exactly
the same in both bases.

Bar visibility (RS-03)
----------------------
The engine calls a strategy with ``as_of`` = the start of the decision bar
and decides at that bar's close. A bar of interval ``I`` stamped ``S`` is
complete at ``S + I``, so a decision on a bar of length ``L`` may see it
when ``S + I <= as_of + L`` (:func:`visible_cutoff`). The "as of" readers of
:class:`BarCache` (``last_n_bars``, ``last_n_closes``, ``last_close``) apply
this rule, so a daily bar stays hidden during its own session in an
intraday run, and a 4h bar stays hidden inside a 1h run until it closes.

``L`` comes from :func:`decision_interval` when the caller sets it (the
backtest engine and the tick know their bar). Without it: an intraday read
keeps every bar stamped on or before ``as_of`` (the bar the decision stands
on), a daily or coarser read at a midnight ``as_of`` is a daily decision
(``L`` = one day, the day's own bar counts), and at any other time of day
only bars already closed at ``as_of`` count. The last case is conservative
on 24/7 markets. The one blind spot is a 24/7 intraday run's midnight bar
with no decision interval set, which reads like a daily decision.
"""

from __future__ import annotations

import copy
import dataclasses
import math
import weakref
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date, datetime, timedelta
from typing import Any

import numpy as np
import pandas as pd

from stonks.core.corporate_actions import CorporateAction, PriceBasis
from stonks.core.interval import Interval
from stonks.core.interval import known_through as core_known_through
from stonks.core.interval import visible_cutoff as core_visible_cutoff
from stonks.core.timeutil import as_datetime, iso
from stonks.core.types import Order, Portfolio
from stonks.features.price_adjustment import PRICE_COLUMNS, SeriesAdjustment
from stonks.store.corporate_actions import LakeCorporateActions
from stonks.store.pit import PitSession, PointInTimeLake
from stonks.strategies.base import strategy_data_tickers

__all__ = [
    "MAX_STALENESS_DAYS",
    "BarCache",
    "DayMemo",
    "LakeBarCaches",
    "as_datetime",
    "asks_past_days",
    "close_all",
    "closes_only",
    "current_decision_interval",
    "days_asked",
    "decision_interval",
    "equal_weight_new_picks",
    "get_last_n_bars",
    "is_fresh",
    "is_recent",
    "iso",
    "long_only_decide",
    "memo_scope",
    "oldest_fresh_stamp",
    "sell_all_longs",
    "session_bar_cache",
    "split_effects",
    "staleness_limit",
    "visible_cutoff",
]

# Shortest regular session we plan for (US cash equities: 6.5 hours).
# Markets that trade longer (futures, crypto) simply over-fetch a little.
_MIN_SESSION = timedelta(hours=6, minutes=30)
# Calendar slack on top of the weekday estimate for holidays / half days.
_HOLIDAY_SLACK = timedelta(days=5)
# How many times the window is doubled when it still holds too few bars
# (long exchange closures, sparse data). 2**6 = 64x the initial estimate.
_MAX_WIDENINGS = 6


_DECISION_INTERVAL: ContextVar[Interval | None] = ContextVar(
    "stonks_decision_interval", default=None
)
_ONE_DAY = timedelta(days=1)
#: What a replay announces when only today's bar is new: that bar and the
#: decision itself, which may be stamped apart.
REPLAY_NOW = 2


@contextmanager
def decision_interval(interval: Interval | None) -> Iterator[None]:
    """Declare the bar length of the decisions made inside the block (see
    the module doc). The engine and the tick wrap their strategy calls in
    it; ``None`` falls back to the midnight rule."""
    token = _DECISION_INTERVAL.set(interval)
    try:
        yield
    finally:
        _DECISION_INTERVAL.reset(token)


def current_decision_interval() -> Interval | None:
    """The bar length :func:`decision_interval` declared, or ``None``."""
    return _DECISION_INTERVAL.get()


#: Past decisions the block running now asks about (:func:`days_asked`).
_DAYS_ASKED: ContextVar[int] = ContextVar("stonks_days_asked", default=0)


@contextmanager
def days_asked(count: int) -> Iterator[None]:
    """Say that the block asks a strategy about ``count`` decisions, once per
    name, so every :class:`DayMemo` keeps that many and each day is worked
    out once for all names. Blocks inside each other add up."""
    token = _DAYS_ASKED.set(_DAYS_ASKED.get() + count)
    try:
        yield
    finally:
        _DAYS_ASKED.reset(token)


def asks_past_days() -> bool:
    """Whether the block running now asks about more than one new day."""
    return _DAYS_ASKED.get() > REPLAY_NOW


class DayMemo:
    """Values worked out once per decision: a cross section every name reads.

    Keeps the ``keep`` newest days (backtests move forward), or as many as
    :func:`days_asked` announced. The next value worked out for a single day
    drops the rest."""

    def __init__(self, keep: int = 1) -> None:
        self._keep = keep
        self._days: dict[Any, Any] = {}

    def __len__(self) -> int:
        return len(self._days)

    def get(self, day: Any, compute: Callable[[], Any]) -> Any:
        if day in self._days:
            return self._days[day]
        value = compute()
        room = max(self._keep, _DAYS_ASKED.get()) - 1
        for old in sorted(self._days)[: max(0, len(self._days) - room)]:
            del self._days[old]
        self._days[day] = value
        return value


def visible_cutoff(as_of: Any, interval: Interval) -> datetime:
    """The latest bar stamp of ``interval`` that is complete at a decision
    on the bar starting at ``as_of``: ``as_of + L - I`` (see the module
    doc). Months and years use calendar offsets. The rule itself lives in
    :func:`stonks.core.interval.visible_cutoff`; this reads ``L`` from
    :func:`decision_interval`."""
    return core_visible_cutoff(as_datetime(as_of), interval, _DECISION_INTERVAL.get())


def known_day(as_of: Any) -> date:
    """The last calendar day whose day-stamped rows (a macro print, a
    yield, a filing) are known at a decision on the bar starting at
    ``as_of``: that day for a daily decision, the day before for an
    intraday one (BE-20). Reads ``L`` from :func:`decision_interval`."""
    return core_known_through(as_datetime(as_of), _DECISION_INTERVAL.get())


def _initial_span(interval: Interval, n: int) -> timedelta:
    """Calendar span that holds ``n`` bars of ``interval`` on a
    weekday-only market with short sessions and a few holidays."""
    bar = interval.to_timedelta()
    if interval.is_intraday:
        bars_per_session = max(1, math.floor(_MIN_SESSION / bar))
        sessions = math.ceil(n / bars_per_session)
        return timedelta(days=math.ceil(sessions * 7 / 5)) + _HOLIDAY_SLACK
    if bar < timedelta(days=7):
        # daily-ish bars only print on weekdays
        return bar * math.ceil(n * 7 / 5) + _HOLIDAY_SLACK
    return bar * (n + 1)


def _window_start(end: datetime, span: timedelta) -> datetime:
    try:
        return end - span
    except OverflowError:
        return datetime(1, 1, 1)


def _ticker_events(lake: Any, ticker: str) -> tuple[CorporateAction, ...]:
    return LakeCorporateActions(lake).load([ticker]).for_ticker(ticker)


def get_last_n_bars(
    lake: Any,
    ticker: str,
    interval: Interval,
    as_of: Any,
    n: int,
    *,
    basis: PriceBasis = "adjusted",
) -> pd.DataFrame:
    """Return the last ``n`` bars of ``ticker`` at ``interval`` with
    timestamp ``<= as_of``, oldest first, re-indexed ``0..len-1``, on the
    given price ``basis`` (see the module docstring).

    Lookbacks are defined in bars, but markets close overnight, at
    weekends and on holidays, so a window of ``n * interval`` wall-clock
    time can hold far fewer than ``n`` bars. We start from a calendar
    estimate that allows for weekends, short sessions and holidays, and
    widen it until it holds ``n`` bars. When the lake simply doesn't have
    ``n`` bars of history the result is shorter; callers check ``len``.
    """
    end_dt = as_datetime(as_of)
    span = _initial_span(interval, n)
    df = lake.get_bars(ticker, interval, start=_window_start(end_dt, span), end=as_of)
    for _ in range(_MAX_WIDENINGS):
        if df is None or len(df) >= n:
            break
        try:
            span *= 2
        except OverflowError:
            break
        df = lake.get_bars(ticker, interval, start=_window_start(end_dt, span), end=as_of)
    if df is None:
        return pd.DataFrame()
    df = df.reset_index(drop=True)
    lo = len(df) - len(df.iloc[-n:])
    if basis == "adjusted" and lo < len(df):
        return SeriesAdjustment.build(df, _ticker_events(lake, ticker)).apply(df, lo, len(df))
    return df.iloc[lo:].reset_index(drop=True)


# ---- shared bar cache -------------------------------------------------------

# Bounds wide enough to cover every bar a lake can hold.
_HISTORY_START = datetime(1900, 1, 1)
_HISTORY_END = datetime(2200, 1, 1)


class _Series:
    """One ticker's full bar history at one interval, oldest first, with
    the back-adjustment factors from its corporate actions."""

    __slots__ = ("_raw", "adjustment", "closes", "frame", "interval", "timestamps")

    def __init__(
        self,
        frame: pd.DataFrame,
        events: tuple[CorporateAction, ...] = (),
        interval: Interval = Interval.DAY_1,
    ) -> None:
        self.frame = frame.reset_index(drop=True)
        self.interval = interval
        self.adjustment = SeriesAdjustment.build(self.frame, events)
        if frame.empty:
            self.timestamps = np.array([], dtype="datetime64[us]")
            self.closes = np.array([], dtype=float)
        else:
            self.timestamps = pd.to_datetime(frame["timestamp"]).to_numpy(dtype="datetime64[us]")
            self.closes = frame["close"].to_numpy(dtype=float)
        #: Float columns, converted once on first read (see :meth:`arrays`).
        self._raw: dict[str, np.ndarray] = {}

    def end_index(self, as_of: Any) -> int:
        """Number of bars with ``timestamp <= as_of``."""
        cutoff = np.datetime64(as_datetime(as_of), "us")
        return int(np.searchsorted(self.timestamps, cutoff, side="right"))

    def visible_end(self, as_of: Any) -> int:
        """Number of bars complete at a decision on ``as_of`` (RS-03)."""
        return self.end_index(visible_cutoff(as_of, self.interval))

    def rows(self, lo: int, hi: int, basis: PriceBasis) -> pd.DataFrame:
        """Rows ``lo:hi`` (a copy), adjusted as of row ``hi - 1`` unless raw."""
        if basis == "raw":
            return self.frame.iloc[lo:hi].reset_index(drop=True)
        return self.adjustment.apply(self.frame, lo, hi)

    def arrays(
        self, lo: int, hi: int, columns: Sequence[str], basis: PriceBasis
    ) -> dict[str, np.ndarray]:
        """Float copies of ``columns`` over rows ``lo:hi``: bit for bit the
        columns of :meth:`rows` (the same products), without the frame."""
        out: dict[str, np.ndarray] = {}
        adj = self.adjustment
        for col in columns:
            values = self.raw(col)[lo:hi].copy()
            if basis == "adjusted" and hi > lo and not adj.is_identity:
                if col in PRICE_COLUMNS and adj.price is not None:
                    values = values * (adj.price[lo:hi] / adj.price[hi - 1])
                elif col == "volume" and adj.volume is not None:
                    values = values * (adj.volume[lo:hi] / adj.volume[hi - 1])
            out[col] = values
        return out

    def raw(self, col: str) -> np.ndarray:
        """The raw column as floats, converted once (do not modify)."""
        raw = self._raw.get(col)
        if raw is None:
            raw = self.frame[col].to_numpy(dtype=float)
            self._raw[col] = raw
        return raw

    def close_slice(self, lo: int, hi: int, basis: PriceBasis) -> np.ndarray:
        """Closes ``lo:hi`` (a copy), adjusted as of row ``hi - 1`` unless raw."""
        if basis == "raw":
            return self.closes[lo:hi].copy()
        return self.adjustment.closes(self.closes, lo, hi)


class BarCache:
    """Read-through, look-ahead-safe bar cache over one lake.

    The first read of a ``(ticker, interval)`` pulls that series' whole
    history in one query (plus one for its corporate actions); every later
    read slices it in memory. A backtest asks for the trailing window on
    every bar, so this replaces one query per ticker per bar with one query
    per ticker per run.

    Look-ahead safety: the cache holds bars after ``as_of`` (it holds the
    whole series), so every accessor slices strictly on
    ``timestamp <= as_of`` (or ``<= end``) before returning anything, and
    returns copies so callers can't mutate the cached history. Adjusted
    reads (the default ``basis``) are adjusted as of the last returned bar,
    so events after the cutoff never leak in (see the module docstring).

    Rows written to the lake after a series is first read are not seen.
    Scope a cache to something short-lived (one strategy instance, which is
    one backtest trial or one production tick).
    """

    def __init__(self, lake: Any, *, weak: bool = False) -> None:
        # ``weak=True`` (used by :class:`LakeBarCaches`) keeps the cache from
        # pinning its lake alive when it is stored under that lake as a key.
        self._lake: Any = weakref.ref(lake) if weak else (lambda: lake)
        self._series: dict[tuple[str, str], _Series] = {}
        #: The bar cutoff of a point-in-time view that bounds every read
        #: (BL-49), or ``None``.
        self._cap: Callable[[Interval], datetime] | None = None
        #: The unclamped cache this one was clamped from, or ``None``.
        self._root: BarCache | None = None

    def __deepcopy__(self, memo: dict[int, Any]) -> BarCache:
        """A cache of its own over the same series. A series is never written
        to and every read returns a copy, so a copied strategy (one per book
        in a tick) shares the bars already read instead of holding a second
        set of them."""
        return copy.copy(self)

    def clamped(self, view: Any) -> BarCache:
        """This cache seen through a point-in-time view: the same series
        (read once), but no read ever goes past ``view.bar_cutoff``.

        The clamped cache keeps the view's cutoff, never the view itself:
        :class:`LakeBarCaches` stores it under the view as a weak key, and a
        strong reference back would keep every decision view of a run (and
        every memo keyed by one) alive until the job ends."""
        out = copy.copy(self)
        cutoffs: Any = getattr(view, "bar_cutoffs", None)
        cap: Callable[[Interval], datetime] = (
            view.bar_cutoffs() if cutoffs is not None else view.bar_cutoff
        )
        out._cap = cap
        out._root = self.unclamped
        return out

    @property
    def unclamped(self) -> BarCache:
        """The cache every clamped view of one run shares (itself when not
        clamped). A memo of values stamped by bar keys on this, so it holds
        across decisions; each value must depend only on bars at or before
        its own stamp (see :func:`memo_scope`)."""
        return self if self._root is None else self._root

    def history(self, ticker: str, interval: Interval) -> tuple[pd.DataFrame, SeriesAdjustment]:
        """The whole cached series, raw and oldest first, with its adjustment
        factors. It holds bars after any cutoff: index it only below
        :meth:`bar_count`."""
        series = self._get(ticker, interval)
        return series.frame, series.adjustment

    def price_factor(self, ticker: str, interval: Interval, as_of: Any) -> float:
        """The back-adjustment factor of the last bar an adjusted read at
        ``as_of`` returns (1.0 without one). Adjusted rows are the raw rows
        times ``factor(row) / price_factor``, so two reads with the same
        value return bit-identical adjusted values for the bars they share:
        a memo of adjusted values keys on it to stay exact across splits."""
        series = self._get(ticker, interval)
        price = series.adjustment.price
        end = self._limit(series, series.visible_end(as_of))
        if price is None or end <= 0:
            return 1.0
        return float(price[end - 1])

    def bar_count(self, ticker: str, interval: Interval, as_of: Any) -> int:
        """Bars complete at a decision on ``as_of``: an "as of" read of the
        last ``n`` bars returns rows ``bar_count - n`` to ``bar_count - 1``
        of the series."""
        series = self._get(ticker, interval)
        return self._limit(series, series.visible_end(as_of))

    def bar_limit(self, ticker: str, interval: Interval) -> int:
        """Bars this cache may read at all: the whole series, or the bars up
        to the view's cutoff when clamped."""
        series = self._get(ticker, interval)
        return self._limit(series, len(series.timestamps))

    def stamps_at(self, ticker: str, interval: Interval, rows: np.ndarray) -> np.ndarray:
        """The bar stamps (``datetime64[us]``) of ``rows`` of the series."""
        return self._get(ticker, interval).timestamps[np.asarray(rows, dtype=np.intp)]

    def factors_at(
        self, ticker: str, interval: Interval, rows: np.ndarray
    ) -> tuple[np.ndarray, np.ndarray]:
        """The price and volume back-adjustment factors of ``rows`` (1.0
        without one). A read adjusted as of row ``a`` scales each row by its
        factor over ``a``'s, so equal factors mean bit-identical values."""
        series = self._get(ticker, interval)
        rows = np.asarray(rows, dtype=np.intp)
        adj = series.adjustment
        ones = np.ones(rows.shape, dtype=float)
        price = adj.price[rows] if adj.price is not None else ones
        volume = adj.volume[rows] if adj.volume is not None else ones
        return price, volume

    def adjusted_windows(
        self,
        ticker: str,
        interval: Interval,
        ends: np.ndarray,
        n: int,
        columns: Sequence[str],
        anchors: np.ndarray | None = None,
    ) -> dict[str, np.ndarray]:
        """Many windows of ``n`` bars at once: for each column an ``(n, k)``
        float array whose column ``j`` holds rows ``ends[j] - n`` to
        ``ends[j] - 1``, adjusted as of row ``anchors[j]`` (default
        ``ends[j] - 1``, what an "as of" read ending there returns).

        Column ``j`` is bit for bit :meth:`last_n_arrays` at a decision whose
        :meth:`bar_count` is ``ends[j]`` (with the same products). Every end
        must lie in ``[n, bar_limit]``, so a clamped cache never reads past
        its cutoff. On the unclamped cache (:attr:`unclamped`) a window may
        end after a decision's cutoff: that is only for a memo of values
        stamped by each window's own last bar (see :func:`memo_scope`)."""
        series = self._get(ticker, interval)
        ends = np.asarray(ends, dtype=np.intp)
        limit = self._limit(series, len(series.timestamps))
        if n < 1 or (ends.size and (int(ends.min()) < n or int(ends.max()) > limit)):
            raise ValueError(f"windows of {n} bars must end in [{n}, {limit}]")
        anchors = ends - 1 if anchors is None else np.asarray(anchors, dtype=np.intp)
        if anchors.shape != ends.shape or (
            anchors.size and (bool((anchors < ends - 1).any()) or int(anchors.max()) >= limit)
        ):
            raise ValueError("each anchor must be a readable row at or after its window")
        rows = ends[None, :] - n + np.arange(n, dtype=np.intp)[:, None]
        adj = series.adjustment
        out: dict[str, np.ndarray] = {}
        for col in columns:
            values = series.raw(col)[rows]
            if not adj.is_identity and ends.size:
                if col in PRICE_COLUMNS and adj.price is not None:
                    values = values * (adj.price[rows] / adj.price[anchors][None, :])
                elif col == "volume" and adj.volume is not None:
                    values = values * (adj.volume[rows] / adj.volume[anchors][None, :])
            out[col] = values
        return out

    def _limit(self, series: _Series, end: int) -> int:
        if self._cap is None:
            return end
        return min(end, series.end_index(self._cap(series.interval)))

    def _get(self, ticker: str, interval: Interval) -> _Series:
        key = (ticker, interval.code)
        series = self._series.get(key)
        if series is None:
            lake = self._lake()
            df = lake.get_bars(ticker, interval, start=_HISTORY_START, end=_HISTORY_END)
            if df is None or df.empty:
                series = _Series(pd.DataFrame() if df is None else df, interval=interval)
            else:
                series = _Series(df, _ticker_events(lake, ticker), interval)
            self._series[key] = series
        return series

    def close_history(self, ticker: str, interval: Interval) -> np.ndarray:
        """Every close this cache may show, oldest first, adjusted as of
        the last one (a copy). Block scoring (``strategies/block.py``) reads
        it once per ticker and slices it with :meth:`visible_ends`. A ratio
        of two closes is the same in this basis as in a read at any earlier
        cutoff, up to rounding, because the two bases differ by one factor."""
        series = self._get(ticker, interval)
        end = self._limit(series, len(series.timestamps))
        return series.close_slice(0, end, "adjusted")

    def visible_ends(self, ticker: str, interval: Interval, cutoffs: np.ndarray) -> np.ndarray:
        """For each bar stamp in ``cutoffs`` (``datetime64[us]``, sorted),
        the number of bars with a stamp at or before it, within this
        cache's limit: row ``i`` of a block sees closes ``[:ends[i]]``."""
        series = self._get(ticker, interval)
        ends = np.searchsorted(series.timestamps, cutoffs, side="right")
        limit = self._limit(series, len(series.timestamps))
        return np.minimum(ends, limit).astype(np.int64)

    def last_n_bars(
        self,
        ticker: str,
        interval: Interval,
        as_of: Any,
        n: int,
        *,
        basis: PriceBasis = "adjusted",
    ) -> pd.DataFrame:
        """The last ``n`` bars complete at a decision on ``as_of`` (see the
        module doc), oldest first, re-indexed ``0..len-1``."""
        series = self._get(ticker, interval)
        if n <= 0 or series.frame.empty:
            return series.frame.iloc[0:0].copy()
        end = self._limit(series, series.visible_end(as_of))
        return series.rows(max(0, end - n), end, basis)

    def last_n_arrays(
        self,
        ticker: str,
        interval: Interval,
        as_of: Any,
        n: int,
        columns: Sequence[str],
        *,
        basis: PriceBasis = "adjusted",
    ) -> tuple[np.ndarray, dict[str, np.ndarray]]:
        """:meth:`last_n_bars` as arrays: the bar stamps (``datetime64[us]``)
        and a float copy of each of ``columns``, the same values bit for bit
        but without building a frame (a cross-sectional strategy reads
        every name on every bar)."""
        series = self._get(ticker, interval)
        if n <= 0 or series.frame.empty:
            return np.array([], dtype="datetime64[us]"), {
                c: np.array([], dtype=float) for c in columns
            }
        end = self._limit(series, series.visible_end(as_of))
        lo = max(0, end - n)
        return series.timestamps[lo:end].copy(), series.arrays(lo, end, columns, basis)

    def last_n_closes(
        self,
        ticker: str,
        interval: Interval,
        as_of: Any,
        n: int,
        *,
        basis: PriceBasis = "adjusted",
    ) -> np.ndarray:
        """Closes of :meth:`last_n_bars` as a float array (a copy)."""
        series = self._get(ticker, interval)
        if n <= 0:
            return np.array([], dtype=float)
        end = self._limit(series, series.visible_end(as_of))
        return series.close_slice(max(0, end - n), end, basis)

    def last_close(
        self, ticker: str, interval: Interval, as_of: Any
    ) -> tuple[datetime, float] | None:
        """``(timestamp, close)`` of the latest bar complete at a decision on
        ``as_of``, or ``None`` when there is none. The latest bar as of a
        cutoff is never adjusted, so this is the raw quote in either basis."""
        series = self._get(ticker, interval)
        end = self._limit(series, series.visible_end(as_of))
        if end == 0:
            return None
        ts = pd.Timestamp(series.timestamps[end - 1]).to_pydatetime()
        return ts, float(series.closes[end - 1])

    def bars_between(
        self,
        ticker: str,
        interval: Interval,
        start: Any,
        end: Any,
        *,
        basis: PriceBasis = "adjusted",
    ) -> pd.DataFrame:
        """Bars with ``start <= timestamp <= end``, oldest first, like
        ``lake.get_bars``; adjusted as of the last returned bar."""
        series = self._get(ticker, interval)
        if series.frame.empty:
            return series.frame.iloc[0:0].copy()
        lo = int(
            np.searchsorted(series.timestamps, np.datetime64(as_datetime(start), "us"), "left")
        )
        hi = self._limit(series, series.end_index(end))
        return series.rows(lo, hi, basis)


# ---- names that stopped trading ----------------------------------------------

#: A last bar older than this (calendar days) means the name stopped trading
#: (delisted, taken over, halted): its frozen prices must not score or rank.
#: Long holiday closures stay inside it.
MAX_STALENESS_DAYS = 10


def staleness_limit(max_days: int = MAX_STALENESS_DAYS) -> timedelta:
    """The most time between a last bar's stamp and a decision. One day is
    added to ``max_days`` because the last complete bar of a decision made
    during the day is the day before's."""
    return timedelta(days=max_days + 1)


def oldest_fresh_stamp(as_of: Any, max_days: int = MAX_STALENESS_DAYS) -> datetime:
    """The oldest last bar that still counts as trading at a decision on
    ``as_of``."""
    return as_datetime(as_of) - staleness_limit(max_days)


def is_recent(last: Any, as_of: Any, max_days: int = MAX_STALENESS_DAYS) -> bool:
    """Whether a last bar stamped ``last`` is recent enough at ``as_of``."""
    return as_datetime(last) >= oldest_fresh_stamp(as_of, max_days)


def is_fresh(cache: BarCache, ticker: str, as_of: Any) -> bool:
    """Whether ``ticker`` still trades at a decision on ``as_of``: it has a
    daily bar, and its latest visible one is recent."""
    last = cache.last_close(ticker, Interval.DAY_1, as_of)
    return last is not None and is_recent(last[0], as_of)


class LakeBarCaches:
    """One :class:`BarCache` per lake, held weakly.

    Strategies keep one of these per instance: the lab's permutation and
    perturbation tests hand the same strategy different lakes, which must
    never share bars. A lake that can't be weakly referenced gets a fresh
    (uncached, but correct) :class:`BarCache` on every call.

    Behind a point-in-time view the full-history reads belong to the view's
    session (:func:`session_bar_cache`), so every strategy of one tick or one
    run reads a series once (performance plan row 1). The clamped cache each
    strategy gets stays its own, so memos keyed by it stay per strategy.
    """

    def __init__(self) -> None:
        self._caches: weakref.WeakKeyDictionary[Any, BarCache] = weakref.WeakKeyDictionary()
        self._views: weakref.WeakKeyDictionary[Any, BarCache] = weakref.WeakKeyDictionary()

    def for_lake(self, lake: Any) -> BarCache:
        if isinstance(lake, PointInTimeLake):
            # One cache per session (read once per run), clamped to each
            # view; the clamped cache is kept per view, so memos keyed by the
            # cache object hold within one decision. Keyed by the session,
            # not the raw lake: a new session (the live engine opens one per
            # bar close) must see the bars written since.
            view = self._views.get(lake)
            if view is None:
                view = session_bar_cache(lake.pit_session).clamped(lake)
                self._views[lake] = view
            return view
        try:
            cache = self._caches.get(lake)
            if cache is None:
                cache = BarCache(lake, weak=True)
                self._caches[lake] = cache
        except TypeError:
            return BarCache(lake)
        return cache

    def __len__(self) -> int:
        return len(self._caches)


#: The :meth:`PitSession.cached` key of a session's shared base cache.
_SESSION_BAR_CACHE = ("stonks.strategies._common", "BarCache")


def session_bar_cache(session: Any) -> BarCache:
    """The one unclamped :class:`BarCache` of a point-in-time session,
    shared by every strategy that reads through one of its views.

    It holds only raw bars and their corporate-action factors, which no
    strategy parameter changes, so sharing it is exact. It lives as long as
    the session (one tick, one backtest), and a new session reads afresh."""

    def build() -> BarCache:
        try:
            return BarCache(session.lake, weak=True)
        except TypeError:  # a lake that can't be weakly referenced
            return BarCache(session.lake)

    return session.cached(_SESSION_BAR_CACHE, build)


def strategy_view(
    session: PitSession,
    strategy: Any,
    as_of: Any,
    *,
    decision_interval: Interval,
    names: Sequence[str] | None = None,
) -> PointInTimeLake:
    """The view of ``session`` that ``strategy`` scores through. It lists the
    session's names plus the tickers the strategy declares
    (``data_tickers()``), as a lab run's dataset does, so a strategy that
    ranks sees the same names wherever it runs. Views of one session share
    its bar cache, whatever they list. ``names``: the strategy chooses from a
    list of its own, so its view lists that one."""
    listed = session.listed if names is None else tuple(names)
    if listed is not None:
        listed = (*listed, *strategy_data_tickers(strategy))
    return session.at(as_of, decision_interval=decision_interval, listed=listed, traded=names)


def memo_scope(lake: Any) -> Any:
    """The key for a per-lake memo of values stamped by bar (a signal on
    bar ``t``). Behind a point-in-time lake it is the run's session, so the
    memo outlives one decision's view: a value for bar ``t`` was computed
    at a decision on or after ``t`` and on or before today, so it never
    holds anything past today's decision. Memos of whole histories must key
    on the lake itself (a view), never on this."""
    return lake.pit_session if isinstance(lake, PointInTimeLake) else lake


# ---- shared decide helpers (RS-37) ------------------------------------------


def long_only_decide(
    strategy_id: str,
    target: str,
    allocation: float,
    my_picks: Sequence[tuple[float, str]],
    portfolio: Portfolio,
    prices: Mapping[str, float],
    as_of: Any,
) -> list[Order]:
    """Buy ``allocation`` of cash when picked and flat; sell everything when
    not picked and holding."""
    price = prices.get(target)
    holding = portfolio.positions.get(target, 0.0)
    picked = any(t == target for _, t in my_picks)
    if picked and price and price > 0 and holding <= 0 and portfolio.cash > 0:
        qty = portfolio.cash * float(allocation) / price
        if qty <= 0:
            return []
        side, quantity = "buy", qty
    elif not picked and holding > 0:
        side, quantity = "sell", holding
    else:
        return []
    return [
        Order(
            client_id=f"{strategy_id}:{side}:{target}:{iso(as_of)}",
            ticker=target,
            side=side,
            quantity=quantity,
            order_type="market",
            strategy_id=strategy_id,
        )
    ]


def equal_weight_new_picks(
    strategy_id: str,
    my_picks: Sequence[tuple[float, str]],
    portfolio: Portfolio,
    prices: Mapping[str, float],
    as_of: Any,
) -> list[Order]:
    """Sell every long that is no longer a pick, and split the free cash
    equally across the picks not yet held. Held picks are left alone."""
    picked = {t for _, t in my_picks}
    orders = [
        Order(
            client_id=f"{strategy_id}:sell:{t}:{iso(as_of)}",
            ticker=t,
            side="sell",
            quantity=qty,
            order_type="market",
            strategy_id=strategy_id,
        )
        for t, qty in portfolio.positions.items()
        if qty > 0 and t not in picked
    ]
    new = [t for t in sorted(picked) if portfolio.positions.get(t, 0.0) <= 0]
    if not new or portfolio.cash <= 0:
        return orders
    budget = portfolio.cash / len(new)
    for ticker in new:
        price = prices.get(ticker)
        if not price or price <= 0:
            continue
        orders.append(
            Order(
                client_id=f"{strategy_id}:buy:{ticker}:{iso(as_of)}",
                ticker=ticker,
                side="buy",
                quantity=budget / price,
                order_type="market",
                strategy_id=strategy_id,
            )
        )
    return orders


def close_all_positions(strategy_id: str, portfolio: Portfolio, as_of: Any) -> list[Order]:
    """A market close of every position: longs sold, shorts covered (a
    wrapper's risk-off exit, BE-14). For a long-only book it is
    :func:`sell_all_longs` with each order marked as a close."""
    out: list[Order] = []
    for ticker, qty in portfolio.positions.items():
        if qty == 0:
            continue
        side = "sell" if qty > 0 else "buy"
        token = "sell" if qty > 0 else "cover"
        out.append(
            Order(
                client_id=f"{strategy_id}:{token}:{ticker}:{iso(as_of)}",
                ticker=ticker,
                side=side,
                quantity=abs(qty),
                order_type="market",
                strategy_id=strategy_id,
                position_effect="close",
            )
        )
    return out


def closing_orders(orders: Sequence[Order], portfolio: Portfolio) -> list[Order]:
    """The legs of ``orders`` that reduce a position, split at zero against
    ``portfolio``: a risk-off block keeps covers and sells of longs and
    drops every order that opens or adds to one (BE-14)."""
    from stonks.execution.orders import classify_all

    return [o for o in classify_all(orders, portfolio.positions) if o.position_effect == "close"]


def sell_all_longs(strategy_id: str, portfolio: Portfolio, as_of: Any) -> list[Order]:
    """A market sell of every long position (a wrapper's risk-off exit)."""
    return [
        Order(
            client_id=f"{strategy_id}:sell:{ticker}:{iso(as_of)}",
            ticker=ticker,
            side="sell",
            quantity=qty,
            order_type="market",
            strategy_id=strategy_id,
        )
        for ticker, qty in portfolio.positions.items()
        if qty > 0
    ]


def close_all(strategy_id: str, portfolio: Portfolio, as_of: Any) -> list[Order]:
    """A market close of every position: longs sold, shorts covered (a
    wrapper's risk-off exit, BE-14)."""
    return [
        Order(
            client_id=f"{strategy_id}:{'sell' if qty > 0 else 'cover'}:{ticker}:{iso(as_of)}",
            ticker=ticker,
            side="sell" if qty > 0 else "buy",
            quantity=abs(qty),
            order_type="market",
            strategy_id=strategy_id,
            position_effect="close",
        )
        for ticker, qty in portfolio.positions.items()
        if abs(qty) > 1e-12
    ]


def split_effects(orders: Sequence[Order], portfolio: Portfolio) -> list[Order]:
    """``orders`` split at zero against the book, each leg with its position
    effect: the part that reduces a position is ``close``, the rest
    ``open``. An order with an effect already passes as it is."""
    held = dict(portfolio.positions)
    out: list[Order] = []
    for order in orders:
        if order.position_effect is not None:
            out.append(order)
            continue
        qty = held.get(order.ticker, 0.0)
        closable = max(-qty, 0.0) if order.side == "buy" else max(qty, 0.0)
        close = min(order.quantity, closable)
        rest = order.quantity - close
        if close > 1e-12:
            out.append(dataclasses.replace(order, quantity=close, position_effect="close"))
        if rest > 1e-12:
            cid = f"{order.client_id}:open" if close > 1e-12 else order.client_id
            out.append(
                dataclasses.replace(order, client_id=cid, quantity=rest, position_effect="open")
            )
        held[order.ticker] = qty + (order.quantity if order.side == "buy" else -order.quantity)
    return out


def closes_only(orders: Sequence[Order], portfolio: Portfolio) -> list[Order]:
    """The closing legs of ``orders`` (a risk-off wrapper blocks new risk,
    long or short, and lets exits through)."""
    return [o for o in split_effects(orders, portfolio) if o.position_effect == "close"]
