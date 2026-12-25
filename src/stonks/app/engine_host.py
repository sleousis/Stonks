"""The intraday engine inside ``stonks serve`` (REQ-ADV-STREAM-13).

DuckDB takes one writing process per lake file. A separate ``python -m
stonks.engine run`` opens the lake itself, so beside a running app it works
only on the Parquet bar store. With ``[engine] run_in_app`` the app runs the
engine instead, on a thread of its own:

- it reads the lake through a connection of the app's own process (the
  decision step opens a fresh point-in-time view on every bar close);
- every lake write goes through the app's ``lake_write`` lane: the stream's
  bars, quarantine and gap backfill (:func:`~stonks.app.stream_host.build_lane_runner`)
  and the decision bars the engine writes before it decides. Each write
  waits at most :data:`ENGINE_LANE_WAIT_SECONDS`, so a long job on the lane
  never stalls a bar close: the stream's writer keeps its bars for the next
  flush, and a close whose decision write was missed is not decided on (only
  a flatten goes out), so no strategy trades on a lake that misses it;
- it takes the same engine lock and reads the same control files as the
  process, so the console's start and stop, the scheduler's
  ``engine_start`` and ``engine_stop``, the status and the history work
  unchanged.

While the app serves with ``run_in_app`` on, :meth:`EngineHostService.start_hosted`
registers this service as the launcher (``engine.control.set_hosted_launcher``).
The app's stop ends a running session (its finished bars are written first)
and removes it. Never raises into the app: a start that fails is logged and
kept in :attr:`EngineHostService.error`.
"""

from __future__ import annotations

import os
import threading
from collections.abc import Callable, Mapping
from datetime import date
from typing import TYPE_CHECKING, Any

from stonks.app.context import AppContext
from stonks.app.errors import ConflictError
from stonks.app.stream_host import LAKE_WRITE_LANE, build_lane_runner
from stonks.core.clock import SYSTEM_CLOCK, Clock
from stonks.engine.control import (
    EngineAlreadyRunningError,
    EngineControl,
    EngineLauncher,
    LaunchResult,
    hosted_launcher,
    set_hosted_launcher,
)
from stonks.logging import get_logger

if TYPE_CHECKING:
    from stonks.core.protocols import Strategy
    from stonks.engine.process import EngineProcess

_log = get_logger("stonks.app.engine_host")

#: Longest wait for the lane before one engine write gives up. Short, so a
#: bar close is never held behind a long ingest or backup on the lane.
ENGINE_LANE_WAIT_SECONDS = 2.0
#: The actor of a stop the app's own shutdown asks for.
APP_STOP_ACTOR = "service:system"


class EngineHostService(EngineLauncher):
    def __init__(
        self,
        ctx: AppContext,
        jobs: Any,
        *,
        clock: Clock = SYSTEM_CLOCK,
        strategies: Callable[[], Mapping[str, Strategy]] | None = None,
    ) -> None:
        self._ctx = ctx
        self._jobs = jobs
        self._clock = clock
        #: Tests hand the strategies in; the app resolves them from the registry.
        self._strategies = strategies
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._process: EngineProcess | None = None
        #: Set by the app's stop, so a session still being built never starts.
        self._stopping = threading.Event()
        self.error: str | None = None
        #: The last finished session's counters (``EngineStats.snapshot``).
        self.last_stats: dict[str, Any] | None = None

    # ---- wiring ---------------------------------------------------------------------

    def _lane(self, fn: Callable[[], Any]) -> Any:
        return self._jobs.run_in_lane(LAKE_WRITE_LANE, fn, timeout=ENGINE_LANE_WAIT_SECONDS)

    # ---- the app's lifecycle --------------------------------------------------------

    def start_hosted(self) -> None:
        """At app start: be the engine launcher while ``[engine]
        run_in_app`` is on. The scheduler's ``engine_start`` and the console
        start the session."""
        if self._ctx.settings.engine.run_in_app:
            set_hosted_launcher(self)
            _log.info("engine_host.hosted")

    def stop_hosted(self, timeout: float | None = None) -> None:
        """At app stop: end a running session (finished bars are written
        first) and stop being the launcher."""
        if hosted_launcher() is self:
            set_hosted_launcher(None)
        with self._lock:
            self._stopping.set()
            process, thread = self._process, self._thread
        if thread is None:
            return
        if process is not None:
            process.stop("the app is stopping", actor=APP_STOP_ACTOR)
        wait = self._ctx.settings.engine.stop_timeout_seconds if timeout is None else timeout
        thread.join(wait)
        if thread.is_alive():
            _log.warning("engine_host.stop_timeout", seconds=wait)

    def running(self) -> bool:
        thread = self._thread
        return thread is not None and thread.is_alive()

    def wait(self, timeout: float) -> bool:
        """Wait for the session's thread to end. ``True`` when it has."""
        thread = self._thread
        if thread is None:
            return True
        thread.join(timeout)
        return not thread.is_alive()

    # ---- EngineLauncher -------------------------------------------------------------

    def launch(self, control: EngineControl, session: date) -> LaunchResult:
        """Start ``session`` on a thread of the app. Takes the engine lock
        here, so a second start is refused at once."""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                raise ConflictError("the engine already runs in the app")
            try:
                lock = control.acquire()
            except EngineAlreadyRunningError:
                raise ConflictError("the engine already runs") from None
            self.error = None
            self._process = None
            self._stopping.clear()
            self._thread = threading.Thread(
                target=self._run,
                args=(control, lock, session),
                name="stonks-engine",
                daemon=True,
            )
            self._thread.start()
        _log.info("engine_host.started", session=session.isoformat())
        return LaunchResult(pid=os.getpid(), command=("stonks serve", "engine"))

    def _run(self, control: EngineControl, lock: Any, session: date) -> None:
        from stonks.engine.process import build_engine
        from stonks.streaming.lane import LaneBarSink

        settings = self._ctx.settings
        cfg = settings.engine
        try:
            with self._ctx.lake() as lake, self._ctx.state() as state:
                runner = build_lane_runner(
                    self._ctx, self._lane, clock=self._clock, source_id=cfg.source
                )
                runner.tickers = list(cfg.universe or settings.streaming.tickers)
                process = build_engine(
                    settings,
                    lake=lake,
                    state=state,
                    session=session,
                    runner=runner,
                    clock=self._clock,
                    control=control,
                    strategies=self._strategies() if self._strategies is not None else None,
                    bar_sink=LaneBarSink(self._lane, self._ctx.lake),
                )
                with self._lock:
                    if self._stopping.is_set():
                        _log.info("engine_host.start_skipped", reason="the app is stopping")
                        return
                    self._process = process
                process.start()
                stats = process.run()
                self.last_stats = {"run_id": process.run_id, **stats.snapshot()}
                _log.info("engine_host.stopped", **self.last_stats)
        except Exception as exc:  # a refused book, a pending order, the crash limit
            self.error = f"the engine stopped: {exc}"
            _log.error("engine_host.failed", error=str(exc))
        finally:
            lock.release()
