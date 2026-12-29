"""The one model slot (docs/assistant.md, Model switching).

Only one local model fits the 10 GB GPU, so a chat that picks another
model makes the server unload one and load the other, which takes about
9 s and can fail in many ways. :class:`ModelSlot` owns that work
(CHAT-MODEL-1):

- It is the only code that loads or unloads a model or reads ``/api/ps``,
  and it runs at most one unload or load at a time.
- Turns, switches and warm-ups from every person share one first-in,
  first-out queue (CHAT-MODEL-25). Turns on the loaded model run side by
  side; a switch waits until the running turns end, so it never cuts
  another person's answer (CHAT-MODEL-9). Scheduled work (briefings, the
  research loop) never starts a switch while a person waits (CHAT-MODEL-28),
  and its calls wait while a person's call runs or waits (CHAT-FAIL-10).
- A switch is a record with an id and the time of each phase (waiting,
  unloading, loading, warming, then ready, failed, cancelled or
  interrupted), stored in ``assistant_model_switches`` and published to
  every subscriber the moment a phase starts (CHAT-MODEL-2).
- Every step has a time bound (CHAT-MODEL-6), every failure ends in a plain
  message with a code and a known slot state read back from ``/api/ps``
  (CHAT-MODEL-19), and nothing loops: a failed load is not retried for a
  while, repeated failures pause switching, and a fallback load runs once.

The slot runs its own event loop on a daemon thread, so callers on any
thread or event loop (the API's, a job thread's ``anyio.run``) use it the
same way: thread-safe calls that return at once, and :class:`Ticket` and
:class:`Subscription` objects they poll.
"""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import math
import secrets
import statistics
import threading
import time
from collections import deque
from collections.abc import Callable, Coroutine
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from urllib.parse import urlsplit

from stonks.assistant.gpu import others_mb
from stonks.assistant.memory import free_ram_bytes
from stonks.assistant.model_server import (
    InstalledModel,
    LoadedModel,
    LoadRejected,
    ModelMissing,
    ModelServer,
    NotOllama,
    OllamaServer,
    OutOfMemory,
    ServerProblem,
    ServerTimeout,
    ServerUnreachable,
    server_root,
)
from stonks.assistant.settings import AssistantConfig, ModelSlotSettings
from stonks.assistant.switch_store import (
    Placement,
    SwitchReason,
    SwitchRecord,
    SwitchStatus,
    SwitchStore,
)
from stonks.logging import get_logger

_log = get_logger("stonks.assistant.slot")

#: Bytes per GB in the memory check.
_GB = 1024**3
#: A turn's slot event queue keeps at most this many unread events.
_MAX_EVENTS = 500
#: The longest a phase announcement waits for a slow store write: never.
_SLOW_FLOOR_SECONDS = 30.0
#: No estimate yet: "slow" after this long (CHAT-MODEL-4, -5).
_SLOW_WITHOUT_ESTIMATE = 60.0

EntryKind = Literal["turn", "switch", "background"]
TicketStatus = Literal["waiting", "granted", "failed", "cancelled"]
ServerFactory = Callable[[AssistantConfig], ModelServer]
Notify = Callable[[str, str, str], None]


class SwitchRefused(Exception):
    """A switch request the slot will not take, with a code and a sentence."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


# ---- events -----------------------------------------------------------------------


class Subscription:
    """Slot events for one listener (an open chat). Thread-safe; the oldest
    events drop when nobody reads."""

    def __init__(self, owner: ModelSlot) -> None:
        self._owner = owner
        self._events: deque[dict[str, Any]] = deque(maxlen=_MAX_EVENTS)

    def put(self, event: dict[str, Any]) -> None:
        self._events.append(event)

    def drain(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        while True:
            try:
                out.append(self._events.popleft())
            except IndexError:
                return out

    def close(self) -> None:
        self._owner.unsubscribe(self)


@dataclass
class Ticket:
    """A place in the slot's queue for one turn (or one scheduled model
    call). Poll :attr:`status` and :meth:`drain`; :meth:`release` when the
    turn ends, :meth:`cancel` when it is dropped before its start."""

    id: str
    model: str
    requester_id: str | None
    interactive: bool
    slot: ModelSlot
    status: TicketStatus = "waiting"
    #: The switch that loads this ticket's model, when one was needed.
    switch_id: str | None = None
    error_code: str | None = None
    error: str | None = None
    retry_in_seconds: float | None = None
    created: float = field(default_factory=time.monotonic)
    granted_at: float | None = None
    _last_wait: tuple[Any, ...] | None = None
    _events: deque[dict[str, Any]] = field(default_factory=lambda: deque(maxlen=_MAX_EVENTS))

    @property
    def done(self) -> bool:
        return self.status != "waiting"

    def put(self, event: dict[str, Any]) -> None:
        self._events.append(event)

    def drain(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        while True:
            try:
                out.append(self._events.popleft())
            except IndexError:
                return out

    def release(self) -> None:
        self.slot.release(self)

    def cancel(self) -> None:
        self.slot.cancel_ticket(self)


@dataclass
class _Entry:
    kind: EntryKind
    model: str
    requester_id: str | None
    ticket: Ticket | None = None
    switch: SwitchRecord | None = None
    not_before: float = 0.0
    #: The model to load back if this switch is cancelled mid-way.
    restore: bool = True

    @property
    def interactive(self) -> bool:
        return self.kind != "background" and not (
            self.switch is not None and self.switch.reason in ("scheduled", "fallback")
        )


@dataclass
class _Running:
    entry: _Entry
    task: asyncio.Task[None]
    #: Cancelled because a newer pick replaced it: no going back.
    superseded: bool = False
    #: The phase the switch is in, for the cancel's going back.
    unloaded: bool = False


# ---- the slot -------------------------------------------------------------------------


class ModelSlot:
    def __init__(
        self,
        config: Callable[[], AssistantConfig],
        store: SwitchStore,
        *,
        server_factory: ServerFactory | None = None,
        free_ram: Callable[[], int | None] = free_ram_bytes,
        free_gpu: Callable[[], int | None] | None = None,
        gpu_used: Callable[[], int | None] | None = None,
        notify: Notify | None = None,
        monotonic: Callable[[], float] = time.monotonic,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self._config = config
        self._store = store
        self._server_factory: ServerFactory = server_factory or _ollama_server
        self._free_ram = free_ram
        #: Bytes of GPU memory free now (CHAT-MODEL-16); None: never asked.
        self._free_gpu = free_gpu
        #: MiB of GPU memory in use (CHAT-FAIL-22); None: never asked.
        self._gpu_used = gpu_used
        self._notify = notify
        self._mono = monotonic
        self._now = now or (lambda: datetime.now(UTC))
        self._lock = threading.RLock()
        #: One writer thread keeps the store's rows in phase order, sends the
        #: admin notices and never holds the slot up on a slow state write (P49).
        self._saver = ThreadPoolExecutor(max_workers=1, thread_name_prefix="model-switch-save")
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._started = threading.Event()
        # what the server holds
        self._root: str | None = None
        self._known = False
        self._loaded: str | None = None
        self._placement: dict[str, LoadedModel] = {}
        self._last_ps: float | None = None
        self._refresh_failed_at: float | None = None
        self._version: str | None = None
        self._passive_until = 0.0
        self._installed: tuple[float, dict[str, InstalledModel]] | None = None
        # health
        self._probe_ok_at: float | None = None
        self._probe_failed_since: float | None = None
        self._stuck: str | None = None
        self._two_models = False
        self._paused_until: datetime | None = None
        self._failures: deque[float] = deque()
        self._cooldown: dict[str, datetime] = {}
        self._incidents: set[str] = set()
        # the queue
        self._queue: deque[_Entry] = deque()
        self._leases: dict[str, Ticket] = {}
        self._running: _Running | None = None
        self._refreshing = False
        self._switches: dict[str, SwitchRecord] = {}
        self._retries: dict[str, tuple[int, float]] = {}
        self._subs: set[Subscription] = set()
        # statistics
        self._loads: dict[str, deque[float]] = {}
        self._turns: deque[float] = deque(maxlen=50)
        self._ended: deque[tuple[float, str]] = deque(maxlen=1000)
        self._outcomes: dict[str, int] = {}
        self._waits: list[float] = [0.0, 0.0]  # sum, count
        self._last_request: float | None = None

    # ---- lifecycle ----------------------------------------------------------------

    def start(self) -> None:
        """Start the slot's thread, then (in the background, never before the
        app serves) mark switches a previous process left open as
        interrupted and read what the server holds (CHAT-MODEL-22)."""
        with self._lock:
            if self._thread is not None:
                return
            if getattr(self._saver, "_shutdown", False):  # started again after a stop
                self._saver = ThreadPoolExecutor(
                    max_workers=1, thread_name_prefix="model-switch-save"
                )
            self._thread = threading.Thread(
                target=self._run, name="assistant-model-slot", daemon=True
            )
            self._thread.start()
        self._started.wait(5.0)
        self._submit(self._startup())

    def stop(self) -> None:
        with self._lock:
            loop, thread = self._loop, self._thread
            self._thread = None
            self._loop = None
        if loop is not None:
            with contextlib.suppress(RuntimeError):  # stopped already
                loop.call_soon_threadsafe(loop.stop)
        if thread is not None:
            thread.join(timeout=5.0)
        self._saver.shutdown(wait=True)

    def _run(self) -> None:
        loop = asyncio.new_event_loop()
        self._loop = loop
        self._started.set()
        loop.set_exception_handler(
            lambda _loop, ctx: _log.warning(
                "assistant.slot_loop_error", message=str(ctx.get("message"))
            )
        )
        try:
            loop.run_forever()
        finally:
            for task in asyncio.all_tasks(loop):
                task.cancel()
            with contextlib.suppress(Exception):
                loop.run_until_complete(asyncio.sleep(0))
            loop.close()

    def _ensure(self) -> None:
        if self._thread is None:
            self.start()

    def _submit(self, coro: Coroutine[Any, Any, Any]) -> None:
        loop = self._loop
        if loop is None:
            coro.close()
            return
        try:
            asyncio.run_coroutine_threadsafe(coro, loop)
        except RuntimeError:  # the slot stopped
            coro.close()

    def _wake(self) -> None:
        loop = self._loop
        if loop is None:
            return
        with contextlib.suppress(RuntimeError):  # the slot stopped
            loop.call_soon_threadsafe(self._pump)

    async def _startup(self) -> None:
        try:
            interrupted = await asyncio.to_thread(self._store.interrupt_open, self._now())
            for rec in interrupted:
                rec.error = (
                    f"The switch to {self._label(rec.to_model)} was interrupted by a restart"
                )
                self._store.save(rec)
            history = await asyncio.to_thread(
                self._store.load_history, self._settings().estimate_loads
            )
            with self._lock:
                for model, loads in history.items():
                    self._loads[model] = deque(loads, maxlen=self._settings().estimate_loads)
        except Exception as exc:
            _log.warning("assistant.slot_startup_failed", error=str(exc))
        if self._active():
            await self._probe_only()
            await self._refresh(bound=5.0)
        self._pump()

    # ---- settings and helpers -------------------------------------------------------

    def _cfg(self) -> AssistantConfig:
        return self._config()

    def _settings(self) -> ModelSlotSettings:
        return self._cfg().slot

    def _active(self) -> bool:
        """Manage loads: an endpoint is set, the mode is auto and it is Ollama."""
        cfg = self._cfg()
        if not cfg.enabled or cfg.slot.mode == "off":
            return False
        root = server_root(cfg.base_url or "")
        if root != self._root:  # a new endpoint: forget what the old one held
            with self._lock:
                self._root = root
                self._known = False
                self._loaded = None
                self._installed = None
                self._passive_until = 0.0
                self._stuck = None
        return self._mono() >= self._passive_until

    def _server(self) -> ModelServer:
        return self._server_factory(self._cfg())

    def _label(self, model: str | None) -> str:
        if not model:
            return "no model"
        for spec in self._cfg().models:
            if spec.model == model:
                return spec.label
        return model

    def _default_model(self) -> str:
        return self._cfg().model_name

    def _publish(self, event: dict[str, Any]) -> None:
        for sub in list(self._subs):
            sub.put(event)

    # ---- the public calls (any thread) ----------------------------------------------

    def subscribe(self) -> Subscription:
        sub = Subscription(self)
        with self._lock:
            self._subs.add(sub)
        return sub

    def unsubscribe(self, sub: Subscription) -> None:
        with self._lock:
            self._subs.discard(sub)

    def request_turn(
        self, model: str, *, requester_id: str | None, interactive: bool = True
    ) -> Ticket:
        """A place in the queue for a turn on ``model``. Granted at once when
        the model is loaded and nobody waits; else poll the ticket."""
        ticket = Ticket(
            id=f"tkt_{secrets.token_hex(6)}",
            model=model,
            requester_id=requester_id,
            interactive=interactive,
            slot=self,
        )
        if not self._active():
            ticket.status = "granted"
            ticket.granted_at = self._mono()
            return ticket
        self._ensure()
        with self._lock:
            self._last_request = self._mono()
            self._queue.append(
                _Entry(
                    kind="turn" if interactive else "background",
                    model=model,
                    requester_id=requester_id,
                    ticket=ticket,
                )
            )
        self._wake()
        return ticket

    def release(self, ticket: Ticket) -> None:
        with self._lock:
            if self._leases.pop(ticket.id, None) is not None and ticket.granted_at is not None:
                self._turns.append(max(0.0, self._mono() - ticket.granted_at))
            self._last_request = self._mono()
        self._wake()

    def cancel_ticket(self, ticket: Ticket) -> None:
        """Drop a waiting ticket (its client left). A switch it started goes
        on: a dropped connection never cancels a switch (CHAT-MODEL-23)."""
        with self._lock:
            for entry in list(self._queue):
                if entry.ticket is ticket:
                    self._queue.remove(entry)
            if ticket.status == "waiting":
                ticket.status = "cancelled"
            self._leases.pop(ticket.id, None)
        self._wake()

    def mark_unknown(self) -> None:
        """The endpoint dropped an answer (it may have restarted): read
        ``/api/ps`` again before the next turn (CHAT-MODEL-21)."""
        with self._lock:
            self._known = False
            self._refresh_failed_at = None
        self._wake()

    def request_switch(
        self,
        model: str,
        *,
        requester_id: str | None,
        reason: SwitchReason = "pick",
    ) -> SwitchRecord:
        """Ask for ``model`` to be loaded. A person's newer pick replaces
        their waiting or running one and ends the retries of a failed one,
        and a pick of the loaded model ends a waiting one with no unload
        (CHAT-MODEL-10)."""
        cfg = self._cfg()
        if cfg.lock_to_default and reason in ("pick", "warm") and model != cfg.model_name:
            raise SwitchRefused(
                "locked", f"Your admin set {self._label(cfg.model_name)} for all chats"
            )
        if model and model not in {m.model for m in cfg.models} and model != cfg.model_name:
            raise SwitchRefused("unknown_model", f"{model} is not one of the assistant's models")
        if not self._active():
            raise SwitchRefused(
                "not_managed",
                "This model server loads models by itself, so there is nothing to switch",
            )
        self._ensure()
        now = self._now()
        with self._lock:
            mine = requester_id is not None and reason == "pick"
            if mine:
                for switch_id in list(self._retries):
                    failed = self._switches.get(switch_id)
                    if failed is not None and failed.requester_id == requester_id:
                        self._drop_retry(switch_id)
                for entry in list(self._queue):
                    sw = entry.switch
                    if (
                        entry.kind == "switch"
                        and sw is not None
                        and sw.reason == "pick"
                        and (entry.requester_id == requester_id)
                    ):
                        self._queue.remove(entry)
                        self._end(
                            sw, "cancelled", code="superseded", message="Replaced by a newer pick"
                        )
                running = self._running
                if (
                    running is not None
                    and running.entry.requester_id == requester_id
                    and running.entry.switch is not None
                    and running.entry.switch.reason in ("pick", "turn")
                    and running.entry.model != model
                ):
                    running.superseded = True
                    running.task.cancel()
            if (
                self._known
                and self._loaded == model
                and (self._running is None or self._running.superseded)
            ):
                rec = self._new_switch(model, requester_id, reason, now)
                self._end(rec, "ready")
                return rec
            rec = self._new_switch(model, requester_id, reason, now)
            debounce = self._settings().debounce_seconds if reason == "pick" else 0.0
            self._queue.append(
                _Entry(
                    kind="switch",
                    model=model,
                    requester_id=requester_id,
                    switch=rec,
                    not_before=self._mono() + debounce,
                )
            )
            self._last_request = self._mono()
        self._wake()
        return rec

    def warm(self, model: str, *, requester_id: str | None) -> SwitchRecord | None:
        """Warm ``model`` for a chat that opened (CHAT-PERF-6), only when the
        loaded model had no request for a while and nobody waits
        (CHAT-MODEL-27). None when skipped."""
        if not self._active():
            return None
        with self._lock:
            idle = self._settings().warm_idle_seconds
            busy = (
                self._queue
                or self._leases
                or self._running is not None
                or (self._last_request is not None and self._mono() - self._last_request < idle)
            )
            if busy or (self._known and self._loaded == model):
                return None
        try:
            return self.request_switch(model, requester_id=requester_id, reason="warm")
        except SwitchRefused:
            return None

    def cancel(
        self, switch_id: str, *, requester_id: str | None, admin: bool = False
    ) -> SwitchRecord:
        """Cancel a waiting or running switch (CHAT-MODEL-7). A switch that
        already unloaded the old model loads it back."""
        with self._lock:
            rec = self._switches.get(switch_id)
            if rec is None:
                raise KeyError(switch_id)
            if not admin and rec.requester_id != requester_id:
                raise PermissionError(switch_id)
            for entry in list(self._queue):
                if entry.switch is rec:
                    self._queue.remove(entry)
                    self._end(rec, "cancelled", code="cancelled", message="Switch cancelled")
            running = self._running
            if running is not None and running.entry.switch is rec:
                running.task.cancel()
            self._drop_retry(switch_id)
        self._wake()
        return rec

    def retry(self, switch_id: str, *, requester_id: str | None) -> SwitchRecord:
        """Retry now a switch that failed because the server did not answer."""
        with self._lock:
            rec = self._switches.get(switch_id)
            if rec is None:
                raise KeyError(switch_id)
            if rec.requester_id != requester_id:
                raise PermissionError(switch_id)
        return self.request_switch(rec.to_model, requester_id=requester_id, reason=rec.reason)

    def get(self, switch_id: str) -> SwitchRecord | None:
        with self._lock:
            rec = self._switches.get(switch_id)
        if rec is not None:
            return rec
        return self._store.get(switch_id)

    def clear_cooldown(self, model: str | None = None) -> None:
        """An admin lets a model that failed to load be tried again, and lifts
        a pause."""
        with self._lock:
            if model is None:
                self._cooldown.clear()
            else:
                self._cooldown.pop(model, None)
            self._paused_until = None
            self._failures.clear()
            self._stuck = None
        self._wake()

    def unload_all(self, *, requester_id: str | None) -> SwitchRecord:
        """An admin unloads every model (``to_model`` empty)."""
        if not self._active():
            raise SwitchRefused("not_managed", "This model server loads models by itself")
        self._ensure()
        with self._lock:
            rec = self._new_switch("", requester_id, "admin", self._now())
            self._queue.appendleft(
                _Entry(
                    kind="switch", model="", requester_id=requester_id, switch=rec, restore=False
                )
            )
        self._wake()
        return rec

    def probe_soon(self) -> None:
        """Probe the server in the background when the last probe is old (the
        health report asks; it never waits)."""
        if not self._active():
            return
        self._ensure()
        last = self._probe_ok_at or 0.0
        if self._probe_failed_since is not None or self._mono() - last > 60.0:
            self._submit(self._probe_only())

    # ---- status ------------------------------------------------------------------------

    def turn_wait_seconds(self) -> float:
        """The longest a turn waits for its model (CHAT-FAIL-32): a switch
        with every step at its bound, a load by another client first, and a
        minute in the queue."""
        s = self._settings()
        return (
            2 * s.load_timeout_seconds
            + s.unload_timeout_seconds
            + s.warmup_timeout_seconds
            + 4 * s.probe_timeout_seconds
            + 60.0
        )

    def loaded_model(self) -> str | None:
        """The model the server holds now, as the slot last read it, or None
        when nothing is loaded or the slot does not know yet."""
        with self._lock:
            return self._loaded if self._known else None

    def estimate(self, model: str) -> float | None:
        """Median of the last loads of ``model``, None with too few (CHAT-MODEL-4)."""
        with self._lock:
            loads = list(self._loads.get(model, ()))
        if len(loads) < self._settings().min_loads_for_estimate:
            return None
        return round(statistics.median(loads))

    def median_turn_seconds(self) -> float:
        with self._lock:
            turns = list(self._turns)
        return statistics.median(turns) if turns else self._settings().default_turn_seconds

    def snapshot(self, requester_id: str | None = None) -> dict[str, Any]:
        """Everything the status route and the health report show."""
        active = self._active()
        now = self._mono()
        cfg = self._cfg()
        with self._lock:
            running = self._running.entry.switch if self._running else None
            others = any(t.requester_id != requester_id for t in self._leases.values()) or any(
                e.requester_id != requester_id and e.kind in ("turn", "background")
                for e in self._queue
            )
            window = self._settings().busy_window_minutes * 60
            recent = sum(
                1 for at, status in self._ended if now - at <= window and status == "ready"
            )
            models = []
            for spec in cfg.models:
                cooldown = self._cooldown.get(spec.model)
                installed = None
                if self._installed is not None:
                    installed = spec.model in self._installed[1]
                loads = list(self._loads.get(spec.model, ()))
                models.append(
                    {
                        "id": spec.id,
                        "model": spec.model,
                        "loaded": self._known and self._loaded == spec.model,
                        "installed": installed,
                        "estimate_seconds": self.estimate(spec.model),
                        "last_load_seconds": loads[-1] if loads else None,
                        "failed_until": cooldown if cooldown and cooldown > self._now() else None,
                        "locked": cfg.lock_to_default and spec.model != cfg.model_name,
                    }
                )
            loaded = self._placement.get(self._loaded or "") if self._known else None
            return {
                "managed": active,
                "known": self._known,
                "loaded": self._loaded if self._known else None,
                "version": self._version,
                "size": loaded.size if loaded else None,
                "size_vram": loaded.size_vram if loaded else None,
                "placement": _placement(loaded) if loaded else None,
                "switching": None if running is None else running.id,
                "queue_length": len(self._queue),
                "running_turns": len(self._leases),
                "others_using": others,
                "busy": recent > self._settings().busy_switches,
                "switches_recent": recent,
                "paused_until": self._paused_until
                if self._paused_until and self._paused_until > self._now()
                else None,
                "stuck": self._stuck,
                "two_models": self._two_models,
                "down_seconds": None
                if self._probe_failed_since is None
                else round(now - self._probe_failed_since, 1),
                "models": models,
                "lock_to_default": cfg.lock_to_default,
                "median_turn_seconds": round(self.median_turn_seconds(), 1),
            }

    def health(self) -> list[tuple[str, str]]:
        """Problems now as (code, sentence with its fix), for the health
        report (CHAT-MODEL-34). Memory only, never waits."""
        if not self._active():
            return []
        out: list[tuple[str, str]] = []
        snap = self.snapshot()
        down = snap["down_seconds"]
        if down is not None and down >= self._settings().down_after_seconds:
            self._incident(
                "down",
                "The assistant's model server is down",
                f"It has not answered for {round(down)} s. Check the Ollama server task.",
            )
            out.append(
                (
                    "down",
                    f"The model server has not answered for {round(down)} s. "
                    "Check that the Ollama server task runs.",
                )
            )
        if snap["stuck"]:
            out.append(
                (
                    "stuck",
                    "The model server is stuck: it answers but does not load or list models. "
                    "Restart the Ollama server task.",
                )
            )
        placement = snap["placement"]
        label = self._label(snap["loaded"])
        if placement == "cpu":
            out.append(
                (
                    "no_gpu",
                    f"{label} runs on the processor: the model server has no GPU. "
                    "Restart the Ollama server task once memory is free.",
                )
            )
        elif placement == "partial":
            out.append(
                (
                    "partial",
                    f"{label} runs partly on the processor, so answers are slow. "
                    "Free GPU memory or choose a smaller model.",
                )
            )
        if snap["two_models"]:
            out.append(
                (
                    "two_models",
                    "Two models are loaded. Check OLLAMA_MAX_LOADED_MODELS=1.",
                )
            )
        if snap["paused_until"] is not None:
            out.append(
                (
                    "paused",
                    "Model switching is paused after repeated failed loads for "
                    f"{_wait_text(snap['paused_until'], self._now())} more.",
                )
            )
        for m in snap["models"]:
            median = m["estimate_seconds"]
            last = m["last_load_seconds"]
            if median and last and last > 3 * median:
                out.append(
                    (
                        "slow_load",
                        f"The last load of {self._label(m['model'])} took {round(last)} s, over "
                        f"3 times the usual {round(median)} s. The server may be short of memory.",
                    )
                )
        return out

    def view(self, rec: SwitchRecord) -> dict[str, Any]:
        """A switch as the API shows it: labels, elapsed time, the estimate,
        whether it is slow, and its place in the queue."""
        now_wall = self._now()
        with self._lock:
            position, wait, other = self._position(rec)
        estimate = self.estimate(rec.to_model) if rec.to_model else None
        started = rec.phases.get(rec.status) if rec.open else None
        loading_since = rec.phases.get("loading")
        elapsed = (
            None
            if rec.status != "loading" or loading_since is None
            else round((now_wall - loading_since).total_seconds(), 1)
        )
        threshold = _slow_after(estimate)
        return {
            "id": rec.id,
            "reason": rec.reason,
            "requester_id": rec.requester_id,
            "from_model": rec.from_model,
            "from_label": self._label(rec.from_model) if rec.from_model else None,
            "to_model": rec.to_model,
            "to_label": self._label(rec.to_model),
            "status": rec.status,
            "phase_started_at": started,
            "phases": dict(rec.phases),
            "created_at": rec.created_at,
            "finished_at": rec.finished_at,
            "elapsed_seconds": round((now_wall - rec.created_at).total_seconds(), 1),
            "load_elapsed_seconds": elapsed,
            "load_seconds": rec.load_seconds,
            "estimate_seconds": estimate,
            "first_loads": estimate is None,
            "slow": elapsed is not None and elapsed >= threshold,
            "queue_position": position,
            "wait_seconds": wait,
            "waiting_for_other_chat": other,
            "placement": rec.placement,
            "error_code": rec.error_code,
            "error": rec.error,
            "error_detail": rec.error_detail,
            "admin_hint": rec.admin_hint,
            "notice": rec.notice,
            "retry_at": rec.retry_at,
        }

    def metrics_text(self) -> str:
        """Prometheus families (CHAT-MODEL-36)."""
        lines = [
            "# HELP stonks_assistant_model_switches_total Model switches by outcome since start.",
            "# TYPE stonks_assistant_model_switches_total counter",
        ]
        with self._lock:
            outcomes = dict(self._outcomes)
            loads = {k: list(v) for k, v in self._loads.items()}
            waits = list(self._waits)
            queue = len(self._queue)
        for outcome in ("ready", "failed", "cancelled", "interrupted"):
            lines.append(
                f'stonks_assistant_model_switches_total{{outcome="{outcome}"}} {outcomes.get(outcome, 0)}'
            )
        lines += [
            "# HELP stonks_assistant_model_load_seconds Median load time per model.",
            "# TYPE stonks_assistant_model_load_seconds gauge",
        ]
        for model, values in sorted(loads.items()):
            if values:
                lines.append(
                    f'stonks_assistant_model_load_seconds{{model="{_escape(model)}"}} '
                    f"{statistics.median(values):g}"
                )
        lines += [
            "# HELP stonks_assistant_model_queue_wait_seconds Time turns waited for the model.",
            "# TYPE stonks_assistant_model_queue_wait_seconds summary",
            f"stonks_assistant_model_queue_wait_seconds_sum {waits[0]:g}",
            f"stonks_assistant_model_queue_wait_seconds_count {int(waits[1])}",
            "# HELP stonks_assistant_model_queue_length Requests waiting for the model.",
            "# TYPE stonks_assistant_model_queue_length gauge",
            f"stonks_assistant_model_queue_length {queue}",
        ]
        return "\n".join(lines) + "\n"

    # ---- the queue (slot thread) ---------------------------------------------------------

    def _position(self, rec: SwitchRecord) -> tuple[int | None, float | None, bool]:
        """(place in the queue from 1, seconds to wait, waiting on another
        person's chat) of a waiting switch."""
        if rec.status != "waiting":
            return None, None, False
        ahead: list[_Entry] = []
        for entry in self._queue:
            if entry.switch is rec:
                break
            ahead.append(entry)
        else:
            return None, None, False
        turn = self.median_turn_seconds()
        now = self._mono()
        wait = max(
            (max(0.0, turn - (now - (t.granted_at or now))) for t in self._leases.values()),
            default=0.0,
        )
        for entry in ahead:
            if entry.kind == "switch":
                wait += self.estimate(entry.model) or 30.0
            else:
                wait += turn
        other = any(t.requester_id != rec.requester_id for t in self._leases.values()) or any(
            e.requester_id != rec.requester_id for e in ahead
        )
        return len(ahead) + 1, round(wait), other

    def _pump(self) -> None:
        """Grant what can run, start the next switch. Runs on the slot thread
        after every change."""
        try:
            self._pump_once()
        except Exception as exc:  # never let the slot stop
            _log.error("assistant.slot_pump_failed", error=str(exc))

    def _pump_once(self) -> None:
        loop = self._loop
        if loop is None:
            return
        if not self._active():
            self._drain_passive()
            return
        with self._lock:
            if self._running is not None or self._refreshing:
                return
            now = self._mono()
            moved: set[int] = set()
            while self._queue:
                entry = self._queue[0]
                if entry.ticket is not None and entry.ticket.done:
                    self._queue.popleft()
                    continue
                if entry.not_before > now:
                    loop.call_later(entry.not_before - now, self._pump)
                    break
                if not self._known and (
                    self._refresh_failed_at is None or now - self._refresh_failed_at > 5.0
                ):
                    self._refreshing = True
                    loop.create_task(self._refresh_then_pump())
                    break
                if entry.kind != "switch" and self._known and self._stale(now):
                    self._refreshing = True
                    loop.create_task(self._refresh_then_pump())
                    break
                if entry.kind == "background":
                    waiting = any(e.interactive for e in list(self._queue)[1:])
                    if waiting and id(entry) not in moved:
                        # a person's call goes first (CHAT-FAIL-10, CHAT-MODEL-28)
                        self._queue.popleft()
                        last = max(i for i, e in enumerate(self._queue) if e.interactive)
                        self._queue.insert(last + 1, entry)
                        moved.add(id(entry))
                        continue
                    if waiting or any(t.interactive for t in self._leases.values()):
                        break  # scheduled work waits while a person's call runs
                if entry.model == "":  # unload everything
                    needs = not (self._known and self._loaded is None)
                else:
                    needs = not (self._known and self._loaded == entry.model)
                if not needs:
                    self._queue.popleft()
                    if entry.kind == "switch":
                        assert entry.switch is not None
                        self._end(entry.switch, "ready")
                    else:
                        self._grant(entry)
                    continue
                if self._leases:
                    break  # the switch waits for the running turns (CHAT-MODEL-9)
                if entry.kind == "switch":
                    self._queue.popleft()
                    job = entry
                else:
                    # the turn stays at the head and runs once its model is in
                    rec = self._new_switch(
                        entry.model,
                        entry.requester_id,
                        "turn" if entry.kind == "turn" else "scheduled",
                        self._now(),
                    )
                    job = _Entry(
                        kind="switch",
                        model=entry.model,
                        requester_id=entry.requester_id,
                        switch=rec,
                    )
                    if entry.ticket is not None:
                        entry.ticket.switch_id = rec.id
                        entry.ticket.put({"type": "switch", "switch": self.view(rec)})
                task = loop.create_task(self._switch(job))
                running = _Running(entry=job, task=task)
                self._running = running
                task.add_done_callback(lambda _t, r=running: self._switch_done(r))
                break
            self._announce_waits()

    def _stale(self, now: float) -> bool:
        after = self._settings().refresh_after_seconds
        return self._last_ps is None or now - self._last_ps > after

    def _grant(self, entry: _Entry) -> None:
        ticket = entry.ticket
        assert ticket is not None
        ticket.status = "granted"
        ticket.granted_at = self._mono()
        self._leases[ticket.id] = ticket
        self._waits[0] += ticket.granted_at - ticket.created
        self._waits[1] += 1

    def _announce_waits(self) -> None:
        """Tell each waiting ticket and switch its place (CHAT-MODEL-25)."""
        turn = self.median_turn_seconds()
        for position, entry in enumerate(self._queue, start=1):
            ticket = entry.ticket
            if ticket is None or entry.switch is not None:
                continue
            ahead = list(self._queue)[: position - 1]
            others = any(
                t.requester_id != entry.requester_id for t in self._leases.values()
            ) or any(e.requester_id != entry.requester_id for e in ahead)
            wait = round(
                (turn if self._leases else 0.0)
                + sum(
                    (self.estimate(e.model) or 30.0) if e.kind == "switch" else turn for e in ahead
                )
            )
            key = (position, others, wait)
            if ticket._last_wait == key:
                continue
            ticket._last_wait = key
            ticket.put(
                {
                    "type": "wait",
                    "position": position,
                    "model": entry.model,
                    "loaded": self._loaded if self._known else None,
                    "others": others,
                    "wait_seconds": wait,
                }
            )

    async def _refresh_then_pump(self) -> None:
        try:
            await self._refresh(bound=self._settings().probe_timeout_seconds)
        finally:
            with self._lock:
                self._refreshing = False
            self._pump()

    async def _refresh(self, *, bound: float) -> bool:
        """Read ``/api/ps`` into the slot's view (CHAT-MODEL-19). False when
        it did not answer."""
        try:
            loaded = await asyncio.wait_for(self._server().loaded(bound=bound), bound + 0.5)
        except NotOllama:
            with self._lock:
                self._passive_until = self._mono() + 300.0
                self._known = False
            return False
        except (ServerProblem, TimeoutError, Exception) as exc:
            with self._lock:
                self._refresh_failed_at = self._mono()
                self._known = False
            _log.warning("assistant.slot_refresh_failed", error=str(exc))
            return False
        self._seen(loaded)
        return True

    def _seen(self, loaded: list[LoadedModel]) -> None:
        with self._lock:
            self._known = True
            self._refresh_failed_at = None
            self._last_ps = self._mono()
            self._placement = {m.name: m for m in loaded}
            names = [m.name for m in loaded]
            if self._loaded in names:
                pass
            else:
                self._loaded = names[0] if names else None
            self._two_models = len(names) > 1
            self._probe_ok(clear_stuck=True)

    def _probe_ok(self, *, clear_stuck: bool = False) -> None:
        self._probe_ok_at = self._mono()
        self._probe_failed_since = None
        self._clear_incident("down")
        if clear_stuck and self._stuck:
            self._stuck = None
            self._clear_incident("stuck")

    def _probe_failed(self) -> None:
        if self._probe_failed_since is None:
            self._probe_failed_since = self._mono()
        if self._mono() - self._probe_failed_since >= self._settings().down_after_seconds:
            self._incident(
                "down",
                "The assistant's model server is down",
                "It has not answered for 2 minutes. Check the Ollama server task.",
            )

    async def _probe_only(self) -> None:
        try:
            bound = self._settings().probe_timeout_seconds
            version = await asyncio.wait_for(self._server().version(bound=bound), bound + 0.5)
        except NotOllama:
            with self._lock:
                self._passive_until = self._mono() + 300.0
            return
        except Exception:
            with self._lock:
                self._probe_failed()
            return
        with self._lock:
            self._version = version
            self._probe_ok()

    # ---- incidents -----------------------------------------------------------------------

    def _incident(self, key: str, title: str, body: str) -> None:
        """Tell admins once per incident (CHAT-MODEL-13, -34). The notice is
        a state write and callers may hold the lock, so the writer thread
        sends it (P49)."""
        if key in self._incidents:
            return
        self._incidents.add(key)
        _log.warning("assistant.model_incident", incident=key, message=body)
        self._write(self._send_notice, key, title, body)

    def _send_notice(self, key: str, title: str, body: str) -> None:
        if self._notify is None:
            return
        try:
            self._notify(key, title, body)
        except Exception as exc:
            _log.warning("assistant.model_incident_notify_failed", error=str(exc))

    def _clear_incident(self, key: str) -> None:
        self._incidents.discard(key)

    # ---- switch records -------------------------------------------------------------------

    def _new_switch(
        self, model: str, requester_id: str | None, reason: SwitchReason, now: datetime
    ) -> SwitchRecord:
        rec = SwitchRecord(
            id=f"msw_{secrets.token_hex(8)}",
            requester_id=requester_id,
            reason=reason,
            from_model=self._loaded if self._known else None,
            to_model=model,
            status="waiting",
            created_at=now,
            phases={"waiting": now},
        )
        self._switches[rec.id] = rec
        if len(self._switches) > 500:  # keep memory bounded: the store has them all
            for old in [k for k, v in self._switches.items() if not v.open][:100]:
                self._switches.pop(old, None)
        self._save_and_publish(rec)
        return rec

    def _phase(self, rec: SwitchRecord, status: SwitchStatus) -> None:
        with self._lock:
            rec.status = status
            rec.phases[status] = self._now()
        self._save_and_publish(rec)

    def _end(
        self,
        rec: SwitchRecord,
        status: SwitchStatus,
        *,
        code: str | None = None,
        message: str | None = None,
        detail: str | None = None,
    ) -> None:
        with self._lock:
            rec.status = status
            now = self._now()
            rec.phases[status] = now
            rec.finished_at = now
            rec.error_code = code
            rec.error = message
            rec.error_detail = detail
            self._outcomes[status] = self._outcomes.get(status, 0) + 1
            if "loading" in rec.phases or "unloading" in rec.phases:
                self._ended.append((self._mono(), status))
        self._save_and_publish(rec)

    def _write(self, fn: Callable[..., None], *args: Any) -> None:
        """Run a state write on the writer thread, in the order asked."""
        try:
            self._saver.submit(fn, *args)
        except RuntimeError:  # the slot stopped: write it here
            fn(*args)

    def _save_and_publish(self, rec: SwitchRecord) -> None:
        self._write(self._store.save, _copy(rec))
        event = {"type": "switch", "switch": self.view(rec)}
        self._publish(event)
        with self._lock:
            entries = list(self._queue)
            if self._running is not None:
                entries.append(self._running.entry)
        for entry in entries:
            ticket = entry.ticket
            if (
                ticket is not None
                and not ticket.done
                and (ticket.switch_id == rec.id or entry.model == rec.to_model)
            ):
                ticket.put(event)

    # ---- one switch (slot thread) ------------------------------------------------------------

    async def _switch(self, entry: _Entry) -> None:
        rec = entry.switch
        assert rec is not None
        running = self._running
        assert running is not None
        try:
            await self._steps(entry, rec, running)
        except asyncio.CancelledError:
            self._cancelled(entry, rec, running)
        except Exception as exc:  # a bug: end the switch, keep the slot alive
            _log.error("assistant.switch_crashed", switch_id=rec.id, error=str(exc))
            self._fail(entry, rec, "server_error", "The model switch failed", str(exc))
            await self._refresh(bound=self._settings().probe_timeout_seconds)

    def _switch_done(self, running: _Running) -> None:
        """The switch task ended, however it ended (a task cancelled before
        it started never runs its body): end its record, free the slot."""
        rec = running.entry.switch
        if rec is not None and rec.open:
            self._cancelled(running.entry, rec, running)
        with self._lock:
            if self._running is running:
                self._running = None
        self._pump()

    def _fail(
        self,
        entry: _Entry,
        rec: SwitchRecord,
        code: str,
        message: str,
        detail: str | None = None,
        *,
        retry_in: float | None = None,
        hint: str | None = None,
    ) -> None:
        if retry_in is not None:
            rec.retry_at = self._now() + timedelta(seconds=retry_in)
        rec.admin_hint = hint
        self._end(rec, "failed", code=code, message=message, detail=detail)
        with self._lock:
            # the turns that needed this model fail with it
            for e in [entry, *self._queue]:
                if (
                    e.ticket is not None
                    and e.model == rec.to_model
                    and e.ticket.status == "waiting"
                ):
                    e.ticket.status = "failed"
                    e.ticket.switch_id = rec.id
                    e.ticket.error_code = code
                    e.ticket.error = message
                    e.ticket.retry_in_seconds = retry_in
                    e.ticket.put({"type": "switch", "switch": self.view(rec)})
            for e in list(self._queue):
                if e.ticket is not None and e.ticket.status == "failed":
                    self._queue.remove(e)

    def _cancelled(self, entry: _Entry, rec: SwitchRecord, running: _Running) -> None:
        superseded = running.superseded
        self._end(
            rec,
            "cancelled",
            code="superseded" if superseded else "cancelled",
            message="Replaced by a newer pick" if superseded else "Switch cancelled",
        )
        with self._lock:
            for e in [entry, *self._queue]:
                t = e.ticket
                if t is not None and t.status == "waiting" and t.switch_id == rec.id:
                    t.status = "cancelled"
                    t.error_code = "cancelled"
                    t.error = "Switch cancelled"
                    t.put({"type": "switch", "switch": self.view(rec)})
            self._queue = deque(e for e in self._queue if e.ticket is None or not e.ticket.done)
            self._known = False  # whatever was half loaded: read it again
            self._refresh_failed_at = None
            back = rec.from_model
            if running.unloaded and not superseded and entry.restore and back:
                estimate = self.estimate(back)
                about = f"about {estimate:g} s" if estimate else "up to a minute"
                fallback = self._new_switch(back, rec.requester_id, "fallback", self._now())
                fallback.notice = f"{self._label(back)} was unloaded. Going back takes {about}"
                self._queue.appendleft(
                    _Entry(
                        kind="switch",
                        model=back,
                        requester_id=rec.requester_id,
                        switch=fallback,
                        restore=False,
                    )
                )
                self._save_and_publish(fallback)

    async def _bounded(self, coro: Coroutine[Any, Any, Any], bound: float) -> Any:
        """Run one server call within ``bound`` (plus a margin for the
        transport's own timeout), as a :class:`ServerTimeout` past it."""
        try:
            return await asyncio.wait_for(coro, bound + 1.0)
        except TimeoutError as exc:
            raise ServerTimeout(f"no answer within {bound:g} s") from exc

    async def _steps(self, entry: _Entry, rec: SwitchRecord, running: _Running) -> None:
        s = self._settings()
        server = self._server()
        target = rec.to_model
        label = self._label(target)
        # 1. reachability: nothing is unloaded when the server is down (CHAT-MODEL-12)
        try:
            version = await self._bounded(
                server.version(bound=s.probe_timeout_seconds), s.probe_timeout_seconds
            )
        except NotOllama as exc:
            with self._lock:
                self._passive_until = self._mono() + 300.0
            self._release_all_for_passive()
            self._fail(
                entry, rec, "not_managed", "This model server loads models by itself", exc.detail
            )
            return
        except ServerProblem as exc:
            with self._lock:
                self._probe_failed()
            wait = self._next_retry(rec)
            message = (
                f"The model server is not answering. Retrying in {round(wait)} s"
                if wait is not None
                else "The model server is not answering"
            )
            self._fail(entry, rec, "unreachable", message, exc.detail, retry_in=wait)
            return
        with self._lock:
            self._version = version
            self._probe_ok()
            self._retries.pop(rec.id, None)
        # 2. a stuck server gets no further load until /api/ps answers (CHAT-MODEL-13)
        if self._stuck is not None and not await self._refresh(bound=s.probe_timeout_seconds):
            self._stuck_fail(entry, rec, "the server still does not list its models")
            return
        # 3. the gates: paused, a recent failed load
        now = self._now()
        if self._paused_until is not None and self._paused_until > now:
            self._fail(
                entry,
                rec,
                "paused",
                "Model switching is paused after repeated failures. "
                f"Try again in {_wait_text(self._paused_until, now)}",
            )
            return
        until = self._cooldown.get(target)
        if target and until is not None and until > now:
            self._fail(
                entry,
                rec,
                "load_failed_recently",
                f"{label} could not load a few minutes ago. Try again in {_wait_text(until, now)}",
            )
            return
        # 4. installed? (CHAT-MODEL-14), with its size for the memory check
        size = 0
        if target:
            try:
                installed = await self._installed_models(server, s)
            except ServerProblem as exc:
                self._stuck_fail(entry, rec, f"/api/tags: {exc.detail}")
                return
            found = installed.get(target)
            if found is None:
                self._fail(
                    entry,
                    rec,
                    "not_installed",
                    f"{label} is not installed on the server",
                    hint=f"Run: ollama pull {target}",
                )
                return
            size = found.size
            # 5. memory (CHAT-MODEL-16): never unload for a load that cannot fit
            check = self._check_memory()
            free = self._free_ram() if check else None
            gpu = await self._gpu_after_unload(target, s.probe_timeout_seconds) if check else None
            need = size + int(s.memory_margin_gb * _GB)
            if free is not None and size and free < need:
                detail = f"free {free / _GB:.1f} GB, needs {need / _GB:.1f} GB"
                if gpu is not None:
                    detail += f", GPU free after the unload {gpu / _GB:.1f} GB"
                self._fail(
                    entry,
                    rec,
                    "low_memory",
                    f"Not enough free memory on the server to load {label}. "
                    "Try again in a few minutes",
                    detail,
                )
                return
            if gpu is not None and size > gpu:
                # it loads, partly on the processor: say so before it starts
                _log.info(
                    "assistant.model_spills_to_cpu",
                    model=target,
                    size_gb=round(size / _GB, 1),
                    gpu_free_gb=round(gpu / _GB, 1),
                )
                rec.notice = (
                    f"{label} does not fit in the free GPU memory, "
                    "so part of it runs on the processor and answers more slowly"
                )
        # 6. what is loaded now. Ollama answers /api/ps only once a load
        # another client started (a warm-up) ends: wait for it like our own
        # load, within the load bound, before calling the server stuck (P49)
        try:
            loaded = await self._bounded(
                server.loaded(bound=s.probe_timeout_seconds), s.probe_timeout_seconds
            )
        except ServerTimeout:
            self._phase(rec, "loading")
            try:
                loaded = await self._bounded(
                    server.loaded(bound=s.load_timeout_seconds), s.load_timeout_seconds
                )
            except ServerProblem as exc:
                self._stuck_fail(entry, rec, f"/api/ps during a load: {exc.detail}")
                return
        except ServerProblem as exc:
            self._stuck_fail(entry, rec, f"/api/ps: {exc.detail}")
            return
        self._seen(loaded)
        names = [m.name for m in loaded]
        if target and names == [target]:
            rec.placement = _placement(loaded[0])
            self._end(rec, "ready")
            return
        # 7. unload the others (CHAT-MODEL-6: 15 s)
        others = [n for n in names if n != target]
        if others:
            self._phase(rec, "unloading")
            running.unloaded = True
            try:
                for name in others:
                    await self._bounded(
                        server.unload(name, bound=s.unload_timeout_seconds),
                        s.unload_timeout_seconds,
                    )
                left = await self._wait_unloaded(server, others, s.unload_timeout_seconds)
            except ServerProblem as exc:
                self._stuck_fail(entry, rec, f"unload: {exc.detail}")
                return
            if left:
                self._stuck_fail(entry, rec, f"still loaded after the unload: {left}")
                return
            with self._lock:
                self._loaded = target if target in names else None
                self._placement = {k: v for k, v in self._placement.items() if k not in others}
        if not target:  # unload everything (admin)
            self._end(rec, "ready")
            return
        if target in names:  # it was loaded next to another one
            await self._refresh(bound=s.probe_timeout_seconds)
            self._end(rec, "ready")
            return
        # 8. load (CHAT-MODEL-6: load_timeout_seconds, default 240 s). Past
        # the bound the load goes on (Ollama aborts a load whose client
        # leaves), so a slow disk is "still loading", not a stuck server.
        self._phase(rec, "loading")
        running.unloaded = True
        self._schedule_slow_notice(rec)
        started = self._mono()
        try:
            await self._bounded(
                server.load(target, bound=s.load_timeout_seconds), s.load_timeout_seconds
            )
        except OutOfMemory as exc:
            await self._out_of_memory(entry, rec, exc.detail)
            return
        except ModelMissing as exc:
            self._fail(
                entry,
                rec,
                "not_installed",
                f"{label} is not installed on the server",
                exc.detail,
                hint=f"Run: ollama pull {target}",
            )
            await self._refresh(bound=s.probe_timeout_seconds)
            return
        except LoadRejected as exc:
            await self._rejected(entry, rec, exc.detail)
            return
        except ServerTimeout as exc:
            if server.loading_since(target) is not None:
                self._fail(
                    entry,
                    rec,
                    "load_slow",
                    f"{label} is still loading on the server (a busy disk is slow). "
                    "Try again in a minute",
                    f"load: {exc.detail}",
                    retry_in=30.0,
                )
                return
            self._count_failure()
            self._stuck_fail(entry, rec, f"load: {exc.detail}")
            return
        except ServerUnreachable as exc:
            self._fail(entry, rec, "unreachable", "The model server stopped answering", exc.detail)
            await self._refresh(bound=s.probe_timeout_seconds)
            return
        load_seconds = round(self._mono() - started, 1)
        # 9. warm up (30 s)
        self._phase(rec, "warming")
        try:
            await self._bounded(
                server.warm(target, bound=s.warmup_timeout_seconds), s.warmup_timeout_seconds
            )
        except OutOfMemory as exc:
            await self._out_of_memory(entry, rec, exc.detail)
            return
        except ServerTimeout as exc:
            self._stuck_fail(entry, rec, f"warm-up: {exc.detail}")
            return
        except ServerProblem as exc:
            await self._rejected(entry, rec, f"warm-up: {exc.detail}")
            return
        # 10. check what the server holds now (CHAT-MODEL-18, -20)
        try:
            after = await self._bounded(
                server.loaded(bound=s.probe_timeout_seconds), s.probe_timeout_seconds
            )
        except ServerProblem:
            after = [LoadedModel(target, 0, 0)]
        extra = [m.name for m in after if m.name != target]
        for name in extra:
            with contextlib.suppress(ServerProblem, TimeoutError):
                await self._bounded(
                    server.unload(name, bound=s.unload_timeout_seconds), s.unload_timeout_seconds
                )
        if extra:
            left = await self._wait_unloaded(server, extra, s.unload_timeout_seconds)
            if left:
                self._incident(
                    "two_models",
                    "Two assistant models are loaded",
                    "Check OLLAMA_MAX_LOADED_MODELS=1 on the Ollama server.",
                )
            after = [m for m in after if m.name not in extra or m.name in left]
        self._seen(after)
        mine = next((m for m in after if m.name == target), None)
        with self._lock:
            self._loaded = target
            self._known = True
            rec.load_seconds = load_seconds
            rec.placement = _placement(mine) if mine and mine.size else None
            self._loads.setdefault(target, deque(maxlen=s.estimate_loads)).append(load_seconds)
        if rec.placement == "cpu":
            self._incident(
                "no_gpu",
                "The assistant's model runs without a GPU",
                "Restart the Ollama server task once memory is free.",
            )
        elif rec.placement == "gpu":
            self._clear_incident("no_gpu")
        self._end(rec, "ready")

    def _release_all_for_passive(self) -> None:
        with self._lock:
            for e in list(self._queue):
                if e.ticket is not None:
                    self._queue.remove(e)
                    self._grant(e)

    def _drain_passive(self) -> None:
        """Not managing loads (another server, or mode off): turns go
        straight on, waiting switches end."""
        with self._lock:
            entries = list(self._queue)
            self._queue.clear()
        for e in entries:
            if e.ticket is not None:
                with self._lock:
                    self._grant(e)
            elif e.switch is not None and e.switch.open:
                self._end(
                    e.switch,
                    "failed",
                    code="not_managed",
                    message="This model server loads models by itself",
                )

    async def _installed_models(
        self, server: ModelServer, s: ModelSlotSettings
    ) -> dict[str, InstalledModel]:
        cached = self._installed
        if cached is not None and self._mono() - cached[0] < s.tags_cache_seconds:
            return cached[1]
        models = await self._bounded(
            server.installed(bound=s.probe_timeout_seconds), s.probe_timeout_seconds
        )
        found = {m.name: m for m in models}
        with self._lock:
            self._installed = (self._mono(), found)
        return found

    async def _wait_unloaded(
        self, server: ModelServer, names: list[str], bound: float
    ) -> list[str]:
        """Poll ``/api/ps`` until ``names`` are gone; the ones left."""
        deadline = self._mono() + bound
        left = list(names)
        while True:
            loaded = await self._bounded(server.loaded(bound=bound), bound)
            present = {m.name for m in loaded}
            left = [n for n in names if n in present]
            if not left or self._mono() >= deadline:
                return left
            await asyncio.sleep(0.25)

    def _schedule_slow_notice(self, rec: SwitchRecord) -> None:
        """Publish the switch again when the load passes the slow mark, so
        the strip adds "Taking longer than usual" (CHAT-MODEL-5)."""
        loop = self._loop
        if loop is None:
            return
        threshold = _slow_after(self.estimate(rec.to_model))

        def again() -> None:
            if rec.status == "loading":
                self._publish({"type": "switch", "switch": self.view(rec)})

        loop.call_later(threshold, again)

    async def _gpu_after_unload(self, target: str, bound: float) -> int | None:
        """GPU memory free once the other models are unloaded: free now plus
        what they hold on the GPU, or None when no reading came in time."""
        reader = self._free_gpu
        if reader is None:
            return None
        try:
            free = await asyncio.wait_for(asyncio.to_thread(reader), max(bound, 3.0))
        except Exception as exc:  # no reading never blocks a switch (P49)
            _log.info("assistant.gpu_reading_failed", error=type(exc).__name__)
            return None
        if free is None:
            return None
        with self._lock:
            held = sum(m.size_vram for n, m in self._placement.items() if n != target)
        return free + held

    def _check_memory(self) -> bool:
        mode = self._settings().memory_check
        if mode == "off":
            return False
        if mode == "on":
            return True
        return _is_loopback(self._cfg().base_url or "")

    def _next_retry(self, rec: SwitchRecord) -> float | None:
        """Seconds to the next automatic retry of a switch the server did not
        answer, or None once it has retried long enough (CHAT-MODEL-12)."""
        if rec.reason not in ("pick", "warm", "admin"):
            return None
        s = self._settings()
        with self._lock:
            count, first = self._retries.get(rec.id, (0, self._mono()))
            if self._mono() - first > s.retry_for_minutes * 60:
                self._retries.pop(rec.id, None)
                return None
            wait = s.retry_seconds[min(count, len(s.retry_seconds) - 1)]
            self._retries[rec.id] = (count + 1, first)
        loop = self._loop
        if loop is not None:
            loop.call_later(wait, lambda: self._auto_retry(rec))
        return wait

    def _drop_retry(self, switch_id: str) -> None:
        """Under the lock: a failed switch is not tried again by itself."""
        self._retries.pop(switch_id, None)
        rec = self._switches.get(switch_id)
        if rec is not None and rec.status == "failed":
            rec.retry_at = None

    def _chose_another_since(self, rec: SwitchRecord) -> bool:
        """The person picked, or sent a message on, another model after
        ``rec``, whether that switch still waits or is done."""
        if rec.requester_id is None:
            return False
        later = False
        for other in self._switches.values():  # in the order they were asked for
            if other is rec:
                later = True
            elif (
                later
                and other.requester_id == rec.requester_id
                and other.reason in ("pick", "turn", "admin")
                and other.to_model != rec.to_model
            ):
                return True
        return False

    def _auto_retry(self, rec: SwitchRecord) -> None:
        with self._lock:
            if rec.id not in self._retries or rec.retry_at is None:
                return  # cancelled, or a newer pick took its place
            if self._chose_another_since(rec):
                self._drop_retry(rec.id)
                return
            rec.retry_at = None
            rec.status = "waiting"
            rec.finished_at = None
            rec.error_code = rec.error = rec.error_detail = None
            rec.phases["waiting"] = self._now()
            self._queue.append(
                _Entry(kind="switch", model=rec.to_model, requester_id=rec.requester_id, switch=rec)
            )
        self._save_and_publish(rec)
        self._pump()

    def _stuck_fail(self, entry: _Entry, rec: SwitchRecord, detail: str) -> None:
        """Version answers but a list, unload or load does not (CHAT-MODEL-13)."""
        with self._lock:
            self._stuck = detail
            self._known = False
        self._incident(
            "stuck",
            "The assistant's model server is stuck",
            "It answers but does not load or list models. Restart the Ollama server task.",
        )
        self._fail(
            entry, rec, "stuck", "The model server is stuck. Your admin has been told", detail
        )

    def _count_failure(self) -> None:
        """A failed load; enough of them pause switching (CHAT-MODEL-17)."""
        s = self._settings()
        now = self._mono()
        with self._lock:
            self._failures.append(now)
            window = s.failure_window_minutes * 60
            while self._failures and now - self._failures[0] > window:
                self._failures.popleft()
            if len(self._failures) >= s.pause_after_failures:
                self._paused_until = self._now() + timedelta(minutes=s.pause_minutes)
                self._failures.clear()
                self._incident(
                    "paused",
                    "Assistant model switching is paused",
                    f"{s.pause_after_failures} loads failed within "
                    f"{s.failure_window_minutes:g} minutes.",
                )

    async def _rejected(self, entry: _Entry, rec: SwitchRecord, detail: str) -> None:
        """The server would not load the model (CHAT-MODEL-15): no new try
        for a while, then the server default loads once."""
        s = self._settings()
        target = rec.to_model
        until = self._now() + timedelta(minutes=s.failed_load_cooldown_minutes)
        with self._lock:
            self._cooldown[target] = until
        self._count_failure()
        self._fail(
            entry,
            rec,
            "load_rejected",
            f"{self._label(target)} could not load. The model file may be damaged",
            detail,
        )
        await self._refresh(bound=s.probe_timeout_seconds)
        self._fallback(entry, rec)

    async def _out_of_memory(self, entry: _Entry, rec: SwitchRecord, detail: str) -> None:
        """Out of memory (CHAT-MODEL-17): unload everything, wait, then load
        the server default once. When another program holds the GPU
        (CHAT-FAIL-22) the turn hears so with a retry time, and nothing loads
        until then: the default would not fit either."""
        s = self._settings()
        server = self._server()
        busy = await self._gpu_busy(server, s)
        self._count_failure()
        if busy:
            until = self._now() + timedelta(seconds=s.gpu_busy_retry_seconds)
            with self._lock:
                self._cooldown[rec.to_model] = until
            self._fail(
                entry,
                rec,
                "gpu_busy",
                "The GPU is busy with another program",
                detail,
                retry_in=s.gpu_busy_retry_seconds,
            )
        else:
            self._fail(
                entry,
                rec,
                "out_of_memory",
                f"The server ran out of memory while loading {self._label(rec.to_model)}",
                detail,
            )
        with contextlib.suppress(Exception):
            loaded = await self._bounded(
                server.loaded(bound=s.probe_timeout_seconds), s.probe_timeout_seconds
            )
            for m in loaded:
                with contextlib.suppress(Exception):
                    await self._bounded(
                        server.unload(m.name, bound=s.unload_timeout_seconds),
                        s.unload_timeout_seconds,
                    )
        await self._refresh(bound=s.probe_timeout_seconds)
        if not busy:
            self._fallback(entry, rec, settle=s.oom_settle_seconds)

    async def _gpu_busy(self, server: ModelServer, s: ModelSlotSettings) -> bool:
        """Other programs than the model server hold at least
        ``gpu_busy_mb`` of GPU memory (CHAT-FAIL-22). Unknown is not busy."""
        if self._gpu_used is None or not self._check_memory():
            return False  # no reading, or a model server on another machine
        try:
            used = await asyncio.to_thread(self._gpu_used)
            loaded = await self._bounded(
                server.loaded(bound=s.probe_timeout_seconds), s.probe_timeout_seconds
            )
        except Exception:  # no reading: the out of memory answer stands
            return False
        held = sum(m.size_vram for m in loaded)
        others = others_mb(used, held)
        return others is not None and others >= s.gpu_busy_mb

    def _fallback(self, entry: _Entry, rec: SwitchRecord, *, settle: float = 0.0) -> None:
        """Load the server default once after a failed load. A fallback that
        fails starts no other, and nothing loads while switching is paused."""
        if rec.reason == "fallback":
            return
        target = self._default_model()
        if target == rec.to_model:
            target = rec.from_model or ""
        with self._lock:
            if not target or (self._known and self._loaded == target):
                return
            if self._paused_until is not None and self._paused_until > self._now():
                return
            back = self._new_switch(target, None, "fallback", self._now())
            self._queue.appendleft(
                _Entry(
                    kind="switch",
                    model=target,
                    requester_id=None,
                    switch=back,
                    not_before=self._mono() + settle,
                    restore=False,
                )
            )


# ---- helpers ------------------------------------------------------------------------------


def _ollama_server(config: AssistantConfig) -> ModelServer:
    return OllamaServer(
        config.base_url or "",
        num_ctx=config.num_ctx,
        keep_alive=config.keep_alive,
        api_key=AssistantConfig.api_key(),
    )


def _placement(model: LoadedModel) -> Placement:
    if model.size_vram <= 0:
        return "cpu"
    if model.size_vram < model.size:
        return "partial"
    return "gpu"


def _slow_after(estimate: float | None) -> float:
    """The load time past which a switch counts as slow (CHAT-MODEL-5)."""
    if estimate is None:
        return _SLOW_WITHOUT_ESTIMATE
    return max(_SLOW_FLOOR_SECONDS, 2 * estimate)


def _wait_text(until: datetime, now: datetime) -> str:
    """``4 minutes``: how long until ``until``. Everyone shares the slot, so
    its messages name a wait and never a clock time in one zone."""
    minutes = max(1, math.ceil((until - now).total_seconds() / 60))
    return "1 minute" if minutes == 1 else f"{minutes} minutes"


def _is_loopback(base_url: str) -> bool:
    host = urlsplit(base_url).hostname or ""
    if host in ("localhost", "host.docker.internal"):
        return host == "localhost"
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _copy(rec: SwitchRecord) -> SwitchRecord:
    return SwitchRecord(**{**rec.__dict__, "phases": dict(rec.phases)})
