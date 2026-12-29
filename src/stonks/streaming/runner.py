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
from collections.abc import Callable, Sequence
from concurrent.futures import Future, wait
from datetime import datetime, timedelta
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
from stonks.streaming.health import Gap, GapReason, StreamHealth
from stonks.streaming.quality import StreamQualityGate
from stonks.streaming.recorder import StreamRecorder
from stonks.streaming.settings import StreamingSettings
from stonks.streaming.silence import FeedWatch, MarketHours, ticker_hours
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
#: Sends an operator alert (``Notifier.notify``).
AlertSink = Callable[["Notification"], object]


def cap_symbols(tickers: Sequence[str], limit: int) -> tuple[list[str], list[str]]:
    """``tickers`` without repeats, split into the first ``limit`` and the rest."""
    unique = list(dict.fromkeys(tickers))
    return unique[:limit], unique[limit:]


class Backfiller(Protocol):
    def backfill(self, tickers: Sequence[str], start: datetime, end: datetime) -> int:
        """Fetch ``tickers``' bars over ``[start, end]`` into the store.
        Returns how many tickers came back. Raises when one did not: a
        :class:`~stonks.streaming.base.BackfillError` says which."""
        ...


class _StaleError(StreamDisconnectedError):
    """No data from ``feeds`` for too long while their market is open."""

    def __init__(self, message: str, feeds: Sequence[str]) -> None:
        super().__init__(message)
        self.feeds = list(feeds)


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
        clock: Clock = SYSTEM_CLOCK,
        sleep: Callable[[float], object] | None = None,
        rng: random.Random | None = None,
        subscribers: Sequence[EventSubscriber] = (),
        bar_subscribers: Sequence[BarSubscriber] = (),
        max_reconnects: int | None = None,
        quality: StreamQualityGate | None = None,
        alert: AlertSink | None = None,
    ) -> None:
        self.source = source
        self.settings = settings
        self.tickers = list(settings.tickers if tickers is None else tickers)
        self.builder = BarBuilder(
            mode=settings.bar_mode,
            grace=timedelta(seconds=settings.bar_grace_seconds),
            accept_delayed=settings.accept_delayed_quotes,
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
        self.clock = clock
        self.backoff = Backoff(settings.backoff, rng=rng)
        self.subscribers = list(subscribers)
        self.bar_subscribers = list(bar_subscribers)
        self.max_reconnects = max_reconnects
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
        #: (:data:`_WHOLE`) and each feed that went silent on its own.
        self._gaps: dict[str | None, Gap] = {}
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

    def run(self) -> StreamHealth:
        """Stream until :meth:`stop`, the end of a finite source, a refused
        login (raised) or too many reconnects (raised)."""
        self._stop.clear()
        self._apply_symbol_cap()
        self._watch = FeedWatch(
            self.source.by_feed(self.tickers), after=self._stale_after, hours_of=self.hours_of
        )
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
                except (StreamDisconnectedError, OSError, TimeoutError) as exc:
                    if self._stop.is_set():
                        break
                    self._on_disconnect(exc)
            return self.health
        finally:
            self._shutdown(drain=finite_end)

    def _apply_symbol_cap(self) -> None:
        limit = self.settings.max_symbols
        kept, refused = cap_symbols(self.tickers, limit)
        self.tickers = kept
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
        if self._cut_at is not None and now - self._cut_at >= self._min_gap:
            self._open_gap(_WHOLE, self._cut_at, "stale")  # reconnecting took long
        self._cut_at = None
        whole = self._gaps.get(_WHOLE)
        if whole is not None and whole.end is None:
            whole.end = now
        _log.info("stream.connected", source=self.health.source, tickers=len(self.tickers))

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
            gap.end = now  # it speaks again: the gap can be refilled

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

    def _startup_gap(self, now: datetime) -> None:
        if self.backfiller is None or self.hours is None:
            return
        session = self.hours.session(now.date())
        if session is not None and session.open < now < session.close:
            self._open_gap(_WHOLE, session.open, "startup")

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
        asked = False

        def refill() -> None:
            nonlocal asked
            if writer is not None:
                # Stream bars first, so the vendor's bars land last. While
                # they cannot be written the refill waits: they would land
                # on top of the vendor's bars later.
                writer.flush()
            asked = True
            backfiller.backfill(tickers, start, end)

        def done(error: BaseException | None) -> None:
            self._flushed()
            missing, again = _still_missing(error, tickers)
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
        for key, gap in self._gaps.items():
            if key != _WHOLE and gap.end is None:
                gap.end = now  # a feed that stayed silent to the end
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
) -> StreamRunner:
    """A runner from ``[streaming]``: the source from the registry, the bar
    store of ``lake`` (or ``store``), the quality checks on its bars, the
    recorder when ``[streaming.record]`` is on, the REST backfill when
    ``backfill`` is on and its source builds (or ``backfiller``), operator
    alerts, and the market hours of each ticker's exchange (``calendar`` for
    the startup gap and a ticker without one)."""
    from stonks.ingest.sources.registry import SourceConfigError, build_source
    from stonks.ingest.wiring import build_ingest_pipeline
    from stonks.scheduling.calendar import get_calendar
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
    if quality is None and lake is not None and bar_store is not None:
        quality = build_quality_gate(settings, lake, source=source.source_id or "stream")
    hours = get_calendar(cfg.calendar)
    return StreamRunner(
        source,
        cfg,
        store=bar_store,
        recorder=recorder,
        backfiller=backfiller,
        hours=hours,
        hours_of=ticker_hours(hours),
        clock=clock,
        quality=quality,
        alert=operator_alert(settings),
    )
