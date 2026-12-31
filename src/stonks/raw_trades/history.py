"""Past trades from a data vendor, planned before anything is fetched
(REQ-LEAD-TICK-2).

:func:`plan_fetch` says what a range will cost: the trading days in it, the
vendor calls, and roughly how many trades, how much disk and how long. The
sizes come from the stored daily volume, so they are a guide. It refuses what
the store's limits cannot hold: a fetch never pushes out days somebody kept.

:func:`fetch_history` then asks for each session in windows of half an hour
of regular trading, puts the windows together (they share a second, so each
trade is kept once) and writes one file per day. A day already fetched is
skipped, so a stopped fetch goes on where it was.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Literal, Protocol

import pandas as pd

from stonks.ingest.sources.base import (
    DataSourceError,
    KeyRefusedError,
    PlanLacksDataError,
    QuotaExceededError,
    UnsupportedCapabilityError,
)
from stonks.logging import get_logger
from stonks.raw_trades.settings import RawTradeSettings
from stonks.raw_trades.store import RawTradeStore, concat_trades

_log = get_logger("stonks.raw_trades.history")

#: Length of one request.
WINDOW = timedelta(minutes=30)
#: Shares per trade, for the guess from the day's volume. Measured on one
#: session of a very large US stock: 45 million shares in 722,444 trades.
SHARES_PER_TRADE = 62.0
#: Trades guessed for a day whose volume is not stored.
UNKNOWN_DAY_TRADES = 100_000
#: Bytes one trade takes on disk, and in the vendor's answer.
DISK_BYTES, ANSWER_BYTES = 8.0, 46.0
#: The guess for the time: a wait per request, then this many bytes a second.
CALL_SECONDS, BYTES_PER_SECOND = 1.0, 3_000_000.0

#: Errors that end the whole fetch: every later day fails the same way.
_FINAL = (PlanLacksDataError, QuotaExceededError, KeyRefusedError, UnsupportedCapabilityError)


class SessionLike(Protocol):
    @property
    def date(self) -> date: ...

    @property
    def open(self) -> datetime: ...

    @property
    def close(self) -> datetime: ...


class TradeSource(Protocol):
    def fetch_trades(self, ticker: str, start: datetime, end: datetime) -> pd.DataFrame: ...


class HistoryRangeError(ValueError):
    """The range cannot be fetched. The message says why, in plain words."""


@dataclass(frozen=True)
class FetchPlan:
    """What fetching a range takes. ``trades``, ``bytes`` and ``seconds``
    are guesses, ``calls`` is not."""

    ticker: str
    sessions: tuple[SessionLike, ...]
    #: Trading days of the range that are fetched already.
    held: int
    calls: int
    trades: int
    bytes: int
    seconds: float
    #: Days whose volume is not stored, so their size is a rough guess.
    days_without_volume: int = 0
    #: Room left under the store's limits before this fetch.
    free_bytes: int = 0
    free_days: int = 0
    #: Why the store cannot take it, in plain words, or ``None``.
    refused: str | None = None
    #: Which limit refused it, so a screen can say it in its own words.
    refused_by: Literal["days", "size"] | None = None


@dataclass
class FetchResult:
    ticker: str
    days: list[date] = field(default_factory=list)
    #: Days the vendor had no trades for.
    empty: list[date] = field(default_factory=list)
    failed: list[date] = field(default_factory=list)
    trades: int = 0
    seconds: float = 0.0
    #: Why the fetch ended early, in plain words, or ``None``.
    stopped: str | None = None


def session_windows(session: SessionLike) -> list[tuple[datetime, datetime]]:
    """One session's regular hours in windows of :data:`WINDOW`."""
    out: list[tuple[datetime, datetime]] = []
    at = session.open
    while at < session.close:
        end = min(at + WINDOW, session.close)
        out.append((at, end))
        at = end
    return out


def _days(n: int) -> str:
    return "1 day" if n == 1 else f"{n} days"


def _gb(size: float) -> str:
    return f"{size / 1e9:.1f} GB" if size >= 1e8 else f"{max(size / 1e6, 0.1):.1f} MB"


def plan_fetch(
    ticker: str,
    sessions: Sequence[SessionLike],
    volumes: Mapping[date, float],
    store: RawTradeStore,
    settings: RawTradeSettings,
    *,
    today: date,
) -> FetchPlan:
    """What fetching ``ticker`` over ``sessions`` takes. ``volumes`` holds
    the stored daily volumes. Raises :class:`HistoryRangeError` for a range with
    nothing to fetch."""
    if not sessions:
        raise HistoryRangeError("There is no trading day in this range.")
    if any(s.date >= today for s in sessions):
        raise HistoryRangeError("Choose days that are over. Today's trades are not complete yet.")
    have = store.fetched_days(ticker)
    wanted = tuple(s for s in sessions if s.date not in have)
    calls = sum(len(session_windows(s)) for s in wanted)
    trades = 0.0
    unknown = 0
    for session in wanted:
        volume = volumes.get(session.date)
        if volume is None or volume <= 0:
            unknown += 1
            trades += UNKNOWN_DAY_TRADES
        else:
            trades += volume / SHARES_PER_TRADE
    size = int(trades * DISK_BYTES)
    usage = store.usage()
    new_days = {s.date for s in wanted} - set(store.days())
    free_days = max(0, settings.max_days - usage.days)
    free_bytes = max(0, settings.max_bytes - usage.bytes)
    refused, refused_by = None, None
    if len(new_days) > free_days:
        refused = (
            f"This adds {_days(len(new_days))}, and the store has room for {_days(free_days)} "
            f"under its limit of {_days(settings.max_days)}. Choose a shorter range or raise "
            "the limit."
        )
        refused_by = "days"
    elif size > free_bytes:
        refused = (
            f"This takes about {_gb(size)}, and the store has {_gb(free_bytes)} left under its "
            f"limit of {settings.max_gb:g} GB. Choose a shorter range or raise the limit."
        )
        refused_by = "size"
    return FetchPlan(
        ticker=ticker,
        sessions=wanted,
        held=len(sessions) - len(wanted),
        calls=calls,
        trades=int(trades),
        bytes=size,
        seconds=calls * CALL_SECONDS + trades * ANSWER_BYTES / BYTES_PER_SECOND,
        days_without_volume=unknown,
        free_bytes=free_bytes,
        free_days=free_days,
        refused=refused,
        refused_by=refused_by,
    )


def fetch_history(
    plan: FetchPlan,
    source: TradeSource,
    store: RawTradeStore,
    settings: RawTradeSettings,
    *,
    checkpoint: Callable[[], object] = lambda: None,
    on_day: Callable[[date], object] = lambda day: None,
) -> FetchResult:
    """Fetch the plan's days, one file each. A day that fails is listed and
    the next one is tried. What fails every day (the plan, the key, the
    allowance, the size limit) ends the fetch with a plain sentence and keeps
    the days already written."""
    if plan.refused is not None:
        raise HistoryRangeError(plan.refused)
    result = FetchResult(plan.ticker)
    started = time.perf_counter()
    for session in plan.sessions:
        checkpoint()
        try:
            parts: list[pd.DataFrame] = []
            for start, end in session_windows(session):
                checkpoint()
                parts.append(source.fetch_trades(plan.ticker, start, end))
        except _FINAL as exc:
            result.stopped = _why(exc)
            break
        except (DataSourceError, OSError) as exc:  # requests' errors are OSErrors
            _log.warning(
                "raw_trades.history.day_failed",
                ticker=plan.ticker,
                day=session.date.isoformat(),
                error=str(exc),
            )
            result.failed.append(session.date)
            on_day(session.date)
            continue
        trades = concat_trades(parts)
        if trades.empty:
            result.empty.append(session.date)
        else:
            store.save_history(plan.ticker, session.date, trades)
            result.days.append(session.date)
            result.trades += len(trades)
            if store.usage().bytes > settings.max_bytes:
                result.stopped = (
                    "The store reached its size limit, so the fetch stopped. "
                    "The days it already has are kept."
                )
                on_day(session.date)
                break
        on_day(session.date)
    result.seconds = time.perf_counter() - started
    _log.info(
        "raw_trades.history.done",
        ticker=plan.ticker,
        days=len(result.days),
        empty=len(result.empty),
        failed=len(result.failed),
        trades=result.trades,
        seconds=round(result.seconds, 1),
        stopped=result.stopped,
    )
    return result


def _why(exc: DataSourceError) -> str:
    if isinstance(exc, PlanLacksDataError):
        return str(exc)
    if isinstance(exc, QuotaExceededError):
        return (
            "The data plan's calls for today are used up. The days it already has are kept. "
            "Start the same range again tomorrow and it goes on where it stopped."
        )
    if isinstance(exc, KeyRefusedError):
        return "The data vendor refused the key of this install, so nothing more was fetched."
    return "This data vendor has no trade by trade history for this ticker."
