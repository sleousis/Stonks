"""Which tickers miss minutes of the running session, and filling them the
same day (REQ-LEAD-LIVE-10).

A stream that drops, stays silent or starts late leaves minutes out. The
vendor's REST minutes are final only hours after the close, so they cannot
fill a gap while the session runs. A source can serve its newest closed
minutes itself (``StreamingSource.recent_minutes``, proved by a live test).
:class:`GapBook` keeps one :class:`TickerGap` per ticker and decides from
such an answer whether the gap is closed:

- the answer reaches back to the gap's first minute, and
- it holds a closed minute at or after the gap's last one, so the vendor
  has caught up. A minute missing inside the answer had no trade.

What the answer covers is filled at once and the gap shrinks to the rest. A
part older than the answer reaches can only be filled by the vendor's final
bars after the close, so it stays marked for the session.

While a ticker is marked the engine sends no opening order on it
(:func:`split_gap_orders`). Closes always go out.

:class:`RecentFetcher` asks the source on worker threads, so a slow answer
never holds up the stream. :class:`GapStore` keeps the marks over a restart.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import AbstractContextManager
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any, Protocol

from stonks.core.clock import SYSTEM_CLOCK
from stonks.core.interval import Interval
from stonks.core.stream import StreamBar
from stonks.core.types import Order
from stonks.logging import get_logger
from stonks.streaming.health import GapReason

if TYPE_CHECKING:
    from stonks.store.state import SqliteState

_log = get_logger("stonks.streaming.gaps")

MINUTE = timedelta(minutes=1)


def floor_minute(when: datetime) -> datetime:
    return when.astimezone(UTC).replace(second=0, microsecond=0)


@dataclass(frozen=True)
class TickerGap:
    """The minutes ``first`` to ``last`` (both included, bar starts in UTC)
    that ``ticker`` may miss. ``next_try`` is ``None`` once only the
    vendor's final bars can fill them."""

    ticker: str
    first: datetime
    last: datetime
    reason: GapReason
    tries: int = 0
    next_try: datetime | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "ticker": self.ticker,
            "first": self.first.isoformat(),
            "last": self.last.isoformat(),
            "reason": self.reason,
            "tries": self.tries,
            "waits_for_final_bars": self.next_try is None,
        }


@dataclass(frozen=True)
class Settled:
    #: The bars of the answer that belong in the gap, to store.
    bars: list[StreamBar]
    #: The gap is closed, so the mark is gone.
    closed: bool


class GapStore(Protocol):
    """Keeps the marks of a session over a restart."""

    def load(self, day: date) -> list[TickerGap]: ...

    def save(self, gap: TickerGap) -> None: ...

    def remove(self, tickers: Collection[str]) -> None: ...


class GapBook:
    """The marked tickers. ``retry`` doubles after each try up to
    ``retry_max``."""

    def __init__(
        self,
        *,
        retry: timedelta = timedelta(seconds=30),
        retry_max: timedelta = timedelta(minutes=5),
        store: GapStore | None = None,
    ) -> None:
        self.retry = retry
        self.retry_max = retry_max
        self.store = store
        self._gaps: dict[str, TickerGap] = {}

    def __bool__(self) -> bool:
        return bool(self._gaps)

    @property
    def tickers(self) -> frozenset[str]:
        return frozenset(self._gaps)

    def get(self, ticker: str) -> TickerGap | None:
        return self._gaps.get(ticker)

    def all(self) -> list[TickerGap]:
        return [self._gaps[t] for t in sorted(self._gaps)]

    def mark(
        self,
        ticker: str,
        first: datetime,
        last: datetime,
        reason: GapReason,
        *,
        now: datetime,
        delay: timedelta | None = None,
    ) -> None:
        """Mark ``ticker``'s minutes ``first`` to ``last``. A ticker already
        marked keeps one gap that spans both."""
        first, last = floor_minute(first), floor_minute(last)
        if last < first:
            return
        old = self._gaps.get(ticker)
        if old is not None:
            first, last, reason = min(old.first, first), max(old.last, last), old.reason
        wait = self.retry if delay is None else delay
        self._put(TickerGap(ticker, first, last, reason, 0, now + wait))

    def restore(self, gaps: Iterable[TickerGap], now: datetime) -> None:
        """Marks an earlier run of the session left open."""
        for gap in gaps:
            self.mark(gap.ticker, gap.first, gap.last, gap.reason, now=now, delay=timedelta(0))

    def due(self, now: datetime) -> list[TickerGap]:
        """The gaps to ask for now, oldest try first."""
        out = [g for g in self._gaps.values() if g.next_try is not None and g.next_try <= now]
        return sorted(out, key=lambda g: (g.next_try or now, g.ticker))

    def failed(self, ticker: str, now: datetime, *, wait: timedelta | None = None) -> None:
        """No answer that helps: ask again later (after ``wait``)."""
        gap = self._gaps.get(ticker)
        if gap is not None:
            later = self._wait(gap.tries + 1) if wait is None else wait
            self._put(replace(gap, tries=gap.tries + 1, next_try=now + later))

    def park(self, ticker: str) -> None:
        """Asking again helps nothing: the mark waits for the vendor's final
        bars."""
        gap = self._gaps.get(ticker)
        if gap is not None:
            self._put(replace(gap, next_try=None))

    def settle(self, ticker: str, answer: Sequence[StreamBar], now: datetime) -> Settled:
        """Take the source's newest minutes of ``ticker`` (see module doc)."""
        gap = self._gaps.get(ticker)
        if gap is None:
            return Settled([], True)
        bars = sorted(answer, key=lambda b: b.timestamp)
        if not bars:
            self.failed(ticker, now)
            return Settled([], False)
        oldest, newest = bars[0].timestamp, bars[-1].timestamp
        found = [b for b in bars if gap.first <= b.timestamp <= gap.last]
        if oldest <= gap.first and newest >= gap.last:
            self.clear([ticker])
            return Settled(found, True)
        if newest >= gap.last:
            # everything newer is in. The start is out of the source's reach
            self._put(replace(gap, last=min(gap.last, oldest - MINUTE), next_try=None))
        elif oldest <= gap.first <= newest:
            # filled up to the newest closed minute, the rest is still coming
            self._put(replace(gap, first=newest + MINUTE, tries=0, next_try=now + self.retry))
        else:
            self.failed(ticker, now)
        return Settled(found, False)

    def expire(self, today: date) -> list[str]:
        """Drop the marks of earlier days: they belong to a session that is
        over. Returns their tickers."""
        old = [t for t, gap in self._gaps.items() if gap.last.date() < today]
        self.clear(old)
        return old

    def clear(self, tickers: Collection[str]) -> None:
        gone = [t for t in tickers if self._gaps.pop(t, None) is not None]
        if gone and self.store is not None:
            self._stored(lambda store: store.remove(gone))

    # ---- internals ------------------------------------------------------------------

    def _wait(self, tries: int) -> timedelta:
        return min(self.retry_max, self.retry * 2 ** min(tries, 16))

    def _put(self, gap: TickerGap) -> None:
        before = self._gaps.get(gap.ticker)
        self._gaps[gap.ticker] = gap
        if before is None or (before.first, before.last) != (gap.first, gap.last):
            self._stored(lambda store: store.save(gap))

    def _stored(self, write: Callable[[GapStore], None]) -> None:
        if self.store is None:
            return
        try:
            write(self.store)
        except Exception as exc:  # the marks in memory still hold
            _log.warning("stream.gap_store_failed", error=str(exc))


class RecentFetcher:
    """Asks ``fetch`` for a ticker's newest minutes, on ``workers`` threads.
    ``workers=0`` asks inline (a replay, tests)."""

    def __init__(self, fetch: Callable[[str], list[StreamBar]], *, workers: int = 4) -> None:
        self._fetch = fetch
        self._pool = (
            ThreadPoolExecutor(max_workers=workers, thread_name_prefix="stream-gap")
            if workers
            else None
        )
        self._running: dict[str, Future[list[StreamBar]]] = {}

    def ask(self, ticker: str) -> None:
        if ticker in self._running:
            return
        if self._pool is not None:
            self._running[ticker] = self._pool.submit(self._fetch, ticker)
            return
        done: Future[list[StreamBar]] = Future()
        try:
            done.set_result(self._fetch(ticker))
        except Exception as exc:
            done.set_exception(exc)
        self._running[ticker] = done

    def asking(self, ticker: str) -> bool:
        return ticker in self._running

    def answers(self) -> list[tuple[str, list[StreamBar] | BaseException]]:
        """The answers that came in since the last call."""
        out: list[tuple[str, list[StreamBar] | BaseException]] = []
        for ticker in [t for t, f in self._running.items() if f.done()]:
            future = self._running.pop(ticker)
            error = future.exception()
            out.append((ticker, error if error is not None else future.result()))
        return out

    def close(self) -> None:
        if self._pool is not None:
            self._pool.shutdown(wait=False, cancel_futures=True)


class StateGapStore:
    """The marks in the state DB (``stream_gaps``), one row per ticker, so a
    restart in the middle of a session still knows what is missing."""

    def __init__(self, open_state: Callable[[], AbstractContextManager[SqliteState]]) -> None:
        self._open = open_state

    def load(self, day: date) -> list[TickerGap]:
        with self._open() as state:
            state.execute("DELETE FROM stream_gaps WHERE day < ?", [day.isoformat()])
            rows = state.sql("SELECT * FROM stream_gaps WHERE day = ?", [day.isoformat()])
        return [
            TickerGap(
                r["ticker"],
                datetime.fromisoformat(r["first_minute"]),
                datetime.fromisoformat(r["last_minute"]),
                r["reason"],
            )
            for r in rows
        ]

    def save(self, gap: TickerGap) -> None:
        with self._open() as state:
            state.execute(
                "INSERT INTO stream_gaps (ticker, day, first_minute, last_minute, reason,"
                " updated_at) VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (ticker) DO UPDATE SET"
                " day = excluded.day, first_minute = excluded.first_minute,"
                " last_minute = excluded.last_minute, reason = excluded.reason,"
                " updated_at = excluded.updated_at",
                [
                    gap.ticker,
                    gap.last.date().isoformat(),
                    gap.first.isoformat(),
                    gap.last.isoformat(),
                    gap.reason,
                    SYSTEM_CLOCK.now().isoformat(),
                ],
            )

    def remove(self, tickers: Collection[str]) -> None:
        with self._open() as state:
            for ticker in tickers:
                state.execute("DELETE FROM stream_gaps WHERE ticker = ?", [ticker])


def newest_minutes(lake: Any, tickers: Sequence[str], since: datetime) -> dict[str, datetime]:
    """Each ticker's newest stored 1m bar at or after ``since`` (UTC)."""
    if not tickers:
        return {}
    rows = lake.con.execute(
        f"SELECT ticker, MAX(timestamp) FROM {lake.bars_for(tickers, Interval.MIN_1)}"
        " WHERE timestamp >= ? GROUP BY ticker",
        [since.astimezone(UTC).replace(tzinfo=None)],
    ).fetchall()
    return {str(t): ts.replace(tzinfo=UTC) for t, ts in rows if ts is not None}


def split_gap_orders(
    orders: Sequence[Order], marked: Collection[str], positions: Mapping[str, float]
) -> tuple[list[Order], list[Order]]:
    """``(kept, held back)``: opening orders on a marked ticker are held
    back, everything else goes on."""
    from stonks.production.rules._common import is_opening

    if not marked:
        return list(orders), []
    held = [o for o in orders if o.ticker in marked and is_opening(o, positions)]
    ids = {o.client_id for o in held}
    return [o for o in orders if o.client_id not in ids], held
