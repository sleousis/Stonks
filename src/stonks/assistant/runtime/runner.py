"""The turn runner: turns run on the server, not in the request (design D2, D3).

:class:`AssistantRuntime` lives for the app's lifetime (started in the API
lifespan). Each turn is a task in its task group with its own cancel scope:

- a dropped connection never touches it; only :meth:`stop` cancels it
  (CHAT-FAIL-4, CHAT-FAIL-5);
- however it ends (answer, stop, error, deadline, a card), the end runs in
  a shielded scope: partial text kept, open tool calls answered
  ``cancelled`` (valid history, CHAT-FAIL-6), the turn row finished, the
  outcome and the terminal event written, the person's slot released and
  the next queued message started;
- a confirm card or a question ends the run at once (D5): the model and the
  slot are free while the person reads;
- before a restart (:meth:`AssistantRuntime.begin_drain`) a running turn gets
  a grace period, then stops before its next model call with a ``paused``
  event and is kept with what it needs to go on (REQ-OPS-CD-53).
"""

from __future__ import annotations

import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import anyio
from anyio.abc import TaskGroup

from stonks.assistant.chat_loop import (
    PAUSED_UPDATE,
    ChatTurn,
    SessionRevoked,
    TurnDeadline,
    TurnState,
)
from stonks.assistant.chat_store import ChatStore, TurnRow, now_iso
from stonks.assistant.errors import Failure, classify, detail, detail_with_fix
from stonks.assistant.errors import failure as failure_of
from stonks.assistant.events import ChatEvent
from stonks.assistant.model import ModelError
from stonks.assistant.runtime.eventlog import EventLog
from stonks.assistant.runtime.metrics import TurnMetrics
from stonks.assistant.runtime.scheduler import ModelScheduler, Priority
from stonks.logging import get_logger

_log = get_logger("stonks.assistant.runner")

#: Endings that hold the conversation's queue (R2.3): nothing starts by itself.
HOLD_FOR: dict[str, str] = {
    "awaiting_confirm": "card",
    "awaiting_input": "question",
    "stopped": "stopped",
}

#: Endings that wait for the person's answer.
WAITING = ("awaiting_confirm", "awaiting_input")
#: Endings a later run goes on from, for the same message: it must know what
#: this one read (CHAT-SAFE-5) and could not check (CHAT-TOOL-17).
GOES_ON = (*WAITING, "max_steps", "deadline", "length")

#: What an older client shows for a paused turn (the console has its own copy).
PAUSED_TEXT = "Paused for an update, continues by itself"

SWEEP_SECONDS = 30.0
FLUSH_SECONDS = 0.05


@dataclass
class TurnPlan:
    conversation_id: str
    owner_id: str
    turn_id: str
    kind: str
    user_message_id: int | None
    parent_id: int | None
    parent_turn_id: str | None = None
    extra: dict[str, Any] = field(default_factory=dict[str, Any])


#: Builds the turn's worker: ``(plan, emit, slot) -> (turn, cleanup)``.
TurnBuilder = Callable[
    [TurnPlan, Callable[[ChatEvent], None], Callable[[], Any]],
    Awaitable[tuple[ChatTurn, Callable[[], Awaitable[None]]]],
]
#: After a turn: ``(plan, state, ending)``, for grounding, outcome and drafts.
TurnFinisher = Callable[[TurnPlan, TurnState, str, Callable[[ChatEvent], None]], Awaitable[None]]
#: What a paused turn needs to go on after the restart (plain JSON).
PauseData = Callable[[TurnPlan, TurnState], dict[str, Any]]


@dataclass
class _Running:
    plan: TurnPlan
    scope: anyio.CancelScope
    stop_requested: bool = False
    done: anyio.Event = field(default_factory=anyio.Event)
    #: The turn's worker, once built (Stop reads whether a write runs).
    turn: ChatTurn | None = None
    #: "Send now" arrived: queued messages join at the next step boundary.
    steer_requested: bool = False
    #: Stopped so a steered message starts a new turn: the queue is not held.
    restart: bool = False
    #: Started while the app prepares to restart: kept, answered after it.
    held: bool = False
    #: The person was disabled or their session revoked (CHAT-SAFE-24).
    revoked: bool = False


#: A model slot hold for one model call: ``gate(owner_id, emit, conversation_id)``.
ModelGate = Callable[
    [str, Callable[[str, dict[str, Any]], None], str], AbstractAsyncContextManager[None]
]


class AssistantRuntime:
    def __init__(
        self,
        store: ChatStore,
        events: EventLog,
        *,
        scheduler: ModelScheduler | None = None,
        builder: TurnBuilder,
        finisher: TurnFinisher | None = None,
        on_idle: Callable[[str], None] | None = None,
        on_sweep: Callable[[], object] | None = None,
        structured_wait: Callable[[], float] = lambda: 600.0,
        pause_data: PauseData | None = None,
    ) -> None:
        self.store = store
        self.events = events
        self.scheduler = scheduler or ModelScheduler()
        #: Set by the service when a model slot manages the server: held
        #: around every model call, given the owner and the run's emitter.
        self.gate: ModelGate | None = None
        #: Set by the service: a turn's place in the model queue
        #: (CHAT-MKT-7). None: every chat turn is ``interactive``.
        self.priority_for: Callable[[TurnPlan], Priority] | None = None
        self._builder = builder
        self._finisher = finisher
        self.on_idle = on_idle
        #: Run with every event sweep: erases idle temporary chats (CHAT-PRIV-9).
        self.on_sweep = on_sweep
        self._structured_wait = structured_wait
        self._pause_data = pause_data
        #: Set by the service: whether the person behind a turn may still run
        #: it (account active, session not revoked). Read at the turn's next
        #: event, at most every :attr:`session_check_seconds` (CHAT-SAFE-24).
        self.session_alive: Callable[[TurnPlan], bool] | None = None
        self.session_check_seconds = 1.0
        #: Monotonic time from which running turns pause; None: no restart.
        self._pause_at: float | None = None
        self._tg: TaskGroup | None = None
        self._running: dict[str, _Running] = {}
        #: Set by the service: a running row that something else works on (the
        #: deprecated message route), so the sweep leaves it alone.
        self.runs_elsewhere: Callable[[TurnRow], bool] = lambda _turn: False
        #: Running rows with no task here that the last sweep saw.
        self._strays: set[str] = set()
        #: What finished turns add to ``GET /metrics`` (CHAT-OBS-4).
        self.metrics = TurnMetrics()

    # ---- lifetime ----------------------------------------------------------------

    @property
    def started(self) -> bool:
        return self._tg is not None

    @asynccontextmanager
    async def serve(self) -> AsyncIterator[AssistantRuntime]:
        from stonks.assistant.runtime.recovery import recover

        recover(self.store, self.events)
        async with anyio.create_task_group() as tg:
            self._tg = tg
            tg.start_soon(self._housekeeping)
            try:
                yield self
            finally:
                for running in list(self._running.values()):
                    running.scope.cancel()
                tg.cancel_scope.cancel()
        self._tg = None

    async def _housekeeping(self) -> None:
        last_sweep = 0.0
        while True:
            await anyio.sleep(FLUSH_SECONDS)
            try:
                self.events.flush_due()
                if time.monotonic() - last_sweep >= SWEEP_SECONDS:
                    last_sweep = time.monotonic()
                    self.sweep()
            except Exception as exc:  # never let housekeeping kill the runtime
                _log.warning("assistant.housekeeping_failed", error=type(exc).__name__)

    def sweep(self) -> None:
        """The housekeeping of every 30 s. One part that fails never keeps
        the others from running."""
        for part in (self._close_strays, self.events.sweep, self.on_sweep):
            if part is None:
                continue
            try:
                part()
            except Exception as exc:
                _log.warning("assistant.housekeeping_failed", error=type(exc).__name__)

    def _close_strays(self) -> None:
        """End every turn row that says running while no task works on it (its
        start or its end failed on a busy state file). One person has one
        running turn, so such a row would hold all their chats for ever. It
        is closed when a second sweep still sees it."""
        from stonks.assistant.runtime.recovery import close_turn

        seen = [
            t
            for t in self.store.running_turns()
            if t.id not in self._running and not self.runs_elsewhere(t)
        ]
        due = [t for t in seen if t.id in self._strays]
        self._strays = {t.id for t in seen}
        for turn in due:
            _log.error("assistant.turn_without_task", turn_id=turn.id)
            close_turn(self.store, self.events, turn, ending="interrupted")
            self._idle(turn.owner_id)

    def _idle(self, owner_id: str) -> None:
        """The person has no running turn: their next message may start."""
        if self.on_idle is None:
            return
        try:
            self.on_idle(owner_id)
        except Exception as exc:
            _log.warning("assistant.dispatch_failed", error=type(exc).__name__)

    # ---- turns -------------------------------------------------------------------

    def emit_for(self, conversation_id: str) -> Callable[[ChatEvent], None]:
        def emit(event: ChatEvent) -> None:
            self.events.append(conversation_id, event)

        return emit

    def is_running(self, turn_id: str) -> bool:
        return turn_id in self._running

    def plan_in(self, conversation_id: str) -> TurnPlan | None:
        """The plan of the turn that runs in this chat now."""
        plans = (r.plan for r in self._running.values())
        return next((p for p in plans if p.conversation_id == conversation_id), None)

    # ---- a restart (REQ-OPS-CD-53) -------------------------------------------------
    # Called from the drain's thread: they only read and set plain values.

    def begin_drain(self, grace_seconds: float) -> None:
        """The app wants to restart: turns running now may go on for
        ``grace_seconds``, then pause at their next step; a turn started from
        now on is kept for after the restart."""
        self._pause_at = time.monotonic() + max(0.0, grace_seconds)

    def lift_drain(self) -> None:
        self._pause_at = None

    @property
    def draining(self) -> bool:
        return self._pause_at is not None

    def live(self) -> list[str]:
        """The conversation of every turn running now."""
        return [r.plan.conversation_id for r in list(self._running.values())]

    def _pause_due(self, running: _Running) -> bool:
        at = self._pause_at
        return at is not None and (running.held or time.monotonic() >= at)

    def launch(self, plan: TurnPlan) -> None:
        """Start a turn whose row is already ``running``."""
        if self._tg is None:
            raise RuntimeError("the assistant runtime is not started")
        running = _Running(plan, anyio.CancelScope(), held=self.draining)
        self._running[plan.turn_id] = running
        self._tg.start_soon(self._run, running)

    def spawn(self, job: Callable[[], Awaitable[None]], name: str = "job") -> None:
        """Run a side job (a summary, a title) on the runtime; errors are logged."""
        if self._tg is None:
            raise RuntimeError("the assistant runtime is not started")

        async def guarded() -> None:
            try:
                await job()
            except Exception as exc:
                _log.warning("assistant.side_job_failed", job=name, error=type(exc).__name__)

        self._tg.start_soon(guarded)

    async def stop(self, turn_id: str, *, wait: bool = True) -> bool:
        """Stop a running turn (idempotent). False when it was not running.

        A ``stonks.stop_ack`` goes out first, with whether a change is still
        running (it finishes, then the turn stops), and the status says so.
        ``wait=False`` returns at once: the turn's RUN_FINISHED ends it."""
        running = self._running.get(turn_id)
        if running is None:
            return False
        if not running.stop_requested:
            running.stop_requested = True
            self._ack_stop(running)
        running.scope.cancel()
        if wait:
            with anyio.move_on_after(5):
                await running.done.wait()
        return True

    def _ack_stop(self, running: _Running) -> None:
        plan = running.plan
        writing = bool(running.turn is not None and running.turn.state.write_running)
        emit = self.emit_for(plan.conversation_id)
        try:
            emit(
                ChatEvent(
                    "stop_ack",
                    {"runId": plan.turn_id, "writeRunning": writing},
                    run_id=plan.turn_id,
                )
            )
            emit(
                ChatEvent(
                    "status",
                    {
                        "phase": "finishing_write" if writing else "stopping",
                        "startedAt": int(time.time() * 1000),
                    },
                    run_id=plan.turn_id,
                )
            )
        except Exception as exc:  # the stop itself never fails on the ack
            _log.warning("assistant.stop_ack_failed", error=type(exc).__name__)

    def steer(self, turn_id: str) -> str | None:
        """Queued messages should join the running turn ("send now").

        Returns ``"step"`` when they join at the turn's next step boundary,
        ``"restart"`` when the turn was writing its final answer with no
        tool pending (it stops and a new turn starts with them), or None
        when the turn is not running."""
        running = self._running.get(turn_id)
        if running is None or running.stop_requested:
            return None
        running.steer_requested = True
        turn = running.turn
        state = turn.state if turn is not None else None
        if state is not None and state.text_open and not state.open_calls:
            running.restart = True
            running.stop_requested = True
            self._ack_stop(running)
            running.scope.cancel()
            return "restart"
        return "step"

    def _take_steered(self, running: _Running, leaf_id: int | None) -> list[int]:
        """The queued messages of the chat as user rows of the running turn."""
        if not running.steer_requested:
            return []
        running.steer_requested = False
        plan = running.plan
        items = self.store.take_queue(plan.conversation_id, as_state="done")
        ids: list[int] = []
        parent = leaf_id
        emit = self.emit_for(plan.conversation_id)
        for item in items:
            mid = self.store.add_message(
                plan.conversation_id,
                "user",
                item.text,
                parent_id=parent,
                turn_id=plan.turn_id,
                client_message_id=item.client_message_id,
                attachments=item.attachment_ids,
                context_refs=item.context_refs,
            )
            ids.append(mid)
            emit(
                ChatEvent(
                    "user_message",
                    {
                        "messageId": mid,
                        "clientMessageId": item.client_message_id,
                        "parentId": parent,
                        "text": item.text,
                        "attachmentIds": list(item.attachment_ids),
                        "createdAt": int(time.time() * 1000),
                        "steered": True,
                    },
                )
            )
            parent = mid
        if items:
            self.emit_queue(plan.conversation_id)
        return ids

    async def wait(self, turn_id: str, wait_seconds: float = 10.0) -> None:
        running = self._running.get(turn_id)
        if running is not None:
            with anyio.move_on_after(wait_seconds):
                await running.done.wait()

    def _priority(self, plan: TurnPlan) -> Priority:
        if self.priority_for is None:
            return "interactive"
        try:
            return self.priority_for(plan)
        except Exception as exc:  # a failed lookup never holds the turn
            _log.warning("assistant.priority_failed", turn_id=plan.turn_id, error=str(exc))
            return "interactive"

    def _watched(
        self, running: _Running, emit: Callable[[ChatEvent], None]
    ) -> Callable[[ChatEvent], None]:
        """``emit`` that also checks, at the turn's events, that the person
        may still run it. A disabled account or a revoked session cancels
        the turn at once; it ends as ``session_revoked`` (CHAT-SAFE-24)."""
        last = [float("-inf")]

        def watched(event: ChatEvent) -> None:
            emit(event)
            check = self.session_alive
            if check is None or running.revoked:
                return
            now = time.monotonic()
            if now - last[0] < self.session_check_seconds:
                return
            last[0] = now
            try:
                alive = check(running.plan)
            except Exception as exc:  # the tool calls check again; never break a turn here
                _log.warning("assistant.session_check_failed", error=type(exc).__name__)
                return
            if not alive:
                _log.warning("assistant.session_revoked", turn_id=running.plan.turn_id)
                running.revoked = True
                running.scope.cancel()

        return watched

    async def _run(self, running: _Running) -> None:
        plan = running.plan
        emit = self._watched(running, self.emit_for(plan.conversation_id))

        def run_event(kind: str, data: dict[str, Any]) -> None:
            emit(ChatEvent(kind, data, run_id=plan.turn_id))  # type: ignore[arg-type]

        turn: ChatTurn | None = None
        cleanup: Callable[[], Awaitable[None]] | None = None
        failure: BaseException | None = None
        paused_early = False
        started = time.monotonic()

        @asynccontextmanager
        async def slot() -> AsyncIterator[None]:
            def position(ahead: int) -> None:
                run_event(
                    "status",
                    {"phase": "queued", "startedAt": int(time.time() * 1000), "ahead": ahead},
                )

            async with self.scheduler.slot(
                self._priority(plan), on_position=position, owner=plan.owner_id
            ):
                if self.gate is None:
                    yield
                else:  # the model slot: wait for this chat's model to load
                    async with self.gate(plan.owner_id, run_event, plan.conversation_id):
                        yield

        with running.scope:
            try:
                run_event(
                    "run_started",
                    {
                        "userMessageId": plan.user_message_id or 0,
                        "kind": plan.kind,
                        **({"parentRunId": plan.parent_turn_id} if plan.parent_turn_id else {}),
                    },
                )
                # An answered card still does its action now: the person said
                # yes to it now, not after the restart.
                if "resume" not in plan.extra and self._pause_due(running):
                    paused_early = True
                else:
                    turn, cleanup = await self._builder(plan, emit, slot)
                    running.turn = turn
                    turn.take_steered = lambda leaf: self._take_steered(running, leaf)
                    turn.pause_due = lambda: self._pause_due(running)
                    turn.give_way = lambda: running.steer_requested or self._pause_due(running)
                    await turn.run()
            except anyio.get_cancelled_exc_class():
                raise
            except Exception as exc:
                failure = exc
        if running.revoked and failure is None:
            failure = SessionRevoked()
        # the end of every turn, whatever happened: never cut short
        with anyio.CancelScope(shield=True):
            try:
                await self._finish(
                    plan, turn, running, failure, run_event, started, paused_early=paused_early
                )
            except Exception as exc:  # the end must never raise
                _log.error("assistant.finish_failed", turn_id=plan.turn_id, error=detail(exc))
                self._release(plan, "failed", "internal")
            finally:
                if cleanup is not None:
                    with anyio.move_on_after(5):
                        try:
                            await cleanup()
                        except Exception as exc:
                            _log.warning("assistant.cleanup_failed", error=type(exc).__name__)
                self._running.pop(plan.turn_id, None)
                running.done.set()
                self._idle(plan.owner_id)

    async def _finish(
        self,
        plan: TurnPlan,
        turn: ChatTurn | None,
        running: _Running,
        failure: BaseException | None,
        run_event: Callable[[str, dict[str, Any]], None],
        started: float,
        *,
        paused_early: bool = False,
    ) -> None:
        state = turn.state if turn is not None else TurnState(leaf_id=plan.parent_id)
        if paused_early:
            state.ending = PAUSED_UPDATE
        error: Failure | None = None
        error_detail: str | None = None
        if running.stop_requested and failure is None:
            ending = "stopped"
        elif failure is not None:
            if isinstance(failure, TurnDeadline):
                ending, error = "deadline", failure_of("turn_deadline")
            elif isinstance(failure, SessionRevoked):
                ending, error = "refused", failure_of("session_revoked")
            else:
                ending, error = "refused", classify(failure)
            error_detail = detail_with_fix(failure, error)
            # every failure is in the server log with its turn (CHAT-FAIL-33)
            _log.error(
                "assistant.turn_failed",
                turn_id=plan.turn_id,
                conversation_id=plan.conversation_id,
                code=error.code,
                error=detail(failure),
                model_error=isinstance(failure, ModelError),
            )
        else:
            ending = state.ending or "answered"
        if turn is not None:
            self._close_partial(turn, ending, error is not None)
            self._cancel_open_calls(turn)
        if error is not None:
            self._keep_error(plan, state, error)
        paused = ending == PAUSED_UPDATE
        after_update: dict[str, Any] | None = None
        if paused:
            after_update = {
                **(self._pause_data(plan, state) if self._pause_data is not None else {}),
                "parent_id": state.leaf_id,
            }
            self._keep_pause(plan, state)
        ttft_ms = int((state.first_token_at - started) * 1000) if state.first_token_at else None
        state.ttft_ms = ttft_ms
        if self._finisher is not None and turn is not None:
            try:
                with anyio.move_on_after(5):
                    await self._finisher(plan, state, ending, self.emit_for(plan.conversation_id))
            except Exception as exc:
                _log.warning("assistant.finisher_failed", error=type(exc).__name__)
        tps = (
            round(state.completion_tokens / (state.eval_ms / 1000), 2)
            if state.eval_ms and state.completion_tokens
            else None
        )
        status = "failed" if error else ("stopped" if ending == "stopped" else "done")
        if paused or ending in WAITING:
            status = "paused"
        self.store.finish_turn(
            plan.turn_id,
            status=status,
            outcome=ending,
            error_code=error.code if error else None,
            error_detail=error_detail,
            trace=state.trace,
            draft_ids=state.draft_ids,
            steps=state.steps,
            metrics={
                "ttft_ms": ttft_ms,
                "first_answer_seconds": state.first_answer_seconds,
                "load_ms": state.load_ms,
                "prompt_tokens": state.prompt_tokens or None,
                "completion_tokens": state.completion_tokens or None,
                "tokens_per_second": tps,
                "model_calls": state.model_calls,
                "tool_ms": state.tool_ms,
                "model_digest": state.model_digest,
                "claims_flagged": state.claims_flagged,
                **state.grounding_metrics,
            },
            flags={
                "stopped": ending == "stopped",
                "regenerate": plan.kind == "regenerate",
                "edit": plan.kind == "edit",
                "context_dropped": state.context_dropped,
                "attachment_hashes": self._attachment_hashes(plan),
                "context_truncated": state.context_truncated,
                **({"after_update": after_update} if after_update is not None else {}),
                **({"carried": state.carry_on()} if ending in GOES_ON else {}),
            },
        )
        self.metrics.record(
            ending,
            ttft_seconds=ttft_ms / 1000 if ttft_ms is not None else None,
            tokens_per_second=tps,
            load_seconds=state.load_ms / 1000 if state.load_ms is not None else None,
            answer_cut=ending == "length",
            history_cut=state.context_dropped > 0,
        )
        assistant_id = state.text_message_id or state.step_message_id
        usage = (
            turn.run_usage()
            if turn is not None
            else {"elapsedMs": int((time.monotonic() - started) * 1000), "modelCalls": 0}
        )
        if error is not None:
            body: dict[str, Any] = {
                "message": error.message,
                "code": error.code,
                "partialKept": bool(state.text.strip()),
                "usage": usage,
            }
            # the chat counts down and tries once more by itself; a retry that
            # fails the same way waits for a person, so it never loops (CHAT-FAIL-22)
            if error.retry_after_ms and not (error.code == "gpu_busy" and plan.kind == "retry"):
                body["retryAfterMs"] = error.retry_after_ms
            run_event("error", body)
        elif ending in WAITING:
            run_event(
                "interrupt",
                {
                    "interrupts": state.interrupts,
                    "ending": ending,
                    "assistantMessageId": assistant_id,
                    "usage": usage,
                },
            )
        else:
            if paused:
                run_event(
                    "paused",
                    {"runId": plan.turn_id, "resumeAfter": "update", "text": PAUSED_TEXT},
                )
            run_event(
                "done", {"ending": ending, "assistantMessageId": assistant_id, "usage": usage}
            )
        self.events.seal_run(plan.conversation_id, plan.turn_id)
        hold = HOLD_FOR.get(ending) or ("error" if error else None)
        if running.restart and ending == "stopped":
            hold = None  # stopped for a steered message: it starts next
        if state.draft_ids and hold is None and not paused:
            hold = "suggested_order"
        waiting = bool(self.store.queued(plan.conversation_id))
        if hold is not None and (waiting or hold in ("card", "question")):
            self.store.set_hold(plan.conversation_id, hold)
            self.emit_queue(plan.conversation_id)
        elif waiting:
            self.emit_queue(plan.conversation_id)

    def _keep_error(self, plan: TurnPlan, state: TurnState, f: Failure) -> None:
        """The error stays on the turn's answer (a new empty one if none), so
        a reload shows it too."""
        mid = state.text_message_id or state.step_message_id
        if mid is None:
            conv = self.store.conversation(plan.conversation_id)
            parent = (
                state.leaf_id
                if state.leaf_id is not None
                else (conv.active_leaf_id if conv else None)
            )
            mid = self.store.add_message(
                plan.conversation_id,
                "assistant",
                "",
                parent_id=parent,
                turn_id=plan.turn_id,
                status="failed",
            )
            state.step_message_id = mid
        self.store.update_message(mid, meta={"error": {"code": f.code, "message": f.message}})

    def _keep_pause(self, plan: TurnPlan, state: TurnState) -> None:
        """An empty answer that says the turn is paused, so a reload shows it
        too. It goes when the turn goes on (``ChatStore.settle_paused``)."""
        state.step_message_id = state.text_message_id = self.store.add_message(
            plan.conversation_id,
            "assistant",
            "",
            parent_id=state.leaf_id,
            turn_id=plan.turn_id,
            meta={"placeholder": True, "ending": PAUSED_UPDATE},
        )

    def _close_partial(self, turn: ChatTurn, ending: str, failed: bool) -> None:
        s = turn.state
        if s.reasoning_open and s.step_message_id is not None:
            turn.close_reasoning()
        if s.step_message_id is not None:
            status = {"stopped": "stopped", "deadline": "stopped"}.get(ending, "complete")
            if failed:
                status = "failed"
            msg = self.store.message(s.step_message_id)
            if msg is not None and msg.status in ("streaming",):
                self.store.update_message(s.step_message_id, content=s.text, status=status)
        if s.text_open and s.text_message_id is not None:
            s.text_open = False
            turn.emit("text_end", {"messageId": s.text_message_id})

    def _cancel_open_calls(self, turn: ChatTurn) -> None:
        """Every call the model made gets an answer (CHAT-FAIL-6)."""
        for call_id, name in list(turn.state.open_calls.items()):
            if any(i["toolCallId"] == call_id for i in turn.state.interrupts):
                continue  # a card waiting for the person stays open
            turn.cancel_call(call_id, name)

    def _attachment_hashes(self, plan: TurnPlan) -> list[str]:
        """SHA-256 of the files the person sent with the turn (CHAT-OBS-2)."""
        try:
            msg = (
                self.store.message(plan.user_message_id)
                if plan.user_message_id is not None
                else None
            )
            return self.store.attachment_hashes(msg.attachments) if msg is not None else []
        except Exception as exc:
            _log.warning("assistant.attachment_hashes_failed", error=type(exc).__name__)
            return []

    def _release(self, plan: TurnPlan, status: str, code: str) -> None:
        try:
            self.store.finish_turn(plan.turn_id, status=status, outcome="refused", error_code=code)
        except Exception as exc:
            _log.error("assistant.release_failed", error=type(exc).__name__)

    # ---- queue snapshots ------------------------------------------------------------

    def queue_snapshot(self, conversation_id: str) -> dict[str, Any]:
        conv = self.store.conversation(conversation_id)
        items = self.store.queued(conversation_id)
        hold = conv.queue_hold if conv else None
        out: list[dict[str, Any]] = []
        for item in items:
            state = "held" if hold else "queued"
            other = None
            if item.state == "starting":
                state = "starting"
            elif item.editing_until is not None and item.editing_until > utc_now():
                state = "waiting_edit"
            elif not hold:
                running = self.store.running_turn(item.owner_id)
                if running is not None and running.conversation_id != conversation_id:
                    other_conv = self.store.conversation(running.conversation_id)
                    state = "waiting_other_chat"
                    other = {
                        "id": running.conversation_id,
                        "title": other_conv.title if other_conv else "",
                    }
            entry: dict[str, Any] = {
                "id": item.id,
                "clientMessageId": item.client_message_id,
                "text": item.text,
                "attachmentIds": item.attachment_ids,
                "contextRefs": [
                    {
                        "kind": r.get("kind", ""),
                        "id": r.get("id", ""),
                        "label": r.get("label", r.get("id", "")),
                    }
                    for r in item.context_refs
                ],
                "state": state,
                "createdAt": int(datetime.fromisoformat(item.created_at).timestamp() * 1000),
            }
            if other is not None:
                entry["otherConversation"] = other
            out.append(entry)
        return {"conversationId": conversation_id, "items": out, "hold": hold}

    def emit_queue(self, conversation_id: str) -> None:
        self.events.append(
            conversation_id, ChatEvent("queue", self.queue_snapshot(conversation_id))
        )


def utc_now() -> str:
    return now_iso(datetime.now(UTC))
