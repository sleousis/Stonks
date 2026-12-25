"""The preview worker: one warm process, a fair queue, and hard stops.

Parent side (:class:`ValuesWorker`), in the app:

- :meth:`ValuesWorker.submit` queues a request under its owner and its
  draft. A newer request for the same draft replaces a queued one at once
  and asks a running one to stop. A request equal to one queued, running or
  just answered joins it, so asking again never starts the work twice.
- One dispatcher thread takes the next request round robin between owners
  (REQ-FLOW-LIVE-7), and sends it to the worker. It waits while ``paused``
  names a reason (a trading run, low free memory) and the request says so.
- A replaced preview that has not stopped within ``cancel_seconds`` has its
  worker stopped, and every preview ends within ``hard_limit_seconds``
  (REQ-FLOW-LIVE-6). A stopped worker starts again with the next request.
  The time a worker takes to start is not the preview's: on a busy PC it
  would be stopped in the middle of its start, and again at every retry.

Child side (:func:`serve`): caps its own memory with the OS (the sandbox's
job object or rlimits), keeps a series cache between previews, checks the
shared stop flag between blocks and names, and never opens the lake.
"""

from __future__ import annotations

import contextlib
import itertools
import multiprocessing
import threading
import time
from collections import OrderedDict, deque
from collections.abc import Callable
from dataclasses import dataclass, field
from multiprocessing.connection import Connection
from typing import Any, Literal, Protocol

from stonks.logging import get_logger
from stonks.values.settings import ValuesSettings

_log = get_logger(__name__)

TicketState = Literal["queued", "running", "done", "failed", "replaced"]

#: A year of CPU: the worker lives long, only its memory is capped.
_CPU_SECONDS = 365 * 24 * 3600
_POLL_SECONDS = 0.05


@dataclass
class Ticket:
    """One preview request and, once there, its answer."""

    id: int
    owner: str
    draft: str
    fingerprint: str
    request: Any
    state: TicketState = "queued"
    result: dict[str, Any] | None = None
    #: A plain sentence when it failed.
    error: str | None = None
    #: Why it waits, while the worker is paused.
    paused: str | None = None
    created: float = field(default_factory=time.monotonic)
    finished: float | None = None
    done: threading.Event = field(default_factory=threading.Event)
    stop_asked: float | None = None

    @property
    def key(self) -> tuple[str, str]:
        return (self.owner, self.draft)

    def wait(self, seconds: float) -> bool:
        """True when it ended (answered, failed or replaced) within ``seconds``."""
        return self.done.wait(max(0.0, seconds))


class Child(Protocol):
    """The worker as the dispatcher sees it."""

    def ready(self, timeout: float) -> bool: ...
    def send(self, ticket_id: int, request: Any) -> None: ...
    def poll(self, timeout: float) -> tuple[str, int, Any] | None: ...
    def stop_ticket(self, ticket_id: int) -> None: ...
    def kill(self) -> None: ...
    def alive(self) -> bool: ...


class ValuesWorker:
    """Queue, dispatcher and worker process of block values (module doc)."""

    def __init__(
        self,
        settings: ValuesSettings | Callable[[], ValuesSettings],
        *,
        paused: Callable[[], str | None] = lambda: None,
        child: Callable[[ValuesSettings], Child] | None = None,
    ) -> None:
        self._settings = settings if callable(settings) else (lambda: settings)
        self._paused = paused
        self._new_child = child or ProcessChild
        self._lock = threading.Condition()
        self._queues: OrderedDict[str, deque[Ticket]] = OrderedDict()
        self._known: dict[tuple[str, str], list[Ticket]] = {}
        self._running: Ticket | None = None
        self._child: Child | None = None
        self._ids = itertools.count(1)
        self._closed = False
        self._thread: threading.Thread | None = None
        self.restarts = 0

    # ---- the API side --------------------------------------------------------------

    def submit(self, owner: str, draft: str, fingerprint: str, request: Any) -> Ticket:
        """Queue ``request`` (or join an equal one) and return its ticket."""
        settings = self._settings()
        with self._lock:
            self._forget_old(settings.keep_answers_seconds)
            for ticket in self._known.get((owner, draft), []):
                if ticket.fingerprint == fingerprint and ticket.state not in ("replaced", "failed"):
                    return ticket
            for ticket in self._known.get((owner, draft), []):
                if ticket.state == "queued":
                    self._drop(ticket)
                elif ticket.state == "running" and ticket.stop_asked is None:
                    ticket.stop_asked = time.monotonic()
                    if self._child is not None:
                        self._child.stop_ticket(ticket.id)
            ticket = Ticket(next(self._ids), owner, draft, fingerprint, request)
            self._known.setdefault((owner, draft), []).append(ticket)
            self._queues.setdefault(owner, deque()).append(ticket)
            self._start_thread()
            self._lock.notify_all()
        return ticket

    def waiting_reason(self) -> str | None:
        return self._paused()

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._lock.notify_all()
            for queue in self._queues.values():
                for ticket in queue:
                    self._end(ticket, "failed", error=_CLOSING)
            self._queues.clear()
        if self._thread is not None:
            self._thread.join(timeout=5)
        if self._child is not None:
            self._child.kill()
            self._child = None

    # ---- the dispatcher ---------------------------------------------------------------

    def _start_thread(self) -> None:
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._loop, name="flow-values", daemon=True)
            self._thread.start()

    def _next(self) -> Ticket | None:
        """Round robin between owners (REQ-FLOW-LIVE-7)."""
        while self._queues:
            owner, queue = next(iter(self._queues.items()))
            ticket = queue.popleft() if queue else None
            if queue:
                self._queues.move_to_end(owner)
            else:
                del self._queues[owner]
            if ticket is not None and ticket.state == "queued":
                return ticket
        return None

    def _loop(self) -> None:
        while True:
            with self._lock:
                while not self._closed and not self._queues:
                    if not self._lock.wait(timeout=30) and not self._queues:
                        self._thread = None  # idle: the next submit starts one
                        return
                if self._closed:
                    return
                reason = self._paused()
                if reason is not None:
                    for queue in self._queues.values():
                        for ticket in queue:
                            ticket.paused = reason
                    self._lock.wait(timeout=0.25)
                    continue
                ticket = self._next()
                if ticket is None:
                    continue
                ticket.state = "running"
                ticket.paused = None
                self._running = ticket
            try:
                self._run(ticket)
            except Exception as exc:  # the dispatcher never dies
                _log.warning("values.dispatch_failed", error=str(exc))
                self._kill_child()
                self._end(ticket, "failed", error=_FAILED)
            finally:
                with self._lock:
                    self._running = None

    def _run(self, ticket: Ticket) -> None:
        settings = self._settings()
        child = self._ensure_child(settings)
        if not self._started(child, ticket, settings):
            return
        child.send(ticket.id, ticket.request)
        deadline = time.monotonic() + settings.hard_limit_seconds
        while True:
            try:
                reply = child.poll(_POLL_SECONDS)
            except (EOFError, OSError):
                _log.warning("values.worker_stopped", ticket=ticket.id)
                self._kill_child()
                self._end(ticket, "failed", error=_STOPPED)
                return
            if reply is not None:
                tag, ticket_id, value = reply
                if ticket_id != ticket.id:
                    continue  # a late answer for an older preview
                if tag == "ok" and ticket.stop_asked is None:
                    self._end(ticket, "done", result=value)
                elif tag in ("ok", "cancelled"):
                    self._end(ticket, "replaced")
                else:
                    self._end(ticket, "failed", error=_FAILED)
                return
            now = time.monotonic()
            stop = ticket.stop_asked
            if stop is not None and now - stop > settings.cancel_seconds:
                self._kill_child()
                self._end(ticket, "replaced")
                return
            if now > deadline:
                _log.warning("values.hard_limit", ticket=ticket.id)
                self._kill_child()
                self._end(ticket, "failed", error=_TOO_LONG)
                return

    def _started(self, child: Child, ticket: Ticket, settings: ValuesSettings) -> bool:
        """Wait until the worker has started. False when the ticket ended
        meanwhile: replaced, or the worker never came up."""
        deadline = time.monotonic() + settings.start_seconds
        while True:
            try:
                if child.ready(_POLL_SECONDS):
                    return True
            except (EOFError, OSError):
                _log.warning("values.worker_stopped", ticket=ticket.id)
                self._kill_child()
                self._end(ticket, "failed", error=_STOPPED)
                return False
            if ticket.stop_asked is not None:  # the next preview waits for the same start
                self._end(ticket, "replaced")
                return False
            if self._closed or time.monotonic() > deadline:
                _log.warning("values.worker_not_started", ticket=ticket.id)
                self._kill_child()
                self._end(ticket, "failed", error=_FAILED)
                return False

    def _ensure_child(self, settings: ValuesSettings) -> Child:
        if self._child is None or not self._child.alive():
            if self._child is not None:
                self._child.kill()
                self.restarts += 1
            self._child = self._new_child(settings)
        return self._child

    def _kill_child(self) -> None:
        if self._child is not None:
            self._child.kill()
            self._child = None
            self.restarts += 1

    # ---- bookkeeping ------------------------------------------------------------------

    def _end(
        self,
        ticket: Ticket,
        state: TicketState,
        *,
        result: dict[str, Any] | None = None,
        error: str | None = None,
    ) -> None:
        ticket.state = state
        ticket.result = result
        ticket.error = error
        ticket.finished = time.monotonic()
        ticket.done.set()

    def _drop(self, ticket: Ticket) -> None:
        queue = self._queues.get(ticket.owner)
        if queue is not None:
            with contextlib.suppress(ValueError):
                queue.remove(ticket)
            if not queue:
                del self._queues[ticket.owner]
        self._end(ticket, "replaced")

    def _forget_old(self, keep: float) -> None:
        now = time.monotonic()
        for key in list(self._known):
            kept = [t for t in self._known[key] if t.finished is None or now - t.finished <= keep]
            if kept:
                self._known[key] = kept
            else:
                del self._known[key]


_FAILED = "Stonks could not work out the values this time."
_STOPPED = "The values worker stopped, most likely at its memory limit. Try fewer names."
_TOO_LONG = "The values took longer than their time limit. Try fewer names."
_CLOSING = "The server is stopping."

#: What a preview that failed says, in Greek too.
FAILURES: dict[str, str] = {
    _FAILED: "Το Stonks δεν μπόρεσε να υπολογίσει τις τιμές αυτή τη φορά.",
    _STOPPED: "Ο υπολογισμός των τιμών σταμάτησε, μάλλον επειδή έφτασε το όριο μνήμης του. "
    "Δοκιμάστε λιγότερους τίτλους.",
    _TOO_LONG: "Οι τιμές χρειάστηκαν περισσότερο από το όριο χρόνου τους. Δοκιμάστε λιγότερους "
    "τίτλους.",
    _CLOSING: "Ο διακομιστής σταματά.",
}


# ---- the worker process ----------------------------------------------------------------


class ProcessChild:
    """The warm worker process (``spawn``, no window, its own memory cap)."""

    def __init__(self, settings: ValuesSettings) -> None:
        ctx = multiprocessing.get_context("spawn")
        self._stop = ctx.Value("q", 0)
        here, there = ctx.Pipe()
        from stonks.lab.parallel import pinned_thread_env

        # daemon: it dies with the app, never left behind
        self._process = ctx.Process(
            target=serve, args=(there, self._stop, settings.memory_mb), daemon=True
        )
        with pinned_thread_env(1):
            self._process.start()
        there.close()
        self._conn: Connection = here
        self._ready = False

    @property
    def pid(self) -> int | None:
        return self._process.pid

    def ready(self, timeout: float) -> bool:
        """True once the worker has started and waits for its first request."""
        if not self._ready:
            self.poll(timeout)
        return self._ready

    def send(self, ticket_id: int, request: Any) -> None:
        self._stop.value = 0
        self._conn.send(("run", ticket_id, request))

    def poll(self, timeout: float) -> tuple[str, int, Any] | None:
        if not self._conn.poll(timeout):
            if not self._process.is_alive():
                raise EOFError("the worker stopped")
            return None
        reply = self._conn.recv()
        if reply[0] == "ready":
            self._ready = True
            return None
        return reply

    def stop_ticket(self, ticket_id: int) -> None:
        self._stop.value = ticket_id

    def kill(self) -> None:
        if self._process.is_alive():
            self._process.kill()
        self._process.join(timeout=5)
        with contextlib.suppress(OSError):
            self._conn.close()

    def alive(self) -> bool:
        return self._process.is_alive()


def _lower_priority() -> None:
    """Run after the trading run and the API: previews never take a core
    from them (REQ-FLOW-LIVE-7). Best effort."""
    try:
        import psutil

        me = psutil.Process()
        if psutil.WINDOWS:
            me.nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)  # pyright: ignore[reportAttributeAccessIssue]
        else:
            me.nice(min(19, me.nice() + 10))
    except Exception as exc:
        _log.warning("values.priority_unchanged", error=str(exc))


def serve(conn: Connection, stop: Any, memory_mb: int) -> None:
    """The worker's loop (runs in the child)."""
    from stonks.lab.parallel import mark_worker
    from stonks.sandbox.guard import apply_os_limits
    from stonks.strategies.flow.values import Cancelled, SeriesCache, block_values

    mark_worker()
    _lower_priority()
    try:
        apply_os_limits(memory_mb=memory_mb, cpu_seconds=_CPU_SECONDS, max_file_mb=1)
    except Exception as exc:  # the cap is best effort, the hard time limit is not
        _log.warning("values.no_memory_cap", error=str(exc))
    cache = SeriesCache()
    conn.send(("ready", 0, None))
    while True:
        try:
            message = conn.recv()
        except (EOFError, OSError):
            return
        if message[0] != "run":
            return
        _tag, ticket_id, request = message

        def asked_to_stop(ticket_id: int = ticket_id) -> bool:
            return stop.value == ticket_id

        try:
            answer = block_values(request, cache=cache, cancelled=asked_to_stop)
            conn.send(("ok", ticket_id, answer))
        except Cancelled:
            conn.send(("cancelled", ticket_id, None))
        except MemoryError:
            cache.items.clear()
            conn.send(("error", ticket_id, "memory"))
        except Exception as exc:
            conn.send(("error", ticket_id, f"{type(exc).__name__}: {exc}"))
