"""One agentic chat turn (design sections 6.2 to 6.9).

The runner (:mod:`stonks.assistant.runtime.runner`) owns the turn's task,
its cancel scope and its ending; this module does the work inside: it calls
the model, streams text and reasoning, runs tools through the bridge as
the signed-in person, and stores every message on the conversation's
active branch. Everything it shows goes out as a
:class:`~stonks.assistant.events.ChatEvent` through ``emit``.

The model proposes, deterministic code decides (P-numbers in
docs/principles.md; safety in docs/assistant.md):

- only offered tools run; invalid JSON, a schema failure or an unoffered
  tool gets one tool error and the turn goes on (CHAT-TOOL-11);
- a write that is not a research write, or any write with Ask before any
  change on, waits for the person as a confirm card; the run ends at once
  and an answer starts a new run (D5);
- writes run in a shielded scope, so Stop never cuts one in half (CHAT-FAIL-8);
- the same call three times ends the turn (CHAT-TOOL-12), a repeating text
  stops the call (CHAT-FAIL-17), and every model call and tool call is time
  bounded (CHAT-FAIL-11, CHAT-FAIL-15).
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

import anyio

from stonks.assistant import catalog, widgets
from stonks.assistant.chat_store import ChatStore, MessageRow
from stonks.assistant.context import estimate_tokens, fit_history, shorten, tools_tokens
from stonks.assistant.errors import ModelTimeout
from stonks.assistant.events import ChatEvent
from stonks.assistant.guard import Gate
from stonks.assistant.markup import StreamSplitter, parse_tool_block
from stonks.assistant.model import (
    ChatMessage,
    ChatModel,
    ModelError,
    ModelTurn,
    ReasoningDelta,
    ToolCall,
    ToolSpec,
)
from stonks.assistant.privacy import arguments_hash
from stonks.assistant.prompt import PROMPT_VERSION, chat_system_prompt
from stonks.assistant.settings import AssistantConfig
from stonks.assistant.tools import ToolBridge, ToolInfo, ToolOutcome
from stonks.logging import get_logger

_log = get_logger("stonks.assistant.chat_loop")

Emit = Callable[[ChatEvent], None]
#: Waits for the model slot; called with a callback for the queue position.
SlotFactory = Callable[[], Any]
#: Raises when the person was disabled or the session revoked (CHAT-SAFE-24).
SessionCheck = Callable[[], Awaitable[None]]
#: ``(tool_call_id, tool) -> refusal``: counts one write against the person's
#: write rate (the envelope's freeze), or refuses it. None means go ahead.
WriteCheck = Callable[[str, str], str | None]
WRITE_CHECK_FAILED = "Not run: the safety check failed, so nothing was changed."

CANCELLED = {"ok": False, "error": "cancelled"}
NOT_OFFERED = "Not run: the tool {name!r} is not available in this chat."
BAD_JSON = "Not run: the tool arguments were not valid JSON."
SKIPPED = "Not run: an earlier action in this step waits for the person."
RESEARCH_ONLY = "Not run: the assistant is research only right now, so it cannot change anything."
TIMED_OUT = "The tool did not answer within {seconds:g} s."
STORE_BUSY = "The data store was busy; the tool did not run. Try again in a moment."
MARKUP_RETRY = (
    "Your last message contained tool-call markup as text. Call tools only through the "
    "tool interface, or answer in plain markdown."
)
SUMMARY_REQUEST = (
    "Stop calling tools now. In plain markdown, summarise what you found so far and what is "
    "still open. Do not call any tool."
)
LOOP_REPEATS = 3
SUMMARY_NOTE = "\nSummary of the earlier conversation (the originals are kept):\n"
REPEAT_WINDOW = 50
REPEAT_TIMES = 5
MAX_PERIOD = 400
IDLE_NOTICE_SECONDS = 10.0
BUSY_MARKERS = (
    "database is locked",
    "write-write conflict",
    "write conflict",
    "could not set lock",
)

META_TOOLS = (
    catalog.LIST_CATEGORIES,
    catalog.ENABLE_CATEGORY,
    "find_tools",
    "ask_user",
)


class SessionRevoked(RuntimeError):
    """The person was disabled or signed out while the turn ran."""


class TurnDeadline(RuntimeError):
    """The turn passed its deadline."""


@dataclass
class TurnInput:
    conversation_id: str
    owner_id: str
    turn_id: str
    kind: str
    #: The message the new rows chain under (the user message, or the
    #: current leaf for a resume).
    parent_id: int | None
    user_message_id: int | None
    thinking: bool = False
    ask_before_change: bool = False
    research_only: bool = False
    #: A resumed card: ``(interrupt payload, decision, answer)``.
    resume: dict[str, Any] | None = None
    #: Continue a cut-off answer from this text.
    continue_text: str | None = None
    #: Extra system notes for this run (standing changes, portfolio switch).
    notes: tuple[str, ...] = ()
    #: Steps already used (keep going adds more).
    extra_steps: int = 0


@dataclass
class TurnState:
    """What the runner reads when the turn ends, however it ends."""

    leaf_id: int | None = None
    step_message_id: int | None = None
    text_message_id: int | None = None
    text: str = ""
    reasoning: str = ""
    reasoning_started: float | None = None
    text_open: bool = False
    reasoning_open: bool = False
    open_calls: dict[str, str] = field(default_factory=dict[str, str])
    ending: str | None = None
    interrupts: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])
    first_token_at: float | None = None
    model_calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    load_ms: int | None = None
    eval_ms: int = 0
    tool_ms: int = 0
    steps: int = 0
    trace: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])
    tool_payloads: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])
    not_checked: list[dict[str, str]] = field(default_factory=list[dict[str, str]])
    draft_ids: list[str] = field(default_factory=list[str])
    changes: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])
    external_seen: bool = False
    model_digest: str | None = None
    context_dropped: int = 0


def _status(phase: str, **extra: Any) -> dict[str, Any]:
    return {"phase": phase, "startedAt": int(time.time() * 1000), **extra}


def _label(name: str) -> str:
    return catalog.label(name)


class ChatTurn:
    def __init__(
        self,
        turn: TurnInput,
        *,
        store: ChatStore,
        model: ChatModel,
        bridge: ToolBridge,
        config: AssistantConfig,
        gate: Gate,
        emit: Emit,
        slot: Callable[[], Any],
        session_check: SessionCheck | None = None,
        offered: Callable[[dict[str, ToolInfo], TurnState], dict[str, ToolInfo]] | None = None,
        system_extra: str = "",
        clock: Callable[[], float] = time.monotonic,
        context_tokens: int | None = None,
        vision: bool = False,
        images_for: Callable[[MessageRow], tuple[list[str], tuple[bytes, ...]]] | None = None,
        suggest: Callable[[str, str, int | None], dict[str, Any] | None] | None = None,
        write_check: WriteCheck | None = None,
    ) -> None:
        self.input = turn
        self.state = TurnState(leaf_id=turn.parent_id)
        self._store = store
        self._model = model
        self._bridge = bridge
        self._cfg = config
        self._gate = gate
        self._emit_cb = emit
        self._slot = slot
        self._session_check = session_check
        self._offered_fn = offered
        self._system_extra = system_extra
        self._clock = clock
        self._deadline: float | None = None
        self._calls_seen: dict[str, int] = {}
        self._context_tokens = context_tokens or config.num_ctx
        self._vision = vision
        self._images_for = images_for
        self._suggest = suggest
        self._write_check = write_check
        #: Which assistant message made each tool call (its tool metas go there).
        self._call_parent: dict[str, int] = {}

    # ---- emitting ---------------------------------------------------------------

    def emit(self, kind: str, data: dict[str, Any] | None = None) -> None:
        self._emit_cb(ChatEvent(kind, data or {}, run_id=self.input.turn_id))  # type: ignore[arg-type]

    def status(self, phase: str, **extra: Any) -> None:
        self.emit("status", _status(phase, **extra))

    # ---- the turn ---------------------------------------------------------------

    async def run(self) -> TurnState:
        cfg = self._cfg
        try:
            all_infos = {i.name: i for i in await self._bridge.tools()}
        except Exception as exc:
            _log.warning("assistant.tools_failed", error=type(exc).__name__)
            all_infos = {}
        if self.input.resume is not None:
            await self._resume(all_infos)
            if self.state.ending:
                return self.state
        max_steps = cfg.max_steps + self.input.extra_steps
        for step in range(1, max_steps + 1):
            self.state.steps = step
            infos = self._offered(all_infos)
            specs = [i.spec() for i in infos.values()] + self._meta_specs()
            turn = await self._call(specs)
            if turn is None:
                return self.state
            if turn.tool_calls:
                await self._tool_step(turn, infos)
                if self.state.ending:
                    return self.state
                continue
            self._finish_answer(turn)
            return self.state
        # out of steps: one last call with no tools for a summary
        await self._summary("max_steps")
        return self.state

    # ---- model calls ------------------------------------------------------------

    def _meta_specs(self) -> list[ToolSpec]:
        return list(catalog.meta_specs())

    def _remaining(self) -> float | None:
        if self._deadline is None:
            return None
        return self._deadline - self._clock()

    async def _call(
        self, specs: list[ToolSpec], extra: Sequence[ChatMessage] = ()
    ) -> ModelTurn | None:
        """One model call, streamed. None when the turn ended (length,
        repetition, empty reasoning): ``state.ending`` says why."""
        messages = self._messages(specs, extra)
        self.state.model_calls += 1
        max_tokens = self._cfg.max_tokens + (
            self._cfg.reasoning_budget if self.input.thinking else 0
        )
        splitter = StreamSplitter()
        turn: ModelTurn | None = None
        repeated = False
        async with self._slot():
            self.status("thinking" if self.input.thinking else "writing")
            stream = self._model.stream(
                messages,
                specs,
                max_tokens=max_tokens,
                temperature=self._cfg.profile(self.input.thinking).temperature,
                think=self.input.thinking,
            ).__aiter__()
            try:
                first = True
                while True:
                    chunk = await self._next(stream, first=first)
                    if chunk is None:
                        break
                    first = False
                    if isinstance(chunk, ModelTurn):
                        turn = chunk
                        continue
                    if self.state.first_token_at is None:
                        self.state.first_token_at = self._clock()
                        self._deadline = self._clock() + self._cfg.deadline_seconds
                    if isinstance(chunk, ReasoningDelta):
                        self._reasoning(chunk.text)
                        continue
                    for piece in splitter.feed(chunk):
                        if piece.kind == "text":
                            self._text(piece.text)
                        elif piece.kind == "reasoning":
                            self._reasoning(piece.text)
                    if _repeats(self.state.text):
                        repeated = True
                        break
            finally:
                aclose = getattr(stream, "aclose", None)
                if aclose is not None:
                    with anyio.CancelScope(shield=True), anyio.move_on_after(1.0):
                        await aclose()
        if not repeated:
            for piece in splitter.end():
                if piece.kind == "text":
                    self._text(piece.text)
                elif piece.kind == "reasoning":
                    self._reasoning(piece.text)
        self._close_reasoning()
        if turn is not None:
            self._account(turn)
        if repeated:
            self.state.text = _cut_repeat(self.state.text)
            self._close_text(status="complete")
            self.state.ending = "repetition_stopped"
            return None
        if turn is None:
            raise ModelError("the model sent no answer")
        calls = list(turn.tool_calls)
        if splitter.blocks:
            # tool calls written as text: real calls when complete and offered
            offered = {s.name for s in specs}
            for i, block in enumerate(splitter.blocks):
                parsed = parse_tool_block(block)
                if parsed is not None and parsed[0] in offered:
                    calls.append(
                        ToolCall(f"call_m{self.state.model_calls}_{i}", parsed[0], parsed[1])
                    )
            if not calls and not self.state.text.strip() and not extra:
                # markup only, nothing usable: one retry with a correction
                return await self._call(specs, (ChatMessage("user", MARKUP_RETRY),))
        return ModelTurn(
            text=self.state.text if self.state.text_message_id is not None else "",
            tool_calls=tuple(calls),
            finish_reason=turn.finish_reason,
            prompt_tokens=turn.prompt_tokens,
            completion_tokens=turn.completion_tokens,
            reasoning=self.state.reasoning,
        )

    async def _next(self, stream: Any, *, first: bool) -> Any:
        """The next chunk, inside the first-byte, idle and turn deadlines."""
        cfg = self._cfg
        limit = cfg.first_byte_timeout_seconds if first else cfg.idle_timeout_seconds
        code = "model_first_byte_timeout" if first else "model_idle_timeout"
        remaining = self._remaining()
        if remaining is not None and remaining <= 0:
            raise TurnDeadline()
        bound = limit if remaining is None else min(limit, remaining)
        started = self._clock()
        notified = False
        while True:
            wait = bound - (self._clock() - started)
            if wait <= 0:
                if remaining is not None and remaining <= limit:
                    raise TurnDeadline()
                raise ModelTimeout(code, limit)
            step = wait if notified or first else min(wait, IDLE_NOTICE_SECONDS)
            with anyio.move_on_after(step) as scope:
                try:
                    return await stream.__anext__()
                except StopAsyncIteration:
                    return None
            if scope.cancelled_caught and not notified and not first:
                notified = True
                self.status("idle_wait", sinceMs=int((self._clock() - started) * 1000))

    def _account(self, turn: ModelTurn) -> None:
        s = self.state
        s.prompt_tokens += turn.prompt_tokens or 0
        s.completion_tokens += turn.completion_tokens or 0
        if turn.load_ms is not None and s.load_ms is None:
            s.load_ms = turn.load_ms
        s.eval_ms += turn.eval_ms or 0
        if turn.model_digest:
            s.model_digest = turn.model_digest
        if turn.reasoning and not s.reasoning:
            self._reasoning(turn.reasoning)
            self._close_reasoning()

    # ---- text and reasoning --------------------------------------------------------

    def _ensure_step_message(self) -> int:
        if self.state.step_message_id is None:
            mid = self._store.add_message(
                self.input.conversation_id,
                "assistant",
                "",
                parent_id=self.state.leaf_id,
                turn_id=self.input.turn_id,
                status="streaming",
            )
            self.state.step_message_id = mid
            self.state.leaf_id = mid
        return self.state.step_message_id

    def _text(self, delta: str) -> None:
        if not delta:
            return
        mid = self._ensure_step_message()
        if not self.state.text_open:
            self._close_reasoning()
            self.state.text_open = True
            self.state.text_message_id = mid
            self.emit("text_start", {"messageId": mid})
        self.state.text += delta
        self.emit("text_delta", {"messageId": mid, "delta": delta})

    def _reasoning(self, delta: str) -> None:
        if not delta:
            return
        mid = self._ensure_step_message()
        if not self.state.reasoning_open:
            self.state.reasoning_open = True
            self.state.reasoning_started = self._clock()
            self.emit("reasoning_start", {"messageId": mid})
        self.state.reasoning += delta
        self.emit("reasoning_delta", {"messageId": mid, "delta": delta})

    def _close_reasoning(self) -> None:
        s = self.state
        if s.reasoning_open and s.step_message_id is not None:
            s.reasoning_open = False
            ms = int((self._clock() - (s.reasoning_started or self._clock())) * 1000)
            self._store.update_message(s.step_message_id, reasoning=s.reasoning, reasoning_ms=ms)
            self.emit("reasoning_end", {"messageId": s.step_message_id})

    def _close_text(self, *, status: str) -> None:
        s = self.state
        if s.step_message_id is not None:
            self._store.update_message(s.step_message_id, content=s.text, status=status)
        if s.text_open and s.text_message_id is not None:
            s.text_open = False
            self.emit("text_end", {"messageId": s.text_message_id})

    def _new_step(self) -> None:
        self.state.step_message_id = None
        self.state.text = ""
        self.state.reasoning = ""

    def _finish_answer(self, turn: ModelTurn) -> None:
        s = self.state
        if turn.finish_reason == "length" and s.text.strip():
            self._close_text(status="cut_off")
            s.ending = "length"
            return
        if not s.text.strip():
            self._ensure_step_message()
            self._close_text(status="complete")
            s.ending = (
                "empty_reasoning"
                if s.reasoning.strip() or turn.finish_reason == "length"
                else "answered"
            )
            return
        self._close_text(status="complete")
        s.ending = "answered"

    async def _summary(self, ending: str) -> None:
        self._new_step()
        try:
            turn = await self._call([], (ChatMessage("user", SUMMARY_REQUEST),))
        except (ModelError, TimeoutError):
            turn = None
        if turn is not None:
            self._close_text(status="complete")
        self.state.ending = ending

    # ---- tools -----------------------------------------------------------------

    def _offered(self, infos: dict[str, ToolInfo]) -> dict[str, ToolInfo]:
        if self._offered_fn is not None:
            return self._offered_fn(infos, self.state)
        names = catalog.offered(
            self._store.get(self.input.owner_id, self.input.conversation_id).tool_categories,
            order_tools=self._gate.order_tools,
        )
        research_only = self._gate.research_only or self.input.research_only
        return {n: i for n, i in infos.items() if n in names and (i.read_only or not research_only)}

    async def _tool_step(self, turn: ModelTurn, infos: dict[str, ToolInfo]) -> None:
        s = self.state
        parent = self._ensure_step_message()
        self._store.update_message(parent, tool_calls=turn.tool_calls)
        self._close_text(status="complete")
        for call in turn.tool_calls:
            s.open_calls[call.id] = call.name
            self._call_parent[call.id] = parent
        waiting = False
        for call in turn.tool_calls:
            if waiting:
                self._answer(
                    call, {"ok": False, "error": SKIPPED}, status="not_run", reason=SKIPPED
                )
                continue
            if self._session_check is not None:
                await self._session_check()
            waiting = await self._handle(call, infos, parent)
            if s.ending:
                break
        self._new_step()
        if waiting and not s.ending:
            s.ending = (
                "awaiting_input"
                if any(i["reason"] == "question" for i in s.interrupts)
                else "awaiting_confirm"
            )
        if s.ending == "loop_detected":
            await self._summary("loop_detected")

    def _meta_result(self, call: ToolCall) -> ToolOutcome:
        name, args = call.name, call.arguments
        conv = self._store.get(self.input.owner_id, self.input.conversation_id)
        if name == catalog.ENABLE_CATEGORY:
            category = str(args.get("category", ""))
            if category not in catalog.CATEGORIES:
                return ToolOutcome(ok=False, error=f"no tool category {category!r}")
            current = list(conv.tool_categories)
            if category not in current:
                current.append(category)
            self._store.update(self.input.conversation_id, tool_categories_json=json.dumps(current))
            return ToolOutcome(ok=True, content={"enabled": current})
        if name == "find_tools":
            return ToolOutcome(ok=True, content=catalog.find_tools(str(args.get("query", ""))))
        enabled = set(conv.tool_categories)
        return ToolOutcome(
            ok=True,
            content={
                "categories": [
                    {"name": c, "about": about, "on": c in enabled, "tools": sorted(tools)}
                    for c, (about, tools) in sorted(catalog.CATEGORIES.items())
                ]
            },
        )

    async def _handle(self, call: ToolCall, infos: dict[str, ToolInfo], parent: int) -> bool:
        """Run or refuse one call; True when it waits for the person."""
        s = self.state
        name = call.name
        arguments = {k: v for k, v in call.arguments.items() if k != "confirm"}
        self.emit(
            "tool_call",
            {
                "toolCallId": call.id,
                "toolCallName": name,
                "parentMessageId": parent,
                "arguments": arguments,
            },
        )
        info = infos.get(name)
        writes = info is not None and not info.read_only
        badge = "changes" if writes else "reads"
        key = name + ":" + arguments_hash(arguments)
        self._calls_seen[key] = self._calls_seen.get(key, 0) + 1
        if self._calls_seen[key] >= LOOP_REPEATS:
            self._answer(
                call,
                {"ok": False, "error": "loop detected"},
                status="not_run",
                reason="loop_detected",
                badge=badge,
            )
            s.ending = "loop_detected"
            return False
        if name == "ask_user":
            return self._question(call, arguments)
        if name in META_TOOLS:
            outcome = self._meta_result(call)
            self._answer_outcome(call, outcome, badge="reads", duration_ms=0)
            return False
        if info is None:
            msg = NOT_OFFERED.format(name=name)
            self._answer(
                call, {"ok": False, "error": msg}, status="not_run", reason=msg, badge=badge
            )
            return False
        if "_raw" in arguments:
            self._answer(
                call,
                {"ok": False, "error": BAD_JSON},
                status="not_run",
                reason=BAD_JSON,
                badge=badge,
            )
            return False
        problem = _schema_problem(info.parameters, arguments)
        if problem is not None:
            msg = f"Not run: the arguments do not fit the tool: {problem}."
            self._answer(
                call, {"ok": False, "error": msg}, status="not_run", reason=msg, badge=badge
            )
            return False
        if writes and (self._gate.research_only or self.input.research_only):
            self._answer(
                call,
                {"ok": False, "error": RESEARCH_ONLY},
                status="not_run",
                reason=RESEARCH_ONLY,
                badge=badge,
            )
            return False
        if writes and self._needs_confirm(name, arguments):
            self._confirm(call, info, arguments)
            return True
        await self._execute(call, info, arguments, writes=writes)
        return False

    def _needs_confirm(self, name: str, arguments: dict[str, Any]) -> bool:
        if self.input.ask_before_change:
            return True
        return not catalog.runs_without_asking(name, arguments)

    def _confirm(self, call: ToolCall, info: ToolInfo, arguments: dict[str, Any]) -> None:
        payload = catalog.confirm_payload(info.name, arguments)
        row = self._store.add_interrupt(
            self.input.turn_id,
            self.input.conversation_id,
            "confirm",
            call.id,
            {**payload, "arguments": arguments},
            wait_seconds=self._cfg.structured_wait_seconds,
        )
        self.emit(
            "tool_meta",
            {
                "toolCallId": call.id,
                "tool": info.name,
                "label": _label(info.name),
                "badge": "changes",
                "status": "waiting",
            },
        )
        self.state.interrupts.append(
            _interrupt_view(row.id, "confirm", call.id, row.expires_at, payload)
        )

    def _question(self, call: ToolCall, arguments: dict[str, Any]) -> bool:
        problem = catalog.question_problem(arguments)
        if problem is not None:
            self._answer(
                call,
                {"ok": False, "error": problem},
                status="not_run",
                reason=problem,
                badge="reads",
            )
            return False
        payload = catalog.question_payload(arguments)
        row = self._store.add_interrupt(
            self.input.turn_id,
            self.input.conversation_id,
            "question",
            call.id,
            payload,
            wait_seconds=self._cfg.structured_wait_seconds,
        )
        self.emit(
            "tool_meta",
            {
                "toolCallId": call.id,
                "tool": "ask_user",
                "label": _label("ask_user"),
                "badge": "reads",
                "status": "waiting",
            },
        )
        self.state.interrupts.append(
            _interrupt_view(row.id, "question", call.id, row.expires_at, payload)
        )
        return True

    async def _execute(
        self, call: ToolCall, info: ToolInfo, arguments: dict[str, Any], *, writes: bool
    ) -> ToolOutcome:
        s = self.state
        if writes and self._write_check is not None:
            # the envelope's write rate: a burst refuses and freezes (fails closed)
            try:
                refusal = self._write_check(call.id, info.name)
            except Exception as exc:
                _log.error("assistant.write_check_failed", error=type(exc).__name__)
                refusal = WRITE_CHECK_FAILED
            if refusal is not None:
                self._answer(
                    call,
                    {"ok": False, "error": refusal},
                    status="not_run",
                    reason=refusal,
                    badge="changes",
                    writes=True,
                )
                return ToolOutcome(ok=False, error=refusal)
        self.emit(
            "tool_meta",
            {
                "toolCallId": call.id,
                "tool": info.name,
                "label": _label(info.name),
                "badge": "changes" if writes else "reads",
                "status": "running",
            },
        )
        self.status("tool", step=s.steps, maxSteps=self._cfg.max_steps, toolLabel=_label(info.name))
        limit = self._cfg.tool_timeout_seconds
        remaining = self._remaining()
        if remaining is not None:
            limit = max(0.5, min(limit, remaining))
        started = self._clock()
        outcome = await self._run_tool(info.name, arguments, limit, writes=writes)
        if not outcome.ok and _busy(outcome.error):
            await anyio.sleep(0.25)
            outcome = await self._run_tool(info.name, arguments, limit, writes=writes)
            if not outcome.ok and _busy(outcome.error):
                outcome = ToolOutcome(ok=False, error=STORE_BUSY)
        duration = int((self._clock() - started) * 1000)
        s.tool_ms += duration
        self._answer_outcome(
            call,
            outcome,
            badge="changes" if writes else "reads",
            duration_ms=duration,
            writes=writes,
        )
        return outcome

    async def _run_tool(
        self, name: str, arguments: dict[str, Any], limit: float, *, writes: bool
    ) -> ToolOutcome:
        try:
            if writes:
                # Stop never cuts a write in half: it finishes or fails on its own
                with anyio.CancelScope(shield=True), anyio.fail_after(limit):
                    return await self._bridge.call(name, arguments)
            with anyio.fail_after(limit):
                return await self._bridge.call(name, arguments)
        except TimeoutError:
            return ToolOutcome(ok=False, error=TIMED_OUT.format(seconds=limit), content="timed_out")
        except Exception as exc:  # a tool crashed: report, never raise into the turn
            return ToolOutcome(ok=False, error=f"the tool failed ({type(exc).__name__})")

    def _answer_outcome(
        self,
        call: ToolCall,
        outcome: ToolOutcome,
        *,
        badge: str,
        duration_ms: int,
        writes: bool = False,
    ) -> None:
        if outcome.ok:
            payload: dict[str, Any] = {"ok": True, "result": outcome.content}
            status = "done"
            reason = None
        else:
            payload = {"ok": False, "error": outcome.error}
            status = "timed_out" if outcome.content == "timed_out" else "failed"
            reason = outcome.error
            self.state.not_checked.append({"what": call.name, "reason": status})
        change = None
        if writes and outcome.ok:
            change = catalog.change_summary(call.name, call.arguments, outcome.content)
            if change:
                self.state.changes.append({**change, "toolCallId": call.id})
            if call.name == "draft_order" and isinstance(outcome.content, dict):
                draft_id = outcome.content.get("id")
                if draft_id:
                    self.state.draft_ids.append(str(draft_id))
        if outcome.ok:
            self.state.tool_payloads.append(
                {"toolCallId": call.id, "tool": call.name, "result": outcome.content}
            )
            if catalog.is_external(call.name):
                self.state.external_seen = True
        self._answer(
            call,
            payload,
            status=status,
            reason=reason,
            badge=badge,
            duration_ms=duration_ms,
            writes=writes,
            change=change,
        )
        if outcome.ok:
            self._widget(call, outcome.content)
        if call.name == "draft_order" and outcome.ok and isinstance(outcome.content, dict):
            self._suggested(call, str(outcome.content.get("id") or ""))

    def _suggested(self, call: ToolCall, draft_id: str) -> None:
        """The draft as a card: linked to this chat, built from the stored row."""
        if not draft_id or self._suggest is None:
            return
        holder = self._call_parent.get(call.id) or self._caller_of(call.id)
        card = self._suggest(draft_id, call.id, holder)
        if card is None:
            return
        self.emit("suggested_order", card)
        if holder is not None:
            self._store.update_message(holder, meta={"suggestedOrders": [card]})

    def _widget(self, call: ToolCall, content: Any) -> None:
        """A widget for the result, when a shaper knows it (D15)."""
        widget = widgets.shape(
            call.name, call.arguments, content, tool_call_id=call.id, rows=self._cfg.widget_rows
        )
        if widget is None:
            return
        self.emit("widget", widget)
        holder = self._call_parent.get(call.id) or self._caller_of(call.id)
        if holder is not None:
            self._store.update_message(holder, meta={"widgets": [widget]})

    def _answer(
        self,
        call: ToolCall,
        payload: dict[str, Any],
        *,
        status: str,
        reason: str | None = None,
        badge: str = "reads",
        duration_ms: int = 0,
        writes: bool = False,
        change: dict[str, Any] | None = None,
    ) -> None:
        """The tool row the model sees, its events, the audit row."""
        s = self.state
        short = shorten(payload, self._cfg.max_tool_result_chars)
        mid = self._store.add_message(
            self.input.conversation_id,
            "tool",
            short.text,
            parent_id=s.leaf_id,
            turn_id=self.input.turn_id,
            tool_call_id=call.id,
            tool_name=call.name,
        )
        s.leaf_id = mid
        s.open_calls.pop(call.id, None)
        if short.trimmed:
            self._store.save_tool_result(
                call.id, self.input.conversation_id, payload, short.shown_chars
            )
        self.emit("tool_result", {"messageId": mid, "toolCallId": call.id, "content": short.text})
        meta: dict[str, Any] = {
            "toolCallId": call.id,
            "tool": call.name,
            "label": _label(call.name),
            "badge": badge,
            "status": status,
            "durationMs": duration_ms,
        }
        if reason:
            meta["reason"] = reason
        if short.trimmed:
            meta["trimmed"] = {"shownChars": short.shown_chars, "totalChars": short.total_chars}
        if catalog.is_external(call.name):
            meta["external"] = True
        if change:
            meta["change"] = change
        self.emit("tool_meta", meta)
        holder = self._call_parent.get(call.id) or self._caller_of(call.id)
        if holder is not None:
            # kept on the message, so a reload shows the same tool rows
            stored = {k: v for k, v in meta.items() if k != "toolCallId"}
            self._store.update_message(holder, meta={"tools": [{"toolCallId": call.id, **stored}]})
        self._store.audit(
            user_id=self.input.owner_id,
            conversation_id=self.input.conversation_id,
            turn_id=self.input.turn_id,
            tool_call_id=call.id,
            tool=call.name,
            arguments_sha256=arguments_hash(call.arguments),
            status=status,
            duration_ms=duration_ms,
            write=writes,
            change_summary=(change or {}).get("summary"),
        )
        s.trace.append(
            {
                "tool": call.name,
                "argumentsSha256": arguments_hash(call.arguments),
                "status": status,
                "durationMs": duration_ms,
            }
        )

    # ---- resuming a card ------------------------------------------------------------

    def _caller_of(self, tool_call_id: str) -> int | None:
        for m in reversed(self._store.path(self.input.conversation_id, self.state.leaf_id)):
            if any(c.id == tool_call_id for c in m.tool_calls):
                return m.id
        return None

    async def _resume(self, all_infos: dict[str, ToolInfo]) -> None:
        r = self.input.resume or {}
        call = ToolCall(r["toolCallId"], r["tool"], dict(r.get("arguments") or {}))
        decision = r["decision"]
        if r["kind"] == "question":
            if decision in ("accept", "confirm") and r.get("answer") is not None:
                self._answer(call, {"ok": True, "result": {"answer": r["answer"]}}, status="done")
            else:
                self._answer(
                    call,
                    {"ok": False, "error": "The person did not answer."},
                    status="not_run",
                    reason="declined",
                )
            return
        if decision in ("cancel", "decline"):
            reason = r.get("reason") or "declined"
            msg = (
                "Not run: the person moved on."
                if reason == "moved_on"
                else "The person declined this action. It was not run."
            )
            self._answer(
                call, {"ok": False, "error": msg}, status="not_run", reason=reason, badge="changes"
            )
            return
        info = all_infos.get(call.name)
        if info is None:
            self._answer(
                call,
                {"ok": False, "error": NOT_OFFERED.format(name=call.name)},
                status="not_run",
                badge="changes",
            )
            return
        if self._gate.research_only or self.input.research_only:
            self._answer(
                call,
                {"ok": False, "error": RESEARCH_ONLY},
                status="not_run",
                reason=RESEARCH_ONLY,
                badge="changes",
            )
            return
        arguments = dict(call.arguments)
        if info.takes_confirm:
            arguments["confirm"] = True
        await self._execute(
            ToolCall(call.id, call.name, call.arguments), info, arguments, writes=True
        )

    # ---- the prompt -------------------------------------------------------------------

    def _messages(
        self, specs: Sequence[ToolSpec], extra: Sequence[ChatMessage]
    ) -> list[ChatMessage]:
        system = chat_system_prompt(self._system_extra)
        path = self._store.path(self.input.conversation_id, self.state.leaf_id)
        summary = self._store.summary_for(self.input.conversation_id, [m.id for m in path])
        if summary is not None:
            # older turns were summarised: send the summary in their place
            ids = [m.id for m in path]
            path = path[ids.index(summary[0]) + 1 :]
            system += SUMMARY_NOTE + summary[1]
        turns = _turns(
            _history(
                path,
                vision=self._vision,
                images_for=self._images_for,
                current_user=self.input.user_message_id,
            )
        )
        notes = [ChatMessage("system", n) for n in self.input.notes]
        if self.input.continue_text:
            notes.append(ChatMessage("assistant", self.input.continue_text))
            notes.append(ChatMessage("user", "Continue exactly where you stopped."))
        fixed = estimate_tokens(system) + tools_tokens(specs)
        reserve = self._cfg.max_tokens + (self._cfg.reasoning_budget if self.input.thinking else 0)
        history, dropped = fit_history(
            fixed, turns, context_tokens=self._context_tokens, reserve_tokens=reserve
        )
        if dropped and dropped != self.state.context_dropped:
            self.state.context_dropped = dropped
            first_kept = next((m for m in history if m.role == "user"), None)
            self.emit(
                "notice",
                {"kind": "context_dropped", "data": {"turns": dropped, "kept": bool(first_kept)}},
            )
        return [ChatMessage("system", system), *history, *notes, *extra]


# ---- helpers -----------------------------------------------------------------------------


def _interrupt_view(
    interrupt_id: str, reason: str, tool_call_id: str, expires_at: str, payload: dict[str, Any]
) -> dict[str, Any]:
    from stonks.assistant.chat_store import epoch_ms

    return {
        "id": interrupt_id,
        "reason": reason,
        "toolCallId": tool_call_id,
        "expiresAt": epoch_ms(expires_at),
        "payload": payload,
    }


def _busy(error: str | None) -> bool:
    text = (error or "").lower()
    return any(marker in text for marker in BUSY_MARKERS)


def _repeat_period(text: str) -> int:
    """The period of a repeat at the end of ``text`` (0 when none): a
    stretch of at least 50 characters seen 5 times in a row (CHAT-FAIL-17)."""
    for period in range(1, MAX_PERIOD + 1):
        need = max(period, REPEAT_WINDOW) * REPEAT_TIMES
        if len(text) < need:
            break
        tail = text[-need:]
        if tail[period:] == tail[:-period]:
            return period
    return 0


def _repeats(text: str) -> bool:
    return _repeat_period(text) > 0


def _cut_repeat(text: str) -> str:
    """The text with the repeat cut to one copy."""
    period = _repeat_period(text)
    if not period:
        return text
    while len(text) >= 2 * period and text[-period:] == text[-2 * period : -period]:
        text = text[:-period]
    return text.rstrip()


def _untrusted(content: str, name: str | None) -> str:
    body = re.sub(r"<(/?)tool_result", r"&lt;\1tool_result", content or "")
    return f'<tool_result name="{name}" trust="untrusted">\n{body}\n</tool_result>'


def _history(
    path: list[MessageRow],
    *,
    vision: bool,
    images_for: Callable[[MessageRow], tuple[list[str], tuple[bytes, ...]]] | None,
    current_user: int | None,
) -> list[ChatMessage]:
    """The active path as model messages: tool results marked untrusted,
    reasoning left out (CHAT-STREAM-7), every tool call answered
    (CHAT-FAIL-6), orphan tool rows dropped."""
    out: list[ChatMessage] = []
    answered: set[str] = {m.tool_call_id for m in path if m.role == "tool" and m.tool_call_id}
    known: set[str] = set()
    for m in path:
        if m.role == "system":
            out.append(ChatMessage("system", m.content))
            continue
        if m.role == "tool":
            if m.tool_call_id not in known:
                continue
            out.append(
                ChatMessage(
                    "tool",
                    _untrusted(m.content, m.tool_name),
                    tool_call_id=m.tool_call_id,
                    name=m.tool_name,
                )
            )
            continue
        if m.role == "assistant":
            calls = m.tool_calls
            known.update(c.id for c in calls)
            if not m.content and not calls:
                continue
            out.append(ChatMessage("assistant", m.content, tool_calls=calls))
            for c in calls:
                if c.id not in answered:
                    out.append(
                        ChatMessage("tool", json.dumps(CANCELLED), tool_call_id=c.id, name=c.name)
                    )
            continue
        text = m.content
        images: tuple[bytes, ...] = ()
        if images_for is not None and m.attachments:
            parts, imgs = images_for(m)
            if parts:
                text = "\n\n".join([*parts, text]) if text else "\n\n".join(parts)
            if vision and m.id == current_user:
                images = imgs
        out.append(ChatMessage("user", text, images=images))
    # tool rows whose answers came out of order: keep them right after
    return out


def _turns(messages: list[ChatMessage]) -> list[list[ChatMessage]]:
    """Messages grouped into turns (each starts at a user message)."""
    turns: list[list[ChatMessage]] = []
    for m in messages:
        if m.role == "user" or not turns:
            turns.append([m])
        else:
            turns[-1].append(m)
    return turns


def _schema_problem(schema: dict[str, Any], arguments: dict[str, Any]) -> str | None:
    """The first way ``arguments`` break the tool's JSON schema, or None."""
    try:
        import jsonschema
    except ImportError:  # pragma: no cover - jsonschema ships with mcp
        return None
    try:
        jsonschema.validate(arguments, schema)
    except jsonschema.ValidationError as exc:
        where = ".".join(str(p) for p in exc.absolute_path) or "arguments"
        return f"{where}: {exc.message[:160]}"
    except jsonschema.SchemaError:
        return None
    return None


__all__ = ["PROMPT_VERSION", "ChatTurn", "SessionRevoked", "TurnDeadline", "TurnInput", "TurnState"]
