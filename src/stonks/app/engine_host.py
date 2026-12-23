"""The intraday engine inside ``stonks serve`` (REQ-LEAD-INTRA-2).

The ``engine_start`` job and an admin's start both ask
:func:`stonks.scheduling.jobs.engine_launcher` for a launcher. While the app
runs, that is this host: it runs one
:class:`~stonks.engine.process.EngineProcess` on a thread instead of a
second process. A second process could not open the lake the app holds, and
could not share the vendor's one connection.

- **Prices** come from the app's own stream
  (:class:`~stonks.streaming.feed.EngineFeed`), so the engine takes no
  symbol of its own and starts with the minutes the stream has seen.
- **Reads** go to an in-memory lake copied for its tickers
  (:mod:`stonks.engine.live_lake`), so a backfill never holds up a
  decision. The app's stream stores the bars in the real lake.
- **Control** is the same as for the engine process: the same lock, stop
  request, run rows and history, so every page and command reads it the
  same way. ``python -m stonks.engine run`` still runs it as a process on an
  install without ``stonks serve``.

A failure ends the engine's run, never the app.

After the close the day is replayed against what the engine decided
(:mod:`stonks.engine.parity`, REQ-LEAD-INTRA-5), on the minutes the stream
stored and before the vendor's final bars take their place in the night.
"""

from __future__ import annotations

import json
import os
import threading
from collections.abc import Callable
from datetime import date, timedelta
from typing import TYPE_CHECKING

from stonks.app.context import AppContext
from stonks.core.clock import SYSTEM_CLOCK, Clock
from stonks.engine.control import (
    EngineAlreadyRunningError,
    EngineControl,
    EngineLauncher,
    LaunchResult,
    use_launcher,
)
from stonks.engine.settings import control_dir_for
from stonks.logging import get_logger
from stonks.store.state import SqliteState
from stonks.streaming.feed import EngineFeed, LiveFeed

if TYPE_CHECKING:
    from stonks.engine.process import EngineProcess
    from stonks.engine.session_log import LoggedRun

_log = get_logger("stonks.app.engine_host")

STOP_TIMEOUT_SECONDS = 30.0
#: Who stops the engine when the app stops.
APP_ACTOR = "service:system"
#: How long the check after the close waits for the last minutes to be
#: stored, and how often it looks.
BARS_WAIT = timedelta(minutes=60)
BARS_POLL_SECONDS = 20.0
_TOO_LATE = "The app was not running after the close, so the day was not replayed."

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
        self._bars_poll = bars_poll_seconds
        self._checker: threading.Thread | None = None
        #: Why the last engine did not run, ``None`` when it did.
        self.error: str | None = None

    # ---- lifecycle ------------------------------------------------------------------

    def start_hosted(self) -> None:
        """Take over the starts of this process, and replay a finished day
        a stop of the app left unchecked."""
        self._closing.clear()
        use_launcher(self)
        self._checker = threading.Thread(
            target=self._check_left_over, name="stonks-engine-check", daemon=True
        )
        self._checker.start()

    def stop_hosted(self, timeout: float = STOP_TIMEOUT_SECONDS) -> None:
        """At app stop: end the run cleanly, its orders and its row too."""
        with self._lock:
            self._closing.set()
            process = self._process
        use_launcher(None, only=self)
        if process is not None:
            process.stop("the app stops", actor=APP_ACTOR)
        for thread in (self._thread, self._checker):
            if thread is not None and thread is not threading.current_thread():
                thread.join(timeout)
                if thread.is_alive():
                    _log.warning("engine_host.stop_timeout", thread=thread.name, seconds=timeout)

    def running(self) -> bool:
        thread = self._thread
        return thread is not None and thread.is_alive()

    def launch(self, control: EngineControl, session: date) -> LaunchResult:
        with self._lock:
            if self._closing.is_set():
                raise RuntimeError("the app is stopping")
            if self._thread is None or not self._thread.is_alive():
                self.error = None
                self._thread = threading.Thread(
                    target=self._run, args=(control, session), name="stonks-engine", daemon=True
                )
                self._thread.start()
        _log.info("engine_host.launched", session=session.isoformat())
        return LaunchResult(pid=os.getpid(), command=("stonks", "serve"))

    # ---- the engine's thread --------------------------------------------------------------

    def _run(self, control: EngineControl, session: date) -> None:
        try:
            lock = control.acquire()
        except EngineAlreadyRunningError as exc:
            self.error = str(exc)
            _log.warning("engine_host.already_running", error=str(exc))
            return
        try:
            self._trade(control, session)
        except Exception as exc:  # the engine's run ends, the app goes on
            self.error = str(exc)
            _log.error("engine_host.failed", error=str(exc), exc_info=True)
        finally:
            with self._lock:
                self._process = None
            lock.release()
        self.check_day(session)

    def _trade(self, control: EngineControl, session: date) -> None:
        from stonks.engine.live_lake import engine_lake, seed_bars
        from stonks.engine.process import build_engine, engine_universe
        from stonks.engine.session_log import SessionLog, log_path

        settings = self._ctx.settings
        tickers = engine_universe(settings)
        feed = EngineFeed(
            self._feed,
            tickers,
            clock=self._clock,
            heartbeat_seconds=settings.streaming.eodhd.heartbeat_seconds,
        )
        try:
            with self._ctx.lake() as real:
                lake = engine_lake(real, tickers, session)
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

    # ---- after the close ------------------------------------------------------------------

    def check_day(self, session: date) -> None:
        """Replay ``session`` against the engine's log, once it is over.
        Never raises."""
        from stonks.engine.parity import record_sessions
        from stonks.engine.process import session_window
        from stonks.engine.session_log import log_path, prune_logs, read_log

        settings = self._ctx.settings
        control = control_dir_for(settings.engine, settings.state.path)
        path = log_path(control, session)
        window = session_window(settings.engine.calendar, session)
        if window is None or self._clock.now() < window[1] or not path.exists():
            return
        try:
            runs = read_log(path)
            with self._ctx.state() as state:
                from stonks.engine.book_checks import real_money_portfolios
                from stonks.engine.session_log import logged_portfolios

                portfolios = logged_portfolios(runs)
                at_risk = real_money_portfolios(state, portfolios)
                record_sessions(state, runs, session, window, real_money=at_risk)
            problem = self._replay_day(runs, session)
            if problem is not None and not self._closing.is_set():
                self._not_checked(portfolios, session, problem)
            prune_logs(control, session)
        except Exception as exc:
            _log.error("engine_host.check_failed", session=str(session), error=str(exc))

    def _replay_day(self, runs: list[LoggedRun], session: date) -> str | None:
        """Why the day could not be replayed, ``None`` when it was."""
        from stonks.engine.live_lake import engine_lake
        from stonks.engine.parity import bars_ready, check_day
        from stonks.engine.process import resolve_strategies

        give_up = self._clock.now() + BARS_WAIT
        while True:
            with self._ctx.lake() as real:
                if bars_ready(real, runs, session):
                    break
            if self._clock.now() >= give_up:
                return "The day's last minutes were never stored, so it was not replayed."
            if self._closing.wait(self._bars_poll):
                return "The app stopped before the day was replayed."
        tickers = list(dict.fromkeys(t for r in runs for t in r.universe))
        names = list(dict.fromkeys(n for r in runs for n in r.strategies))
        try:
            with self._ctx.lake() as real:
                copy = engine_lake(real, tickers, session)
            with copy, self._ctx.state() as state:
                strategies = resolve_strategies(names, state, self._ctx.settings)
                result = check_day(state, copy, runs, session, strategies, clock=self._clock)
        except Exception as exc:
            _log.error("engine_host.replay_failed", session=str(session), error=str(exc))
            return f"The replay failed: {exc}"
        _log.info("engine_host.replayed", session=str(session), results=sorted(result.values()))
        return None

    def _not_checked(self, portfolios: list[str], session: date, why: str) -> None:
        from stonks.engine.parity import save_check

        with self._ctx.state() as state:
            for pid in portfolios:
                save_check(state, pid, session, "not_checked", [why], clock=self._clock)

    def _check_left_over(self) -> None:
        """A day whose replay a stop of the app cut off: today's still runs,
        an older one is too late (the final bars took the recording's
        place)."""
        try:
            today = self._clock.now().date()
            with self._ctx.state() as state:
                rows = state.sql(
                    "SELECT DISTINCT day FROM intraday_sessions WHERE check_status = 'waiting'"
                )
                old = [str(r["day"]) for r in rows if str(r["day"]) < today.isoformat()]
                for day in old:
                    state.execute(
                        "UPDATE intraday_sessions SET check_status = 'not_checked',"
                        " check_json = ? WHERE day = ? AND check_status = 'waiting'",
                        [json.dumps([_TOO_LATE]), day],
                    )
                done = state.sql(
                    "SELECT 1 FROM intraday_sessions WHERE day = ? AND check_status != 'waiting'",
                    [today.isoformat()],
                )
            if not done and not self.running():
                self.check_day(today)
        except Exception as exc:
            _log.warning("engine_host.left_over_failed", error=str(exc))
