"""Keep the machine awake while a market it trades is open (REQ-OPS-DEP-20).

A local PC that sleeps through the trading run only catches up after it
wakes. ``stonks serve`` starts a :class:`WakeKeeper` when it hosts the
scheduler. Once a minute it checks the clock against the exchange
calendars the scheduled jobs use (plus ``[wake] calendars``) and holds a
:class:`WakeLock` from ``minutes_before_open`` before an open to
``minutes_after_close`` after the close.

:class:`WakeLock` is the seam. On Windows :class:`WindowsWakeLock` asks
the power manager to keep the system on (``SetThreadExecutionState``),
which never blocks the screen from turning off or a user from choosing
Sleep. Everywhere else :class:`NullWakeLock` does nothing: Docker hosts
and servers do not sleep on their own.

A lock that fails is logged and ignored. Staying awake is a convenience.
The app never stops for it. The health report's ``missed_fires`` check
shows a run that still started late.
"""

from __future__ import annotations

import sys
import threading
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterable, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from stonks.core.clock import SYSTEM_CLOCK
from stonks.logging import get_logger
from stonks.ops.config import WakeConfig
from stonks.scheduling.calendar import MarketCalendar

_log = get_logger("stonks.ops.wake")


class WakeLock(ABC):
    """Holds the machine awake. Both calls come from the keeper's own
    thread, because the Windows request belongs to the calling thread."""

    @abstractmethod
    def hold(self) -> None: ...

    @abstractmethod
    def release(self) -> None: ...


class NullWakeLock(WakeLock):
    def hold(self) -> None:
        return None

    def release(self) -> None:
        return None


class WindowsWakeLock(WakeLock):
    """``SetThreadExecutionState``: the system stays on while the calling
    thread holds ``ES_CONTINUOUS | ES_SYSTEM_REQUIRED``."""

    _ES_CONTINUOUS = 0x80000000
    _ES_SYSTEM_REQUIRED = 0x00000001

    def __init__(self) -> None:
        import ctypes

        self._kernel32: Any = ctypes.windll.kernel32  # type: ignore[attr-defined]

    def hold(self) -> None:
        self._set(self._ES_CONTINUOUS | self._ES_SYSTEM_REQUIRED)

    def release(self) -> None:
        self._set(self._ES_CONTINUOUS)

    def _set(self, flags: int) -> None:
        if not self._kernel32.SetThreadExecutionState(flags):
            raise OSError("SetThreadExecutionState refused the request")


def default_wake_lock(platform: str | None = None) -> WakeLock:
    """The lock for this platform: Windows has one, the rest a no-op."""
    if (platform or sys.platform) == "win32":
        return WindowsWakeLock()
    return NullWakeLock()


def in_market_hours(calendars: Iterable[MarketCalendar], now: datetime, config: WakeConfig) -> bool:
    """Whether ``now`` falls in any session, widened by the margins."""
    before = timedelta(minutes=config.minutes_before_open)
    after = timedelta(minutes=config.minutes_after_close)
    today = now.astimezone(UTC).date()
    for cal in calendars:
        for offset in (-1, 0, 1):
            try:
                session = cal.session(today + timedelta(days=offset))
            except Exception:  # outside the calendar's range: not open
                continue
            if session is not None and session.open - before <= now <= session.close + after:
                return True
    return False


def wake_calendars(scheduler: Any, config: WakeConfig) -> list[MarketCalendar]:
    """The calendars the enabled scheduled jobs name, plus ``calendars``.
    A name the calendar registry does not know is logged and skipped."""
    from stonks.scheduling.calendar import get_calendar

    names: list[str] = []
    for job in scheduler.jobs:
        name = getattr(job.trigger, "calendar", None)
        if job.enabled and name and name not in names:
            names.append(name)
    for name in config.calendars:
        if name not in names:
            names.append(name)
    out: list[MarketCalendar] = []
    for name in names:
        try:
            out.append(get_calendar(name))
        except Exception as exc:
            _log.warning("wake.unknown_calendar", calendar=name, error=str(exc))
    return out


class WakeKeeper:
    """Holds the lock in market hours from a daemon thread."""

    def __init__(
        self,
        calendars: Sequence[MarketCalendar],
        config: WakeConfig,
        *,
        lock_factory: Callable[[], WakeLock] = default_wake_lock,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._calendars = list(calendars)
        self._config = config
        self._lock_factory = lock_factory
        self._clock = clock or (lambda: SYSTEM_CLOCK.now())
        self._lock: WakeLock | None = None
        self._stop = threading.Event()
        self._checked = threading.Event()
        self._thread: threading.Thread | None = None
        self.holding = False

    def step(self, now: datetime) -> None:
        """Hold or release for ``now``, with a call only when that changes."""
        want = in_market_hours(self._calendars, now, self._config)
        if want == self.holding:
            return
        try:
            lock = self._lock or self._lock_factory()
            self._lock = lock
            if want:
                lock.hold()
            else:
                lock.release()
        except Exception as exc:
            _log.warning("wake.lock_failed", holding=want, error=str(exc))
            return
        self.holding = want
        _log.info("wake.held" if want else "wake.released")

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, name="stonks-wake", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)
            self._thread = None

    def wait_until_checked(self, timeout: float) -> bool:
        return self._checked.wait(timeout)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.step(self._clock())
            except Exception as exc:  # a calendar error never ends the thread
                _log.warning("wake.check_failed", error=str(exc))
            self._checked.set()
            self._stop.wait(self._config.poll_seconds)
        if self.holding and self._lock is not None:
            try:
                self._lock.release()
            except Exception as exc:
                _log.warning("wake.lock_failed", holding=False, error=str(exc))
            self.holding = False


def start_wake_keeper(settings: Any) -> WakeKeeper | None:
    """The keeper for a ``stonks serve`` that hosts the scheduler, started.
    None when ``[wake]`` is off or no calendar is known."""
    config: WakeConfig = settings.wake
    if not config.enabled:
        return None
    calendars = wake_calendars(settings.scheduler, config)
    if not calendars:
        return None
    keeper = WakeKeeper(calendars, config)
    keeper.start()
    _log.info("wake.started", calendars=[c.name for c in calendars])
    return keeper
