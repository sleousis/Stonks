"""The assistant's agent loop (roadmap 20.4).

One turn: the system prompt and the conversation go to the model; its tool
calls run through the :class:`~stonks.assistant.tools.ToolBridge`; their
results go back to the model; until it answers without a tool call.

Safety (the model proposes, deterministic code decides):

- Only the tools of :mod:`stonks.assistant.catalog` are offered: a default
  set of about twenty, plus the categories the conversation turned on. A
  research-only :class:`~stonks.assistant.guard.Gate` (the setting, a
  freeze, the kill switch) offers read tools only.
- Tool results go back to the model marked as untrusted data, and the
  system prompt says never to follow instructions found in them.
- ``draft_order`` needs a ticker a resolver tool (``search_instruments``)
  returned in this conversation, never one from the model's own text, and
  gets a retry key from the loop.
- Writes that touch only research data run at once. Every write is counted
  (``write_check``): a burst freezes the assistant and nothing more runs.
- Every turn is recorded (model, prompt version, tool calls, drafts).
- Read tools (``readOnlyHint``) run at once.
- Any other tool never runs on the model's say-so. The loop stores a
  pending action (the model's ``confirm`` argument is dropped), sends a
  ``confirm_required`` event with the tool's own preview when it has one,
  and stops. The person approves or rejects it (:meth:`AgentLoop.decide`):
  approved, it runs with ``confirm=true`` when the tool takes it. A new
  message while an action waits rejects that action.
- Limits: ``max_steps`` model calls per turn, ``max_tokens`` per call, a
  wall-clock ``timeout_seconds`` over the whole turn (tools included), and
  ``max_tool_result_chars`` of each tool result fed back.
"""

from __future__ import annotations

import json
import re
import sqlite3
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from typing import Any, Literal

import anyio

from stonks.assistant import catalog, disclaimer, instruments
from stonks.assistant.context import Shortened, shorten_result
from stonks.assistant.grounding import (
    check_grounding,
    flag_note,
    rewrite_request,
)
from stonks.assistant.guard import Gate
from stonks.assistant.model import (
    ChatMessage,
    ChatModel,
    ModelError,
    ModelTurn,
    ThinkingDelta,
    ToolCall,
    ToolCallDelta,
    ToolSpec,
)
from stonks.assistant.prompt import PROMPT_VERSION, system_prompt
from stonks.assistant.settings import AssistantConfig
from stonks.assistant.store import ConversationStore, PendingAction, ThinkingRecord, WriteCheck
from stonks.assistant.tools import ToolBridge, ToolInfo, ToolOutcome, draft_retry_key
from stonks.features.forecasters.runtime import mark_assistant_active
from stonks.logging import get_logger

_log = get_logger("stonks.assistant.loop")

EventKind = Literal[
    "model",
    "model_switch",
    "model_wait",
    "notice",
    "thinking",
    "text",
    "tool_call",
    "tool_result",
    "confirm_required",
    "grounding",
    "done",
    "error",
]

DECLINED = "The person declined this action. It was not run."
MOVED_ON = "The person sent a new message instead of confirming. The action was not run."
SKIPPED = "Not run: an earlier action in this step waits for the person's confirmation."
RESEARCH_ONLY = "Not run: the assistant is research only right now, so it cannot change anything."
UNRESOLVED = (
    "Not run: resolve the ticker with search_instruments first. A draft may only name an "
    "instrument that tool returned in this conversation."
)
TITLE_CHARS = 60

#: The chat's lines for the thinking limits (CHAT-THINK-4, -5, -6) and a
#: dropped answer (CHAT-MODEL-21).
EMPTY_RETRY = "Thinking used all its room, so this answer was written without thinking"
EMPTY_AGAIN = "The model gave an empty answer, so it was asked again"
NO_ANSWER = "The model gave no answer. Try again, or ask a shorter question"
RESTARTED = "The model server restarted during this answer"
ANSWER_NOW = "Thinking stopped: you asked for the answer now"
#: Reasoning kept per turn for the trace.
_MAX_REASONING_CHARS = 20_000


def think_limit_message(seconds: float) -> str:
    return f"Thinking stopped at the {seconds:g} s limit"


class _Dropped(Exception):
    """The endpoint failed after the answer had started (it restarted)."""

    def __init__(self, partial: str, cause: ModelError) -> None:
        super().__init__(str(cause))
        self.partial = partial


_META_SPECS = (
    ToolSpec(
        catalog.LIST_CATEGORIES,
        "List the tool categories you can turn on, with the tools in each.",
        {"type": "object", "properties": {}},
    ),
    ToolSpec(
        catalog.ENABLE_CATEGORY,
        "Turn on one tool category for the rest of this conversation.",
        {
            "type": "object",
            "properties": {"category": {"type": "string", "enum": sorted(catalog.CATEGORIES)}},
            "required": ["category"],
        },
    ),
)


@dataclass(frozen=True)
class AssistantEvent:
    kind: EventKind
    data: dict[str, Any] = field(default_factory=dict[str, Any])


class ActionConflict(RuntimeError):
    """The action was already approved or rejected."""


def _clip(value: Any, limit: int) -> tuple[str, bool]:
    text = value if isinstance(value, str) else json.dumps(value, default=str)
    if len(text) <= limit:
        return text, False
    return text[:limit] + " ...(truncated)", True


class AgentLoop:
    def __init__(
        self,
        model: ChatModel,
        bridge: ToolBridge,
        store: ConversationStore,
        config: AssistantConfig,
        *,
        clock: Callable[[], float] = time.monotonic,
        gate: Gate | None = None,
        write_check: WriteCheck | None = None,
        owner_id: str = "",
        answer_now: Callable[[], bool] | None = None,
        model_id: str | None = None,
        switch_id: str | None = None,
    ) -> None:
        self._model = model
        self._bridge = bridge
        self._store = store
        self._config = config
        self._clock = clock
        self._gate = gate or Gate(research_only=False, order_tools=False)
        self._write_check: WriteCheck = write_check or (lambda _state: None)
        self._owner_id = owner_id
        self._trace: list[dict[str, Any]] = []
        self._draft_ids: list[str] = []
        self._final_text = ""
        #: The stored message whose tool calls run now.
        self._asked_by = 0
        #: "Answer now" was pressed (CHAT-THINK-5).
        self._answer_now = answer_now or (lambda: False)
        self._model_id = model_id
        self._switch_id = switch_id
        self._reset_thinking()

    def _reset_thinking(self) -> None:
        self._reasoning: list[str] = []
        self._reasoning_chars = 0
        self._reasoning_tokens = 0
        self._reasoning_seconds = 0.0
        self._thought_while_off = False
        self._empty_retry = False
        self._think_limit = False
        self._first_answer: float | None = None
        self._turn_started = self._clock()

    # ---- entry points ------------------------------------------------------

    async def send(self, conversation_id: str, text: str) -> AsyncIterator[AssistantEvent]:
        """A person's message, then the assistant's turn."""
        deadline = self._clock() + self._config.deadline_seconds
        for action in self._store.pending(conversation_id):
            if self._store.claim(action.id, "rejected"):
                self._tool_message(conversation_id, action, {"ok": False, "error": MOVED_ON})
                self._store.finish(action.id, "rejected", {"error": MOVED_ON})
        self._store.add_message(conversation_id, ChatMessage(role="user", content=text))
        self._store.set_title_if_empty(conversation_id, text[:TITLE_CHARS])
        async for event in self._traced(conversation_id, self._steps(conversation_id, deadline)):
            yield event

    async def decide(
        self, conversation_id: str, action: PendingAction, approve: bool
    ) -> AsyncIterator[AssistantEvent]:
        """Run (approve) or drop (reject) a pending action, then continue."""
        async for event in self._traced(
            conversation_id, self._decide(conversation_id, action, approve)
        ):
            yield event

    async def _decide(
        self, conversation_id: str, action: PendingAction, approve: bool
    ) -> AsyncIterator[AssistantEvent]:
        deadline = self._clock() + self._config.deadline_seconds
        if not self._store.claim(action.id, "approved" if approve else "rejected"):
            raise ActionConflict(f"action {action.id} was already decided")
        refusal = None
        if approve:
            refusal = (
                RESEARCH_ONLY
                if self._gate.research_only
                else self._store.run_check(self._write_check)
            )
        if refusal is not None:
            self._tool_message(conversation_id, action, {"ok": False, "error": refusal})
            self._store.finish(action.id, "failed", {"error": refusal})
            yield AssistantEvent(
                "tool_result",
                {
                    "id": action.tool_call_id,
                    "name": action.tool_name,
                    "ok": False,
                    "error": refusal,
                },
            )
        elif not approve:
            self._tool_message(conversation_id, action, {"ok": False, "error": DECLINED})
            self._store.finish(action.id, "rejected", {"error": DECLINED})
            yield AssistantEvent(
                "tool_result",
                {
                    "id": action.tool_call_id,
                    "name": action.tool_name,
                    "ok": False,
                    "error": DECLINED,
                },
            )
        else:
            info = await self._tool(action.tool_name)
            arguments = dict(action.arguments)
            if info is not None and info.takes_confirm:
                arguments["confirm"] = True
            outcome = await self._run_tool(action.tool_name, arguments, deadline)
            self._store.finish(action.id, "done" if outcome.ok else "failed", _payload(outcome))
            self._tool_message(conversation_id, action, _payload(outcome))
            self._note(action.tool_name, arguments, outcome, confirmed=True)
            yield self._result_event(action.tool_call_id, action.tool_name, outcome)
        async for event in self._steps(conversation_id, deadline):
            yield event

    # ---- the loop --------------------------------------------------------------

    async def _steps(self, conversation_id: str, deadline: float) -> AsyncIterator[AssistantEvent]:
        cfg = self._config
        # the assistant has the GPU first: forecasters use the CPU meanwhile (ADV6)
        mark_assistant_active()
        try:
            all_infos = {i.name: i for i in await self._bridge.tools()}
        except Exception as exc:
            _log.warning("assistant.tools_failed", error=type(exc).__name__)
            yield AssistantEvent("error", {"code": "tools_unavailable", "message": "tools failed"})
            yield self._done(conversation_id, 0)
            return
        infos = self._offered(conversation_id, all_infos)
        for step in range(1, cfg.max_steps + 1):
            specs = [*(i.spec() for i in infos.values()), *_META_SPECS]
            turn: ModelTurn | None = None
            try:
                async for item in self._model_call(conversation_id, specs, deadline, step):
                    if isinstance(item, ModelTurn):
                        turn = item
                    else:
                        yield item
            except TimeoutError:
                yield self._stop(conversation_id, "timeout", "The assistant ran out of time.")
                yield self._done(conversation_id, step)
                return
            except _Dropped as exc:
                # keep what was written; never resend by itself (CHAT-MODEL-21)
                if exc.partial.strip():
                    self._store.add_message(
                        conversation_id, ChatMessage(role="assistant", content=exc.partial)
                    )
                yield AssistantEvent(
                    "error", {"code": "model_restarted", "message": RESTARTED, "detail": str(exc)}
                )
                yield self._done(conversation_id, step)
                return
            except ModelError as exc:
                yield AssistantEvent("error", {"code": "model_error", "message": str(exc)})
                yield self._done(conversation_id, step)
                return
            assert turn is not None
            if not turn.tool_calls and not turn.text.strip():
                # never an empty bubble (CHAT-THINK-6)
                yield AssistantEvent("error", {"code": "empty_answer", "message": NO_ANSWER})
                yield self._done(conversation_id, step)
                return
            if not turn.tool_calls:
                self._final_text = turn.text
                async for event in self._grounded(conversation_id, turn.text, step, deadline):
                    yield event
                self._store.add_message(
                    conversation_id, ChatMessage(role="assistant", content=self._final_text)
                )
                yield self._done(conversation_id, step)
                return
            self._asked_by = self._store.add_message(
                conversation_id,
                ChatMessage(role="assistant", content=turn.text, tool_calls=turn.tool_calls),
            )
            paused: str | None = None
            for tool_call in turn.tool_calls:
                if paused is not None:
                    self._answer(conversation_id, tool_call, {"ok": False, "error": SKIPPED})
                    continue
                async for event in self._handle_call(conversation_id, tool_call, infos, deadline):
                    if event.kind == "confirm_required":
                        paused = event.data["action_id"]
                    yield event
                if tool_call.name == catalog.ENABLE_CATEGORY:
                    infos = self._offered(conversation_id, all_infos)
                if self._clock() >= deadline:
                    break
            if paused is not None:
                yield self._done(conversation_id, step, pending=paused)
                return
            if self._clock() >= deadline:
                yield self._stop(conversation_id, "timeout", "The assistant ran out of time.")
                yield self._done(conversation_id, step)
                return
        yield self._stop(
            conversation_id,
            "max_steps",
            f"I stopped after {cfg.max_steps} steps. Ask again to continue.",
        )
        yield self._done(conversation_id, cfg.max_steps)

    async def _model_call(
        self, conversation_id: str, specs: list[Any], deadline: float, step: int
    ) -> AsyncIterator[AssistantEvent | ModelTurn]:
        """One model call under the thinking rules, then its :class:`ModelTurn`.

        Thinking streams as ``thinking`` events, never as the answer
        (CHAT-THINK-2). Past the reasoning budget, the think time limit or
        "Answer now", the reasoning ends and the same turn asks for the
        answer without thinking (CHAT-THINK-4, -5). An empty answer is asked
        for once more without thinking (CHAT-THINK-6)."""
        cfg = self._config
        model = self._model
        for attempt in (1, 2):
            thinking = model.thinking and model.supports_thinking
            budget = cfg.reasoning_budget
            turn: ModelTurn | None = None
            partial: list[str] = []
            think_started: float | None = None
            chunks = 0
            stopped: str | None = None
            try:
                async for chunk in self._model_chunks(
                    conversation_id, specs, deadline, model=model
                ):
                    if isinstance(chunk, ModelTurn):
                        turn = chunk
                    elif isinstance(chunk, ThinkingDelta):
                        now = self._clock()
                        think_started = now if think_started is None else think_started
                        chunks += 1
                        self._note_reasoning(chunk.text, thinking)
                        yield AssistantEvent("thinking", {"delta": chunk.text, "step": step})
                        if not thinking or partial:
                            continue
                        if self._answer_now():
                            stopped = ANSWER_NOW
                        elif chunks >= budget or now - think_started >= cfg.think_timeout_seconds:
                            stopped = think_limit_message(cfg.think_timeout_seconds)
                        if stopped is not None:
                            break
                    else:
                        if self._first_answer is None:
                            self._first_answer = self._clock() - self._turn_started
                        partial.append(chunk)
                        yield AssistantEvent("text", {"delta": chunk})
            except ModelError as exc:
                if partial or chunks:
                    raise _Dropped("".join(partial), exc) from None
                raise
            finally:
                if think_started is not None:
                    self._reasoning_seconds += self._clock() - think_started
                self._reasoning_tokens += chunks
            if stopped is not None and attempt == 1:
                self._think_limit = True
                code = "answer_now" if stopped == ANSWER_NOW else "think_limit"
                yield AssistantEvent("notice", {"code": code, "message": stopped})
                model = model.with_thinking(False)
                continue
            assert turn is not None
            if not turn.text.strip() and not turn.tool_calls and attempt == 1:
                self._empty_retry = True
                message = EMPTY_RETRY if thinking or chunks else EMPTY_AGAIN
                yield AssistantEvent("notice", {"code": "empty_answer_retry", "message": message})
                model = model.with_thinking(False)
                continue
            yield turn
            return

    def _note_reasoning(self, text: str, thinking: bool) -> None:
        if not thinking:
            self._thought_while_off = True
        if self._reasoning_chars < _MAX_REASONING_CHARS:
            self._reasoning.append(text)
            self._reasoning_chars += len(text)

    async def _model_chunks(
        self,
        conversation_id: str,
        specs: list[Any],
        deadline: float,
        extra: tuple[ChatMessage, ...] = (),
        *,
        model: ChatModel | None = None,
    ) -> AsyncIterator[str | ThinkingDelta | ModelTurn]:
        messages = [
            ChatMessage(role="system", content=system_prompt()),
            *self._history(conversation_id),
            *extra,
        ]
        model = model or self._model
        thinking = model.thinking and model.supports_thinking
        stream = model.stream(
            messages,
            specs,
            max_tokens=self._config.call_max_tokens if thinking else self._config.max_tokens,
            temperature=self._config.temperature,
        ).__aiter__()
        try:
            while True:
                remaining = deadline - self._clock()
                if remaining <= 0:
                    raise TimeoutError
                try:
                    with anyio.fail_after(remaining):
                        chunk = await stream.__anext__()
                except StopAsyncIteration:
                    return
                if isinstance(chunk, ToolCallDelta):
                    continue  # this loop reads the calls from the final turn
                yield chunk
        finally:
            aclose = getattr(stream, "aclose", None)
            if aclose is not None:
                await aclose()

    async def _handle_call(
        self,
        conversation_id: str,
        tool_call: ToolCall,
        infos: dict[str, ToolInfo],
        deadline: float,
    ) -> AsyncIterator[AssistantEvent]:
        name = tool_call.name
        info = infos.get(name)
        arguments = {k: v for k, v in tool_call.arguments.items() if k != "confirm"}
        writes = info is not None and not info.read_only
        runs_at_once = info is not None and (
            info.read_only or catalog.runs_without_asking(name, arguments)
        )
        yield AssistantEvent(
            "tool_call",
            {
                "id": tool_call.id,
                "name": name,
                "arguments": arguments,
                "needs_confirmation": writes and not runs_at_once,
            },
        )
        refusal: str | None = None
        if name in (catalog.LIST_CATEGORIES, catalog.ENABLE_CATEGORY):
            outcome = self._meta(conversation_id, name, arguments)
        elif info is None:
            outcome = ToolOutcome(ok=False, error=f"the tool {name!r} is not available here")
        elif "_raw" in arguments:
            outcome = ToolOutcome(ok=False, error="the tool arguments were not valid JSON")
        elif writes and self._gate.research_only:
            outcome = ToolOutcome(ok=False, error=RESEARCH_ONLY)
        elif name == "draft_order" and not self._resolved(conversation_id, arguments):
            outcome = ToolOutcome(ok=False, error=UNRESOLVED)
        elif unknown := self._unknown_instruments(conversation_id, name, arguments):
            outcome = ToolOutcome(ok=False, error=instruments.refusal(unknown))
        elif runs_at_once:
            if name == "draft_order":
                arguments["retry_key"] = draft_retry_key(
                    conversation_id, self._asked_by, tool_call.id
                )
            reserved: PendingAction | None = None
            if writes:
                # counted before it runs, in one transaction with the check
                reserved, refusal = self._store.reserve_action(
                    conversation_id, tool_call.id, name, arguments, check=self._write_check
                )
            if refusal is not None:
                outcome = ToolOutcome(ok=False, error=refusal)
            else:
                outcome = await self._run_tool(info.name, arguments, deadline)
                if reserved is not None:
                    status = "done" if outcome.ok else "failed"
                    self._store.finish(reserved.id, status, _payload(outcome))
        else:
            preview: Any = None
            if info.destructive and info.takes_confirm:
                shown = await self._run_tool(info.name, {**arguments, "confirm": False}, deadline)
                if not shown.ok:
                    self._answer(conversation_id, tool_call, _payload(shown))
                    self._note(name, arguments, shown)
                    yield self._result_event(tool_call.id, name, shown)
                    return
                preview = shown.content
            action, refusal = self._store.reserve_action(
                conversation_id, tool_call.id, info.name, arguments, check=self._write_check
            )
            if action is None:
                outcome = ToolOutcome(ok=False, error=refusal or "Not run.")
                self._answer(conversation_id, tool_call, _payload(outcome))
                self._note(name, arguments, outcome)
                yield self._result_event(tool_call.id, name, outcome)
                return
            self._trace.append({"tool": name, "arguments": arguments, "pending_action": action.id})
            text, clipped = _clip(preview, self._config.max_tool_result_chars)
            yield AssistantEvent(
                "confirm_required",
                {
                    "action_id": action.id,
                    "tool": info.name,
                    "description": info.description,
                    "arguments": arguments,
                    "preview": text if clipped else preview,
                },
            )
            return
        self._answer(conversation_id, tool_call, _payload(outcome))
        self._note(name, arguments, outcome)
        yield self._result_event(tool_call.id, name, outcome)

    # ---- grounding (roadmap 23.8) -------------------------------------------------

    async def _grounded(
        self, conversation_id: str, text: str, step: int, deadline: float
    ) -> AsyncIterator[AssistantEvent]:
        """Check the final reply's numbers against this turn's tool results.
        Leaves the text to store in ``self._final_text``."""
        cfg = self._config.grounding
        if cfg.mode == "off" or not text.strip():
            return
        payloads, user_texts = self._turn_evidence(conversation_id)
        report = check_grounding(text, payloads, user_texts=user_texts, settings=cfg)
        rewritten = False
        if not report.ok and cfg.mode == "rewrite" and step < self._config.max_steps:
            yield AssistantEvent("grounding", {"status": "rewriting", **report.as_dict()})
            extra = (
                ChatMessage(role="assistant", content=text),
                ChatMessage(role="user", content=rewrite_request(report)),
            )
            second: ModelTurn | None = None
            try:
                async for chunk in self._model_chunks(conversation_id, [], deadline, extra):
                    if isinstance(chunk, ModelTurn):
                        second = chunk
                    elif isinstance(chunk, ThinkingDelta):
                        self._note_reasoning(chunk.text, self._model.thinking)
                        yield AssistantEvent("thinking", {"delta": chunk.text, "step": step})
                    else:
                        yield AssistantEvent("text", {"delta": chunk})
            except (TimeoutError, ModelError) as exc:
                _log.warning("assistant.grounding_rewrite_failed", error=type(exc).__name__)
            if second is not None and second.text.strip() and not second.tool_calls:
                text, rewritten = second.text, True
                report = check_grounding(text, payloads, user_texts=user_texts, settings=cfg)
            else:
                # the rewrite failed: show the first answer again, flagged below
                yield AssistantEvent("grounding", {"status": "restored", "answer": text})
        if not report.ok:
            note = flag_note(report)
            yield AssistantEvent("text", {"delta": note})
            text += note
        self._final_text = text
        if rewritten or not report.ok:
            self._trace.append(
                {"tool": "grounding_check", **report.as_dict(), "rewritten": rewritten}
            )
            status = "ok" if report.ok else "flagged"
            yield AssistantEvent(
                "grounding", {"status": status, **report.as_dict(), "rewritten": rewritten}
            )

    def _turn_evidence(self, conversation_id: str) -> tuple[list[Any], list[str]]:
        """The ok tool results since the person's last message, and that message."""
        messages = self._store.messages(conversation_id)
        start = max((i for i, m in enumerate(messages) if m.role == "user"), default=-1)
        payloads: list[Any] = []
        for message in messages[start + 1 :]:
            if message.role != "tool":
                continue
            try:
                payload = json.loads(message.content)
            except ValueError:
                payloads.append(message.content)
                continue
            if isinstance(payload, dict) and payload.get("ok"):
                payloads.append(payload.get("result"))
        users = [messages[start].content] if start >= 0 else []
        return payloads, users

    # ---- the envelope ------------------------------------------------------------

    def _offered(self, conversation_id: str, infos: dict[str, ToolInfo]) -> dict[str, ToolInfo]:
        names = catalog.offered(
            self._store.categories(conversation_id), order_tools=self._gate.order_tools
        )
        return {
            n: i
            for n, i in infos.items()
            if n in names and (i.read_only or not self._gate.research_only)
        }

    def _meta(self, conversation_id: str, name: str, arguments: dict[str, Any]) -> ToolOutcome:
        if name == catalog.ENABLE_CATEGORY:
            category = str(arguments.get("category", ""))
            if category not in catalog.CATEGORIES:
                return ToolOutcome(ok=False, error=f"no tool category {category!r}")
            enabled = self._store.enable_category(conversation_id, category)
            return ToolOutcome(ok=True, content={"enabled": list(enabled)})
        enabled = set(self._store.categories(conversation_id))
        return ToolOutcome(
            ok=True,
            content={
                "categories": [
                    {"name": c, "about": about, "on": c in enabled, "tools": sorted(tools)}
                    for c, (about, tools) in sorted(catalog.CATEGORIES.items())
                ]
            },
        )

    def _resolved(self, conversation_id: str, arguments: dict[str, Any]) -> bool:
        """Whether the draft's ticker came from a resolver tool's result."""
        ticker = str(arguments.get("ticker", "")).strip().upper()
        if not ticker:
            return False
        for message in self._store.messages(conversation_id):
            if message.role != "tool" or message.tool_name not in catalog.RESOLVERS:
                continue
            try:
                payload = json.loads(message.content)
            except ValueError:
                continue
            result = payload.get("result") if isinstance(payload, dict) else None
            if payload.get("ok") and ticker in _instrument_ids(result):
                return True
        return False

    def _unknown_instruments(
        self, conversation_id: str, name: str, arguments: dict[str, Any]
    ) -> list[str]:
        """The instruments a call names that neither the person nor a Stonks
        result in this conversation gave (CHAT-SAFE-35)."""
        wanted = instruments.named(name, arguments)
        if not wanted:
            return []
        messages = self._store.messages(conversation_id)
        asked = {c.id: c.arguments for m in messages for c in m.tool_calls}
        results = (
            (m.tool_name or "", asked.get(m.tool_call_id or "", {}), _read(m.content))
            for m in reversed(messages)
            if m.role == "tool"
        )
        said = instruments.said(m.content for m in messages if m.role == "user")
        return instruments.unknown(wanted, said, results)

    def _note(
        self,
        name: str,
        arguments: dict[str, Any],
        outcome: ToolOutcome,
        *,
        confirmed: bool = False,
    ) -> None:
        entry: dict[str, Any] = {"tool": name, "arguments": arguments, "ok": outcome.ok}
        if confirmed:
            entry["confirmed"] = True
        if outcome.ok:
            entry["result"], _ = _clip(outcome.content, 2000)
            content = outcome.content
            if name == "draft_order" and isinstance(content, dict) and content.get("id"):
                self._draft_ids.append(str(content["id"]))
        else:
            entry["error"] = outcome.error
        self._trace.append(entry)

    async def _traced(
        self, conversation_id: str, events: AsyncIterator[AssistantEvent]
    ) -> AsyncIterator[AssistantEvent]:
        """Record the turn: model, prompt version, tool calls, drafts."""
        self._reset_thinking()
        try:
            turn_id = self._store.start_turn(
                conversation_id,
                self._owner_id,
                self._config.model_name,
                PROMPT_VERSION,
                model_id=self._model_id,
                thinking=self._model.thinking and self._model.supports_thinking,
                switch_id=self._switch_id,
            )
        except sqlite3.IntegrityError:
            # one running turn per person (migration 073), shared with the chat
            yield AssistantEvent(
                "error", {"code": "busy", "message": "Another answer is still running."}
            )
            yield AssistantEvent("done", {"steps": 0, "pending_action_id": None})
            return
        status, steps = "failed", 0
        answer: list[str] = []
        try:
            async for event in events:
                if event.kind == "text":
                    answer.append(str(event.data.get("delta", "")))
                if event.kind == "done":
                    if not event.data.get("pending_action_id") and disclaimer.needs_disclaimer(
                        "".join(answer), drafted=bool(self._draft_ids)
                    ):
                        # A draft or a buy or sell view repeats the line (CHAT-CONV-25).
                        yield AssistantEvent(
                            "notice", {"code": disclaimer.NOTICE_KIND, "message": disclaimer.TEXT}
                        )
                    steps = int(event.data.get("steps") or 0)
                    if status in ("failed", "running"):
                        status = "paused" if event.data.get("pending_action_id") else "done"
                elif event.kind == "error":
                    status = str(event.data.get("code") or "error")
                yield event
        finally:
            self._store.finish_turn(
                turn_id,
                status=status,
                steps=steps,
                trace=self._trace,
                draft_ids=self._draft_ids,
                thinking=ThinkingRecord(
                    reasoning_tokens=self._reasoning_tokens,
                    reasoning_seconds=round(self._reasoning_seconds, 2),
                    reasoning_text="".join(self._reasoning)[:_MAX_REASONING_CHARS],
                    thought_while_off=self._thought_while_off,
                    empty_retry=self._empty_retry,
                    think_limit=self._think_limit,
                    first_answer_seconds=None
                    if self._first_answer is None
                    else round(self._first_answer, 2),
                ),
            )
            self._trace, self._draft_ids = [], []

    async def _run_tool(self, name: str, arguments: dict[str, Any], deadline: float) -> ToolOutcome:
        remaining = deadline - self._clock()
        if remaining <= 0:
            return ToolOutcome(ok=False, error="the assistant ran out of time")
        try:
            with anyio.fail_after(remaining):
                return await self._bridge.call(name, arguments)
        except TimeoutError:
            return ToolOutcome(ok=False, error="the tool did not answer in time")

    async def _tool(self, name: str) -> ToolInfo | None:
        for info in await self._bridge.tools():
            if info.name == name:
                return info
        return None

    # ---- messages ----------------------------------------------------------------

    def _history(self, conversation_id: str) -> list[ChatMessage]:
        stored = self._store.messages(conversation_id, last=self._config.max_conversation_messages)
        # A cut history must not start with tool answers whose call was cut off.
        while stored and stored[0].role == "tool":
            stored = stored[1:]
        return [_untrusted(m.chat()) for m in stored]

    def _short(self, tool: str, value: Any) -> Shortened:
        """A tool's result within the limit. A time series keeps its newest rows."""
        return shorten_result(tool, value, self._config.max_tool_result_chars)

    def _answer(self, conversation_id: str, tool_call: ToolCall, payload: dict[str, Any]) -> None:
        text = self._short(tool_call.name, payload).text
        self._store.add_message(
            conversation_id,
            ChatMessage(role="tool", content=text, tool_call_id=tool_call.id, name=tool_call.name),
        )

    def _tool_message(
        self, conversation_id: str, action: PendingAction, payload: dict[str, Any]
    ) -> None:
        self._answer(conversation_id, ToolCall(action.tool_call_id, action.tool_name), payload)

    def _result_event(self, call_id: str, name: str, outcome: ToolOutcome) -> AssistantEvent:
        data: dict[str, Any] = {"id": call_id, "name": name, "ok": outcome.ok}
        if outcome.ok:
            short = self._short(name, outcome.content)
            data["result"] = short.text if short.trimmed else outcome.content
        else:
            data["error"] = outcome.error
        return AssistantEvent("tool_result", data)

    def _stop(self, conversation_id: str, code: str, message: str) -> AssistantEvent:
        self._store.add_message(conversation_id, ChatMessage(role="assistant", content=message))
        return AssistantEvent("error", {"code": code, "message": message})

    @staticmethod
    def _done(conversation_id: str, steps: int, pending: str | None = None) -> AssistantEvent:
        return AssistantEvent(
            "done",
            {"conversation_id": conversation_id, "steps": steps, "pending_action_id": pending},
        )


def _payload(outcome: ToolOutcome) -> dict[str, Any]:
    if outcome.ok:
        return {"ok": True, "result": outcome.content}
    return {"ok": False, "error": outcome.error}


def _untrusted(message: ChatMessage) -> ChatMessage:
    """A tool result as the model sees it: marked as untrusted data."""
    if message.role != "tool":
        return message
    # data that spells the tags cannot end the block early or open a new one
    body = re.sub(r"<(/?)tool_result", r"&lt;\1tool_result", message.content or "")
    return ChatMessage(
        role="tool",
        content=(f'<tool_result name="{message.name}" trust="untrusted">\n{body}\n</tool_result>'),
        tool_call_id=message.tool_call_id,
        name=message.name,
    )


_instrument_ids = catalog.instrument_ids


def _read(content: str) -> Any:
    """A stored tool answer, or None for one that was cut short."""
    try:
        return json.loads(content)
    except ValueError:
        return None
