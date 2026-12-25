"""Windows ends the session: a fast drain, not a crash (REQ-OPS-CD-61).

A Windows shutdown, restart or sign-out cannot wait for the normal drain
(10 minutes). Windows sends the app's console a control event and gives it
about 5 seconds before it ends the process. On ``CTRL_SHUTDOWN_EVENT``,
``CTRL_LOGOFF_EVENT`` or ``CTRL_CLOSE_EVENT`` the app:

1. starts a drain with origin ``windows`` and ``long_jobs = "checkpoint"``,
   so new work is held, the backfill stops after its unit and checkpoint
   and lab-type jobs park at their next safe point;
2. waits for ``drained`` at most :data:`SESSION_END_BUDGET_S`;
3. records the stop as :data:`INTERRUPTED_BY_PC` (the drain row and every
   job still running), so the next start resumes what parked and nobody
   reads it as a crash;
4. asks ``stonks serve`` to leave through its normal shutdown.

Ctrl+C and Ctrl+Break are left to the normal shutdown. The handler runs
in a thread Windows starts, so it may block for the budget.

Whether a hidden ``conhost --headless`` process (the scheduled task) gets
these events is not proven on the PC yet (design open question 4): the
deployer's launcher logs show it after the first sign-out test.
"""

from __future__ import annotations

import sys
import threading
import time
from collections.abc import Callable
from typing import Any, Protocol

from stonks.app.errors import ConflictError
from stonks.logging import get_logger

__all__ = [
    "CTRL_BREAK_EVENT",
    "CTRL_CLOSE_EVENT",
    "CTRL_C_EVENT",
    "CTRL_LOGOFF_EVENT",
    "CTRL_SHUTDOWN_EVENT",
    "INTERRUPTED_BY_PC",
    "SESSION_END_BUDGET_S",
    "ConsoleControl",
    "SessionEnd",
    "WindowsConsoleControl",
    "install_session_end",
    "uninstall_all",
]

_log = get_logger("stonks.app.session_end")

CTRL_C_EVENT = 0
CTRL_BREAK_EVENT = 1
CTRL_CLOSE_EVENT = 2
CTRL_LOGOFF_EVENT = 5
CTRL_SHUTDOWN_EVENT = 6
SESSION_END_EVENTS = frozenset({CTRL_CLOSE_EVENT, CTRL_LOGOFF_EVENT, CTRL_SHUTDOWN_EVENT})

#: What the drain row and every job still running say afterwards.
INTERRUPTED_BY_PC = "interrupted by the PC"
#: Windows gives a console process about 5 s after a shutdown event.
SESSION_END_BUDGET_S = 4.5


class ConsoleControl(Protocol):
    """Where the app listens for the console's control events."""

    def install(self, handler: Callable[[int], bool]) -> bool:
        """Register ``handler``; ``False`` when there is nothing to listen on."""
        ...


#: Every installed control, kept alive: Windows calls the handler it holds
#: for the life of the process, and a collected one would be freed memory.
_INSTALLED: list[ConsoleControl] = []


class _Controller(Protocol):
    """The part of ``stonks.app.drain.DrainController`` a session end uses."""

    def start(self, request: Any, /, *, actor: str) -> Any: ...

    def status(self) -> Any: ...

    def end_session(self, reason: str) -> Any: ...


class SessionEnd:
    """The fast drain one session end runs. :meth:`handle` is the handler."""

    def __init__(
        self,
        controller: _Controller,
        settings: Any,
        *,
        budget_s: float = SESSION_END_BUDGET_S,
        poll_s: float = 0.1,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        request_exit: Callable[[], None] | None = None,
    ) -> None:
        self._controller = controller
        self._settings = settings
        self.budget_s = budget_s
        self.poll_s = poll_s
        self._clock = clock
        self._sleep = sleep
        self.request_exit = request_exit
        self._once = threading.Lock()
        self._done = False

    def handle(self, event: int) -> bool:
        """``True`` for a session end (handled here), ``False`` to let the
        next handler (the normal Ctrl+C shutdown) have it."""
        if event not in SESSION_END_EVENTS:
            return False
        with self._once:
            if self._done:
                return True
            self._done = True
        try:
            self._run(event)
        except Exception as exc:  # never keeps Windows waiting on an error
            _log.error("session_end.failed", error=str(exc))
        return True

    def _run(self, event: int) -> None:
        from stonks.app.drain import default_request

        end = self._clock() + self.budget_s
        _log.warning("session_end.begin", ctrl_event=event, budget_s=self.budget_s)
        request = default_request("windows", INTERRUPTED_BY_PC, settings=self._settings)
        # The drain keeps its normal deadline: one that ran out within the
        # budget would lift the drain and start parked work again.
        request = request.model_copy(update={"long_jobs": "checkpoint"})
        began = True
        try:
            self._controller.start(request, actor="windows")
        except ConflictError as exc:  # a hard blocker: Windows stops the app anyway
            began = False
            _log.warning("session_end.refused", reason=str(exc))
        while began and self._clock() < end:
            status = self._controller.status()
            if status is not None and status.state in ("drained", "exiting"):
                break
            self._sleep(min(self.poll_s, max(0.0, end - self._clock())))
        self._controller.end_session(INTERRUPTED_BY_PC)
        _log.warning(
            "session_end.recorded", seconds=round(self.budget_s - (end - self._clock()), 2)
        )
        if self.request_exit is not None:
            self.request_exit()


class WindowsConsoleControl:
    """``SetConsoleCtrlHandler`` through ctypes. The handler object is kept,
    or Windows would call freed memory."""

    def __init__(self) -> None:
        self._keep: Any = None

    def install(self, handler: Callable[[int], bool]) -> bool:
        if sys.platform != "win32":
            return False
        import ctypes
        from ctypes import wintypes

        routine = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD)

        def _call(event: int) -> bool:
            return bool(handler(int(event)))

        self._keep = routine(_call)
        return bool(ctypes.windll.kernel32.SetConsoleCtrlHandler(self._keep, True))

    def uninstall(self) -> None:
        if sys.platform != "win32" or self._keep is None:
            return
        import ctypes

        ctypes.windll.kernel32.SetConsoleCtrlHandler(self._keep, False)
        self._keep = None


def install_session_end(
    controller: _Controller,
    settings: Any,
    *,
    control: ConsoleControl | None = None,
    request_exit: Callable[[], None] | None = None,
) -> SessionEnd | None:
    """Listen for the session's end. ``None`` where there is no console to
    listen on (not Windows), so other platforms keep their signals."""
    end = SessionEnd(controller, settings, request_exit=request_exit)
    control = control if control is not None else WindowsConsoleControl()
    try:
        installed = control.install(end.handle)
    except Exception as exc:  # a start never fails for this
        _log.warning("session_end.install_failed", error=str(exc))
        return None
    if not installed:
        return None
    _INSTALLED.append(control)
    _log.info("session_end.installed")
    return end


def uninstall_all() -> None:
    """Stop listening and let the handlers go (tests, a second app in one
    process)."""
    while _INSTALLED:
        control = _INSTALLED.pop()
        uninstall = getattr(control, "uninstall", None)
        if uninstall is not None:
            uninstall()
