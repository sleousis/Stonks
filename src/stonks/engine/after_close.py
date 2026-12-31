"""After the close: replay the day and keep the answer (REQ-LEAD-INTRA-5).

The app's engine host (``app/engine_host.py``) uses it. The engine wrote what it decided to the
session log (:mod:`stonks.engine.session_log`). Once the last minutes are in
the lake, :func:`stonks.engine.parity.check_day` replays them. A day that
cannot be replayed is kept as ``not_checked`` with the reason, never as
passed.

It has to run on the minutes the stream stored. In the night the vendor's
final bars take their place (``stream_final``, 04:15 UTC), so a day waits
for its replay until :data:`REPLAY_UNTIL` and no longer.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import UTC, date, datetime, time, timedelta
from typing import TYPE_CHECKING

from stonks.core.clock import SYSTEM_CLOCK, Clock
from stonks.engine.settings import control_dir_for
from stonks.logging import get_logger

if TYPE_CHECKING:
    from stonks.config import Settings
    from stonks.engine.session_log import LoggedRun
    from stonks.store.lake import DuckDBLake
    from stonks.store.state import SqliteState

_log = get_logger("stonks.engine.after_close")

#: How long a check waits for the last minutes to be stored.
BARS_WAIT = timedelta(minutes=60)
BARS_POLL_SECONDS = 20.0
#: The time (UTC, the day after) from which a day is no longer replayed.
REPLAY_UNTIL = time(4)

NO_BARS = "The day's last minutes were never stored, so it was not replayed."
STOPPED = "The app stopped before the day was replayed."
TOO_LATE = "The app was not running after the close, so the day was not replayed."
FAILED = "The replay of the day failed. The server log says why."


class AfterClose:
    def __init__(
        self,
        settings: Callable[[], Settings],
        *,
        state: Callable[[], AbstractContextManager[SqliteState]],
        lake: Callable[[], AbstractContextManager[DuckDBLake]],
        clock: Clock = SYSTEM_CLOCK,
        stopping: threading.Event | None = None,
        wait: timedelta = BARS_WAIT,
        poll_seconds: float = BARS_POLL_SECONDS,
    ) -> None:
        self._settings = settings
        self._state = state
        self._lake = lake
        self._clock = clock
        self._stopping = stopping or threading.Event()
        self._wait = wait
        self._poll = poll_seconds

    def check(self, session: date) -> None:
        """Replay ``session`` once it is over. Never raises."""
        from stonks.engine.book_checks import real_money_portfolios
        from stonks.engine.parity import record_sessions, save_check
        from stonks.engine.process import session_window
        from stonks.engine.session_log import log_path, logged_portfolios, prune_logs, read_log

        try:
            settings = self._settings()
            control = control_dir_for(settings.engine, settings.state.path)
            path = log_path(control, session)
            window = session_window(settings.engine.calendar, session)
            if window is None or self._clock.now() < window[1] or not path.exists():
                return
            runs = read_log(path)
            portfolios = logged_portfolios(runs)
            with self._state() as state:
                at_risk = real_money_portfolios(state, portfolios)
                record_sessions(state, runs, session, window, real_money=at_risk)
            problem = self._replay(settings, runs, session)
            if problem == STOPPED:
                return  # the next start goes on with it
            if problem is not None:
                with self._state() as state:
                    for pid in portfolios:
                        save_check(state, pid, session, "not_checked", [problem], clock=self._clock)
            prune_logs(control, session)
        except Exception as exc:
            _log.error("after_close.failed", session=str(session), error=str(exc), exc_info=True)

    def left_over(self) -> None:
        """The days a stop cut off: a recent one is replayed now, an older
        one is kept as not checked. Never raises."""
        try:
            today = self._clock.now().astimezone(UTC).date()
            for day in (today - timedelta(days=1), today):
                if self._replayable(day) and not self._done(day):
                    self.check(day)
            with self._state() as state:
                rows = state.sql(
                    "SELECT DISTINCT day FROM intraday_sessions WHERE check_status = 'waiting'"
                )
                for day in [str(r["day"]) for r in rows]:
                    if not self._replayable(date.fromisoformat(day)):
                        state.execute(
                            "UPDATE intraday_sessions SET check_status = 'not_checked',"
                            " check_json = ? WHERE day = ? AND check_status = 'waiting'",
                            [json.dumps([TOO_LATE]), day],
                        )
        except Exception as exc:
            _log.warning("after_close.left_over_failed", error=str(exc))

    def _replayable(self, day: date) -> bool:
        end = datetime.combine(day + timedelta(days=1), REPLAY_UNTIL, tzinfo=UTC)
        return self._clock.now() < end

    def _done(self, day: date) -> bool:
        with self._state() as state:
            return bool(
                state.sql(
                    "SELECT 1 FROM intraday_sessions WHERE day = ? AND check_status != 'waiting'",
                    [day.isoformat()],
                )
            )

    def _replay(self, settings: Settings, runs: list[LoggedRun], session: date) -> str | None:
        """Why the day could not be replayed, ``None`` when it was."""
        from stonks.engine.live_lake import engine_lake, read_tickers
        from stonks.engine.parity import bars_ready, check_day
        from stonks.engine.process import resolve_strategies

        give_up = self._clock.now() + self._wait
        while True:
            with self._lake() as real:
                if bars_ready(real, runs, session):
                    break
            if self._clock.now() >= give_up:
                return NO_BARS
            if self._stopping.wait(self._poll):
                return STOPPED
        tickers = list(dict.fromkeys(t for r in runs for t in r.universe))
        names = list(dict.fromkeys(n for r in runs for n in r.strategies))
        try:
            with self._state() as state:
                strategies = resolve_strategies(names, state, settings)
            listed = [t for r in runs for t in r.listed]
            with self._lake() as real:
                read = read_tickers(tickers, listed, strategies.values())
                copy = engine_lake(real, read, session)
            with copy, self._state() as state:
                result = check_day(state, copy, runs, session, strategies, clock=self._clock)
        except Exception as exc:
            _log.error("after_close.replay_failed", session=str(session), error=str(exc))
            return FAILED
        _log.info("after_close.replayed", session=str(session), results=sorted(result.values()))
        return None
