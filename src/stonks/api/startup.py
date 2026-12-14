"""Serve first, start up behind (REQ-QUAL-RES-1), and say when setup is
not finished (REQ-API-CORE-19).

The lifespan hands the slow startup work (migrations, job recovery, the
scheduler, the bot, the backfill) to :class:`StartupGate`, which runs it on
a thread, and the server listens at once. :class:`StartupGateMiddleware`
lets the probes answer straight away and holds every other request until
the work ends, up to ``[api].startup_wait_seconds``. After that a request
gets 503 ``starting`` with ``Retry-After``. A failed start answers 503
``start_failed`` and the liveness probe fails, so a supervisor restarts the
process.

Once the app is up, an install where nobody can sign in yet answers every
``/api`` route other than health and the probes with 503 ``not_configured``
naming ``stonks users bootstrap``.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Literal

import anyio
from anyio import to_thread
from starlette.requests import Request
from starlette.types import ASGIApp, Receive, Scope, Send

from stonks.api.errors import problem
from stonks.logging import get_logger

_log = get_logger("stonks.api.startup")

#: Paths that answer while the app starts or is not set up.
PROBE_PATHS = frozenset({"/api/health/live", "/api/health/ready"})
#: Paths that answer before anyone can sign in.
SETUP_EXEMPT_PATHS = PROBE_PATHS | {"/api/health"}
NOT_CONFIGURED_DETAIL = (
    "this install has no account yet: run `stonks users bootstrap` on the server first"
)
_POLL_SECONDS = 0.2
_RETRY_AFTER_SECONDS = 5

GateState = Literal["idle", "starting", "ready", "failed"]


class StartupGate:
    """The startup work's state. ``idle`` until :meth:`begin` (an app
    without a lifespan, as in some tests, is never held)."""

    def __init__(self) -> None:
        self._state: GateState = "idle"
        self._work_done = threading.Event()
        self._thread: threading.Thread | None = None
        #: Set once the gate opens or fails; made in :meth:`begin`, on the
        #: event loop, and set on it only.
        self._settled: anyio.Event | None = None
        self.error: str | None = None
        self.seconds: float | None = None

    @property
    def state(self) -> GateState:
        return self._state

    @property
    def starting(self) -> bool:
        return self._state == "starting"

    @property
    def failed(self) -> bool:
        return self._state == "failed"

    @property
    def work_done(self) -> bool:
        return self._work_done.is_set()

    def begin(self, work: Callable[[], None]) -> None:
        """Run ``work`` on a thread. The gate stays ``starting`` after it
        succeeds, until :meth:`mark_ready` (the lifespan's async part).
        Call it on the event loop."""
        self._state = "starting"
        self._settled = anyio.Event()
        started = time.perf_counter()

        def run() -> None:
            try:
                work()
            except Exception as exc:
                self.error = f"{type(exc).__name__}: {exc}"
                self._state = "failed"
                _log.error("api.startup_failed", error=self.error)
            finally:
                self.seconds = round(time.perf_counter() - started, 3)
                self._work_done.set()

        self._thread = threading.Thread(target=run, name="stonks-startup", daemon=True)
        self._thread.start()

    def mark_ready(self) -> None:
        """Open the gate (on the event loop)."""
        if self._state == "starting":
            self._state = "ready"
            _log.info("api.ready", seconds=self.seconds)
        self.settle()

    def fail(self, error: str) -> None:
        """Fail the start (on the event loop)."""
        self.error = error
        self._state = "failed"
        _log.error("api.startup_failed", error=error)
        self.settle()

    def settle(self) -> None:
        """Wake the requests waiting on the gate (on the event loop)."""
        if self._settled is not None:
            self._settled.set()

    async def wait_settled(self, seconds: float) -> None:
        """Wait up to ``seconds`` for the gate to open or fail."""
        if self._settled is None:
            return
        with anyio.move_on_after(seconds):
            await self._settled.wait()

    async def work_finished(self, stop: anyio.Event) -> bool:
        """Wait for the thread's work; False when ``stop`` came first."""
        while not stop.is_set():
            if await to_thread.run_sync(self._work_done.wait, _POLL_SECONDS):
                return True
        return self._work_done.is_set()

    def wait(self, timeout: float = 30.0) -> bool:
        """Block (off the event loop) until the gate opens or fails; True
        when it opened. For tools and tests that use the services directly
        right after the app starts."""
        deadline = time.monotonic() + timeout
        while self.starting and time.monotonic() < deadline:
            self._work_done.wait(_POLL_SECONDS)
            if self._work_done.is_set():
                time.sleep(0.01)  # the event loop opens the gate next
        return self._state in ("ready", "idle")

    def join(self, timeout: float | None = None) -> None:
        if self._thread is not None:
            self._thread.join(timeout)


class StartupGateMiddleware:
    """Holds requests while the app starts, and refuses them with
    ``not_configured`` while nobody can sign in. Pure ASGI."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        gate: StartupGate,
        wait_seconds: Callable[[], float],
        configured: Callable[[], bool],
    ) -> None:
        self.app = app
        self.gate = gate
        self._wait_seconds = wait_seconds
        self._configured = configured
        #: Once someone can sign in, setup never needs checking again.
        self._known_configured = False

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = str(scope.get("path") or "")
        if path in PROBE_PATHS:
            await self.app(scope, receive, send)
            return
        if self.gate.starting:
            await self.gate.wait_settled(self._wait_seconds())
        if self.gate.starting:
            await self._refuse(
                scope,
                receive,
                send,
                code="starting",
                detail="the app is starting; try again in a few seconds",
                headers={"Retry-After": str(_RETRY_AFTER_SECONDS)},
            )
            return
        if self.gate.failed:
            await self._refuse(
                scope, receive, send, code="start_failed", detail="the app failed to start"
            )
            return
        needs_setup = path.startswith("/api/") and path not in SETUP_EXEMPT_PATHS
        if needs_setup and not await self._is_configured():
            await self._refuse(
                scope, receive, send, code="not_configured", detail=NOT_CONFIGURED_DETAIL
            )
            return
        await self.app(scope, receive, send)

    async def _is_configured(self) -> bool:
        if self._known_configured:
            return True
        try:
            ok = await to_thread.run_sync(self._configured)
        except Exception as exc:
            # The stores cannot say: the routes' own auth still decides.
            _log.warning("api.setup_check_failed", error=type(exc).__name__)
            return True
        self._known_configured = ok
        return ok

    @staticmethod
    async def _refuse(
        scope: Scope,
        receive: Receive,
        send: Send,
        *,
        code: str,
        detail: str,
        headers: dict[str, str] | None = None,
    ) -> None:
        response = problem(Request(scope), 503, code=code, detail=detail, headers=headers)
        await response(scope, receive, send)
