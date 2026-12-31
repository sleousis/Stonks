"""The intraday engine inside ``stonks serve`` (REQ-LEAD-INTRA-2,
REQ-ADV-STREAM-13).

The ``engine_start`` job and an admin's start both ask
:func:`stonks.scheduling.jobs.engine_launcher` for a launcher. While the app
serves with ``[engine] run_in_app`` on (the default), that is this host: it
runs one
:class:`~stonks.engine.process.EngineProcess` on a thread instead of a
second process. A second process could not open the lake the app holds, and
could not share the vendor's one connection.

- **Prices** come from the app's own stream
  (:class:`~stonks.streaming.feed.EngineFeed`), so the engine takes no
  symbol of its own and starts with the minutes the stream has seen.
- **Reads** go to an in-memory lake copied for its tickers
  and those its strategies read (:mod:`stonks.engine.live_lake`), so a backfill never holds up a
  decision. The app's stream stores the bars in the real lake.
- **Control** is the same as for the engine process: the same lock, stop
  request, run rows and history, so every page and command reads it the
  same way. ``python -m stonks.engine run`` still runs it as a process on an
  install without ``stonks serve``, with ``run_in_app`` off.

A failure ends the engine's run, never the app. When the app itself went
down in the session, its next start goes on with the day
(:meth:`EngineHostService.resume`).

After the close the day is replayed against what the engine decided
(:mod:`stonks.engine.after_close`, REQ-LEAD-INTRA-5).
"""

from __future__ import annotations

import os
import threading
from collections.abc import Callable
from datetime import date
from typing import TYPE_CHECKING

from stonks.app.context import AppContext
from stonks.app.errors import ConflictError
from stonks.core.clock import SYSTEM_CLOCK, Clock
from stonks.engine.after_close import BARS_POLL_SECONDS, AfterClose
from stonks.engine.control import (
    EngineAlreadyRunningError,
    EngineControl,
    EngineLauncher,
    LaunchResult,
    hosted_launcher,
    set_hosted_launcher,
)
from stonks.engine.settings import control_dir_for
from stonks.logging import get_logger
from stonks.store.filelock import FileLock
from stonks.store.state import SqliteState
from stonks.streaming.feed import EngineFeed, LiveFeed

if TYPE_CHECKING:
    from stonks.engine.process import EngineProcess

_log = get_logger("stonks.app.engine_host")

STOP_TIMEOUT_SECONDS = 30.0
#: Who stops the engine when the app stops.
APP_ACTOR = "service:system"

Built = Callable[["EngineProcess"], object]


class EngineHostService(EngineLauncher):
    def __init__(
        self,
        ctx: AppContext,
        feed: LiveFeed,
        *,
        clock: Clock = SYSTEM_CLOCK,
        on_built: Built | None = None,
        bars_poll_seconds: float = BARS_POLL_SECONDS,
    ) -> None:
        self._ctx = ctx
        self._feed = feed
        self._clock = clock
        #: Sees each engine before it starts (the decision log, tests).
        self._on_built = on_built
        self._thread: threading.Thread | None = None
        self._process: EngineProcess | None = None
        self._lock = threading.Lock()
        self._closing = threading.Event()
        self._after_close = AfterClose(
            lambda: ctx.settings,
            state=ctx.state,
            lake=ctx.lake,
            clock=clock,
            stopping=self._closing,
            poll_seconds=bars_poll_seconds,
        )
        self._checker: threading.Thread | None = None
        #: Why the last engine did not run, ``None`` when it did.
        self.error: str | None = None

    # ---- lifecycle ------------------------------------------------------------------

    def start_hosted(self) -> None:
        """Take over the starts of this process (with ``run_in_app``), and
        replay a finished day a stop of the app left unchecked."""
        self._closing.clear()
        if self._ctx.settings.engine.run_in_app:
            set_hosted_launcher(self)
        self._checker = threading.Thread(
            target=self._after_close.left_over, name="stonks-engine-check", daemon=True
        )
        self._checker.start()

    def stop_hosted(self, timeout: float = STOP_TIMEOUT_SECONDS) -> None:
        """At app stop: end the run cleanly, its orders and its row too."""
        with self._lock:
            self._closing.set()
            process = self._process
        if hosted_launcher() is self:
            set_hosted_launcher(None)
        if process is not None:
            process.stop("the app stops", actor=APP_ACTOR)
        for thread in (self._thread, self._checker):
            if thread is not None and thread is not threading.current_thread():
                thread.join(timeout)
                if thread.is_alive():
                    _log.warning("engine_host.stop_timeout", thread=thread.name, seconds=timeout)

    def resume(self) -> bool:
        """Start today's engine again when the app went down in the middle of
        the session, so what a portfolio holds keeps its exits. A run that a
        person stopped or that ended by itself stays ended, and an app that
        crashes again and again meets the engine's crash limit."""
        from stonks.engine.book_checks import config_problem
        from stonks.engine.history import EngineHistory
        from stonks.engine.process import session_window
        from stonks.engine.recovery import EngineRuns

        settings = self._ctx.settings
        cfg = settings.engine
        if not (cfg.enabled and cfg.run_in_app and cfg.books and settings.streaming.enabled):
            return False
        now = self._clock.now()
        session = now.date()
        window = session_window(cfg.calendar, session)
        if window is None or not window[0] <= now < window[1]:
            return False
        control = EngineControl(control_dir_for(cfg, settings.state.path))
        if control.running():
            return False
        reason = "the app went down in the session and is back"
        with self._ctx.state() as state:
            last = EngineRuns(state).latest(session)
            if last is None or not (
                last.status == "running"
                or (last.status == "stopped" and last.stopped_by == APP_ACTOR)
            ):
                return False
            if problem := config_problem(settings, state):
                self.error = problem
                _log.error("engine_host.not_resumed", problem=problem)
                return False
            EngineHistory(state, clock=self._clock).record(
                "start_request", actor=APP_ACTOR, reason=reason
            )
        control.request_start(reason, actor=APP_ACTOR)
        self.launch(control, session)
        _log.warning("engine_host.resumed", session=session.isoformat(), after=last.id)
        return True

    def running(self) -> bool:
        thread = self._thread
        return thread is not None and thread.is_alive()

    def launch(self, control: EngineControl, session: date) -> LaunchResult:
        """Start ``session`` on a thread of the app. Takes the engine lock
        here, so a second start is refused at once."""
        with self._lock:
            if self._closing.is_set():
                raise ConflictError("the app is stopping")
            try:
                lock = control.acquire()
            except EngineAlreadyRunningError:
                raise ConflictError("the engine already runs") from None
            self.error = None
            self._thread = threading.Thread(
                target=self._run, args=(control, lock, session), name="stonks-engine", daemon=True
            )
            self._thread.start()
        _log.info("engine_host.launched", session=session.isoformat())
        return LaunchResult(pid=os.getpid(), command=("stonks", "serve"))

    # ---- the engine's thread --------------------------------------------------------------

    def _run(self, control: EngineControl, lock: FileLock, session: date) -> None:
        try:
            self._trade(control, session)
        except Exception as exc:  # the engine's run ends, the app goes on
            self.error = str(exc)
            _log.error("engine_host.failed", error=str(exc), exc_info=True)
        finally:
            with self._lock:
                self._process = None
            lock.release()
        self._after_close.check(session)

    def _trade(self, control: EngineControl, session: date) -> None:
        from stonks.engine.live_lake import engine_lake, read_tickers, seed_bars
        from stonks.engine.process import (
            build_engine,
            engine_strategies,
            engine_universe,
            resolve_strategies,
        )
        from stonks.engine.session_log import SessionLog, log_path
        from stonks.lab.dataset import listed_tickers

        settings = self._ctx.settings
        tickers = engine_universe(settings)
        feed = EngineFeed(
            self._feed,
            tickers,
            clock=self._clock,
            heartbeat_seconds=settings.streaming.heartbeat_seconds,
        )
        try:
            with self._ctx.state() as state:
                strategies = resolve_strategies(engine_strategies(settings), state, settings)
            listed = listed_tickers(tickers, settings.lab.benchmark)
            with self._ctx.lake() as real:
                lake = engine_lake(
                    real, read_tickers(tickers, listed, strategies.values()), session
                )
            # its own connection: the engine writes from this thread all day
            with lake, SqliteState(settings.state.path) as state:
                seed_bars(lake, self._feed.closed_bars(tickers))
                process = build_engine(
                    settings,
                    lake=lake,
                    state=state,
                    session=session,
                    runner=feed,
                    clock=self._clock,
                    control=control,
                    strategies=strategies,
                )
                SessionLog(log_path(control.dir, session)).attach(process)
                if self._on_built is not None:
                    self._on_built(process)
                with self._lock:
                    if self._closing.is_set():
                        return
                    self._process = process
                process.start()
                process.run()
        finally:
            feed.stop()
