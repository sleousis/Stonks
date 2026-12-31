"""The supervised stream runner (roadmap 21.1).

:class:`StreamRunner` keeps one :class:`~stonks.streaming.base.StreamingSource`
flowing into the bar store:

1. Every event goes to the recorder (when one is set), the subscribers
   (the event engine of 21.2, price alerts), and the
   :class:`~stonks.streaming.bars.BarBuilder`. Closed bars go to the
   :class:`~stonks.streaming.writer.BarWriter` and the bar subscribers.
   A bar closes on the time of the events, not on the clock
   (:func:`~stonks.streaming.bars.stream_time`): ticks that waited while
   this thread wrote, refilled or decided still find their minute open.
2. A lost connection is retried with exponential backoff and jitter
   (:class:`~stonks.streaming.backoff.Backoff`, reset once a connection
   delivers). A refused login
   (:class:`~stonks.streaming.base.StreamAuthError`) is never retried.
3. A feed that stays silent for ``stale_after_seconds`` while its market is
   open counts as lost, since a half-open socket can look alive. Each feed
   of the source is judged on its own
   (:class:`~stonks.streaming.silence.FeedWatch`): one that goes quiet
   beside a live one gets a reconnect, a gap for its own tickers up to the
   moment it speaks again, and its name in the status.
4. Gaps: the time between the last event and the reconnect, and at startup
   the time since today's open. Once data flows again (and
   ``backfill_delay_seconds`` later, so the vendor has finished the minute),
   the gap is backfilled through the REST intraday ingest
   (:class:`PipelineBackfiller`). Writes are idempotent, so the backfill and
   the stream never duplicate a bar. The delay runs on event time too, so
   the minute the stream came back in is built and written before the
   vendor's bar lands on it. A failed or partial backfill is asked again
   after a growing wait (``refill_retry``), all open gaps in one call and
   only for the tickers still missing, until ``refill_retry_hours`` after
   the gap ended. Until then, and after, the status counts the gap as open.
   A ticker the vendor has no bars for leaves its gap open too, and is not
   asked again: the vendor did answer.
   The vendor's REST minutes are final only after the close, so a ticker
   whose source serves its newest minutes itself (``serves_recent``) is
   filled from there within the session instead. Each ticker with minutes
   missing in the running session is marked until they are in and stored
   (:mod:`stonks.streaming.gaps`), and the engine opens nothing on it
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

Bar writes and refills are lake work, one at a time and in order. Work that
may wait (the app's write lane, ``waits`` on the sink) runs on a thread of
its own, so a busy lane never holds up the ticks. Its result is taken in on
the stream thread, the only one that touches the health and the gaps. A lake
this process holds itself is written in place: its connection belongs to the
stream thread.

A subscriber that raises is counted and logged, never allowed to stop the
stream. A failed bar write keeps its bars and is tried again after a growing
wait (``write_retry``). On stop the
runner writes every bar whose minute has ended (the minute in progress, or
one whose ticks still waited in line, is left to the next run or backfill),
and at the end of a finite source (a replay) every bar.

Time comes from the :class:`~stonks.core.clock.Clock`. A replay drives a
``FakeClock``, so the runner behaves the same on recorded and live data.
"""

from __future__ import annotations

import random
import threading
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import Future, wait
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import TYPE_CHECKING, Protocol

from stonks.core.clock import SYSTEM_CLOCK, Clock
from stonks.core.interval import Interval
from stonks.core.stream import Heartbeat, StreamBar, StreamEvent
from stonks.logging import get_logger
from stonks.streaming.backoff import Backoff
from stonks.streaming.bars import BarBuilder, stream_time
from stonks.streaming.base import (
    BackfillError,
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
from stonks.streaming.settings import StreamingSettings
from stonks.streaming.silence import FeedWatch, MarketHours, session_hours, ticker_hours
from stonks.streaming.writer import BarSink, BarWriter

if TYPE_CHECKING:
    from stonks.config import Settings
    from stonks.ingest.pipeline import IngestPipeline, IngestRunResult
    from stonks.notify import Notification
    from stonks.raw_trades.settings import RawTradeSettings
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


class Backfiller(Protocol):
    def backfill(self, tickers: Sequence[str], start: datetime, end: datetime) -> int:
        """Fetch ``tickers``' bars over ``[start, end]`` into the store.
        Returns how many tickers came back. Raises when one did not: a
        :class:`~stonks.streaming.base.BackfillError` says which.

        It may also say which tickers it really filled up to a minute:
        ``covered(tickers, last) -> set[str]``. Without that answer a
        ticker's gap in the running session stays marked."""
        ...


class _StaleError(StreamDisconnectedError):
    """No data from ``feeds`` for too long while their market is open."""

    def __init__(self, message: str, feeds: Sequence[str]) -> None:
        super().__init__(message)
        self.feeds = list(feeds)


class _NewSymbolsError(StreamDisconnectedError):
    """The symbols changed and the source cannot change them in place."""


#: The key of a gap that covers the whole connection. Others are feed names.
_WHOLE = None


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
        asked = result.tickers_ok + result.tickers_failed
        details = (result.quality or {}).get("warning_details", [])
        empty = tuple(d["ticker"] for d in details if d["code"] == "no_data")
        if result.tickers_failed > 0:
            raise BackfillError(
                f"the REST backfill failed for {result.tickers_failed} of "
                f"{asked} tickers ({result.status})",
                failed=result.failed,
                empty=empty,
            )
        if empty:
            raise BackfillError(
                f"the REST backfill found no bars for {len(empty)} of {asked} tickers",
                empty=empty,
            )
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
        hours_of: Callable[[str], MarketHours | None] | None = None,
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
                retry=settings.write_retry,
            )
            if store is not None
            else None
        )
        self.recorder = recorder
        self.alert = alert
        self.backfiller = backfiller if settings.backfill else None
        lake_work = [x for x in (store, self.backfiller) if x is not None]
        #: Lake work goes on a thread of its own when it may wait.
        self._beside = bool(lake_work) and all(getattr(x, "waits", False) for x in lake_work)
        self._work: tuple[Future[object], Callable[[BaseException | None], None]] | None = None
        self.hours = hours
        #: A ticker's own calendar, for judging its feed (``hours`` when unset).
        self.hours_of = hours_of or (lambda _ticker: hours)
        #: The session a ticker's gap is measured in: a European stock misses
        #: its own session's minutes, whatever New York does.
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
        #: Filled bars the store and :attr:`gap_subscribers` do not have yet.
        #: Their tickers count as marked until then.
        self._filled: list[StreamBar] = []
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
        #: Gaps still open or waiting for their refill: the whole connection
        #: (:data:`_WHOLE`), each feed that went silent on its own, and the
        #: part of an ended gap that only the REST ingest can fill.
        self._gaps: dict[str | None, Gap] = {}
        self._parts = 0
        #: When a silent feed made the runner drop the others with it.
        self._cut_at: datetime | None = None
        self._watch = FeedWatch({}, after=self._stale_after, hours_of=self.hours_of)
        self._delayed_gap: Gap | None = None
        self._delayed_every = timedelta(seconds=settings.delayed_backfill_seconds)
        #: Ended gaps a refill left open, and when to ask for them again.
        self._failed: list[Gap] = []
        self._refill_at: datetime | None = None
        self._refill_wait = Backoff(settings.refill_retry)
        self._refill_for = timedelta(hours=settings.refill_retry_hours)
        self._warned_delayed = False
        #: How far the stream is (:func:`~stonks.streaming.bars.stream_time`).
        self._reached: datetime | None = None
        #: The source was asked for more and nothing waits in line.
        self._caught_up = False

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
        them while the stream is down, those of a feed while it is silent,
        then each until its gap is filled and stored. Safe from another
        thread."""
        marked = self.gaps.tickers | {bar.ticker for bar in list(self._filled)}
        if self.source.finite:
            return marked
        if self._cut_at is not None:
            return frozenset(self.tickers)
        for gap in list(self._gaps.values()):
            if gap.end is None:
                marked |= frozenset(self.tickers if gap.tickers is None else gap.tickers)
        return marked

    def run(self) -> StreamHealth:
        """Stream until :meth:`stop`, the end of a finite source, a refused
        login (raised) or too many reconnects (raised)."""
        self._stop.clear()
        self._apply_symbol_cap()
        self._watch_feeds()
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
                    # connect again at once: those seconds are a gap too
                    start = self.health.last_event_at or self.clock.now()
                    self._open_gap(_WHOLE, start, "disconnect")
                except (StreamDisconnectedError, OSError, TimeoutError) as exc:
                    if self._stop.is_set():
                        break
                    self._on_disconnect(exc)
            return self.health
        finally:
            self._shutdown(drain=finite_end)

    def _watch_feeds(self) -> None:
        self._watch = FeedWatch(
            self.source.by_feed(self.tickers), after=self._stale_after, hours_of=self.hours_of
        )
        self._watch.restart()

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
        asked = self.clock.now()
        for event in self.source.stream(self.tickers):
            self._caught_up = False
            if self._stop.is_set():
                return
            now = self.clock.now()
            self._watch.waited((now - asked).total_seconds())
            if not connected:
                connected = True
                self._on_connect(now)
            self._take_in()
            self._handle(event, now)
            self._apply_wanted(now)
            self._fill_gaps(now)
            self._store_filled()
            self._maybe_backfill(self._reached or now)
            self._maybe_backfill_delayed(now)
            self._retry_refills(now)
            self._check_stale(now)
            # a stop from here on finds the source empty or waiting
            self._caught_up = not self._stop.is_set()
            asked = self.clock.now()

    def _on_connect(self, now: datetime) -> None:
        self.health.connects += 1
        self.health.connected_at = now
        self.health.state = "streaming"
        self.backoff.reset()
        self._watch.restart()
        if self._cut_at is not None:
            if now - self._cut_at >= self._min_gap:
                self._open_gap(_WHOLE, self._cut_at, "stale")  # reconnecting took long
            else:
                self._mark_cut(self._cut_at, now)
        self._end_gap(_WHOLE, now)
        self._cut_at = None
        _log.info("stream.connected", source=self.health.source, tickers=len(self.tickers))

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
        self._forget(removed)
        self._watch_feeds()
        # A ticker added during the session misses its first minutes, also
        # when the change below needs a new connection.
        gap = self._session_gap(now, added) if added else None
        if gap is not None:
            gap.end, gap.tickers = now, tuple(added)
            self.health.add_gap(gap)
            self._part(gap, now)
        _log.info("stream.symbols_changed", added=len(added), removed=len(removed))
        if not self.source.resubscribe(self.tickers):
            raise _NewSymbolsError("the symbols changed")

    def _on_disconnect(self, exc: BaseException) -> None:
        h = self.health
        now = self.clock.now()
        h.disconnects += 1
        reason: GapReason = "stale" if isinstance(exc, _StaleError) else "disconnect"
        h.note_error(reason, str(exc) or type(exc).__name__)
        if isinstance(exc, _StaleError) and self._watch.several:
            self._cut_at = now
            for feed in exc.feeds:
                since = self._watch.heard_at(feed) or h.connected_at or now
                self._open_gap(feed, since, reason, self._watch.tickers(feed))
        else:
            self._open_gap(_WHOLE, h.last_event_at or h.connected_at or now, reason)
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
        self._reached = stream_time(event, now)
        self.health.count(event, now)
        if not isinstance(event, Heartbeat):
            self._heard(self.source.feed_of(event), now)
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
        bars = self.builder.advance(event, now)
        self.health.late_ticks = self.builder.late_ticks
        self._emit(bars)
        writer = self.writer
        if writer is not None and self._work is None and writer.due(now):
            self._start(lambda: writer.maybe_flush(now), self._flushed)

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

    def _heard(self, feed: str, now: datetime) -> None:
        self._watch.heard(feed, now)
        gap = self._gaps.get(feed)
        if gap is not None and gap.end is None:
            self._end_gap(feed, now)  # it speaks again: the gap can be refilled

    def _check_stale(self, now: datetime) -> None:
        silent = self._watch.judge(now)
        self.health.silent_feeds = self._watch.silent
        if silent:
            raise _StaleError(
                f"no data for {self.settings.stale_after_seconds:g} s ({', '.join(silent)})",
                silent,
            )

    # ---- lake work ------------------------------------------------------------------

    def _start(
        self, work: Callable[[], object], done: Callable[[BaseException | None], None]
    ) -> None:
        """Run ``work`` (a write, a refill), then ``done`` with its error on
        this thread. The caller checks that no other work runs."""
        if not self._beside:
            error: Exception | None = None
            try:
                work()
            except Exception as exc:
                error = exc
            done(error)
            return
        future: Future[object] = Future()

        def run() -> None:
            try:
                future.set_result(work())
            except BaseException as exc:
                future.set_exception(exc)

        self._work = (future, done)
        threading.Thread(target=run, name="stonks-stream-lake", daemon=True).start()

    def _take_in(self, *, finish: bool = False) -> None:
        """Take in the lake work that has ended. ``finish`` waits for it."""
        if self._work is None:
            return
        future, done = self._work
        if finish:
            wait([future])
        if future.done():
            self._work = None
            done(future.exception())

    def _flushed(self, _error: BaseException | None = None) -> None:
        """Read the writer's counts. It keeps the bars of a failed write."""
        writer, health = self.writer, self.health
        if writer is None:
            return
        if writer.failed_flushes > health.write_errors:
            health.note_error("bar_write", f"bar write failed: {writer.last_error}")
            _log.warning("stream.write_failed", error=writer.last_error, waiting=writer.pending)
        health.write_errors = writer.failed_flushes
        health.bars_written = writer.bars_written
        health.bars_quarantined = writer.bars_quarantined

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
            self._open_gap(_WHOLE, gap.start, "startup")

    def _open_gap(
        self,
        key: str | None,
        start: datetime,
        reason: GapReason,
        tickers: tuple[str, ...] | None = None,
    ) -> None:
        gap = self._gaps.get(key)
        if gap is None:
            self._gaps[key] = gap = Gap(start, None, reason, tickers=tickers)
            self.health.add_gap(gap)
        else:  # still down since an earlier gap: it just gets longer
            gap.start = min(gap.start, start)
            gap.end = None

    def _recent(self, ticker: str) -> bool:
        """Whether the source itself fills ``ticker``'s gaps in the session."""
        return self.settings.backfill and self.source.serves_recent(ticker)

    def _end_gap(self, key: str | None, now: datetime) -> None:
        """Data flows again for the gap under ``key``: mark its tickers and
        hand it to whoever can fill it."""
        gap = self._gaps.get(key)
        if gap is None or gap.end is not None:
            return
        if self.source.finite or not any(map(self._recent, self._covers(gap))):
            self._mark(self._covers(gap), gap, now)
            gap.end = now
            return  # the REST ingest fills it all (:meth:`_maybe_backfill`)
        self._part(gap, now)
        del self._gaps[key]

    def _covers(self, gap: Gap) -> tuple[str, ...]:
        return tuple(self.tickers) if gap.tickers is None else gap.tickers

    def _part(self, gap: Gap, now: datetime) -> None:
        """Mark a gap that ends ``now`` and split it by who fills it: the
        source its own tickers now, the REST ingest the others later. The
        marks come first, so :meth:`marked_tickers` never misses one."""
        tickers = self._covers(gap)
        recent = tuple(t for t in tickers if self._recent(t))
        rest = tuple(t for t in tickers if t not in recent)
        other = Gap(gap.start, now, gap.reason, tickers=rest) if recent and rest else gap
        if recent:
            self._mark(recent, gap, now)
        if rest:
            self._mark(rest, other, now)
            self._parts += 1
            self._gaps[f"rest {self._parts}"] = other
        if other is not gap:
            self.health.add_gap(other)
            gap.tickers = recent
        gap.end = now

    def _mark_cut(self, start: datetime, now: datetime) -> None:
        """The live feeds were dropped with a silent one for a moment. Too
        short for the REST ingest, but the source fills its own tickers."""
        silent = {t for g in self._gaps.values() if g.end is None for t in self._covers(g)}
        tickers = tuple(t for t in self.tickers if self._recent(t) and t not in silent)
        if tickers:
            gap = Gap(start, now, "stale", tickers=tickers)
            self.health.add_gap(gap)
            self._mark(tickers, gap, now)

    def _forget(self, removed: Sequence[str]) -> None:
        """Tickers no longer streamed: no gap waits for them."""
        gone = set(removed)
        if not gone:
            return
        self._filled = [bar for bar in self._filled if bar.ticker not in gone]
        for gap in [*self._gaps.values(), *self._failed]:
            if gap.tickers is not None:
                gap.tickers = tuple(t for t in gap.tickers if t not in gone)
                if not gap.tickers:
                    gap.backfilled = None
        self._gaps = {k: g for k, g in self._gaps.items() if g.tickers != ()}
        self._failed = [g for g in self._failed if g.tickers != ()]

    def _mark(self, tickers: Sequence[str], gap: Gap, now: datetime) -> None:
        """Mark the minutes of ``gap`` that fall in the running session."""
        if self.source.finite:
            return
        starts: Mapping[str, datetime] = {}
        if gap.reason == "startup" and self._last_stored is not None:
            # an earlier run of this session has stored a part already
            try:
                starts = self._last_stored(tickers, gap.start)
            except Exception as exc:
                _log.warning("stream.last_stored_failed", error=str(exc))
        waiting: set[str] = set()
        for ticker in tickers:
            start, end = gap.start, gap.end or now
            hours = self.ticker_hours(ticker)
            if hours is not None:
                session = hours.session(end.date())
                if session is None or start >= session.close or end <= session.open:
                    continue
                start = max(start, session.open)
                end = min(end, session.close - timedelta(minutes=1))
            recent = self._recent(ticker)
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
        for ticker in self.gaps.expire(now.date()):
            self._finish_fill(ticker, filled=False)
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
            # known as filled before the mark goes, so it never looks whole early
            before = self.gaps.get(ticker)
            if before is not None:
                self._filled += [b for b in answer if before.first <= b.timestamp <= before.last]
            self.gaps.settle(ticker, answer, now)
            left = self.gaps.get(ticker)
            if left is None or left.next_try is None:
                self._finish_fill(ticker, filled=left is None)
        self._refill_marked(rest)
        self._note_marks()

    def _store_filled(self) -> None:
        """Write the bars that filled gaps, then tell the subscribers. While
        other lake work runs they wait, and so do the marks."""
        if not self._filled or self._work is not None:
            return
        bars, writer = list(self._filled), self.writer
        if writer is not None:
            writer.add(bars)

        def done(_error: BaseException | None) -> None:
            self._flushed()  # after a failed write the writer keeps the bars
            for subscriber in self.gap_subscribers:
                self._notify(subscriber, bars)
            stored = {id(bar) for bar in bars}
            self._filled = [bar for bar in self._filled if id(bar) not in stored]

        self._start(writer.flush if writer is not None else (lambda: None), done)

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

    def _refill_marked(self, due: Sequence[TickerGap]) -> None:
        """Another try through the REST ingest for tickers still marked. One
        that a refill of a gap still waits for is left to that refill."""
        backfiller, writer = self.backfiller, self.writer
        if backfiller is None or self._work is not None:
            return
        waiting = {t for g in [*self._gaps.values(), *self._failed] for t in self._covers(g)}
        marks = [g for g in due if g.ticker not in waiting]
        if not marks:
            return
        tickers = [g.ticker for g in marks]
        start, end = min(g.first for g in marks), max(g.last for g in marks)
        lasts = {g.ticker: g.last for g in marks}
        covered: set[str] = set()

        def refill() -> None:
            if writer is not None:
                writer.flush()  # stream bars first, so the vendor's bars land last
            try:
                backfiller.backfill(tickers, start, end)
            finally:
                covered.update(self._covered(lasts))

        def done(error: BaseException | None) -> None:
            self._flushed()
            if error is not None:
                self.health.note_error("backfill", f"backfill failed: {error}")
                _log.warning("stream.backfill_failed", error=str(error), reasons=["marked"])
            missing, again = _still_missing(error, tickers)
            self._settle_rest(lasts, covered, missing - again)

        self._start(refill, done)

    def _covered(self, lasts: Mapping[str, datetime]) -> set[str]:
        """The tickers whose bars the REST ingest really holds up to their
        last missing minute (lake work)."""
        ask: Callable[[Sequence[str], datetime], set[str]] | None = getattr(
            self.backfiller, "covered", None
        )
        out: set[str] = set()
        if ask is None:
            return out
        for ticker, last in lasts.items():
            try:
                if ticker in ask([ticker], last):
                    out.add(ticker)
            except Exception as exc:
                _log.warning("stream.covered_unread", ticker=ticker, error=str(exc))
        return out

    def _settle_rest(
        self, lasts: Mapping[str, datetime], covered: set[str], empty: set[str]
    ) -> None:
        """Clear the marks of the tickers the REST ingest really filled. The
        others stay marked. One the vendor has no bars for (``empty``), one
        past ``refill_retry_hours``, and every one when nothing can say how
        far the answer reached, is not asked for again."""
        now = self.clock.now()
        told = hasattr(self.backfiller, "covered")
        for ticker, last in lasts.items():
            gap = self.gaps.get(ticker)
            if gap is None:
                continue
            if ticker in covered and gap.last <= last:
                self.gaps.clear([ticker])
            elif not told or ticker in empty or now - gap.last > self._refill_for:
                self.gaps.park(ticker)
            else:  # not final yet, or the gap grew while the ingest ran
                self.gaps.failed(ticker, now, wait=self._rest_retry * (gap.tries + 1))
        self._note_marks()

    def _maybe_backfill(self, reached: datetime, *, force: bool = False) -> None:
        for key, gap in list(self._gaps.items()):
            if gap.end is None or self._work is not None:
                continue
            if not force and reached < gap.end + self._backfill_delay:
                continue
            del self._gaps[key]
            if gap.end - gap.start < self._min_gap:
                continue
            if self.backfiller is None:
                gap.backfilled = False  # nothing here can fill it
                continue
            self._backfill([gap])
            self._take_in(finish=force)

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
        if gap is None or gap.end is None or self._work is not None:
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
        self._backfill([gap])

    def _retry_refills(self, now: datetime) -> None:
        """Ask again for every gap a refill left open. One call for them all:
        the vendor is asked by whole days."""
        if self._refill_at is None or now < self._refill_at or self._work is not None:
            return
        self._refill_at = None
        waiting, self._failed = self._failed, []
        gaps = [g for g in waiting if g.end is not None and now - g.end <= self._refill_for]
        if len(gaps) < len(waiting):
            _log.warning("stream.gaps_given_up", gaps=len(waiting) - len(gaps))
            if not gaps:
                self._refill_wait.reset()
        if gaps:
            self._backfill(gaps)

    def _backfill(self, gaps: list[Gap]) -> None:
        """Refill ``gaps`` (all ended) from their first minute to their last."""
        backfiller, writer = self.backfiller, self.writer
        assert backfiller is not None
        start = min(g.start for g in gaps)
        end = max(g.end for g in gaps if g.end is not None)
        wanted = {t for g in gaps for t in (self.tickers if g.tickers is None else g.tickers)}
        tickers = [t for t in self.tickers if t in wanted]
        if not tickers:
            return
        marks = (self.gaps.get(t) for t in tickers if not self._recent(t))
        lasts = {g.ticker: g.last for g in marks if g is not None}
        if all(g.reason == "delayed" for g in gaps):
            lasts = {}  # a routine round, not an answer to a mark
        final: set[str] = set()
        asked = False

        def refill() -> None:
            nonlocal asked
            if writer is not None:
                # Stream bars first, so the vendor's bars land last. While
                # they cannot be written the refill waits: they would land
                # on top of the vendor's bars later.
                writer.flush()
            asked = True
            try:
                backfiller.backfill(tickers, start, end)
            finally:
                final.update(self._covered(lasts))

        def done(error: BaseException | None) -> None:
            self._flushed()
            missing, again = _still_missing(error, tickers)
            self._settle_rest(lasts, final, missing - again)
            for gap in gaps:
                covered = tickers if gap.tickers is None else gap.tickers
                left = tuple(t for t in covered if t in missing)
                gap.backfilled = not left
                if left and len(left) < len(covered):
                    gap.tickers = left
                if not again.isdisjoint(left):
                    self._failed.append(gap)
            if not self._failed:
                self._refill_wait.reset()
            reasons = sorted({g.reason for g in gaps})
            if error is None:
                self.health.backfills_ok += 1
                _log.info(
                    "stream.backfilled",
                    reasons=reasons,
                    start=start.isoformat(),
                    end=end.isoformat(),
                )
                return
            if asked:
                self.health.backfills_failed += 1
                self.health.note_error("backfill", f"backfill failed: {error}")
            if self._failed and self._refill_at is None:
                delay = timedelta(seconds=self._refill_wait.next_delay())
                self._refill_at = self.clock.now() + delay
            _log.warning(
                "stream.backfill_failed",
                error=str(error),
                reasons=reasons,
                tickers=len(missing),
                again_at=self._refill_at.isoformat() if self._refill_at else None,
            )

        self._start(refill, done)

    # ---- shutdown -------------------------------------------------------------------

    def _shutdown(self, *, drain: bool) -> None:
        self._take_in(finish=True)
        now = self.clock.now()
        reached = now if self._caught_up or self._reached is None else self._reached
        self._emit(self.builder.drain() if drain else self.builder.flush(reached))
        for key in [k for k in self._gaps if k != _WHOLE]:
            self._end_gap(key, now)  # a feed that stayed silent to the end
        self._store_filled()
        self._take_in(finish=True)
        self._maybe_backfill(now, force=True)
        self._maybe_backfill_delayed(now, force=True)
        self._take_in(finish=True)
        if self.writer is not None:
            self._start(self.writer.flush, self._flushed)
            self._take_in(finish=True)
        if self.recorder is not None:
            try:
                self.recorder.close()
            except Exception as exc:
                self._recording_stopped(f"recording stopped: {exc}")
        for subscriber in self.subscribers:  # one that holds data writes it now
            close = getattr(subscriber, "close", None)
            if callable(close):
                try:
                    close()
                except Exception as exc:
                    _log.warning("stream.subscriber_close_failed", error=str(exc))
        self._fetcher.close()
        self.source.close()
        if self.health.state != "failed":
            self.health.state = "stopped"
        _log.info("stream.stopped", **self.health.snapshot()["backfills"])


def _still_missing(error: BaseException | None, asked: Sequence[str]) -> tuple[set[str], set[str]]:
    """The tickers of a refill that still miss their bars, and those of them
    to ask for again. An error that names no ticker leaves them all to ask."""
    if error is None:
        return set(), set()
    if isinstance(error, BackfillError):
        again = set(asked) & set(error.failed)
        missing = again | (set(asked) & set(error.empty))
        if missing:
            return missing, again
    return set(asked), set(asked)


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
    raw_trades: Callable[[], RawTradeSettings] | None = None,
) -> StreamRunner:
    """A runner from ``[streaming]``: the source from the registry, the bar
    store of ``lake`` (or ``store``), the quality checks on its bars, the
    recorder when ``[streaming.record]`` is on, the REST backfill when
    ``backfill`` is on and its source builds (or ``backfiller``), operator
    alerts, and the market hours of each ticker's exchange (``calendar`` for
    the startup gap and a ticker without one). Raw trades and quotes of the
    chosen tickers go to the tick store (``[raw_trades]``, read through
    ``raw_trades`` every few seconds, else fixed at the start)."""
    from stonks.ingest.sources.registry import SourceConfigError, build_source
    from stonks.ingest.wiring import build_ingest_pipeline
    from stonks.raw_trades.keeper import RawTradeKeeper
    from stonks.scheduling.calendar import get_calendar
    from stonks.streaming.registry import build_stream_source

    cfg = settings.streaming
    alert = operator_alert(settings)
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

    if quality is None and lake is not None and bar_store is not None:
        quality = build_quality_gate(settings, lake, source=source.source_id or "stream")
    return StreamRunner(
        source,
        cfg,
        store=bar_store,
        recorder=recorder,
        backfiller=backfiller,
        hours=main_hours,
        hours_of=ticker_hours(main_hours),
        ticker_hours=session_hours(main_hours),
        clock=clock,
        quality=quality,
        alert=alert,
        gap_store=gap_store,
        last_stored=last_stored,
        subscribers=[
            RawTradeKeeper(raw_trades or (lambda: settings.raw_trades), clock=clock, alert=alert)
        ],
    )
