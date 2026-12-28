"""The stream inside ``stonks serve`` (REQ-ADV-STREAM-13).

With ``[streaming] enabled`` and ``run_in_app`` on, the app runs the
:class:`~stonks.streaming.runner.StreamRunner` on a background thread at
start and stops it at shutdown (its finished bars are written first). The
app keeps the lake, so the stream never opens it as a second writer:
bars, quarantined bars and gap backfills all go through the ``lake_write``
lane (:mod:`stonks.streaming.lane`).

Never raises into the app: a stream that cannot start or fails is logged,
and its health says why. ``GET /api/stream/status`` shows it as
``app_stream``.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from stonks.app.context import AppContext
from stonks.core.clock import SYSTEM_CLOCK, Clock
from stonks.logging import get_logger
from stonks.streaming.health import StreamHealth

if TYPE_CHECKING:
    from stonks.streaming.runner import StreamRunner

_log = get_logger("stonks.app.stream_host")

LAKE_WRITE_LANE = "lake_write"
#: Longest wait at app stop for the stream to write its finished bars.
STOP_TIMEOUT_SECONDS = 30.0
#: Longest wait for the lane before one stream write gives up (its bars
#: stay buffered for the next flush).
LANE_WAIT_SECONDS = 30.0


def build_lane_runner(
    ctx: AppContext,
    lane: Callable[[Callable[[], Any]], Any],
    *,
    clock: Clock = SYSTEM_CLOCK,
    source_id: str | None = None,
) -> StreamRunner:
    """A :class:`~stonks.streaming.runner.StreamRunner` from ``[streaming]``
    whose every lake write (bars, quarantine, gap backfill) goes through
    ``lane``. The stream host and the engine host both use it."""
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
            source=f"stream:{source_id or cfg.source}",
        )
    return build_runner(
        settings,
        store=LaneBarSink(lane, ctx.lake),
        backfiller=backfiller,
        quality=quality,
        clock=clock,
        source_id=source_id,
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
    ) -> None:
        self._ctx = ctx
        self._clock = clock
        self._jobs = jobs
        self._build = build or self._build_runner
        self._runner: StreamRunner | None = None
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self.error: str | None = None

    # ---- wiring ---------------------------------------------------------------------

    def _lane(self, fn: Callable[[], Any]) -> Any:
        return self._jobs.run_in_lane(LAKE_WRITE_LANE, fn, timeout=LANE_WAIT_SECONDS)

    def _build_runner(self) -> StreamRunner:
        return build_lane_runner(self._ctx, self._lane, clock=self._clock)

    # ---- lifecycle ------------------------------------------------------------------

    def start_hosted(self) -> None:
        """At app start, when ``[streaming] enabled`` and ``run_in_app``.
        Never raises."""
        cfg = self._ctx.settings.streaming
        if not (cfg.enabled and cfg.run_in_app):
            return
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            try:
                runner = self._build()
            except Exception as exc:
                self.error = f"the stream could not start: {exc}"
                _log.error("stream_host.start_failed", error=str(exc))
                return
            self._runner = runner
            self.error = None
            self._thread = threading.Thread(
                target=self._run, args=(runner,), name="stonks-stream", daemon=True
            )
            self._thread.start()
        _log.info("stream_host.started", source=runner.health.source)

    def _run(self, runner: StreamRunner) -> None:
        try:
            runner.run()
        except Exception as exc:  # a refused login or too many reconnects
            self.error = str(exc)
            _log.error("stream_host.stopped_on_error", error=str(exc))

    def stop_hosted(self, timeout: float = STOP_TIMEOUT_SECONDS) -> None:
        """At app stop: end the stream after its finished bars are written."""
        with self._lock:
            runner, thread = self._runner, self._thread
        if runner is None or thread is None:
            return
        runner.stop()
        thread.join(timeout)
        if thread.is_alive():
            _log.warning("stream_host.stop_timeout", seconds=timeout)

    def running(self) -> bool:
        thread = self._thread
        return thread is not None and thread.is_alive()

    def health(self) -> StreamHealth | None:
        """The hosted stream's health, ``None`` when it never started."""
        runner = self._runner
        return runner.health if runner is not None else None
