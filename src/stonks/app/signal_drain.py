"""A stop signal drains the app before it exits.

``docker stop`` and a service stop send SIGTERM, then kill the process when
the stop grace period ends. Today SIGTERM runs the normal shutdown at once,
which cancels queued jobs and cuts long ones off. With a drain port
registered, the first SIGTERM instead asks the app's drain (the same one as
Prepare for restart, ``docs/design/auto-deploy.md`` section 12) to bring
every block to a safe point, and the app leaves when it is drained.

Rules (REQ-OPS-DEP-32, ``docs/operations.md`` "Stopping the app"):

- The deadline is ``[api].signal_drain_seconds`` (env
  ``STONKS_SIGNAL_DRAIN_SECONDS``, default 9 minutes, inside Compose's
  ``stop_grace_period: 12m``). When it passes, today's shutdown runs.
- A drain that is refused (a tick running, a submit window open) is asked
  again every poll, so a running tick is never cut off by a stop signal. A
  drain lifted while it waits (a tick came due) is asked again too.
- Already drained: the app leaves at once.
- A second SIGTERM, Ctrl+C, a deadline of 0 or no registered port: today's
  shutdown.

This module holds no drain of its own. It talks to a :class:`DrainPort`
that the app registers at start with :func:`set_drain_port`;
:class:`ControllerDrainPort` binds the app's ``DrainController`` and
:func:`app_drain_port` builds the one the app registers.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Any, Literal, Protocol

from stonks.app.errors import ConflictError
from stonks.logging import get_logger

__all__ = [
    "BeginResult",
    "ControllerDrainPort",
    "DrainPort",
    "PortState",
    "SignalDrain",
    "app_drain_port",
    "get_drain_port",
    "set_drain_port",
]

_log = get_logger("stonks.app.signal_drain")

#: ``draining``: the drain began (or one already runs); ``refused``: a hard
#: blocker holds now, ask again; ``unavailable``: this app cannot drain.
BeginResult = Literal["draining", "refused", "unavailable"]
#: ``lifted``: no drain holds work now (cancelled, expired or none).
PortState = Literal["draining", "drained", "lifted"]


class DrainPort(Protocol):
    """What a stop signal needs from the app's drain."""

    def begin(self, *, deadline_s: float) -> BeginResult:
        """Start a drain with origin ``signal``, or join the one running."""
        ...

    def state(self) -> PortState: ...

    def exit(self) -> None:
        """Leave through the drain's own exit, which saves the restart
        manifest so the next start resumes what was held and parked."""
        ...


_PORT: DrainPort | None = None
_PORT_GUARD = threading.Lock()


def set_drain_port(port: DrainPort | None) -> None:
    """Registered by the app at start, cleared at shutdown."""
    global _PORT
    with _PORT_GUARD:
        _PORT = port


def get_drain_port() -> DrainPort | None:
    with _PORT_GUARD:
        return _PORT


class SignalDrain:
    """The wait after one stop signal. :meth:`run` blocks: call it in a
    thread, never in the signal handler (a drain writes to the state DB)."""

    def __init__(
        self,
        port_lookup: Callable[[], DrainPort | None] = get_drain_port,
        *,
        deadline_s: float,
        poll_s: float = 1.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._lookup = port_lookup
        self.deadline_s = deadline_s
        self.poll_s = poll_s
        self._clock = clock
        self._stop = threading.Event()

    def stop(self) -> None:
        """Give up waiting (a second signal): today's shutdown follows."""
        self._stop.set()

    def run(self, request_exit: Callable[[], None]) -> None:
        try:
            self._wait()
        except Exception as exc:  # never keep a stopping app alive by mistake
            _log.error("signal_drain.failed", error=str(exc))
        finally:
            request_exit()

    def _wait(self) -> None:
        if self.deadline_s <= 0:
            return
        port = self._lookup()
        if port is None:
            _log.info("signal_drain.no_port")
            return
        end = self._clock() + self.deadline_s
        began = False
        while not self._stop.is_set():
            left = end - self._clock()
            if left <= 0:
                _log.warning("signal_drain.deadline", seconds=self.deadline_s, began=began)
                return
            if not began:
                try:
                    result = port.begin(deadline_s=left)
                except Exception as exc:
                    _log.error("signal_drain.begin_failed", error=str(exc))
                    return
                if result == "unavailable":
                    _log.info("signal_drain.unavailable")
                    return
                began = result == "draining"
                _log.info("signal_drain.begin", result=result, seconds_left=round(left, 1))
            if began:
                state = port.state()
                if state == "drained":
                    _log.info("signal_drain.drained")
                    try:
                        port.exit()
                    except Exception as exc:  # the exit runs anyway below
                        _log.warning("signal_drain.exit_failed", error=str(exc))
                    return
                if state == "lifted":
                    _log.info("signal_drain.lifted")
                    began = False
            self._stop.wait(self.poll_s)
        _log.info("signal_drain.stopped")


class _Controller(Protocol):
    """The shape of ``stonks.app.drain.DrainController``."""

    def start(self, request: Any, /, *, actor: str) -> Any: ...

    def status(self) -> Any: ...

    def exit(self) -> Any: ...


_DRAINED = frozenset({"drained", "exiting"})
_DRAINING = frozenset({"draining"})


class ControllerDrainPort:
    """Binds the app's ``DrainController`` (Prepare for restart).

    ``make_request(deadline_s)`` builds the controller's request with origin
    ``signal``; it is passed in so this module needs no import of the
    controller's contract. ``start`` is idempotent while a drain runs, so a
    signal during an admin's drain joins it.
    """

    def __init__(
        self,
        controller: _Controller,
        make_request: Callable[[int], Any],
        *,
        actor: str = "signal",
    ) -> None:
        self._controller = controller
        self._make_request = make_request
        self._actor = actor

    def begin(self, *, deadline_s: float) -> BeginResult:
        request = self._make_request(max(1, int(deadline_s)))
        try:
            self._controller.start(request, actor=self._actor)
        except ConflictError as exc:  # DrainRefused: a hard blocker holds now
            _log.info("signal_drain.refused", reason=str(exc))
            return "refused"
        return "draining"

    def _state_name(self) -> str | None:
        status = self._controller.status()
        return None if status is None else str(getattr(status, "state", ""))

    def state(self) -> PortState:
        name = self._state_name()
        if name in _DRAINED:
            return "drained"
        if name in _DRAINING:
            return "draining"
        return "lifted"

    def exit(self) -> None:
        if self._state_name() == "exiting":
            return
        self._controller.exit()


def app_drain_port(services: Any) -> ControllerDrainPort:
    """The port the app registers while it serves: its ``DrainController``
    with origin ``signal``, the deploy settings' expiry and the time left
    before the signal's deadline as the drain's own deadline."""
    from stonks.app.drain import default_request

    def make_request(deadline_s: int) -> Any:
        request = default_request("signal", "stop signal", settings=services.context.settings)
        return request.model_copy(update={"deadline_s": deadline_s})

    return ControllerDrainPort(services.drain, make_request)
