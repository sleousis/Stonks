"""The real-time prices inside ``stonks serve`` (REQ-ADV-STREAM-13,
REQ-LEAD-LIVE-1, REQ-LEAD-LIVE-2).

While ``[streaming] enabled`` and ``run_in_app`` are on (the default), a
small supervisor thread keeps the
:class:`~stonks.streaming.runner.StreamRunner` in line with what the
install wants. Every :data:`POLL_SECONDS` it

- reads the admin's switch, so turning real-time prices on or off needs no
  restart,
- picks the symbols (:mod:`stonks.streaming.symbols`) and changes them on
  the open connection,
- starts a stream that is not running, unless its key is missing or does
  not include the live stream: then the app runs as usual on end-of-day
  prices, says so once, and looks again after :data:`REFUSED_RETRY`,
- checks the price alerts of the people who may see them on the newest prices
  (:mod:`stonks.price_alerts.live`).

The app keeps the lake, so the stream never opens it as a second writer:
bars, quarantined bars and gap backfills all go through the ``lake_write``
lane (:mod:`stonks.streaming.lane`). Its finished bars are written before
the app stops.

Never raises into the app: a stream that cannot start or fails is logged,
and its health says why. ``GET /api/stream/status`` shows it as
``app_stream``.
"""

from __future__ import annotations

import os
import threading
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal

from stonks.app.context import AppContext
from stonks.core.clock import SYSTEM_CLOCK, Clock
from stonks.logging import get_logger
from stonks.price_alerts.live import LivePriceAlerts
from stonks.streaming.feed import LiveFeed
from stonks.streaming.gaps import StateGapStore, newest_minutes
from stonks.streaming.health import StreamHealth

if TYPE_CHECKING:
    from stonks.notify.events import Event
    from stonks.store.state import SqliteState
    from stonks.streaming.runner import StreamRunner
    from stonks.streaming.settings import StreamingSettings

_log = get_logger("stonks.app.stream_host")

LAKE_WRITE_LANE = "lake_write"
#: Longest wait at app stop for the stream to write its finished bars.
STOP_TIMEOUT_SECONDS = 30.0
#: Longest wait for the lane before one stream write gives up (its bars
#: stay buffered for the next flush).
LANE_WAIT_SECONDS = 30.0
#: Between two looks of the supervisor. A new order, alert or watchlist
#: entry streams within a minute.
POLL_SECONDS = 15.0
#: A key without the live stream is tried again after this long (a plan may
#: have changed), a stream that failed for another reason sooner.
REFUSED_RETRY = timedelta(hours=24)
FAILED_RETRY = timedelta(minutes=5)
#: A page opened on a new ticker asks for a look at once. Looks are at least
#: this far apart, so clicking through pages sends no flood of changes.
WAKE_SPACING_SECONDS = 1.0
#: An older price is no news for a price alert.
ALERT_MAX_AGE = timedelta(minutes=2)

#: Tests of the API turn this off, so no test app looks for a stream.
SERVE_STREAM_ENABLED = True

#: What the real-time prices do now. ``no_key`` and ``not_included`` mean the app
#: runs on end-of-day prices.
LivePricesState = Literal["off", "live", "no_symbols", "no_key", "not_included", "failed"]

#: The one sentence the key holder reads.
END_OF_DAY: dict[str, str] = {
    "no_key": (
        "This install has no key for real-time prices, so every page shows the last close."
        " Nothing else changes."
    ),
    "not_included": (
        "The data plan of this install has no real-time prices, so every page shows the last"
        " close. Nothing else changes."
    ),
}


def build_lane_runner(
    ctx: AppContext,
    lane: Callable[[Callable[[], Any]], Any],
    *,
    clock: Clock = SYSTEM_CLOCK,
) -> StreamRunner:
    """A :class:`~stonks.streaming.runner.StreamRunner` from ``[streaming]``
    whose every lake write (bars, quarantine, gap backfill) goes through
    ``lane``. Gaps are kept in the state DB, so a restart still knows them."""
    from stonks.ingest.quality import BarQualityChecker
    from stonks.ingest.sources.registry import SourceConfigError, build_source
    from stonks.ingest.wiring import build_ingest_pipeline
    from stonks.streaming.lane import LaneBackfiller, LaneBarSink, lane_quarantine
    from stonks.streaming.quality import StreamQualityGate
    from stonks.streaming.runner import PipelineBackfiller, build_runner

    settings = ctx.settings
    cfg = settings.streaming
    backfiller = None
    if cfg.backfill:
        try:
            rest = build_source(cfg.backfill_source, settings.sources)
        except SourceConfigError as exc:
            _log.warning("stream_host.backfill_off", error=str(exc))
        else:
            backfiller = LaneBackfiller(
                lane,
                ctx.lake,
                lambda lake: PipelineBackfiller(build_ingest_pipeline(settings, rest, lake)),
            )
    quality = None
    if cfg.quality:

        def asset_class(ticker: str) -> str | None:
            try:
                with ctx.lake() as lake:
                    return lake.get_asset_classes([ticker]).get(ticker)
            except Exception:  # unknown counts as equity, like the ingest
                return None

        quality = StreamQualityGate(
            BarQualityChecker(settings.ingest.quality),
            quarantine=lane_quarantine(lane, ctx.lake),
            asset_class=asset_class,
            source=f"stream:{cfg.source}",
        )

    def last_stored(tickers: Sequence[str], since: datetime) -> dict[str, datetime]:
        with ctx.lake() as lake:
            return newest_minutes(lake, tickers, since)

    return build_runner(
        settings,
        store=LaneBarSink(lane, ctx.lake),
        backfiller=backfiller,
        quality=quality,
        clock=clock,
        gap_store=StateGapStore(ctx.state),
        last_stored=last_stored,
        # an admin's change in the console reaches the running stream
        raw_trades=lambda: ctx.settings.raw_trades,
    )


class StreamHostService:
    def __init__(
        self,
        ctx: AppContext,
        jobs: Any,
        *,
        build: Callable[[], StreamRunner] | None = None,
        clock: Clock = SYSTEM_CLOCK,
        poll_seconds: float = POLL_SECONDS,
    ) -> None:
        self._ctx = ctx
        self._clock = clock
        self._jobs = jobs
        self._build = build or self._build_runner
        self._runner: StreamRunner | None = None
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self.error: str | None = None
        #: The one stream, for everything in the app that listens to it.
        self.feed = LiveFeed()
        self.state: LivePricesState = "off"
        self._poll_seconds = poll_seconds
        self._supervisor: threading.Thread | None = None
        self._closing = threading.Event()
        self._wake = threading.Event()
        #: What each person has open now (``LivePricesService.looking``).
        self.looking: Callable[[], Mapping[str, Sequence[str]]] = dict
        self._asked: list[str] = []
        #: A replay that ended does not start again.
        self._finished = False
        self._retry_at: datetime | None = None
        self._tried = ""
        self._alerts = LivePriceAlerts(ctx.state, ctx.lake, self._publisher)

    # ---- wiring ---------------------------------------------------------------------

    def _lane(self, fn: Callable[[], Any]) -> Any:
        return self._jobs.run_in_lane(LAKE_WRITE_LANE, fn, timeout=LANE_WAIT_SECONDS)

    def _build_runner(self) -> StreamRunner:
        return build_lane_runner(self._ctx, self._lane, clock=self._clock)

    # ---- lifecycle ------------------------------------------------------------------

    def start_hosted(self) -> None:
        """At app start. The first look runs on the supervisor's thread, so
        nothing here holds up the start (P49). It runs also while the switch
        is off, so an admin can turn real-time prices on without a restart."""
        with self._lock:
            if self._supervisor is not None and self._supervisor.is_alive():
                return
            self._closing.clear()
        if not self._ctx.settings.streaming.run_in_app:
            return
        with self._lock:
            self._supervisor = threading.Thread(
                target=self._supervise, name="stonks-live-prices", daemon=True
            )
            self._supervisor.start()

    def _supervise(self) -> None:
        self.check()
        while not self._closing.is_set():
            self._wake.wait(self._poll_seconds)
            self._wake.clear()
            if self._closing.is_set():
                return
            self.check()
            self._closing.wait(WAKE_SPACING_SECONDS)

    def look_again(self) -> None:
        """What people want to see changed: pick the symbols again now."""
        self._wake.set()

    def check(self) -> None:
        """One look: switch, symbols, stream, alerts. Never raises."""
        try:
            self._follow(self._ctx.settings.streaming)
            self._check_alerts()
        except Exception as exc:
            _log.warning("stream_host.check_failed", error=str(exc), exc_info=True)

    def _follow(self, cfg: StreamingSettings) -> None:
        if not (cfg.enabled and cfg.run_in_app):
            if self._runner is not None and self.running():
                _log.info("stream_host.switched_off")
                self._stop_runner(STOP_TIMEOUT_SECONDS)
            self.feed.detach()
            self.feed.board.clear()
            self.state = "off"
            self._retry_at = None
            return
        if self.running():
            tickers = self._symbols()
            runner = self._runner
            assert runner is not None
            if tickers and tickers != self._asked:
                self._asked = tickers
                runner.set_tickers(tickers)
            elif not tickers:
                self._stop_runner(STOP_TIMEOUT_SECONDS)
                self.state = "no_symbols"
            return
        if self._finished or self._closing.is_set():
            return
        now = self._clock.now()
        key = self._source_key(cfg)
        if self._retry_at is not None and now < self._retry_at and key == self._tried:
            return
        self._tried = key
        self._retry_at = None
        self._start()

    def _start(self) -> None:
        from stonks.streaming.base import StreamConfigError

        try:
            runner = self._build()
            tickers = self._symbols(runner)
        except StreamConfigError as exc:
            self._end_of_day("no_key", str(exc))
            return
        except Exception as exc:
            self.error = f"the stream could not start: {exc}"
            self.state = "failed"
            self._retry_at = self._clock.now() + FAILED_RETRY
            _log.error("stream_host.start_failed", error=str(exc))
            return
        if not tickers:
            self.state = "no_symbols"
            return
        runner.tickers = list(tickers)
        self._asked = tickers
        self.feed.attach(runner)
        with self._lock:
            if self._closing.is_set():
                return
            self._runner = runner
            self.error = None
            self.state = "live"
            self._thread = threading.Thread(
                target=self._run, args=(runner,), name="stonks-stream", daemon=True
            )
            self._thread.start()
        _log.info("stream_host.started", source=runner.health.source, tickers=len(tickers))

    def _run(self, runner: StreamRunner) -> None:
        from stonks.streaming.base import StreamAuthError

        try:
            runner.run()
            self._finished = runner.source.finite
        except StreamAuthError as exc:
            self._end_of_day("not_included", str(exc))
        except Exception as exc:  # too many reconnects, a broken source
            self.error = str(exc)
            self.state = "failed"
            self._retry_at = self._clock.now() + FAILED_RETRY
            _log.error("stream_host.stopped_on_error", error=str(exc))

    def _stop_runner(self, timeout: float) -> None:
        with self._lock:
            runner, thread = self._runner, self._thread
        if runner is None or thread is None:
            return
        runner.stop()
        thread.join(timeout)
        if thread.is_alive():
            _log.warning("stream_host.stop_timeout", seconds=timeout)

    def stop_hosted(self, timeout: float = STOP_TIMEOUT_SECONDS) -> None:
        """At app stop: end the stream after its finished bars are written."""
        self._closing.set()
        self._wake.set()
        self._stop_runner(timeout)
        supervisor = self._supervisor
        if supervisor is not None and supervisor is not threading.current_thread():
            supervisor.join(timeout)

    def following(self) -> list[str]:
        """The tickers the stream was last asked for, none while it is off."""
        return list(self._asked) if self.running() else []

    def running(self) -> bool:
        thread = self._thread
        return thread is not None and thread.is_alive()

    def health(self) -> StreamHealth | None:
        """The hosted stream's health, ``None`` when it never started."""
        runner = self._runner
        return runner.health if runner is not None else None

    # ---- what to stream ---------------------------------------------------------------

    def _symbols(self, runner: StreamRunner | None = None) -> list[str]:
        from stonks.streaming.symbols import pick_symbols

        runner = runner or self._runner
        from stonks.engine.process import engine_universe

        settings = self._ctx.settings
        engine = settings.engine
        intraday = engine_universe(settings) if engine.enabled and engine.books else []
        with self._ctx.state() as state:
            return pick_symbols(
                state,
                now=self._clock.now(),
                limit=settings.streaming.max_symbols,
                supports=runner.source.supports if runner is not None else lambda _t: True,
                slots=runner.source.slots if runner is not None else lambda _t: 1,
                looking=self.looking(),
                source=settings.streaming.source,
                intraday=intraday,
                extra=settings.streaming.tickers,
            )

    def _source_key(self, cfg: StreamingSettings) -> str:
        """Changes when another try makes sense: another source or key."""
        from stonks.config import secret_value
        from stonks.ingest.key_refusals import key_fingerprint

        key = secret_value(self._ctx.settings.sources.eodhd.api_key) or os.environ.get(
            "EODHD_API_KEY", ""
        )
        return f"{cfg.source}|{key_fingerprint(key)}"

    # ---- end of day only ----------------------------------------------------------------

    def _end_of_day(self, reason: Literal["no_key", "not_included"], detail: str) -> None:
        """No real-time prices with this key: the app goes on with end-of-day
        prices and tells the key holder once."""
        self.state = reason
        self.error = None
        self._retry_at = self._clock.now() + REFUSED_RETRY
        _log.info("stream_host.end_of_day_prices", reason=reason, detail=detail)
        try:
            self._tell_once(reason)
        except Exception as exc:  # the notice is a side channel
            _log.warning("stream_host.notice_failed", error=str(exc))

    def _tell_once(self, reason: str) -> None:
        from stonks.notify.events import Audience, Event
        from stonks.streaming.access import key_holder

        key = f"live-prices:{reason}"
        with self._ctx.state() as state:
            person = key_holder(state)
            if person is None:
                return
            told = state.sql(
                "SELECT 1 FROM notification_outbox WHERE user_id = ? AND dedupe_key = ? LIMIT 1",
                [person, key],
            )
            if told:
                return
            self._publisher(state)(
                Event(
                    category="system",
                    title="Prices are end of day",
                    body=END_OF_DAY[reason],
                    audience=Audience.users(person),
                    dedupe_key=key,
                    deep_link="/settings?tab=system",
                    # a fact about the install, not something to act on
                    skip_channels=("webpush", "email", "telegram", "webhook"),
                )
            )

    # ---- alerts ---------------------------------------------------------------------------

    def _check_alerts(self) -> None:
        """The price alerts on the prices that moved, for tickers whose market
        is open: the key holder's, and everyone's once the vendor agreed."""
        changed = self.feed.board.take_changed()
        if not changed:
            return
        from stonks.scheduling.calendar import calendar_for_ticker
        from stonks.streaming.access import people_with_live

        now = self._clock.now()
        fresh = [
            p
            for p in changed
            if now - p.at <= ALERT_MAX_AGE and calendar_for_ticker(p.ticker).is_open_at(now)
        ]
        if not fresh:
            return
        with self._ctx.state() as state:
            people = set(people_with_live(state, self._ctx.settings.streaming.source))
        if people:
            self._alerts.run(fresh, people, now)

    @staticmethod
    def _publisher(state: SqliteState) -> Callable[[Event], Any]:
        from stonks.notify.router import configured_router

        return configured_router(state).publish
