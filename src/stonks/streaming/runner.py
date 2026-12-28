"""The supervised stream runner (roadmap 21.1).

:class:`StreamRunner` keeps one :class:`~stonks.streaming.base.StreamingSource`
flowing into the bar store:

1. Every event goes to the recorder (when one is set), the subscribers
   (the event engine of 21.2, price alerts), and the
   :class:`~stonks.streaming.bars.BarBuilder`. Closed bars go to the
   :class:`~stonks.streaming.writer.BarWriter` and the bar subscribers.
2. A lost connection is retried with exponential backoff and jitter
   (:class:`Backoff`, reset once a connection delivers). A refused login
   (:class:`~stonks.streaming.base.StreamAuthError`) is never retried.
3. A stream that stays silent for ``stale_after_seconds`` while the market
   is open counts as lost, since a half-open socket can look alive.
4. Gaps: the time between the last event and the reconnect, and at startup
   the time since today's open. Once data flows again (and
   ``backfill_delay_seconds`` later, so the vendor has finished the minute),
   the gap is backfilled through the REST intraday ingest
   (:class:`PipelineBackfiller`). Writes are idempotent, so the backfill and
   the stream never duplicate a bar. The vendor's REST minutes are final only
   after the close, so a ticker whose source serves its newest minutes itself
   (``serves_recent``) is filled from there within the session instead. Each
   ticker with minutes missing in the running session is marked until they
   are in (:mod:`stonks.streaming.gaps`), and the engine opens nothing on it
   (REQ-LEAD-LIVE-10).
5. :class:`~stonks.streaming.health.StreamHealth` records all of it, and
   says when the source sends only delayed quotes (logged once as
   ``stream.delayed_only``). Delayed quotes build bars only with
   ``accept_delayed_quotes``, and those bars never reach the lake. Their
   minutes form a ``delayed`` gap that the REST backfill fills every
   ``delayed_backfill_seconds`` (leaving the newest
   ``backfill_delay_seconds`` to the next round), so the engine's signals,
   which read the lake, keep moving.

6. Limits: the runner subscribes at most ``max_symbols`` tickers and logs
   the rest as refused (REQ-ADV-STREAM-17). A tick stamped more than
   ``future_tolerance_seconds`` ahead of the clock is dropped and counted
   (REQ-ADV-STREAM-20). With a quality gate, closed bars pass the ingest's
   quality checks before the store (REQ-ADV-STREAM-12). A recording that
   cannot write (a full disk) stops with an alert while the stream goes on
   (REQ-ADV-STREAM-18).

A subscriber that raises is counted and logged, never allowed to stop the
stream. A failed bar write keeps its bars for the next flush. On stop the
runner writes every bar whose minute has ended (the minute in progress is
left to the next run or backfill), and at the end of a finite source
(a replay) every bar.

Time comes from the :class:`~stonks.core.clock.Clock`. A replay drives a
``FakeClock``, so the runner behaves the same on recorded and live data.
"""

from __future__ import annotations

import random
import threading
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from functools import partial
from typing import TYPE_CHECKING, Protocol

from stonks.core.clock import SYSTEM_CLOCK, Clock
from stonks.core.interval import Interval
from stonks.core.stream import Heartbeat, StreamBar, StreamEvent
from stonks.logging import get_logger
from stonks.streaming.bars import BarBuilder
from stonks.streaming.base import (
    StreamAuthError,
    StreamContext,
    StreamDisconnectedError,
    StreamError,
    StreamingSource,
)
from stonks.streaming.gaps import (
    GapBook,
    GapStore,
    RecentFetcher,
    TickerGap,
    newest_minutes,
)
from stonks.streaming.health import Gap, GapReason, StreamHealth
from stonks.streaming.quality import StreamQualityGate
from stonks.streaming.recorder import StreamRecorder
from stonks.streaming.settings import StreamBackoffSettings, StreamingSettings
from stonks.streaming.writer import BarSink, BarWriter

if TYPE_CHECKING:
    from stonks.config import Settings
    from stonks.ingest.pipeline import IngestPipeline, IngestRunResult
    from stonks.notify import Notification
    from stonks.store.lake import DuckDBLake
    from stonks.store.state import SqliteState

_log = get_logger("stonks.streaming.runner")

EventSubscriber = Callable[[StreamEvent], object]
BarSubscriber = Callable[[StreamBar], object]
#: ``(tickers, since) -> {ticker: its newest stored 1m bar}``.
LastStored = Callable[[Sequence[str], datetime], Mapping[str, datetime]]
#: Sends an operator alert (``Notifier.notify``).
AlertSink = Callable[["Notification"], object]


def cap_symbols(
    tickers: Sequence[str], limit: int, slots: Callable[[str], int] = lambda _ticker: 1
) -> tuple[list[str], list[str]]:
    """``tickers`` without repeats, split into the first ones that fit in
    ``limit`` subscriptions (``slots`` says how many each takes) and the rest."""
    unique = list(dict.fromkeys(tickers))
    used = 0
    for i, ticker in enumerate(unique):
        used += slots(ticker)
        if used > limit:
            return unique[:i], unique[i:]
    return unique, []


class _SessionLike(Protocol):
    @property
    def open(self) -> datetime: ...

    @property
    def close(self) -> datetime: ...


class MarketHours(Protocol):
    """What the runner asks a market calendar (``scheduling.calendar``)."""

    def is_open_at(self, when: datetime) -> bool: ...

    def session(self, day: date) -> _SessionLike | None: ...


class Backfiller(Protocol):
    def backfill(self, tickers: Sequence[str], start: datetime, end: datetime) -> int:
        """Fetch ``tickers``' bars over ``[start, end]`` into the store.
        Returns how many tickers came back. Raises when none did.

        It may also say which tickers it really filled up to a minute:
        ``covered(tickers, last) -> set[str]``. Without that answer a
        ticker's gap in the running session stays marked."""
        ...


class _StaleError(StreamDisconnectedError):
    """No data for too long while the market is open."""


class _NewSymbolsError(StreamDisconnectedError):
    """The symbols changed and the source cannot change them in place."""


class Backoff:
    """``initial * multiplier ** n`` seconds, capped at ``max``, each spread
    by up to ``jitter`` of itself."""

    def __init__(self, settings: StreamBackoffSettings, *, rng: random.Random | None = None):
        self.settings = settings
        self._rng = rng or random.Random()
        self._attempt = 0

    def next_delay(self) -> float:
        s = self.settings
        base = min(s.max_seconds, s.initial_seconds * s.multiplier**self._attempt)
        self._attempt += 1
        if s.jitter:
            base *= 1.0 + self._rng.uniform(-s.jitter, s.jitter)
        return base

    def reset(self) -> None:
        self._attempt = 0


class PipelineBackfiller:
    """Backfills through :meth:`IngestPipeline.run_intraday_bars`, which
    fetches whole UTC days, checks quality and records an ``ingest_runs`` row."""

    def __init__(self, pipeline: IngestPipeline, interval: Interval = Interval.MIN_1) -> None:
        self.pipeline = pipeline
        self.interval = interval

    def backfill(self, tickers: Sequence[str], start: datetime, end: datetime) -> int:
        result: IngestRunResult = self.pipeline.run_intraday_bars(
            list(tickers), self.interval, since=start.date(), until=end.date()
        )
        if result.tickers_ok == 0 and result.tickers_failed > 0:
            raise StreamError(f"the REST backfill failed for every ticker ({result.status})")
        return result.tickers_ok

    def covered(self, tickers: Sequence[str], last: datetime) -> set[str]:
        """The tickers with a bar at or after ``last`` that the vendor
        wrote: a streamed bar does not count."""
        lake = self.pipeline.lake
        since = last.astimezone(UTC).replace(tzinfo=None)
        until = since + timedelta(days=1)
        out: set[str] = set()
        for ticker in tickers:
            frame = lake.get_bars(ticker, self.interval, since, until)
            streamed = lake.stream_coverage(ticker, self.interval, since, until)
            if any(ts.to_pydatetime() not in streamed for ts in frame["timestamp"]):
                out.add(ticker)
        return out


class StreamRunner:
    def __init__(
        self,
        source: StreamingSource,
        settings: StreamingSettings,
        *,
        tickers: Sequence[str] | None = None,
        store: BarSink | None = None,
        recorder: StreamRecorder | None = None,
        backfiller: Backfiller | None = None,
        hours: MarketHours | None = None,
        ticker_hours: Callable[[str], MarketHours | None] | None = None,
        clock: Clock = SYSTEM_CLOCK,
        sleep: Callable[[float], object] | None = None,
        rng: random.Random | None = None,
        subscribers: Sequence[EventSubscriber] = (),
        bar_subscribers: Sequence[BarSubscriber] = (),
        max_reconnects: int | None = None,
        quality: StreamQualityGate | None = None,
        alert: AlertSink | None = None,
        gap_store: GapStore | None = None,
        last_stored: LastStored | None = None,
        fetcher: RecentFetcher | None = None,
    ) -> None:
        self.source = source
        self.settings = settings
        self.tickers = list(settings.tickers if tickers is None else tickers)
        self.builder = BarBuilder(
            mode=settings.bar_mode,
            grace=timedelta(seconds=settings.bar_grace_seconds),
            accept_delayed=settings.accept_delayed_quotes,
            coverage=source.volume_coverage,
        )
        self.writer = (
            BarWriter(
                store,
                flush_bars=settings.flush_bars,
                flush_every=timedelta(seconds=settings.flush_seconds),
                quality=quality,
            )
            if store is not None
            else None
        )
        self.recorder = recorder
        self.alert = alert
        self.backfiller = backfiller if settings.backfill else None
        self.hours = hours
        #: The market hours of one ticker: a European stock misses its own
        #: session's minutes, whatever New York does.
        self.ticker_hours = ticker_hours or (lambda _ticker: hours)
        self.clock = clock
        self.backoff = Backoff(settings.backoff, rng=rng)
        self.subscribers = list(subscribers)
        self.bar_subscribers = list(bar_subscribers)
        #: Hear about bars that filled a gap, after the store has them (the
        #: engine keeps its own lake).
        self.gap_subscribers: list[Callable[[list[StreamBar]], object]] = []
        self.max_reconnects = max_reconnects
        #: The tickers with minutes missing in the running session.
        self.gaps = GapBook(
            retry=timedelta(seconds=settings.gap_retry_seconds),
            retry_max=timedelta(seconds=settings.gap_retry_max_seconds),
            store=gap_store,
        )
        self._last_stored = last_stored
        self._fetcher = fetcher or RecentFetcher(source.recent_minutes)
        self._rest_retry = timedelta(seconds=settings.gap_rest_retry_seconds)
        #: Gaps being filled from the source, with the tickers still open.
        self._filling: list[tuple[Gap, set[str]]] = []
        self._wanted: list[str] | None = None
        self._wanted_lock = threading.Lock()
        self.health = StreamHealth(
            source=source.source_id or type(source).__name__,
            symbol_limit=settings.max_symbols,
        )
        tolerance = settings.future_tolerance_seconds
        self._future = timedelta(seconds=tolerance) if tolerance is not None else None
        if recorder is not None:
            self.health.recording = "on"
            if recorder.on_stop is None:
                recorder.on_stop = self._recording_stopped
        self._stop = threading.Event()
        self._sleep: Callable[[float], object] = sleep or self._stop.wait
        self._stale_after = timedelta(seconds=settings.stale_after_seconds)
        self._min_gap = timedelta(seconds=settings.min_gap_seconds)
        self._backfill_delay = timedelta(seconds=settings.backfill_delay_seconds)
        self._gap: Gap | None = None
        self._delayed_gap: Gap | None = None
        self._delayed_every = timedelta(seconds=settings.delayed_backfill_seconds)
        self._warned_delayed = False

    # ---- control --------------------------------------------------------------------

    def stop(self) -> None:
        """End :meth:`run` soon. Safe from another thread."""
        self._stop.set()
        self.source.close()

    def set_tickers(self, tickers: Sequence[str]) -> None:
        """Stream ``tickers`` from now on (REQ-LEAD-LIVE-2). Safe from
        another thread: the loop applies it at its next event, a heartbeat
        at the latest. Open connections stay when the source can change its
        symbols in place."""
        with self._wanted_lock:
            self._wanted = list(tickers)

    def marked_tickers(self) -> frozenset[str]:
        """The tickers that miss minutes of the running session now: all of
        them while the stream is down, then each until its gap is filled."""
        gap = self._gap
        if gap is not None and gap.end is None and not self.source.finite:
            return frozenset(self.tickers)
        return self.gaps.tickers

    def run(self) -> StreamHealth:
        """Stream until :meth:`stop`, the end of a finite source, a refused
        login (raised) or too many reconnects (raised)."""
        self._stop.clear()
        self._apply_symbol_cap()
        self.health.started_at = self.clock.now()
        self._startup_gap(self.health.started_at)
        finite_end = False
        try:
            while not self._stop.is_set():
                self.health.state = "connecting"
                try:
                    self._consume()
                    if self.source.finite:
                        finite_end = True
                        break
                    if self._stop.is_set():
                        break
                    raise StreamDisconnectedError("the stream ended")
                except StreamAuthError as exc:
                    self.health.state = "failed"
                    self.health.note_error("login", str(exc))
                    _log.error("stream.auth_failed", source=self.health.source, error=str(exc))
                    raise
                except _NewSymbolsError:
                    self._reopen()
                except (StreamDisconnectedError, OSError, TimeoutError) as exc:
                    if self._stop.is_set():
                        break
                    self._on_disconnect(exc)
            return self.health
        finally:
            self._shutdown(drain=finite_end)

    def _apply_symbol_cap(self) -> None:
        limit = self.settings.max_symbols
        kept, refused = cap_symbols(self.tickers, limit, self.source.slots)
        self.tickers = kept
        self.health.symbols = sum(self.source.slots(t) for t in kept)
        self.health.tickers = list(kept)
        self.health.symbol_limit = limit
        self.health.symbols_refused = refused
        if refused:
            _log.warning(
                "stream.symbols_refused",
                source=self.health.source,
                limit=limit,
                refused=len(refused),
                tickers=refused[:20],
                reason=f"the stream subscribes at most {limit} symbols ([streaming] max_symbols)",
            )

    def _recording_stopped(self, reason: str) -> None:
        self.health.recording = "stopped"
        self.health.recording_error = reason
        if self.alert is None:
            return
        from stonks.notify import Notification

        try:
            self.alert(
                Notification(
                    level="error",
                    title=f"stream recording stopped ({self.health.source})",
                    message=(
                        f"The stream recording could not write and has stopped: {reason}. "
                        "The stream and its bars go on. Free disk space and restart the "
                        "stream to record again."
                    ),
                    fields={"source": self.health.source},
                )
            )
        except Exception as exc:  # an alert never stops the stream
            _log.warning("stream.alert_failed", error=str(exc))

    def _record(self, event: StreamEvent) -> None:
        recorder = self.recorder
        if recorder is None or recorder.stopped is not None:
            return
        try:
            recorder.write(event)
        except Exception as exc:  # the stream goes on without the recording
            recorder.stopped = f"recording stopped: {exc}"
            self._recording_stopped(recorder.stopped)

    def _from_the_future(self, event: StreamEvent, now: datetime) -> bool:
        if (
            self._future is None
            or isinstance(event, Heartbeat)
            or event.timestamp - now <= self._future
        ):
            return False
        self.health.future_ticks += 1
        if self.health.future_ticks == 1 or self.health.future_ticks % 1000 == 0:
            _log.warning(
                "stream.future_tick_dropped",
                source=self.health.source,
                ahead_seconds=round((event.timestamp - now).total_seconds(), 3),
                dropped=self.health.future_ticks,
            )
        return True

    # ---- the loop -------------------------------------------------------------------

    def _consume(self) -> None:
        connected = False
        for event in self.source.stream(self.tickers):
            if self._stop.is_set():
                return
            now = self.clock.now()
            if not connected:
                connected = True
                self._on_connect(now)
            self._handle(event, now)
            self._apply_wanted(now)
            self._fill_gaps(now)
            self._maybe_backfill(now)
            self._maybe_backfill_delayed(now)
            self._check_stale(now)

    def _on_connect(self, now: datetime) -> None:
        self.health.connects += 1
        self.health.connected_at = now
        self.health.state = "streaming"
        self.backoff.reset()
        if self._gap is not None and self._gap.end is None:
            self._gap.end = now
            self._mark(self.tickers, self._gap, now)
        _log.info("stream.connected", source=self.health.source, tickers=len(self.tickers))

    def _reopen(self) -> None:
        """Connect again at once with the new symbols. The seconds between
        the two connections are a short gap like any other."""
        if self._gap is None:
            start = self.health.last_event_at or self.clock.now()
            self._gap = Gap(start, None, "disconnect")
            self.health.add_gap(self._gap)
        else:  # an earlier gap still waits for its fill: it gets longer
            self._gap.end = None

    def _apply_wanted(self, now: datetime) -> None:
        with self._wanted_lock:
            wanted, self._wanted = self._wanted, None
        if wanted is None:
            return
        before = list(self.tickers)
        self.tickers = wanted
        self._apply_symbol_cap()
        added = [t for t in self.tickers if t not in before]
        removed = [t for t in before if t not in self.tickers]
        if not added and not removed:
            return
        self.gaps.clear(removed)
        for ticker in removed:  # no gap waits for it any more
            self._finish_fill(ticker, filled=True)
        # A ticker added during the session misses its first minutes, also
        # when the change below needs a new connection.
        gap = self._session_gap(now, added) if added else None
        if gap is not None:
            gap.end = now
            self.health.add_gap(gap)
            self._mark(added, gap, now)
        _log.info("stream.symbols_changed", added=len(added), removed=len(removed))
        if not self.source.resubscribe(self.tickers):
            raise _NewSymbolsError("the symbols changed")

    def _on_disconnect(self, exc: BaseException) -> None:
        h = self.health
        now = self.clock.now()
        h.disconnects += 1
        reason: GapReason = "stale" if isinstance(exc, _StaleError) else "disconnect"
        h.note_error(reason, str(exc) or type(exc).__name__)
        start = h.last_event_at or h.connected_at or now
        if self._gap is None:
            self._gap = Gap(start, None, reason)
            h.add_gap(self._gap)
        else:  # still down since an earlier gap: it just gets longer
            self._gap.start = min(self._gap.start, start)
            self._gap.end = None
        _log.warning(
            "stream.disconnected",
            source=h.source,
            reason=reason,
            error=h.last_error,
            disconnects=h.disconnects,
        )
        if self.max_reconnects is not None and h.disconnects > self.max_reconnects:
            h.state = "failed"
            raise StreamError(
                f"the {h.source} stream gave up after {self.max_reconnects} reconnects"
            ) from exc
        h.state = "backoff"
        self._sleep(self.backoff.next_delay())

    def _handle(self, event: StreamEvent, now: datetime) -> None:
        if self._from_the_future(event, now):
            return
        self.health.count(event, now)
        if self.health.delayed_only and not self._warned_delayed:
            self._warned_delayed = True
            _log.warning(
                "stream.delayed_only",
                source=self.health.source,
                accepted=self.settings.accept_delayed_quotes,
            )
        self._record(event)
        for subscriber in self.subscribers:
            self._notify(subscriber, event)
        bars = self.builder.on_event(event)
        if not isinstance(event, Heartbeat):
            bars += self.builder.close_due(now)
        self.health.late_ticks = self.builder.late_ticks
        self._emit(bars)
        if self.writer is not None:
            try:
                self.writer.maybe_flush(now)
            except Exception as exc:  # the buffer stays for the next flush
                self._write_failed(exc)
            self.health.bars_written = self.writer.bars_written
            self.health.bars_quarantined = self.writer.bars_quarantined

    def _emit(self, bars: list[StreamBar]) -> None:
        if not bars:
            return
        if self.writer is not None:
            self.writer.add(bars)
        for bar in bars:
            if bar.delayed:
                self._keep_out(bar)
            for subscriber in self.bar_subscribers:
                self._notify(subscriber, bar)

    def _notify[T](self, subscriber: Callable[[T], object], item: T) -> None:
        try:
            subscriber(item)
        except Exception as exc:
            self.health.subscriber_errors += 1
            _log.warning("stream.subscriber_failed", error=str(exc), kind=type(item).__name__)

    def _write_failed(self, exc: BaseException) -> None:
        self.health.write_errors += 1
        self.health.note_error("bar_write", f"bar write failed: {exc}")
        _log.warning("stream.write_failed", error=str(exc))

    def _check_stale(self, now: datetime) -> None:
        if self.hours is None or not self.hours.is_open_at(now):
            return
        marks = [t for t in (self.health.last_event_at, self.health.connected_at) if t]
        if marks and now - max(marks) > self._stale_after:
            raise _StaleError(f"no data for {self.settings.stale_after_seconds:g} s")

    # ---- gaps -----------------------------------------------------------------------

    def _session_gap(self, now: datetime, tickers: Sequence[str]) -> Gap | None:
        """From the first open today to now, over the sessions of ``tickers``
        that run now. :meth:`_mark` cuts it to each ticker's own session."""
        opens: list[datetime] = []
        for hours in {id(h): h for t in tickers if (h := self.ticker_hours(t))}.values():
            session = hours.session(now.date())
            if session is not None and session.open < now < session.close:
                opens.append(session.open)
        return Gap(min(opens), None, "startup") if opens else None

    def _startup_gap(self, now: datetime) -> None:
        if self.source.finite:
            return
        store = self.gaps.store
        if store is not None:
            try:
                left = [g for g in store.load(now.date()) if g.ticker in self.tickers]
            except Exception as exc:
                _log.warning("stream.gap_store_failed", error=str(exc))
            else:
                self.gaps.restore(left, now)
                self._note_marks()
        gap = self._session_gap(now, self.tickers)
        if gap is not None:
            self._gap = gap
            self.health.add_gap(gap)

    def _mark(self, tickers: Sequence[str], gap: Gap, now: datetime) -> None:
        """Mark the minutes of ``gap`` that fall in the running session."""
        if self.source.finite:
            return
        assert gap.end is not None
        starts: Mapping[str, datetime] = {}
        if gap.reason == "startup" and self._last_stored is not None:
            # an earlier run of this session has stored a part already
            try:
                starts = self._last_stored(tickers, gap.start)
            except Exception as exc:
                _log.warning("stream.last_stored_failed", error=str(exc))
        waiting: set[str] = set()
        for ticker in tickers:
            start, end = gap.start, gap.end
            hours = self.ticker_hours(ticker)
            if hours is not None:
                session = hours.session(end.date())
                if session is None or start >= session.close or end <= session.open:
                    continue
                start = max(start, session.open)
                end = min(end, session.close - timedelta(minutes=1))
            recent = self.source.serves_recent(ticker) and self.settings.backfill
            if not recent and end - start < self._min_gap:
                continue
            first = max(start, starts.get(ticker, start))
            self.gaps.mark(
                ticker, first, end, gap.reason, now=now, delay=None if recent else self._rest_retry
            )
            if recent:
                waiting.add(ticker)
        if waiting:
            self._filling.append((gap, waiting))
        self._note_marks()

    def _note_marks(self) -> None:
        self.health.marked = [g.as_dict() for g in self.gaps.all()]

    def _fill_gaps(self, now: datetime) -> None:
        """Ask for the marked minutes that are due and take the answers."""
        if not self.gaps:
            return
        rest: list[TickerGap] = []
        for gap in self.gaps.due(now):
            if not self.settings.backfill:
                break
            if self.source.serves_recent(gap.ticker):
                self._fetcher.ask(gap.ticker)
            else:
                rest.append(gap)
        for ticker, answer in self._fetcher.answers():
            if isinstance(answer, BaseException):
                self.gaps.failed(ticker, now)
                self.health.note_error("backfill", f"gap fill failed: {answer}")
                _log.warning("stream.gap_fill_failed", ticker=ticker, error=str(answer))
                continue
            settled = self.gaps.settle(ticker, answer, now)
            self._store_filled(settled.bars)
            left = self.gaps.get(ticker)
            if left is None or left.next_try is None:
                self._finish_fill(ticker, filled=left is None)
        if rest and self.backfiller is not None and self._gap is None:
            first, last = min(g.first for g in rest), max(g.last for g in rest)
            self._rest_fill([g.ticker for g in rest], first, last, now)
        self._note_marks()

    def _store_filled(self, bars: list[StreamBar]) -> None:
        if not bars:
            return
        if self.writer is not None:
            self.writer.add(bars)
            try:
                self.writer.flush()
            except Exception as exc:  # the bars stay for the next flush
                self._write_failed(exc)
        for subscriber in self.gap_subscribers:
            self._notify(subscriber, bars)

    def _finish_fill(self, ticker: str, *, filled: bool) -> None:
        """``ticker`` is done with every gap it was in, for this session."""
        for gap, waiting in list(self._filling):
            if ticker not in waiting:
                continue
            waiting.discard(ticker)
            if not filled:
                gap.backfilled = False
            if waiting:
                continue
            self._filling.remove((gap, waiting))
            if gap.backfilled is None:
                gap.backfilled = True
                self.health.backfills_ok += 1
            else:
                self.health.backfills_failed += 1
            _log.info(
                "stream.gap_filled" if gap.backfilled else "stream.gap_out_of_reach",
                reason=gap.reason,
                start=gap.start.isoformat(),
                end=gap.end.isoformat() if gap.end else None,
            )

    def _rest_fill(
        self, tickers: Sequence[str], start: datetime, end: datetime, now: datetime
    ) -> None:
        """Another try through the REST ingest for tickers still marked."""
        assert self.backfiller is not None
        try:
            self.backfiller.backfill(list(tickers), start, end)
        except Exception as exc:
            self.health.note_error("backfill", f"backfill failed: {exc}")
            _log.warning("stream.backfill_failed", error=str(exc), reason="marked")
        self._check_rest(tickers, now)

    def _check_rest(self, tickers: Sequence[str], now: datetime) -> None:
        """Clear the marks of the tickers the REST ingest really filled."""
        covered: Callable[[Sequence[str], datetime], set[str]] | None = getattr(
            self.backfiller, "covered", None
        )
        for ticker in tickers:
            gap = self.gaps.get(ticker)
            if gap is None:
                continue
            try:
                done = covered is not None and ticker in covered([ticker], gap.last)
            except Exception as exc:
                _log.warning("stream.covered_unread", ticker=ticker, error=str(exc))
                done = False
            if done:
                self.gaps.clear([ticker])
            else:
                self.gaps.failed(ticker, now, wait=self._rest_retry * (gap.tries + 1))
        self._note_marks()

    def _maybe_backfill(self, now: datetime, *, force: bool = False) -> None:
        gap = self._gap
        if gap is None or gap.end is None:
            return
        if not force and now < gap.end + self._backfill_delay:
            return
        self._gap = None
        if self.backfiller is None or gap.end - gap.start < self._min_gap:
            return
        # the source fills the others itself, in the same session
        rest = [t for t in self.tickers if not self.source.serves_recent(t)]
        if not rest:
            return
        self._backfill(gap, gap.start, gap.end, rest)
        self._check_rest(rest, now)

    def _keep_out(self, bar: StreamBar) -> None:
        """Note the minutes of a delayed bar, which never reaches the lake,
        for the REST backfill."""
        if self.backfiller is None:
            return
        end = bar.timestamp + bar.interval.to_timedelta()
        gap = self._delayed_gap
        if gap is None:
            self._delayed_gap = Gap(bar.timestamp, end, "delayed")
            self.health.add_gap(self._delayed_gap)
        else:
            gap.start = min(gap.start, bar.timestamp)
            gap.end = max(gap.end or end, end)

    def _maybe_backfill_delayed(self, now: datetime, *, force: bool = False) -> None:
        """Backfill the minutes kept out for delayed bars every
        ``delayed_backfill_seconds``. The newest ``backfill_delay_seconds``
        wait for the next round, so the vendor has finished them."""
        gap = self._delayed_gap
        if gap is None or gap.end is None:
            return
        if not force and now - gap.start < self._delayed_every:
            return
        cut = gap.end if force else min(gap.end, now - self._backfill_delay)
        if cut <= gap.start:
            return
        if cut < gap.end:  # the rest waits for the next round
            self._delayed_gap = Gap(cut, gap.end, "delayed")
            self.health.add_gap(self._delayed_gap)
            gap.end = cut
        else:
            self._delayed_gap = None
        self._backfill(gap, gap.start, cut)

    def _backfill(
        self, gap: Gap, start: datetime, end: datetime, tickers: Sequence[str] | None = None
    ) -> None:
        assert self.backfiller is not None
        if self.writer is not None:
            # stream bars first, so the vendor's bars land last
            try:
                self.writer.flush()
            except Exception as exc:
                self._write_failed(exc)
        try:
            self.backfiller.backfill(self.tickers if tickers is None else tickers, start, end)
        except Exception as exc:
            gap.backfilled = False
            self.health.backfills_failed += 1
            self.health.note_error("backfill", f"backfill failed: {exc}")
            _log.warning("stream.backfill_failed", error=str(exc), reason=gap.reason)
            return
        gap.backfilled = True
        self.health.backfills_ok += 1
        _log.info(
            "stream.backfilled",
            reason=gap.reason,
            start=start.isoformat(),
            end=end.isoformat(),
        )

    # ---- shutdown -------------------------------------------------------------------

    def _shutdown(self, *, drain: bool) -> None:
        now = self.clock.now()
        self._emit(self.builder.drain() if drain else self.builder.flush(now))
        self._maybe_backfill(now, force=True)
        self._maybe_backfill_delayed(now, force=True)
        if self.writer is not None:
            try:
                self.writer.flush()
            except Exception as exc:
                self._write_failed(exc)
            self.health.bars_written = self.writer.bars_written
            self.health.bars_quarantined = self.writer.bars_quarantined
        if self.recorder is not None:
            try:
                self.recorder.close()
            except Exception as exc:
                self._recording_stopped(f"recording stopped: {exc}")
        self._fetcher.close()
        self.source.close()
        if self.health.state != "failed":
            self.health.state = "stopped"
        _log.info("stream.stopped", **self.health.snapshot()["backfills"])


def asset_class_lookup(lake: DuckDBLake) -> Callable[[str], str | None]:
    """A cached ``ticker -> asset class`` from the lake's instruments."""
    cache: dict[str, str | None] = {}

    def of(ticker: str) -> str | None:
        if ticker not in cache:
            try:
                cache[ticker] = lake.get_asset_classes([ticker]).get(ticker)
            except Exception:  # unknown counts as equity, like the ingest
                cache[ticker] = None
        return cache[ticker]

    return of


def build_quality_gate(
    settings: Settings,
    lake: DuckDBLake,
    *,
    source: str,
    quarantine: Callable[..., object] | None = None,
) -> StreamQualityGate | None:
    """The ingest's quality checks (``[ingest.quality]``) for streamed bars,
    quarantining into ``lake`` (or through ``quarantine``). ``None`` when
    ``[streaming] quality`` is off."""
    from stonks.ingest.quality import BarQualityChecker
    from stonks.streaming.quality import lake_quarantine

    if not settings.streaming.quality:
        return None
    return StreamQualityGate(
        BarQualityChecker(settings.ingest.quality),
        quarantine=quarantine or lake_quarantine(lake),
        asset_class=asset_class_lookup(lake),
        source=f"stream:{source}",
    )


def operator_alert(settings: Settings) -> AlertSink:
    """Operator alerts through ``[notify]``, built on first use."""
    built: list[Callable[[Notification], object]] = []

    def send(notification: Notification) -> None:
        if not built:
            from stonks.notify import notifier_from_settings

            built.append(notifier_from_settings(settings).notify)
        built[0](notification)

    return send


def build_runner(
    settings: Settings,
    *,
    lake: DuckDBLake | None = None,
    store: BarSink | None = None,
    state: SqliteState | None = None,
    clock: Clock = SYSTEM_CLOCK,
    source_id: str | None = None,
    record: bool | None = None,
    backfiller: Backfiller | None = None,
    quality: StreamQualityGate | None = None,
    gap_store: GapStore | None = None,
    last_stored: LastStored | None = None,
) -> StreamRunner:
    """A runner from ``[streaming]``: the source from the registry, the bar
    store of ``lake`` (or ``store``), the quality checks on its bars, the
    recorder when ``[streaming.record]`` is on, the REST backfill when
    ``backfill`` is on and its source builds (or ``backfiller``), operator
    alerts, and the market hours of ``calendar``."""
    from stonks.ingest.sources.registry import SourceConfigError, build_source
    from stonks.ingest.wiring import build_ingest_pipeline
    from stonks.scheduling.calendar import (
        NO_OPENING,
        UnknownCalendarError,
        calendar_for_ticker,
        get_calendar,
    )
    from stonks.streaming.registry import build_stream_source

    cfg = settings.streaming
    source = build_stream_source(StreamContext(settings, clock=clock, state=state), source_id)
    bar_store: BarSink | None = (
        store if store is not None else (lake.bar_store if lake is not None else None)
    )
    recorder = None
    if cfg.record.enabled if record is None else record:
        recorder = StreamRecorder(
            cfg.record.dir,
            chunk_events=cfg.record.chunk_events,
            chunk_every=timedelta(seconds=cfg.record.chunk_seconds),
            clock=clock,
            retain_days=cfg.record.retain_days,
        )
    if backfiller is None and cfg.backfill and lake is not None:
        try:
            rest = build_source(cfg.backfill_source, settings.sources)
            backfiller = PipelineBackfiller(build_ingest_pipeline(settings, rest, lake))
        except SourceConfigError as exc:
            _log.warning("stream.backfill_off", error=str(exc))
    if last_stored is None and lake is not None:
        last_stored = partial(newest_minutes, lake)
    main_hours = get_calendar(cfg.calendar)

    def ticker_hours(ticker: str) -> MarketHours:
        """A stock's own exchange. A market that never closes has no open to
        measure a gap from, so it keeps ``calendar``."""
        try:
            own = calendar_for_ticker(ticker)
        except (UnknownCalendarError, ValueError):
            return main_hours
        return main_hours if own.name in NO_OPENING else own

    if quality is None and lake is not None and bar_store is not None:
        quality = build_quality_gate(settings, lake, source=source.source_id or "stream")
    return StreamRunner(
        source,
        cfg,
        store=bar_store,
        recorder=recorder,
        backfiller=backfiller,
        hours=main_hours,
        ticker_hours=ticker_hours,
        clock=clock,
        quality=quality,
        alert=operator_alert(settings),
        gap_store=gap_store,
        last_stored=last_stored,
    )
