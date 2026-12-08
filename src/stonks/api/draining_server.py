"""The uvicorn server ``stonks serve`` runs: SIGTERM drains first.

uvicorn's own handler sets ``should_exit`` on SIGTERM, so the lifespan
shutdown runs at once. This subclass starts :class:`SignalDrain` in a
thread on the first SIGTERM instead and sets ``should_exit`` when the app
is drained or the deadline passes (``stonks.app.signal_drain``). Ctrl+C,
a second SIGTERM and a deadline of 0 keep uvicorn's behaviour.
"""

from __future__ import annotations

import signal
import threading
from collections.abc import Callable
from types import FrameType

import uvicorn

from stonks.app.signal_drain import DrainPort, SignalDrain, get_drain_port
from stonks.logging import get_logger

__all__ = ["DrainingServer"]

_log = get_logger("stonks.api.draining_server")


class DrainingServer(uvicorn.Server):
    def __init__(
        self,
        config: uvicorn.Config,
        *,
        drain_seconds: float,
        port_lookup: Callable[[], DrainPort | None] = get_drain_port,
        poll_s: float = 1.0,
    ) -> None:
        super().__init__(config)
        self.drain_seconds = drain_seconds
        self._port_lookup = port_lookup
        self._poll_s = poll_s
        self._drain: SignalDrain | None = None
        self._drain_thread: threading.Thread | None = None

    @property
    def signal_drained(self) -> bool:
        """A stop signal began a drain: the exit is a stop, not a restart."""
        return self._drain is not None

    def handle_exit(self, sig: int, frame: FrameType | None) -> None:
        if self._drain is not None:
            # A second signal while draining: today's shutdown now.
            _log.warning("serve.signal_again", signal=int(sig))
            self._drain.stop()
            super().handle_exit(sig, frame)
            return
        if sig != signal.SIGTERM or self.should_exit or self.drain_seconds <= 0:
            super().handle_exit(sig, frame)
            return
        # Recorded as uvicorn does, so the signal is raised again after the
        # shutdown and the process still ends as a stopped one.
        self._captured_signals.append(sig)
        _log.info("serve.signal_drain", seconds=self.drain_seconds)
        self._drain = SignalDrain(
            self._port_lookup, deadline_s=self.drain_seconds, poll_s=self._poll_s
        )
        # Never drain inside the signal handler: it writes to the state DB.
        self._drain_thread = threading.Thread(
            target=self._drain.run, args=(self._request_exit,), name="signal-drain", daemon=True
        )
        self._drain_thread.start()

    def _request_exit(self) -> None:
        self.should_exit = True
