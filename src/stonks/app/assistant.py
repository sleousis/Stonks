"""AssistantService: the in-app AI assistant (roadmap 20.4).

Conversations belong to one person (another person's reads as missing).
A turn runs the :class:`~stonks.assistant.loop.AgentLoop` with the
configured model and the MCP tools, as the signed-in person (see
:mod:`stonks.assistant.tools`). The service yields plain
:class:`AssistantEvent` values: the REST API streams them as server-sent
events, and :meth:`AssistantService.collect` gathers them for callers that
do not stream.

Checks (permission, configured, ownership, action state) run when a turn
is opened, before anything streams, so they answer as normal problems.

A message may name a model from the ``[[assistant.models]]`` catalog and
turn thinking on or off; otherwise the defaults apply (docs/assistant.md).
Every turn starts with a ``model`` event naming the model. One model fits
the GPU at a time, so a turn first takes its place in the model slot's
queue (:mod:`stonks.assistant.slot`): while it waits it streams
``model_wait`` events, and while its model loads ``model_switch`` events
with each phase. A switch that fails ends the turn before the message is
stored, so the chat can put it back in the composer (CHAT-MODEL-8).

Each turn runs inside the person's safety gate
(:mod:`stonks.assistant.guard`): research only while frozen, while a kill
switch covers them, for a research-only conversation, or when order tools
are off. Every write is counted, and a burst freezes the assistant.
"""

from __future__ import annotations

import threading
import time
from collections.abc import AsyncGenerator, AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, aclosing, asynccontextmanager, nullcontext
from datetime import UTC, date, datetime
from typing import Any, Literal

import anyio
from pydantic import BaseModel, ConfigDict, Field

from stonks.app.context import AppContext
from stonks.app.errors import ConfigurationError, ConflictError, FieldError, NotFoundError
from stonks.app.pagination import Page
from stonks.app.serialize import UtcDatetime
from stonks.assistant import guard
from stonks.assistant.errors import ModelUnavailable
from stonks.assistant.gpu import gpu_free_bytes, gpu_used_mb
from stonks.assistant.loop import ActionConflict, AgentLoop, AssistantEvent, EventKind
from stonks.assistant.model import (
    ChatModel,
    ModelChunk,
    OpenAICompatibleModel,
)
from stonks.assistant.prompt import PROMPT_VERSION
from stonks.assistant.settings import (
    MODEL_ID_PATTERN,
    AssistantConfig,
    AssistantModelSpec,
    Thinking,
    UnknownModel,
)
from stonks.assistant.slot import ModelSlot, Ticket
from stonks.assistant.store import (
    ActionNotFound,
    ConversationNotFound,
    ConversationStore,
    PendingAction,
    StoredMessage,
)
from stonks.assistant.tools import McpToolBridge, ToolBridge
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.logging import get_logger

_log = get_logger("stonks.app.assistant")

ModelFactory = Callable[[AssistantConfig], ChatModel]
#: ``(ASGI app, principal) -> bridge``: the tools a turn may call.
BridgeFactory = Callable[[Any, Principal], ToolBridge]

NOT_CONFIGURED = (
    "the assistant is off: set [assistant] base_url to an OpenAI-compatible endpoint "
    "(Ollama, vLLM or a llama.cpp server)"
)


#: How often a waiting turn looks at its place in the queue.
_POLL_SECONDS = 0.1
#: The longest a scheduled model call waits for the slot.
_SCHEDULED_WAIT_SECONDS = 300.0


# ---- views and requests -----------------------------------------------------------


class AssistantModelView(BaseModel):
    """One model a person may choose in the chat."""

    id: str = Field(description="The id a message names in its model field.")
    label: str = Field(description="What the chat shows, e.g. Gemma 4 12B.")
    model: str = Field(description="The name the model endpoint serves.")
    supports_thinking: bool = Field(description="Thinking can be turned on and off.")
    supports_vision: bool = Field(description="The model reads images.")
    cutoff: date | None = Field(
        description="The official training cutoff, or null when the maker states none."
    )
    research: bool = Field(
        description="The research loop can run with this model (it needs a cutoff)."
    )


def model_view(config: AssistantConfig, spec: AssistantModelSpec) -> AssistantModelView:
    return AssistantModelView(
        id=spec.id,
        label=spec.label,
        model=spec.model,
        supports_thinking=spec.supports_thinking,
        supports_vision=spec.supports_vision,
        cutoff=spec.cutoff,
        research=config.cutoff_for(spec.id) is not None,
    )


class AssistantStatusView(BaseModel):
    enabled: bool = Field(description="True when a model endpoint is configured.")
    model: str | None = Field(description="The default model's endpoint name, when enabled.")
    default_model: str | None = Field(
        default=None, description="The id of the model a message uses when it names none."
    )
    thinking: Thinking = Field(
        default="off", description="Whether a message thinks first when it does not say."
    )
    thinking_allowed: bool = Field(
        default=True, description="False: an admin turned thinking off for every chat."
    )
    think_timeout_seconds: float = Field(
        default=60.0, description="Longest a model thinks in one call before it must answer."
    )
    lock_to_default: bool = Field(
        default=False, description="An admin locked every chat to the default model."
    )
    models: list[AssistantModelView] = Field(
        default_factory=list[AssistantModelView],
        description="The models a person may choose, when enabled.",
    )
    max_steps: int
    max_tokens: int
    timeout_seconds: float
    prompt_version: str = PROMPT_VERSION
    order_tools: bool = Field(
        default=False, description="The assistant may draft orders for you to approve."
    )
    research_only: bool = Field(default=True, description="No write tool at all for you right now.")
    frozen_until: datetime | None = Field(
        default=None, description="A burst of writes froze your assistant until then."
    )
    reason: str | None = None


class ConversationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(default="", max_length=80)
    research_only: bool = Field(
        default=False, description="Offer no write tool at all in this conversation."
    )


class TurnView(BaseModel):
    """One recorded turn: the model, the prompt version, every tool call and
    result, and the drafts it made."""

    id: str
    model: str
    prompt_version: str
    status: str
    steps: int
    trace: list[dict[str, Any]]
    draft_ids: list[str]
    started_at: UtcDatetime
    finished_at: UtcDatetime | None
    model_id: str | None = Field(default=None, description="The catalog id of the model.")
    thinking: bool = Field(default=False, description="The turn ran with thinking on.")
    reasoning_tokens: int = Field(default=0, description="Thinking chunks, about one token each.")
    reasoning_seconds: float = 0.0
    reasoning: str = Field(default="", description="The model's thinking, never the answer.")
    thought_while_off: bool = Field(
        default=False, description="The model thought although thinking was off."
    )
    empty_retry: bool = Field(
        default=False, description="The answer was empty and was asked for again without thinking."
    )
    think_limit: bool = Field(
        default=False, description="Thinking was stopped by its limit or Answer now."
    )
    first_answer_seconds: float | None = Field(
        default=None, description="Seconds from the turn's start to the first answer token."
    )
    switch_id: str | None = Field(
        default=None, description="The model switch this turn waited for."
    )
    model_digest: str | None = Field(default=None, description="The model's digest (CHAT-OBS-2).")
    skill_id: str | None = None
    skill_version: int | None = None
    prefs_version: int | None = Field(
        default=None, description="The version of your own instructions the turn used."
    )
    catalog_version: str | None = Field(default=None, description="The tool catalog's version.")
    grounding_outcome: str | None = Field(
        default=None, description="ok, flagged, timed_out or no_figures."
    )
    attachment_hashes: list[str] = Field(
        default_factory=list[str], description="SHA-256 of each file sent with the turn."
    )


class TurnChoice(BaseModel):
    """The model and thinking switch of one turn (both optional)."""

    model_config = ConfigDict(extra="forbid")

    model: str | None = Field(
        default=None,
        pattern=MODEL_ID_PATTERN,
        description="A model id from the status route's models. Null: the default model.",
    )
    thinking: bool | None = Field(
        default=None,
        description="Think before answering (models that support it). Null: the setting, "
        "off unless an admin changed it.",
    )


class MessageCreate(TurnChoice):
    content: str = Field(min_length=1, max_length=8000)


class ActionDecision(TurnChoice):
    approve: bool = Field(description="true runs the action, false drops it.")


class ConversationView(BaseModel):
    id: str
    title: str
    research_only: bool = False
    created_at: datetime
    updated_at: datetime
    model: str | None = Field(
        default=None, description="The model id this chat last chose; null: the default."
    )
    thinking: bool | None = Field(
        default=None, description="The thinking choice this chat last made; null: the setting."
    )


class ConversationChoice(TurnChoice):
    """Set a chat's model and thinking without sending (CHAT-THINK-12)."""


class ConversationChoiceView(BaseModel):
    """A chat's kept model and thinking choice."""

    id: str
    model: str | None = Field(description="The model id this chat chose; null: the default.")
    thinking: bool = Field(description="Whether this chat thinks before answering.")


class ToolCallView(BaseModel):
    id: str
    name: str
    arguments: dict[str, Any]


class MessageView(BaseModel):
    id: int
    role: Literal["user", "assistant", "tool"]
    content: str
    tool_calls: list[ToolCallView] = Field(default_factory=list[ToolCallView])
    tool_call_id: str | None = None
    tool_name: str | None = None
    created_at: datetime


class PendingActionView(BaseModel):
    id: str
    tool_call_id: str
    tool_name: str
    arguments: dict[str, Any]
    status: Literal["pending", "approved", "rejected", "done", "failed"]
    created_at: datetime


class ConversationDetailView(ConversationView):
    messages: list[MessageView]
    pending_actions: list[PendingActionView] = Field(
        description="Write actions waiting for you to approve or reject."
    )


class AssistantEventView(BaseModel):
    """One server-sent event of a turn. ``kind`` is also the SSE event name.

    - ``model``: ``{id, label, model, thinking, supports_thinking}``: the model
      of this turn, first
    - ``notice``: ``{code, message}``: a line for the transcript, e.g.
      ``locked`` (an admin set one model for all chats), ``thinking_off``
      (thinking turned off by an admin or not supported), ``think_limit``,
      ``answer_now``, ``empty_answer_retry``
    - ``model_wait``: ``{position, wait_seconds, others, model, loaded}``: the
      turn waits in the model queue (another chat uses the GPU)
    - ``model_switch``: a switch view (see the model routes): the model of
      this turn is loading, phase by phase. A failed switch ends the turn
      with ``error`` and a ``done`` with ``unsent`` true: the message was not
      stored
    - ``thinking``: ``{delta, step}``, a piece of the model's thinking, never
      part of the answer
    - ``text``: ``{delta}``, a piece of the answer
    - ``tool_call``: ``{id, name, arguments, needs_confirmation}``
    - ``tool_result``: ``{id, name, ok, result | error}``
    - ``confirm_required``: ``{action_id, tool, description, arguments, preview}``
    - ``grounding``: ``{status, ok, checked, ungrounded, ...}``: the numeric
      grounding check (``rewriting``: the answer so far is replaced by a
      rewrite, ``restored``: ``{answer}`` is shown again, ``ok`` or ``flagged``)
    - ``error``: ``{code, message}`` (``model_error``, ``model_restarted``,
      ``empty_answer``, ``timeout``, ``max_steps``, a switch's code, ...)
    - ``done``: ``{conversation_id, steps, pending_action_id, unsent}``, always last
    """

    kind: EventKind
    data: dict[str, Any]


def event_view(event: AssistantEvent) -> AssistantEventView:
    return AssistantEventView(kind=event.kind, data=event.data)


def _conversation_view(c: Any) -> ConversationView:
    return ConversationView(
        id=c.id,
        title=c.title,
        research_only=bool(getattr(c, "research_only", False)),
        created_at=datetime.fromisoformat(c.created_at),
        updated_at=datetime.fromisoformat(c.updated_at),
        model=getattr(c, "model_id", None),
        thinking=getattr(c, "thinking", None),
    )


def _message_view(m: StoredMessage) -> MessageView:
    return MessageView(
        id=m.id,
        role=m.role,  # type: ignore[arg-type]  # stored rows are never system
        content=m.content,
        tool_calls=[
            ToolCallView(id=c.id, name=c.name, arguments=c.arguments) for c in m.tool_calls
        ],
        tool_call_id=m.tool_call_id,
        tool_name=m.tool_name,
        created_at=datetime.fromisoformat(m.created_at),
    )


def _action_view(a: PendingAction) -> PendingActionView:
    return PendingActionView(
        id=a.id,
        tool_call_id=a.tool_call_id,
        tool_name=a.tool_name,
        arguments=a.arguments,
        status=a.status,
        created_at=datetime.fromisoformat(a.created_at),
    )


def default_model(
    config: AssistantConfig, *, provider: Literal["ollama", "openai"] | None = None
) -> ChatModel:
    """The OpenAI-compatible endpoint (legacy turns, briefings, research)
    for the configured model, with its thinking switch. A native Ollama
    root URL gets its ``/v1`` added.

    ``provider`` is the server kind when the caller has probed it. Unless
    it is OpenAI, every request carries ``keep_alive``, so Ollama unloads
    an idle model after it (performance plan row 25). Other servers
    ignore the field."""
    assert config.base_url is not None
    url = config.base_url.rstrip("/")
    if config.provider != "openai" and not url.endswith("/v1"):
        url += "/v1"
    spec = config.default_spec
    kind = provider or config.provider
    return OpenAICompatibleModel(
        url,
        spec.model,
        api_key=AssistantConfig.api_key(),
        timeout=config.deadline_seconds,
        connect_timeout=config.connect_timeout_seconds,
        thinking=config.thinking_on,
        supports_thinking=spec.supports_thinking,
        keep_alive=None if kind == "openai" else config.keep_alive,
    )


def turn_config(config: AssistantConfig, choice: TurnChoice) -> AssistantConfig:
    """``config`` for one turn with the model and thinking it asked for."""
    try:
        return config.for_turn(choice.model, choice.thinking)
    except UnknownModel as exc:
        raise FieldError("model", "unknown_model", str(exc)) from None


#: A place in the chat's line for one model call, waited for at most so long.
ModelPlace = Callable[[float], AbstractAsyncContextManager[None]]


class SlotBoundModel(ChatModel):
    """A model whose every call is scheduled work (the research loop). It
    waits in the chat's line behind people (``place``), then takes a place in
    the model slot's queue, in the order a chat turn does. It never starts a
    switch while a person waits (CHAT-MODEL-28)."""

    def __init__(
        self, inner: ChatModel, slot: ModelSlot | None, model: str, place: ModelPlace | None = None
    ) -> None:
        self._inner = inner
        self._slot = slot
        self._model = model
        self._place = place
        self.name = inner.name
        self.thinking = inner.thinking
        self.supports_thinking = inner.supports_thinking

    async def ping(self) -> None:
        await self._inner.ping()

    def with_thinking(self, on: bool) -> ChatModel:
        return SlotBoundModel(self._inner.with_thinking(on), self._slot, self._model, self._place)

    async def stream(
        self,
        messages: Any,
        tools: Any,
        *,
        max_tokens: int,
        temperature: float,
    ) -> AsyncIterator[ModelChunk]:
        place = self._place(_SCHEDULED_WAIT_SECONDS) if self._place else nullcontext()
        async with place, self._lease():
            async for chunk in self._inner.stream(
                messages, tools, max_tokens=max_tokens, temperature=temperature
            ):
                yield chunk

    @asynccontextmanager
    async def _lease(self) -> AsyncIterator[None]:
        if self._slot is None:
            yield
            return
        ticket = self._slot.request_turn(self._model, requester_id=None, interactive=False)
        try:
            await _wait(ticket, _SCHEDULED_WAIT_SECONDS)
            if ticket.status != "granted":
                raise ModelUnavailable(ticket.error_code or "wait_timeout", ticket.error)
            yield
        finally:
            if ticket.status == "granted":
                ticket.release()
            else:
                ticket.cancel()


@asynccontextmanager
async def slot_gate(
    slot: ModelSlot,
    model: str,
    requester_id: str,
    emit: Callable[[str, dict[str, Any]], None],
    *,
    wait_seconds: float | None = None,
    scheduled: bool = False,
) -> AsyncIterator[None]:
    """Hold the model slot for one model call of the agentic chat: wait for
    a switch that loads ``model`` (or for running answers on another
    model), and say each phase as a ``status`` event, so the chat shows the
    switch (CHAT-MODEL-3, -25). The wait is capped (CHAT-FAIL-32). A failed
    switch or a wait past the cap raises :class:`ModelUnavailable` with the
    slot's code and plain reason (CHAT-FAIL-31). A ``scheduled`` turn (a task,
    a briefing) never starts a switch while a person waits (CHAT-MODEL-28)."""
    ticket = slot.request_turn(
        model, requester_id=None if scheduled else requester_id, interactive=not scheduled
    )
    started = int(time.time() * 1000)
    limit = wait_seconds if wait_seconds is not None else slot.turn_wait_seconds()
    try:
        with anyio.move_on_after(limit):
            async with aclosing(_queue_events(ticket)) as events:
                async for event in events:
                    if event.kind == "model_switch":
                        emit(
                            "status",
                            {"phase": "loading_model", "startedAt": started, "switch": event.data},
                        )
                    else:
                        emit("status", {"phase": "queued", "startedAt": started, **event.data})
        if not ticket.done:
            raise ModelUnavailable("wait_timeout", "It did not get ready in time")
        if ticket.status != "granted":
            raise ModelUnavailable(
                ticket.error_code, ticket.error, retry_in_seconds=ticket.retry_in_seconds
            )
        yield
    finally:
        if ticket.status == "granted":
            ticket.release()
        else:
            ticket.cancel()


def _loaded_config(config: AssistantConfig, loaded: str | None) -> AssistantConfig:
    """``config`` on the loaded model when it is a catalog model and no admin
    locked chats to the default (CHAT-MODEL-38), else ``config`` as it is."""
    if loaded is None or config.lock_to_default or loaded == config.model_name:
        return config
    spec = next((m for m in config.models if m.model == loaded), None)
    if spec is None:  # another client's model: not the assistant's to use
        return config
    return config.for_turn(spec.id)


async def _wait(ticket: Ticket, limit: float) -> None:
    waited = 0.0
    while not ticket.done and waited < limit:
        await anyio.sleep(_POLL_SECONDS)
        waited += _POLL_SECONDS
    ticket.drain()


def _admin_notifier(context: AppContext) -> Callable[[str, str, str], None]:
    """Tell admins once per model server incident (CHAT-MODEL-13, -34)."""

    def notify(key: str, title: str, body: str) -> None:
        from stonks.notify.events import Audience, Event
        from stonks.notify.router import configured_router

        day = datetime.now(UTC).date().isoformat()
        event = Event(
            category="system",
            title=title,
            body=body,
            audience=Audience.admins(),
            level="warning",
            dedupe_key=f"assistant-model:{key}:{day}",
            deep_link="/health",
        )
        with context.state() as state:
            configured_router(state).publish(event)

    return notify


def default_bridge(app: Any, principal: Principal) -> ToolBridge:
    return McpToolBridge(app, principal)


class AssistantService:
    def __init__(
        self,
        context: AppContext,
        *,
        model_factory: ModelFactory | None = None,
        bridge_factory: BridgeFactory | None = None,
        clock: Callable[[], datetime] | None = None,
        slot: ModelSlot | None = None,
    ) -> None:
        self._ctx = context
        self._clock = clock or (lambda: datetime.now(UTC))
        self._store = ConversationStore(context.state)
        self.model_factory: ModelFactory = model_factory or default_model
        self.bridge_factory: BridgeFactory = bridge_factory or default_bridge
        if slot is None and model_factory is None:
            from stonks.assistant.switch_store import SwitchStore

            slot = ModelSlot(
                lambda: self.config,
                SwitchStore(context.state),
                free_gpu=gpu_free_bytes,
                gpu_used=gpu_used_mb,
                notify=_admin_notifier(context),
            )
        #: The one model slot; None with an injected model (tests, evals).
        self.slot: ModelSlot | None = slot
        #: "Answer now" flags of running turns, by conversation (CHAT-THINK-5).
        self._answer_now: dict[str, threading.Event] = {}
        #: The chat of each turn of the deprecated message route running now,
        #: by its "answer now" flag: a refused second turn in the same chat
        #: takes away only its own entry. Such a turn takes the person's one
        #: place, as a chat turn does.
        self._open_turns: dict[threading.Event, str] = {}
        #: Set by ``Services.create``: that place is free again, so the
        #: person's next queued chat message may start.
        self.on_turn_end: Callable[[str], None] | None = None
        #: Set by ``Services.create``: the chat's line for the one model.
        self.scheduled_place: ModelPlace | None = None

    def has_open_turn(self, conversation_id: str) -> bool:
        return conversation_id in self._open_turns.values()

    def start(self) -> None:
        """Start the model slot (in the background; it never blocks startup)."""
        if self.slot is not None:
            try:
                self.slot.start()
            except Exception as exc:  # never stop the app over the assistant
                _log.warning("assistant.slot_start_failed", error=str(exc))

    def stop(self) -> None:
        if self.slot is not None:
            self.slot.stop()

    def scheduled_config(self, config: AssistantConfig, *, use_loaded: bool) -> AssistantConfig:
        """The config a scheduled task runs on. With ``use_loaded`` (a
        briefing whose settings allow it) it is on the model the server holds
        now when that is one of the assistant's models, so the task needs no
        switch (CHAT-MODEL-28). The research loop never asks for it: its
        evidence is tied to the chosen model's training cutoff."""
        if use_loaded and self.slot is not None:
            return _loaded_config(config, self.slot.loaded_model())
        return config

    def scheduled_model_factory(
        self, config: AssistantConfig, *, use_loaded: bool = False
    ) -> ChatModel:
        """The model for the research loop: each call waits behind people's
        chats and queues in the slot as scheduled work. ``use_loaded`` as in
        :meth:`scheduled_config`."""
        config = self.scheduled_config(config, use_loaded=use_loaded)
        model = self.model_factory(config)
        if self.slot is None and self.scheduled_place is None:
            return model
        return SlotBoundModel(model, self.slot, config.model_name, self.scheduled_place)

    def answer_now(self, principal: Principal, conversation_id: str) -> bool:
        """End the running turn's thinking and ask for the answer (CHAT-THINK-5).
        False when no turn of this chat is thinking."""
        require(principal, Permission.READ)
        self._owned(principal, conversation_id)
        flag = self._answer_now.get(conversation_id)
        if flag is None:
            return False
        flag.set()
        return True

    def set_choice(
        self, principal: Principal, conversation_id: str, body: ConversationChoice
    ) -> ConversationChoiceView:
        """Keep a chat's model and thinking choice (CHAT-THINK-12)."""
        require(principal, Permission.READ)
        self._owned(principal, conversation_id)
        turn_config(self.config, body)  # an unknown model is refused here
        self._store.set_choice(conversation_id, model_id=body.model, thinking=body.thinking)
        conv = self._owned(principal, conversation_id)
        return ConversationChoiceView(id=conv.id, model=conv.model_id, thinking=bool(conv.thinking))

    def _choice(self, conv: Any, body: TurnChoice) -> TurnChoice:
        """The message's choice, else the chat's last one; an explicit
        choice is kept on the chat."""
        cfg = self.config
        stored_model = getattr(conv, "model_id", None)
        if stored_model is not None and cfg.find(stored_model) is None:
            stored_model = None  # the catalog changed: back to the default
        model = body.model if body.model is not None else stored_model
        thinking = body.thinking if body.thinking is not None else getattr(conv, "thinking", None)
        if body.model is not None or body.thinking is not None:
            self._store.set_choice(conv.id, model_id=model, thinking=thinking)
        return TurnChoice(model=model, thinking=thinking)

    @property
    def config(self) -> AssistantConfig:
        return self._ctx.settings.assistant

    # ---- reads and conversation admin ----------------------------------------

    def status(self, principal: Principal) -> AssistantStatusView:
        require(principal, Permission.READ)
        cfg = self.config
        with self._ctx.state() as state:
            gate = guard.gate_for(state, principal.user_id, cfg.envelope, now=self._clock())
        return AssistantStatusView(
            enabled=cfg.enabled,
            model=cfg.model_name if cfg.enabled else None,
            default_model=cfg.default_spec.id if cfg.enabled else None,
            thinking=cfg.thinking_default,
            thinking_allowed=cfg.thinking_allowed,
            think_timeout_seconds=cfg.think_timeout_seconds,
            lock_to_default=cfg.lock_to_default,
            models=[model_view(cfg, m) for m in cfg.models] if cfg.enabled else [],
            max_steps=cfg.max_steps,
            max_tokens=cfg.max_tokens,
            timeout_seconds=cfg.deadline_seconds,
            order_tools=gate.order_tools,
            research_only=gate.research_only or not gate.order_tools,
            frozen_until=datetime.fromisoformat(gate.frozen_until) if gate.frozen_until else None,
            reason=gate.reason,
        )

    def turns(self, principal: Principal, conversation_id: str) -> list[TurnView]:
        """The recorded turns of one of your conversations, oldest first."""
        require(principal, Permission.READ)
        self._owned(principal, conversation_id)
        return [
            TurnView(
                id=t["id"],
                model=t["model"],
                prompt_version=t["prompt_version"],
                status=t["status"],
                steps=t["steps"],
                trace=t["trace"],
                draft_ids=t["draft_ids"],
                started_at=datetime.fromisoformat(t["started_at"]),
                finished_at=(
                    datetime.fromisoformat(t["finished_at"]) if t["finished_at"] else None
                ),
                model_id=t["model_id"],
                thinking=t["thinking"],
                reasoning_tokens=t["reasoning_tokens"],
                reasoning_seconds=t["reasoning_seconds"],
                reasoning=t["reasoning"],
                thought_while_off=t["thought_while_off"],
                empty_retry=t["empty_retry"],
                think_limit=t["think_limit"],
                first_answer_seconds=t["first_answer_seconds"],
                switch_id=t["switch_id"],
                model_digest=t.get("model_digest"),
                skill_id=t.get("skill_id"),
                skill_version=t.get("skill_version"),
                prefs_version=t.get("prefs_version"),
                catalog_version=t.get("catalog_version"),
                grounding_outcome=t.get("grounding_outcome"),
                attachment_hashes=t.get("attachment_hashes") or [],
            )
            for t in self._store.turns(conversation_id)
        ]

    def clear_freeze(self, principal: Principal, *, reason: str) -> bool:
        """Unfreeze your assistant after a burst (a fresh second factor and a
        reason)."""
        require(principal, Permission.KILLSWITCH_RESUME)
        with self._ctx.state() as state:
            cleared = guard.clear_freeze(
                state, principal.user_id, actor=principal.actor, reason=reason
            )
        _log.warning("assistant.freeze_cleared", user_id=principal.user_id, cleared=cleared)
        return cleared

    def list(self, principal: Principal, *, limit: int, offset: int) -> Page[ConversationView]:
        require(principal, Permission.READ)
        rows, total = self._store.list(principal.user_id, limit=limit, offset=offset)
        return Page[ConversationView](
            items=[_conversation_view(c) for c in rows], total=total, limit=limit, offset=offset
        )

    def create(self, principal: Principal, body: ConversationCreate) -> ConversationView:
        require(principal, Permission.READ)
        return _conversation_view(
            self._store.create(principal.user_id, body.title, research_only=body.research_only)
        )

    def get(self, principal: Principal, conversation_id: str) -> ConversationDetailView:
        require(principal, Permission.READ)
        conv = self._owned(principal, conversation_id)
        base = _conversation_view(conv)
        return ConversationDetailView(
            **base.model_dump(),
            messages=[_message_view(m) for m in self._store.messages(conv.id)],
            pending_actions=[_action_view(a) for a in self._store.pending(conv.id)],
        )

    def delete(self, principal: Principal, conversation_id: str) -> None:
        require(principal, Permission.READ)
        self._owned(principal, conversation_id)
        self._store.delete(principal.user_id, conversation_id)

    # ---- turns ------------------------------------------------------------------

    def open_message(
        self, principal: Principal, app: Any, conversation_id: str, body: MessageCreate
    ) -> AsyncIterator[AssistantEvent]:
        """Check everything, then return the turn's events (not started)."""
        require(principal, Permission.READ)
        self._configured()
        conv = self._owned(principal, conversation_id)
        choice = self._choice(conv, body)
        cfg = turn_config(self.config, choice)
        from stonks.quotas.service import quotas_for

        quotas_for(self._ctx).charge(principal.user_id, "assistant_messages_per_day")
        return self._run(
            principal,
            app,
            lambda loop: loop.send(conversation_id, body.content),
            research_only=conv.research_only,
            config=cfg,
            asked=choice,
            conversation_id=conversation_id,
        )

    def open_decision(
        self,
        principal: Principal,
        app: Any,
        conversation_id: str,
        action_id: str,
        body: ActionDecision,
    ) -> AsyncIterator[AssistantEvent]:
        require(principal, Permission.READ)
        self._configured()
        conv = self._owned(principal, conversation_id)
        choice = self._choice(conv, body)
        cfg = turn_config(self.config, choice)
        try:
            action = self._store.action(conversation_id, action_id)
        except ActionNotFound:
            raise NotFoundError(f"no action {action_id!r} in this conversation") from None
        if action.status != "pending":
            raise ConflictError(f"action {action_id} was already {action.status}")
        return self._run(
            principal,
            app,
            lambda loop: loop.decide(conversation_id, action, body.approve),
            research_only=conv.research_only,
            config=cfg,
            asked=choice,
            conversation_id=conversation_id,
        )

    async def collect(self, events: AsyncIterator[AssistantEvent]) -> list[AssistantEvent]:
        """Every event of a turn, for callers that do not stream."""
        return [e async for e in events]

    async def _run(
        self,
        principal: Principal,
        app: Any,
        start: Callable[[AgentLoop], AsyncIterator[AssistantEvent]],
        *,
        research_only: bool = False,
        config: AssistantConfig | None = None,
        asked: TurnChoice | None = None,
        conversation_id: str | None = None,
    ) -> AsyncIterator[AssistantEvent]:
        cfg = config or self.config
        spec = cfg.default_spec
        yield AssistantEvent(
            "model",
            {
                "id": spec.id,
                "label": spec.label,
                "model": spec.model,
                "thinking": cfg.thinking_on,
                "supports_thinking": spec.supports_thinking,
            },
        )
        for notice in _notices(cfg, asked):
            yield notice
        ticket: Ticket | None = None
        if self.slot is not None:
            ticket = self.slot.request_turn(spec.model, requester_id=principal.user_id)
            try:
                async for event in _queue_events(ticket):
                    yield event
            except BaseException:
                ticket.cancel()  # the client left while it waited
                raise
            if ticket.status != "granted":
                yield AssistantEvent(
                    "error",
                    {
                        "code": ticket.error_code or "model_unavailable",
                        "message": ticket.error or "The model is not available now",
                        "switch_id": ticket.switch_id,
                        "retry_in_seconds": ticket.retry_in_seconds,
                    },
                )
                yield AssistantEvent(
                    "done",
                    {
                        "conversation_id": conversation_id,
                        "steps": 0,
                        "pending_action_id": None,
                        "unsent": True,
                    },
                )
                return
        stop = threading.Event()
        bridge: ToolBridge | None = None
        # From here on the turn holds the model slot: everything that can fail
        # is inside the try, so the slot always gets it back.
        try:
            envelope = cfg.envelope
            with self._ctx.state() as state:
                gate = guard.gate_for(
                    state,
                    principal.user_id,
                    envelope,
                    research_only=research_only,
                    now=self._clock(),
                )

            write_check = guard.write_limiter(principal.user_id, envelope, clock=self._clock)
            if conversation_id is not None:
                self._answer_now[conversation_id] = stop
                self._open_turns[stop] = conversation_id
            model = self.model_factory(cfg)
            bridge = self.bridge_factory(app, principal)
            loop = AgentLoop(
                model,
                bridge,
                self._store,
                cfg,
                gate=gate,
                write_check=write_check,
                owner_id=principal.user_id,
                answer_now=stop.is_set,
                model_id=spec.id,
                switch_id=None if ticket is None else ticket.switch_id,
            )
            async for event in start(loop):
                if (
                    event.kind == "error"
                    and event.data.get("code") in ("model_error", "model_restarted")
                    and self.slot is not None
                ):
                    self.slot.mark_unknown()  # read the server again before the next turn
                yield event
        except ActionConflict as exc:
            yield AssistantEvent("error", {"code": "conflict", "message": str(exc)})
            yield AssistantEvent("done", {"steps": 0, "pending_action_id": None})
        finally:
            if conversation_id is not None and self._answer_now.get(conversation_id) is stop:
                self._answer_now.pop(conversation_id, None)
            self._open_turns.pop(stop, None)
            if ticket is not None:
                ticket.release()
            if self.on_turn_end is not None:
                self.on_turn_end(principal.user_id)
            if bridge is not None:
                await bridge.aclose()
            _log.info("assistant.turn_end", user_id=principal.user_id)

    def _configured(self) -> None:
        if not self.config.enabled:
            raise ConfigurationError(NOT_CONFIGURED)

    def _owned(self, principal: Principal, conversation_id: str) -> Any:
        try:
            return self._store.get(principal.user_id, conversation_id)
        except ConversationNotFound:
            raise NotFoundError(f"no conversation {conversation_id!r}") from None


def _notices(cfg: AssistantConfig, asked: TurnChoice | None) -> list[AssistantEvent]:
    """Transcript lines when the turn runs other than asked: an admin lock
    (CHAT-MODEL-38), thinking turned off by an admin (CHAT-THINK-9) or not
    supported by the model (CHAT-THINK-7)."""
    out: list[AssistantEvent] = []
    if asked is None:
        return out
    spec = cfg.default_spec
    if cfg.lock_to_default and asked.model is not None and asked.model != spec.id:
        out.append(
            AssistantEvent(
                "notice",
                {"code": "locked", "message": f"Your admin set {spec.label} for all chats"},
            )
        )
    wants = asked.thinking if asked.thinking is not None else cfg.thinking_default == "on"
    if wants and not cfg.thinking_on:
        message = (
            "Thinking is turned off by your admin"
            if not cfg.thinking_allowed or cfg.thinking is False
            else f"{spec.label} does not support thinking"
        )
        out.append(AssistantEvent("notice", {"code": "thinking_off", "message": message}))
    return out


async def _queue_events(ticket: Ticket) -> AsyncGenerator[AssistantEvent]:
    """The slot's news for a waiting turn: its place, then the phases of the
    switch that loads its model (CHAT-MODEL-3, -25)."""
    while True:
        for item in ticket.drain():
            if item.get("type") == "switch":
                yield AssistantEvent("model_switch", _public_switch(item["switch"]))
            elif item.get("type") == "wait":
                yield AssistantEvent("model_wait", {k: v for k, v in item.items() if k != "type"})
        if ticket.done:
            for item in ticket.drain():
                if item.get("type") == "switch":
                    yield AssistantEvent("model_switch", _public_switch(item["switch"]))
            return
        await anyio.sleep(_POLL_SECONDS)


def _public_switch(view: dict[str, Any]) -> dict[str, Any]:
    """A switch for a chat stream: never the requester or the raw error."""
    out = {k: v for k, v in view.items() if k not in ("requester_id", "error_detail", "admin_hint")}
    for key, value in out.items():
        if isinstance(value, datetime):
            out[key] = value.isoformat()
    phases = out.get("phases")
    if isinstance(phases, dict):
        out["phases"] = {
            k: v.isoformat() if isinstance(v, datetime) else v for k, v in phases.items()
        }
    return out
