"""AssistantChatService: the agentic chat (design: docs/design/assistant-chat.md).

Turns run on the server (:mod:`stonks.assistant.runtime.runner`), not in
the request: a send answers 202 at once, the answer streams over the
conversation's event stream, and only Stop cancels a turn. One turn runs
per person; later messages wait in the chat's queue.

Every method that starts, stops or publishes runs on the event loop
thread (the routes are ``async def``): the runtime's task group and the
event log's streams are not thread safe.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine, Iterator, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager, contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import anyio
import anyio.to_thread

from stonks.app import assistant_chat_versions as versions_of
from stonks.app import assistant_previews
from stonks.app.assistant_chat_admin import ChatAdminMixin
from stonks.app.assistant_chat_build import (
    conversation_view,
    interrupt_view,
    live_cards,
    message_view,
    queue_item_view,
    queue_view,
    ref_views,
    versions,
)
from stonks.app.assistant_chat_journal import ChatJournalMixin
from stonks.app.assistant_chat_more import ChatExtrasMixin, MentionsMixin
from stonks.app.assistant_chat_share import ChatShareMixin
from stonks.app.assistant_chat_unattended import ChatUnattendedMixin
from stonks.app.assistant_chat_update import ChatUpdateMixin
from stonks.app.assistant_job_reports import JobReports, ended_jobs_note
from stonks.app.assistant_looks import AssistantLooks
from stonks.app.assistant_names import company_names
from stonks.app.assistant_refs import gone_refs, mark_gone
from stonks.app.assistant_safety import across_users, chat_halts
from stonks.app.assistant_shaped import shaped_by
from stonks.app.assistant_starters import GENERIC, MAX_STARTERS, build_starters
from stonks.app.assistant_views import (
    AssistantResumeRequest,
    AssistantStatusView,
    BranchImpactView,
    BtwView,
    CapabilitiesView,
    ChatError,
    ConversationCreate,
    ConversationDetailView,
    ConversationUpdate,
    ConversationView,
    CreatedKind,
    CreatedObjectView,
    DraftRefView,
    EnvelopeView,
    EvalStatusView,
    FeedbackSet,
    LimitsView,
    MessageSend,
    MessageView,
    PortfolioRefView,
    PresenceSet,
    PromptHistoryItem,
    QueueItemUpdate,
    QueueItemView,
    QueueSnapshotView,
    RegenerateRequest,
    RunningTurnView,
    SearchHitView,
    SearchPage,
    SendResult,
    StarterView,
    StatusWarningView,
    SuggestedOrderStatusView,
    ToolCatalogView,
    ToolCategoryView,
    ToolRefView,
    ToolResultView,
    ToolUndoView,
    ToolView,
    TraceStepView,
    TurnAccepted,
    TurnRefView,
    TurnStopView,
    TurnTraceView,
    WhileAwayView,
    WriteRefView,
)
from stonks.app.context import AppContext
from stonks.app.jobs import JobStore
from stonks.app.last_known import SLOW_READ_WAIT_SECONDS, AsyncSingleFlight
from stonks.app.pagination import Page, PageWindow, page_of
from stonks.assistant import catalog, disclaimer, guard, suggested
from stonks.assistant.agui import heartbeat_frame, sse_frame, to_agui
from stonks.assistant.chat_loop import (
    PAUSED_UPDATE,
    ChatTurn,
    SessionRevoked,
    TurnInput,
    TurnState,
)
from stonks.assistant.chat_store import (
    CARDS_KEY,
    ChatStore,
    ConversationNotFound,
    ConversationRow,
    MessageRow,
    QueueRow,
    TurnBusy,
    now_iso,
    path_to,
)
from stonks.assistant.context import effective_context, prompt_budget, summary_due
from stonks.assistant.eval_building import building_status, load_building
from stonks.assistant.eval_gate import eval_status, load_baseline
from stonks.assistant.events import ChatEvent
from stonks.assistant.model import ChatModel
from stonks.assistant.ollama import (
    ModelInfo,
    OllamaChatModel,
    OllamaProbe,
    root_url,
    version_tuple,
)
from stonks.assistant.privacy import arguments_hash
from stonks.assistant.prompt import PROMPT_VERSION
from stonks.assistant.ready_notice import ReadyNotices
from stonks.assistant.runtime.eventlog import EventLog
from stonks.assistant.runtime.recovery import close_turn
from stonks.assistant.runtime.runner import AssistantRuntime, TurnPlan
from stonks.assistant.runtime.scheduler import Priority, place_from_outside
from stonks.assistant.settings import AssistantConfig, loaded_placement, slow_mode
from stonks.assistant.tools import ToolBridge, ToolOutcome
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.core.clock import SYSTEM_CLOCK, today
from stonks.logging import get_logger
from stonks.production.live.stamp import book_stamp
from stonks.production.order_drafts import withdraw_for_conversation
from stonks.quotas.service import quotas_for

_log = get_logger("stonks.app.assistant_chat")

HEARTBEAT_SECONDS = 15.0
#: Why queued messages were dropped when the account was disabled or the
#: session revoked (CHAT-SAFE-24).
QUEUE_DROP_REVOKED = "session_revoked"
#: How long a queued row open for editing holds its chat's queue (CHAT-QUEUE-2).
QUEUE_EDIT_HOLD_SECONDS = 300
#: CHAT-MEM-1: the chat needs at least this much context.
CONTEXT_FLOOR = 32768


def catalog_version() -> str:
    """The tool catalog version each turn records (CHAT-MCP-8, CHAT-OBS-2)."""
    from stonks.assistant.tool_index import tool_index

    try:
        return tool_index().version
    except Exception as exc:  # the version is a record, never a reason to fail a send
        _log.warning("assistant.catalog_version_failed", error=type(exc).__name__)
        return "unknown"


#: The daily allowance (``[accounts.quotas]``) everything a person asks the
#: assistant counts against.
MESSAGE_QUOTA = "assistant_messages_per_day"
#: Follow-ups that ask for a new answer count like a message. An answered card
#: and a turn that goes on after an update belong to a message counted before.
COUNTED_KINDS = frozenset({"regenerate", "retry", "refresh", "continue", "keep_going"})
#: Longest wait for a side answer (/btw), the model slot included.
BTW_SECONDS = 60.0
#: The newest sent prompts the history endpoint pages through.
PROMPT_HISTORY_CAP = 1000
#: The plain starters when the person's state cannot be read (CHAT-CONV-9):
#: reads that need no account data (CHAT-STATE-2), nothing about approvals,
#: none proposes a trade.
STARTERS: tuple[tuple[str, str, str], ...] = GENERIC[:MAX_STARTERS]


def _capable(setting: Any, name: str, reported: frozenset[str]) -> bool:
    """A capability: forced on or off in settings, else what the server reports."""
    if setting is True or setting is False:
        return bool(setting)
    return name in reported


def declared_capabilities(cfg: AssistantConfig) -> CapabilitiesView:
    """What the chat may offer on a server Stonks does not probe (an OpenAI
    endpoint such as Strata, vLLM or a llama.cpp server): a setting forced
    on or off wins, else the catalog entry of the default model says. A
    model outside the catalog offers tools only."""
    spec = cfg.find(cfg.model)

    def declared(setting: Any, supported: bool) -> bool:
        if setting is True or setting is False:
            return bool(setting)
        return spec is not None and supported

    return CapabilitiesView(
        tools=cfg.tools is not False,
        vision=declared(cfg.vision, spec.supports_vision if spec else False),
        thinking=declared(cfg.thinking, spec.supports_thinking if spec else False),
    )


#: A chat is named by this many words of its first message until the model
#: titles it, and when the model title fails (CHAT-FAIL-29).
FALLBACK_TITLE_WORDS = 6


def fallback_title(text: str) -> str:
    """The first 6 words of the first message, "New chat" when it has none."""
    return " ".join(text.split()[:FALLBACK_TITLE_WORDS])[:60] or "New chat"


def _choice_not_installed(
    chosen: str | None,
    cfg: AssistantConfig,
    default: AssistantConfig,
    info: ModelInfo | None,
) -> bool:
    """The chat picked a model other than the default, and the model server
    answered that it is not installed (an unreachable or slow server proves
    nothing, CHAT-FAIL-24)."""
    return (
        bool(chosen)
        and cfg.model_name != default.model_name
        and info is not None
        and info.reachable
        and info.error is None
        and not info.installed
    )


def _carried(turn: Any) -> dict[str, Any] | None:
    """What the run that goes on from ``turn`` must still know: that it read
    outside text (CHAT-SAFE-5), what it could not check (CHAT-TOOL-17) and
    what the person picked (CHAT-TOOL-7, CHAT-TOOL-21)."""
    return (turn.extra.get("flags") or {}).get("carried")


def _not_found(conversation_id: str) -> ChatError:
    return ChatError(f"no conversation {conversation_id!r}", code="not_found", status=404)


#: How long ``POST /warm`` waits for the load before it answers; the load
#: itself goes on in the background.
WARM_WAIT_SECONDS = 1.0
#: The startup read of the model server's version gives up after this.
STARTUP_VERSION_WAIT_SECONDS = 10.0


def _now_ms() -> int:
    return int(time.time() * 1000)


class AssistantChatService(
    ChatExtrasMixin,
    MentionsMixin,
    ChatAdminMixin,
    ChatUpdateMixin,
    ChatUnattendedMixin,
    ChatJournalMixin,
    ChatShareMixin,
):
    def __init__(self, context: AppContext, legacy: Any = None) -> None:
        self._ctx = context
        self._legacy = legacy
        self.store = ChatStore(context.state)
        self.events = EventLog(
            context.state,
            to_agui,
            reattach_window_seconds=lambda: float(self.config.reattach_window_seconds),
        )
        self.runtime = AssistantRuntime(
            self.store,
            self.events,
            builder=self._build_turn,
            finisher=self._finished,
            on_idle=self._dispatch,
            on_sweep=self._on_sweep,
            pause_data=self.pause_data,
        )
        self.runtime.gate = self._model_gate
        self.runtime.priority_for = self._turn_priority
        self.runtime.session_alive = lambda plan: self._may_run(
            plan.owner_id, plan.extra.get("principal")
        )
        if legacy is not None:
            self.runtime.runs_elsewhere = lambda turn: legacy.has_open_turn(turn.conversation_id)
        #: Set by ``Services.create``: the ASGI app the tools call in process.
        self.app_getter: Callable[[], Any] = lambda: None
        #: Set by ``Services.create``: a draft's pre-trade risk result for its
        #: card (CHAT-GENUI-8), or None when it cannot run now.
        self.risk_check: Callable[[Principal, str], dict[str, Any] | None] | None = None
        self._principals: dict[str, Principal] = {}
        self._streams: dict[str, int] = {}
        #: Answer-ready notices for a person who is away (CHAT-PHONE-10).
        self.ready_notices = ReadyNotices(self._publish_notice)
        #: Chat id to (turn id, model) for a turn that asked for another
        #: model (CHAT-MSG-9). One entry per chat at most.
        self._turn_models: dict[str, tuple[str, str]] = {}
        #: Tests put a fake model server here (``httpx2.MockTransport``).
        self.transport: Any = None
        self._provider_cache: tuple[str, str, float] | None = None
        self._info_cache: tuple[ModelInfo, float, str] | None = None
        #: Per running turn: the context window, the answer reserve and the
        #: instructions version it started with (answer meta, summary check).
        self._turn_context: dict[str, tuple[int, int, int | None]] = {}
        #: Chats with a summary job running, so a long chat starts one at a time.
        self._summarizing: set[str] = set()
        #: One probe of the model server at a time per question
        #: (REQ-QUAL-RES-3): callers that arrive meanwhile share its answer.
        self._probes = AsyncSingleFlight()
        self._warmed_at = 0.0
        #: Shows the end of a job in the chat that started it (CHAT-FAIL-37).
        self.job_reports = JobReports(
            self.store, self.events, JobStore(context.settings.state.path)
        )
        #: What runs beside the chat while the app serves. ``Services.create``
        #: adds the people's tasks.
        self.followers: list[Callable[[], Coroutine[Any, Any, None]]] = [self.job_reports.follow]

    @property
    def config(self) -> AssistantConfig:
        return self._ctx.settings.assistant

    def _check_file_count(self, ids: Sequence[str]) -> None:
        """``[assistant.attachments] max_files`` per message, on the server too (CHAT-ATT-5)."""
        most = self.config.attachments.max_files
        if len(ids) > most:
            raise ChatError(f"Only {most} files per message.", code="invalid", status=422)

    def config_for(self, conv: ConversationRow | None, model: str | None = None) -> AssistantConfig:
        """The config for one chat: ``model`` when one turn asked for another
        (CHAT-MSG-9), else its picked model (CHAT-MODEL-9), else the
        default. A model gone from the catalog falls back to the default, and
        an admin lock wins (CHAT-MODEL-38)."""
        cfg = self.config
        model = model or (conv.model if conv is not None else None)
        if not model or cfg.find(model) is None:
            return cfg
        return cfg.for_turn(model)

    # ---- lifetime ---------------------------------------------------------------------

    @asynccontextmanager
    async def serve(self) -> AsyncIterator[AssistantChatService]:
        """Run the turn runtime for the app's lifetime (the API lifespan),
        and check the model server's version (CHAT-PERF-7) and loaded
        context (CHAT-MEM-1) and build the tool list (CHAT-MCP-6) beside it:
        none of them holds the start."""
        try:
            self.adopt_stored_choice()
        except Exception as exc:  # tried again at the next start
            _log.warning("assistant.stored_model_not_moved", error=type(exc).__name__)
        async with self.runtime.serve(), self.accept_continues(), anyio.create_task_group() as tg:
            tg.start_soon(self.check_server_version)
            for follow in self.followers:
                tg.start_soon(follow)
            if self.config.enabled:
                self.runtime.spawn(self._startup_context_check, "context_check")
                self.runtime.spawn(self._startup_tool_index, "tool_index")
            try:
                yield self
            finally:
                tg.cancel_scope.cancel()

    async def check_server_version(self) -> str | None:
        """Read the Ollama version once at startup and log a warning when it
        is below ``min_ollama_version`` (CHAT-PERF-7). Returns the version
        read, or None (no Ollama, no answer, or an OpenAI endpoint). Bounded
        by ``STARTUP_VERSION_WAIT_SECONDS`` and never raises."""
        cfg = self.config
        if not cfg.enabled or self._custom_model_factory():
            return None
        version: str | None = None
        try:
            with anyio.move_on_after(STARTUP_VERSION_WAIT_SECONDS):
                if await self._provider() == "ollama":
                    version = await self._probe().version()
        except Exception as exc:  # a startup check never stops the app
            _log.warning("assistant.version_check_failed", error=type(exc).__name__)
            return None
        if version and version_tuple(version) < version_tuple(cfg.min_ollama_version):
            _log.warning(
                "assistant.ollama_version_old",
                version=version,
                minimum=cfg.min_ollama_version,
                detail=f"Update Ollama to {cfg.min_ollama_version} or later: older "
                "servers parse tool calls of Qwen3.5 and Gemma 4 badly",
            )
        return version

    def side_config(self, conv: ConversationRow | None) -> AssistantConfig:
        """The config for side work on a chat (its title, a summary): the
        model the slot holds now when it is in the catalog, else the chat's
        own model, never the default beside it. A side job never makes the
        server load a second model or switch away (CHAT-PERF-8)."""
        cfg = self.config_for(conv)
        slot = self._managing_slot(cfg)
        if slot is None:
            return cfg
        try:
            loaded = slot.snapshot().get("loaded")
        except Exception:  # never fail side work over the slot's state
            return cfg
        spec = self.config.find(loaded) if isinstance(loaded, str) and loaded else None
        if spec is None or spec.model == cfg.model_name:
            return cfg
        return self.config.for_turn(spec.id)

    async def check_context(self) -> int | None:
        """CHAT-MEM-1: the model's real loaded context; the window when it is
        under the 32k floor (logged with the fix), else None. Never raises."""
        try:
            info = await self._model_info()
        except Exception as exc:
            _log.warning("assistant.context_check_failed", error=type(exc).__name__)
            return None
        loaded = info.loaded_context if info is not None else None
        if loaded is not None and loaded < CONTEXT_FLOOR:
            _log.warning(
                "assistant.context_floor",
                loaded_context=loaded,
                floor=CONTEXT_FLOOR,
                fix="Set OLLAMA_CONTEXT_LENGTH=32768, [assistant] num_ctx or a Modelfile num_ctx.",
            )
            return loaded
        return None

    async def _startup_context_check(self) -> None:
        await self.check_context()

    async def _startup_tool_index(self) -> None:
        """Build the shared tool list now, off the event loop. The first
        build loads the whole MCP package: left to the first message, it made
        that message and every other page wait for seconds."""
        from stonks.assistant import tool_index

        await anyio.to_thread.run_sync(tool_index.tool_index, abandon_on_cancel=True)

    @asynccontextmanager
    async def _model_gate(
        self,
        owner_id: str,
        emit: Callable[[str, dict[str, Any]], None],
        conversation_id: str | None = None,
    ) -> AsyncIterator[None]:
        """The model slot around one model call: a turn waits while its
        chat's model loads and sees each phase (CHAT-MODEL-3). Off for a test
        model or transport, or when no slot manages the server."""
        conv = self.store.conversation(conversation_id) if conversation_id else None
        cfg = self.config_for(conv, self._turn_model(conversation_id))
        slot = self._managing_slot(cfg)
        if slot is None:
            yield
            return
        from stonks.app.assistant import slot_gate

        plan = self.runtime.plan_in(conversation_id) if conversation_id else None
        scheduled = plan is not None and bool(plan.extra.get("unattended"))
        async with slot_gate(slot, cfg.default_spec.model, owner_id, emit, scheduled=scheduled):
            yield

    def _turn_model(self, conversation_id: str | None) -> str | None:
        """The model the running turn of this chat asked for, when it asked
        for another one (CHAT-MSG-9). Only that turn uses it: a later turn
        finds a different running id and gets the chat's own model."""
        if not conversation_id:
            return None
        asked = self._turn_models.get(conversation_id)
        if asked is None:
            return None
        running = self.store.running_in(conversation_id)
        if running is None or running.id != asked[0]:
            return None
        return asked[1]

    def _managing_slot(self, cfg: AssistantConfig) -> Any:
        """The model slot when it manages this server's loads, else None
        (a test model or transport, or no slot)."""
        slot = getattr(self._legacy, "slot", None)
        if (
            slot is None
            or not cfg.enabled
            or self.transport is not None
            or self._custom_model_factory()
        ):
            return None
        return slot

    def _load_estimate(self, cfg: AssistantConfig) -> float | None:
        """The usual load time of the chat's model from the slot's recent
        loads, or None while too few are known (CHAT-STREAM-6)."""
        slot = getattr(self._legacy, "slot", None)
        if slot is None or not cfg.enabled:
            return None
        try:
            return slot.estimate(cfg.model_name)
        except Exception as exc:  # the status never fails over an estimate
            _log.warning("assistant.load_estimate_failed", error=type(exc).__name__)
            return None

    def _placement(self, cfg: AssistantConfig) -> str | None:
        """Where the chat's model runs now (``gpu``, ``partial``, ``cpu``),
        or None when no slot knows (CHAT-FAIL-19)."""
        slot = self._managing_slot(cfg)
        if slot is None:
            return None
        try:
            return loaded_placement(slot.snapshot(), cfg.model_name)
        except Exception as exc:  # never fail a turn over slow mode
            _log.warning("assistant.placement_failed", error=type(exc).__name__)
            return None

    def _custom_model_factory(self) -> bool:
        from stonks.app.assistant import default_model

        return self._legacy is not None and self._legacy.model_factory is not default_model

    async def _provider(self) -> str:
        """``ollama`` or ``openai``: auto asks ``/api/version`` once (cached 5 min)."""
        cfg = self.config
        if cfg.provider != "auto":
            return cfg.provider
        url = cfg.base_url or ""
        cached = self._provider_cache
        if cached is not None and cached[0] == url and time.monotonic() - cached[2] < 300:
            return cached[1]
        version = await self._probes.run(("version", url), self._probe().version)
        if version is None:
            # no answer: an OpenAI-style ``/v1`` URL is OpenAI, else a down Ollama
            # (not cached, so the next call asks again)
            return "openai" if url.rstrip("/").endswith("/v1") else "ollama"
        self._provider_cache = (url, "ollama", time.monotonic())
        return "ollama"

    def _probe(self) -> OllamaProbe:
        return OllamaProbe(self.config.base_url or "", transport=self.transport)

    async def _model(self, thinking: bool, cfg: AssistantConfig | None = None) -> ChatModel:
        cfg = cfg or self.config
        if self._custom_model_factory():
            return self._legacy.model_factory(cfg)
        if await self._provider() == "ollama":
            prof = cfg.profile(thinking)
            return OllamaChatModel(
                cfg.base_url or "",
                cfg.model_name,
                num_ctx=cfg.num_ctx,
                keep_alive=cfg.keep_alive,
                connect_timeout=cfg.connect_timeout_seconds,
                options={"top_p": prof.top_p, "top_k": prof.top_k},
                transport=self.transport,
            )
        from stonks.app.assistant import default_model

        return default_model(cfg, provider="openai")

    async def _model_info(self, model: str | None = None) -> ModelInfo | None:
        """The model server's state for a model (the default when None),
        cached 10 s per model; None for OpenAI endpoints. Answers within
        ``SLOW_READ_WAIT_SECONDS``, with the error ``timeout`` when the server
        is slower (REQ-QUAL-RES-2)."""
        import anyio

        cfg = self.config
        if not cfg.enabled or self._custom_model_factory():
            return None
        name = model or cfg.model_name

        async def read() -> ModelInfo:
            info = await self._probe().info(name)
            self._info_cache = (info, time.monotonic(), name)
            return info

        with anyio.move_on_after(SLOW_READ_WAIT_SECONDS):
            if await self._provider() != "ollama":
                return None
            cached = self._info_cache
            if cached is not None and cached[2] == name and time.monotonic() - cached[1] < 10:
                return cached[0]
            return await self._probes.run(("info", cfg.base_url, name), read)
        return ModelInfo(error="timeout")

    def _bridge(self, principal: Principal) -> ToolBridge:
        if self._legacy is not None:
            return self._legacy.bridge_factory(self.app_getter(), principal)
        from stonks.app.assistant import default_bridge

        return default_bridge(self.app_getter(), principal)

    # ---- guards -----------------------------------------------------------------------

    def _configured(self) -> None:
        if not self.config.enabled:
            raise ChatError(
                "The assistant is off: set [assistant] base_url to a model server.",
                code="not_configured",
                status=503,
            )
        self.check_remote()

    def _running_runtime(self) -> None:
        if not self.runtime.started:
            raise ChatError(
                "The assistant is starting. Try again in a moment.",
                code="not_ready",
                status=503,
                headers={"Retry-After": "2"},
            )

    def _owned(
        self, principal: Principal, conversation_id: str, *, live: bool = True
    ) -> ConversationRow:
        require(principal, Permission.READ)
        try:
            conv = self.store.get(principal.user_id, conversation_id)
        except ConversationNotFound:
            raise _not_found(conversation_id) from None
        if live and conv.deleted_at is not None:
            raise _not_found(conversation_id)
        return conv

    # ---- status, starters, tools ------------------------------------------------------

    async def status(self, principal: Principal) -> AssistantStatusView:
        require(principal, Permission.READ)
        cfg = self.config
        with self._ctx.state() as state:
            gate = guard.gate_for(state, principal.user_id, cfg.envelope)
            try:
                halts = chat_halts(state, principal.user_id, today(SYSTEM_CLOCK))
            except Exception as exc:  # the status still answers; the gate already fails closed
                _log.warning("assistant_chat.halts_failed", error=type(exc).__name__)
                halts = []
        if gate.frozen_until:
            mode = "frozen"
        elif gate.research_only or not gate.order_tools:
            mode = "research_only"
        else:
            mode = "can_suggest"
        envelope = EnvelopeView(
            mode=mode,  # type: ignore[arg-type]
            chat_modes=list(guard.modes_allowed(role=principal.role.value, gate=gate)),  # type: ignore[arg-type]
            frozen_until=datetime.fromisoformat(gate.frozen_until) if gate.frozen_until else None,
            reason=gate.reason,
            live_suggestions=cfg.envelope.live_suggestions,
            research_writes=[
                ToolRefView(tool=t, label=catalog.label(t)) for t in sorted(catalog.RESEARCH_WRITES)
            ],
            cap_currency=cfg.envelope.cap_currency,
        )
        att = cfg.attachments
        is_admin = principal.role.value == "admin"
        info = await self._model_info()
        warnings: list[StatusWarningView] = []
        caps = (
            declared_capabilities(cfg)
            if info is None  # OpenAI endpoints are not probed
            else CapabilitiesView(
                tools=cfg.tools is not False,
                vision=cfg.vision is True,
                thinking=cfg.thinking is True,
            )
        )
        reachable = cfg.enabled and info is None  # OpenAI endpoints are not probed
        loaded = False
        gpu_share: float | None = None
        context_ok = True
        if info is not None:
            reachable, loaded, gpu_share = info.reachable, info.loaded, info.gpu_share
            if info.installed:
                caps = CapabilitiesView(
                    tools=_capable(cfg.tools, "tools", info.capabilities),
                    vision=_capable(cfg.vision, "vision", info.capabilities),
                    thinking=_capable(cfg.thinking, "thinking", info.capabilities),
                )
            elif reachable:
                warnings.append(
                    StatusWarningView(
                        code="model_not_found",
                        admin_fix=f"ollama pull {cfg.model_name}" if is_admin else None,
                    )
                )
            if info.version and version_tuple(info.version) < version_tuple(cfg.min_ollama_version):
                warnings.append(
                    StatusWarningView(
                        code="ollama_version",
                        admin_fix=f"Update Ollama to {cfg.min_ollama_version} or later."
                        if is_admin
                        else None,
                    )
                )
            if info.loaded_context is not None and info.loaded_context < CONTEXT_FLOOR:
                context_ok = False
                warnings.append(
                    StatusWarningView(
                        code="context_floor",
                        admin_fix="Set OLLAMA_CONTEXT_LENGTH=32768, [assistant] num_ctx or a"
                        " Modelfile num_ctx of 32768 or more."
                        if is_admin
                        else None,
                    )
                )
            if gpu_share is not None and gpu_share < 1.0:
                warnings.append(
                    StatusWarningView(
                        code="gpu_share",
                        admin_fix="The model does not fit the GPU; pick a smaller one."
                        if is_admin
                        else None,
                    )
                )
        if cfg.num_ctx < CONTEXT_FLOOR:
            context_ok = False
        verified, eval_at, eval_rate = eval_status(
            load_baseline(), cfg.model_name, info.digest if info is not None else None
        )
        if cfg.enabled and not verified and eval_at is not None:
            # A new digest after ollama pull, or an eval that scored lower (CHAT-OBS-9).
            warnings.append(
                StatusWarningView(
                    code="unverified_model",
                    admin_fix=(
                        f"Run: stonks assistant eval --base-url {root_url(cfg.base_url or '')}/v1"
                        f" --model {cfg.model_name} --record"
                    )
                    if is_admin
                    else None,
                )
            )
        since = self._probe().loading_since(cfg.model_name) if info is not None else None
        if since is not None:
            loaded = False
        return AssistantStatusView(
            remote_model=self.remote_model(),
            configured=cfg.enabled,
            model=cfg.model_name if cfg.enabled else None,
            model_digest=(info.digest if info else None) if is_admin else None,
            reachable=reachable,
            loaded=loaded,
            loading=since is not None,
            loading_since=datetime.fromtimestamp(since, UTC) if since is not None else None,
            load_estimate_seconds=self._load_estimate(cfg),
            gpu_share=gpu_share,
            context_floor_ok=context_ok,
            ollama_version=info.version if info else None,
            warnings=warnings,
            context_tokens=cfg.num_ctx,
            effective_context=(
                info.loaded_context if info is not None and info.loaded_context else cfg.num_ctx
            ),
            eval=EvalStatusView(
                verified=verified,
                last_run_at=datetime.fromisoformat(eval_at) if eval_at else None,
                pass_rate=eval_rate,
            ),
            building=building_status(
                load_building(), cfg.model_name, info.digest if info is not None else None
            ),
            capabilities=caps,
            envelope=envelope,
            halts=halts,
            limits=LimitsView(
                max_file_bytes=att.max_file_bytes,
                max_files=att.max_files,
                max_image_side=att.max_image_side,
                max_video_seconds=att.max_video_seconds,
                max_frames=att.max_frames,
            ),
            role=principal.role.value,
            is_admin=is_admin,
            max_steps=cfg.max_steps,
            prompt_version=PROMPT_VERSION,
        )

    async def warm(self, principal: Principal) -> None:
        """Start loading the model (no generation) and return within about a
        second: at most once a minute, never while someone else's turn holds
        the model. The load runs on in the background with no read timeout,
        because Ollama aborts a load whose client leaves (incident
        2026-12-08); the status says ``loading`` meanwhile, and a turn's
        switch joins the same load."""
        require(principal, Permission.READ)
        cfg = self.config
        if not cfg.enabled or self._custom_model_factory() or await self._provider() != "ollama":
            return
        now = time.monotonic()
        if now - self._warmed_at < 60 or self.runtime.scheduler.busy_for_other(principal.user_id):
            return
        self._warmed_at = now
        slot = self._managing_slot(cfg)
        if slot is not None:
            # the slot loads it: a load beside the slot made turns meet a
            # busy server it did not know about (2026-12-08, CHAT-FAIL-32)
            slot.warm(cfg.model_name, requester_id=principal.user_id)
            return
        if await self._probe().warm(
            cfg.model_name,
            cfg.keep_alive,
            num_ctx=cfg.num_ctx,
            wait_seconds=WARM_WAIT_SECONDS,
        ):
            self._info_cache = None

    def starters(self, principal: Principal) -> list[StarterView]:
        """Three or four starters from the person's own state (CHAT-CONV-9)."""
        require(principal, Permission.READ)
        # a viewer approves nothing, so no starter explains approvals; every
        # starter is a read, so research-only chats get the same list
        can_approve = principal.role.value != "viewer"
        try:
            with self._ctx.state() as state:
                found = build_starters(state, principal.user_id, can_approve=can_approve)
        except Exception as exc:  # the state is busy: the plain catalogue still answers
            _log.warning("assistant_chat.starters_failed", error=str(exc))
            return [StarterView(id=i, text=t, kind=k, template=t) for i, t, k in STARTERS]
        return [
            StarterView(id=s.id, text=s.text, kind=s.kind, template=s.template, params=s.params)
            for s in found
        ]

    async def tools(self, principal: Principal, conversation_id: str | None) -> ToolCatalogView:
        require(principal, Permission.READ)
        stored: tuple[str, ...] = ()
        if conversation_id:
            stored = tuple(self._owned(principal, conversation_id).tool_categories)
        order_tools = self.config.envelope.order_tools
        enabled = set(catalog.effective_categories(stored, order_tools=order_tools))
        # the shared, cached list (CHAT-MCP-6): no MCP server is built per request
        from stonks.assistant.tool_index import tool_index

        try:
            import anyio
            import anyio.to_thread

            with anyio.fail_after(10):
                index = await anyio.to_thread.run_sync(tool_index)
            infos = index.for_toolsets(principal.toolsets)
            version = index.version
        except Exception as exc:
            _log.warning("assistant.tools_list_failed", error=type(exc).__name__)
            infos, version = [], "unknown"
        cats = catalog.categories()
        category_of = {t: c for c, (_a, tools) in cats.items() for t in tools}
        offered = catalog.offered(stored, order_tools=order_tools)
        # a viewer is shown only what the role can run: reads (CHAT-SAFE-8)
        viewer = self._current_principal(principal).role.value == "viewer"
        views = [
            ToolView(
                name=i.name,
                label=catalog.label(i.name),
                verb=catalog.label(i.name),
                badge="reads" if i.read_only else "changes",
                category=category_of.get(i.name),
                mode=None
                if i.read_only
                else ("research_write" if i.name in catalog.RESEARCH_WRITES else "confirm"),
                research_write=i.name in catalog.RESEARCH_WRITES,
                enabled=i.name in offered,
                external=catalog.is_external(i.name),
            )
            for i in infos
            if i.name not in catalog.NEVER and (i.read_only or not viewer)
        ]
        return ToolCatalogView(
            catalog_version=version,
            categories=[
                ToolCategoryView(name=c, about=about, enabled=c in enabled, tools=sorted(tools))
                for c, (about, tools) in sorted(cats.items())
            ],
            tools=sorted(views, key=lambda v: v.name),
            research_writes=[]
            if viewer
            else [
                ToolRefView(tool=t, label=catalog.label(t)) for t in sorted(catalog.RESEARCH_WRITES)
            ],
        )

    # ---- conversations ----------------------------------------------------------------

    def _view(self, conv: ConversationRow) -> ConversationView:
        running = self.store.running_in(conv.id) is not None
        waiting = bool(self.store.open_interrupts(conv.id))
        pending = self.store.pending_drafts(conv.id)  # the list marks it (CHAT-LIST-8)
        view = conversation_view(
            conv, running=running, waiting_card=waiting, pending_orders=pending
        )
        if conv.skill_id:  # CHAT-SKILL-12: a deleted skill shows as deleted
            view = view.model_copy(update={"skill": self.skill_ref(conv.owner_id, conv.skill_id)})
        if conv.portfolio_id:
            view = view.model_copy(
                update={"portfolio": self._portfolio_ref(conv.owner_id, conv.portfolio_id)}
            )
        return view

    def _portfolio_ref(self, owner_id: str, portfolio_id: str) -> PortfolioRefView:
        """The pinned portfolio with its PAPER or LIVE stamp (CHAT-CONV-16).
        One that is gone or no longer the owner's shows as gone; a stamp that
        cannot be read shows LIVE, so it never hides real money."""
        from stonks.production.live.stamp import BookStamps

        try:
            with self._ctx.state() as state:
                rows = state.sql(
                    "SELECT name FROM portfolios WHERE id = ? AND owner_id = ?"
                    " AND status != 'archived'",
                    [portfolio_id, owner_id],
                )
                if not rows:
                    return PortfolioRefView(
                        id=portfolio_id, name=portfolio_id, stamp="PAPER", gone=True
                    )
                stamp = BookStamps(state, self._ctx.settings).get(portfolio_id).label
                return PortfolioRefView(id=portfolio_id, name=str(rows[0]["name"]), stamp=stamp)
        except Exception as exc:
            _log.warning("assistant_chat.portfolio_ref_failed", error=str(exc))
            return PortfolioRefView(id=portfolio_id, name=portfolio_id, stamp="LIVE")

    def _portfolio_choices(self, owner_id: str) -> tuple[tuple[str, str], ...]:
        """The person's open portfolios as ``(id, name)``: with more than one,
        a read that names none asks which (CHAT-TOOL-7). Empty when they
        cannot be read, so the turn never stalls on it."""
        try:
            with self._ctx.state() as state:
                rows = state.sql(
                    "SELECT id, name FROM portfolios WHERE owner_id = ?"
                    " AND status != 'archived' ORDER BY name, id",
                    [owner_id],
                )
        except Exception as exc:
            _log.warning("assistant_chat.portfolio_choices_failed", error=str(exc))
            return ()
        return tuple((str(r["id"]), str(r["name"])) for r in rows)

    def _check_portfolio(self, principal: Principal, portfolio_id: str) -> None:
        """A chat pins only the person's own portfolio: anything else reads
        as not found, so another person's book is never confirmed."""
        with self._ctx.state() as state:
            rows = state.sql(
                "SELECT 1 FROM portfolios WHERE id = ? AND owner_id = ? AND status != 'archived'",
                [portfolio_id, principal.user_id],
            )
        if not rows:
            raise ChatError("No such portfolio.", code="not_found", status=404)

    def list(
        self,
        principal: Principal,
        *,
        q: str | None,
        archived: bool,
        deleted: bool,
        limit: int,
        offset: int,
    ) -> Page[ConversationView]:
        require(principal, Permission.READ)
        # each row takes a few small reads: all on one connection
        with self._ctx.one_state():
            rows, total = self.store.list(
                principal.user_id,
                q=q,
                archived=archived,
                deleted=deleted,
                limit=limit,
                offset=offset,
            )
            views = [self._view(r) for r in rows]
        return Page(items=views, total=total, limit=limit, offset=offset)

    def create(self, principal: Principal, body: ConversationCreate) -> ConversationView:
        require(principal, Permission.READ)
        if body.portfolio_id is not None:
            self._check_portfolio(principal, body.portfolio_id)
        conv = self.store.create(
            principal.user_id,
            body.title,
            research_only=body.research_only,
            skill_id=body.skill_id,
            portfolio_id=body.portfolio_id,
            thinking=body.thinking,
            temporary=body.temporary,
        )
        if body.model is not None:
            self.store.update(conv.id, model=self._catalog_id(body.model))
            conv = self.store.get(principal.user_id, conv.id)
        if body.mode is not None:
            self._check_mode(principal, body.mode)
            self.store.update(conv.id, mode=body.mode, ask_before_change=int(body.mode == "ask"))
            conv = self.store.get(principal.user_id, conv.id)
        if body.title.strip():
            self.store.update(conv.id, title_source="user")
            conv = self.store.get(principal.user_id, conv.id)
        return self._view(conv)

    def detail(
        self,
        principal: Principal,
        conversation_id: str,
        *,
        before_id: int | None,
        limit: int,
        focus_message_id: int | None,
    ) -> ConversationDetailView:
        # CHAT-PERF-10: a dozen small reads, on one connection.
        with self._ctx.one_state():
            return self._detail(
                principal,
                conversation_id,
                before_id=before_id,
                limit=limit,
                focus_message_id=focus_message_id,
            )

    def _detail(
        self,
        principal: Principal,
        conversation_id: str,
        *,
        before_id: int | None,
        limit: int,
        focus_message_id: int | None,
    ) -> ConversationDetailView:
        conv = self._owned(principal, conversation_id, live=False)
        all_messages = self.store.all_messages(conv.id)
        path = path_to(all_messages, conv.active_leaf_id)
        ids = [m.id for m in path]
        if before_id is not None:
            end = next((i for i, mid in enumerate(ids) if mid >= before_id), len(ids))
            start = max(0, end - limit)
        elif focus_message_id is not None and focus_message_id in ids:
            end = len(ids)
            start = max(0, min(ids.index(focus_message_id) - 5, end - limit))
        else:
            end = len(ids)
            start = max(0, end - limit)
        page = path[start:end]
        wrote = self._wrote_by_message(conv.id, all_messages)
        snap = self.store.running_snapshot(conv.id)
        running = snap.turn
        opened = self.store.open_interrupts(conv.id)
        base = self._view(conv)
        # running turn, its phase and lastSeq come from one read (CHAT-STREAM)
        fields = {**base.model_dump(by_alias=False), "last_seq": snap.last_seq}
        # a chip whose thing was deleted or archived since reads "No longer exists"
        gone = gone_refs(
            self._ctx.state,
            self._ctx.lake,
            conv.owner_id,
            ((str(r.get("kind", "")), str(r.get("id", ""))) for m in page for r in m.context_refs),
        )
        return ConversationDetailView(
            **fields,
            messages=self._live_cards(
                [self._message_with_files(m, conv.owner_id, gone) for m in page]
            ),
            has_more=start > 0,
            versions=versions(all_messages, set(ids), wrote),
            active_leaf_id=conv.active_leaf_id,
            pending_interrupt=interrupt_view(opened[-1], _now_ms()) if opened else None,
            while_away=self._while_away(conv, path, all_messages) if before_id is None else None,
            queue=queue_view(self.runtime.queue_snapshot(conv.id)),
            running_turn=RunningTurnView(
                id=running.id,
                started_at=datetime.fromisoformat(running.started_at),
                kind=running.kind,
                start_seq=snap.start_seq,
                status=snap.status,
                usage=snap.usage,
            )
            if running
            else None,
        )

    def away(self, principal: Principal, conversation_id: str) -> WhileAwayView | None:
        """What happened since you last saw this chat (CHAT-FAIL-25): read
        when a hidden tab is shown again, before it marks the chat seen."""
        with self._ctx.one_state():
            conv = self._owned(principal, conversation_id, live=False)
            messages = self.store.all_messages(conv.id)
            return self._while_away(conv, path_to(messages, conv.active_leaf_id), messages)

    def _while_away(
        self, conv: ConversationRow, path: list[MessageRow], all_messages: list[MessageRow]
    ) -> WhileAwayView | None:
        from stonks.app.assistant_away import while_away

        return while_away(
            self._ctx.state,
            conversation_id=conv.id,
            owner_id=conv.owner_id,
            seen_seq=conv.seen_seq,
            seen_at=self.store.seen_at(conv.id),
            path=path,
            all_messages=all_messages,
        )

    def suggested_statuses(
        self, principal: Principal, conversation_id: str
    ) -> list[SuggestedOrderStatusView]:
        """Each suggested order of a chat with its card status now, read by
        an open chat every few seconds (CHAT-GENUI-19)."""
        conv = self._owned(principal, conversation_id)
        with self._ctx.state() as state:
            rows = suggested.live_statuses(state, principal.user_id, conv.id)
        return [SuggestedOrderStatusView(draft_id=r["draftId"], status=r["status"]) for r in rows]

    def _turn_priority(self, plan: TurnPlan) -> Priority:
        """CHAT-MKT-7: a turn in a chat pinned to a LIVE portfolio goes
        ahead of other chat turns during the pre-open rush. One that nobody
        waits for goes behind them all (CHAT-TASK-3)."""
        if plan.extra.get("unattended"):
            return "briefing"
        from stonks.production.trading_moments import in_pre_open_rush
        from stonks.scheduling.calendar import get_calendar

        conv = self.store.conversation(plan.conversation_id)
        if conv is None or not conv.portfolio_id:
            return "interactive"
        with self._ctx.state() as state:
            live = book_stamp(state, self._ctx.settings, conv.portfolio_id).live
        if not live:
            return "interactive"
        submit = self._ctx.settings.production.live.submit
        rush = in_pre_open_rush(
            get_calendar(submit.calendar), datetime.now(UTC), submit.window_minutes
        )
        return "live_rush" if rush else "interactive"

    def draft_changed(self, draft_id: str, status: str, reason: str | None = None) -> None:
        """A suggested order was approved, rejected or voided: tell its chat
        (an order_status event) and keep the new status on the card."""
        with self._ctx.state() as state:
            rows = state.sql(
                "SELECT conversation_id, message_id FROM order_drafts WHERE id = ?", [draft_id]
            )
        if not rows or not rows[0]["conversation_id"]:
            return
        cid, mid = rows[0]["conversation_id"], rows[0]["message_id"]
        value = suggested.status_event(draft_id, status, reason=reason)
        if mid is not None:
            self.store.set_card_status(int(mid), draft_id, value["status"])
        try:
            self.events.append(cid, ChatEvent("order_status", value))
        except Exception as exc:  # a closed log never fails the approval
            _log.warning("assistant_chat.order_status_failed", error=str(exc))

    def _risk(self, principal: Principal, draft_id: str) -> dict[str, Any] | None:
        if self.risk_check is None:
            return None
        try:
            return self.risk_check(principal, draft_id)
        except Exception as exc:  # the card says the checks did not run
            _log.warning("assistant_chat.risk_check_failed", draft=draft_id, error=str(exc))
            return None

    def draft_rechecked(self, principal: Principal, old_id: str, new_id: str) -> None:
        """A suggestion checked again at a fresh quote (CHAT-GENUI-10): the
        new card goes under the old one in its chat, and the old card
        stops offering actions."""
        from stonks.app.order_drafts import submit_window_opens

        with self._ctx.state() as state:
            rows = state.sql(
                "SELECT conversation_id, message_id, status FROM order_drafts WHERE id = ?",
                [old_id],
            )
        if not rows or not rows[0]["conversation_id"]:
            return
        cid, mid = rows[0]["conversation_id"], rows[0]["message_id"]
        cards = self.store.cards(int(mid)) if mid is not None else []
        old_card = next((c for c in cards if c.get("draftId") == old_id), None)
        tool_call_id = str((old_card or {}).get("toolCallId") or old_id)
        env = self.config.envelope
        risk = self._risk(principal, new_id)
        with self._ctx.state() as state:
            card = suggested.card(
                state,
                new_id,
                settings=self._ctx.settings,
                tool_call_id=tool_call_id,
                max_order_notional=env.max_order_notional,
                max_day_notional=env.max_day_notional,
                risk=risk,
                sources=list((old_card or {}).get("sources") or [tool_call_id]),
                user_zone=self._prefs_view(principal.user_id).time_zone,
                submit_window=lambda at: submit_window_opens(self._ctx.settings, at),
            )
        if card is None:
            return
        status = suggested.status_event(old_id, str(rows[0]["status"]))
        status["replacedBy"] = new_id
        if mid is not None:
            self.store.add_card(int(mid), card, replaced=(old_id, status["status"], new_id))
        try:
            self.events.append(cid, ChatEvent("order_status", status))
            self.events.append(cid, ChatEvent("suggested_order", card))
        except Exception as exc:  # a closed log never fails the re-check
            _log.warning("assistant_chat.recheck_event_failed", error=str(exc))

    def _message_with_files(
        self, m: MessageRow, owner_id: str, gone: set[tuple[str, str]] | None = None
    ) -> MessageView:
        if gone and m.context_refs:
            m = replace(m, context_refs=mark_gone(m.context_refs, gone))
        view = message_view(m)
        if m.attachments:
            from stonks.app.assistant_chat_more import attachment_view

            view.attachments = [
                attachment_view(a) for a in self.attachments.many(owner_id, list(m.attachments))
            ]
        return view

    def _live_cards(self, views: list[MessageView]) -> list[MessageView]:
        """CHAT-MKT-10: suggested-order cards say they wait for today's
        trading run only while one writes (one read per page)."""
        if not any(CARDS_KEY in v.meta for v in views):
            return views
        from stonks.app.order_drafts import tick_running

        with self._ctx.state() as state:
            running = tick_running(state)
        for v in views:
            v.meta = live_cards(v.meta, running=running)
        return views

    def _wrote_by_message(
        self, conversation_id: str, messages: list[MessageRow]
    ) -> dict[int, bool]:
        """Per user or assistant message: whether its turns wrote anything."""
        turns = self.store.turns_of(conversation_id)
        written = {
            r["turn_id"]
            for r in self.store.audit_rows(turn_ids=[t.id for t in turns])
            if r["write"] and r["status"] == "done"
        }
        by_user = {t.user_message_id: t.id for t in turns if t.user_message_id}
        out: dict[int, bool] = {}
        for m in messages:
            if m.role == "user":
                out[m.id] = (
                    any(t.id in written for t in turns if t.user_message_id == m.id)
                    or by_user.get(m.id) in written
                )
            elif m.role == "assistant" and m.turn_id:
                out[m.id] = m.turn_id in written
        return out

    def update(
        self, principal: Principal, conversation_id: str, body: ConversationUpdate
    ) -> ConversationView:
        conv = self._owned(principal, conversation_id)
        cols: dict[str, Any] = {}
        change: dict[str, Any] = {}
        if body.title is not None:
            cols["title"] = body.title.strip()[:80]
            cols["title_source"] = "user"
            change["title"] = cols["title"]
        if body.pinned is not None:
            cols["pinned_at"] = now_iso() if body.pinned else None
        if body.archived is not None:
            cols["archived_at"] = now_iso() if body.archived else None
        if body.clear_skill:
            cols["skill_id"] = None
            change["skill"] = None
        elif body.skill_id is not None:
            if self.skill_store.get(principal.user_id, body.skill_id) is None:
                raise ChatError("No such skill.", code="not_found", status=404)
            cols["skill_id"] = body.skill_id
        switched_to: str | None = None
        if body.clear_portfolio:
            cols["portfolio_id"] = None
            change["portfolio"] = None
        elif body.portfolio_id is not None:
            self._check_portfolio(principal, body.portfolio_id)
            cols["portfolio_id"] = body.portfolio_id
            if body.portfolio_id != conv.portfolio_id:
                switched_to = body.portfolio_id
        if body.thinking is not None:
            cols["thinking"] = int(body.thinking)
            change["thinking"] = body.thinking
        if body.clear_model:
            cols["model"] = None
            change["model"] = None
        elif body.model is not None:
            cols["model"] = self._catalog_id(body.model)
            change["model"] = cols["model"]
        mode = body.mode
        if mode is None and body.ask_before_change is not None:
            # an older console: the switch maps to a mode
            mode = "ask" if body.ask_before_change else "auto"
        if mode is not None:
            self._check_mode(principal, mode)
            cols["mode"] = mode
            cols["ask_before_change"] = int(mode == "ask")
            change["mode"] = mode
            change["askBeforeChange"] = mode == "ask"
        if body.tool_categories is not None:
            unknown = [c for c in body.tool_categories if c not in catalog.categories()]
            if unknown:
                raise ChatError(
                    f"Unknown tool categories: {', '.join(unknown)}.", code="invalid", status=422
                )
            import json

            # kept in the order given: the newest last wins the request budget (CHAT-MCP-2)
            cols["tool_categories_json"] = json.dumps(list(dict.fromkeys(body.tool_categories)))
        if body.memory_off is not None:
            cols["memory_off"] = int(body.memory_off)
            change["memoryOff"] = body.memory_off
        if cols:
            cols["updated_at"] = now_iso()
            self.store.update(conv.id, **cols)
        if change:
            self.events.append(conv.id, ChatEvent("conversation", change))
        if switched_to is not None:
            self._portfolio_switched(conv, switched_to)
        return self._view(self.store.get(principal.user_id, conv.id))

    def _portfolio_switched(self, conv: ConversationRow, portfolio_id: str) -> None:
        """A switch mid-chat is written into the transcript (CHAT-CONV-16):
        the notice is kept on the last answer, so it is there after a reload,
        and sent live. A chat with no answer yet has nothing to note."""
        leaf = self.store.message(conv.active_leaf_id) if conv.active_leaf_id else None
        if leaf is None or leaf.role != "assistant":
            return
        ref = self._portfolio_ref(conv.owner_id, portfolio_id)
        notice = {
            "kind": "portfolio_changed",
            "data": {"portfolio": ref.name, "stamp": ref.stamp},
        }
        self.store.update_message(leaf.id, meta={"notices": [notice]})
        self.events.append(conv.id, ChatEvent("notice", {**notice, "messageId": leaf.id}))

    def modes_allowed(self, principal: Principal) -> tuple[str, ...]:
        """The chat modes this person may pick now (role, freeze, halt)."""
        with self._ctx.state() as state:
            gate = guard.gate_for(state, principal.user_id, self.config.envelope)
        return guard.modes_allowed(role=principal.role.value, gate=gate)

    def _check_mode(self, principal: Principal, mode: str) -> None:
        if mode not in self.modes_allowed(principal):
            raise ChatError(
                "Only Research only is open to you right now: your role, a freeze or a"
                " trading stop keeps the assistant from changing anything.",
                code="mode_locked",
                status=409,
            )

    def _catalog_id(self, model: str) -> str:
        """A model id from the catalog, or a 422 naming the ones there are."""
        cfg = self.config
        spec = cfg.find(model)
        if spec is None:
            known = ", ".join(m.id for m in cfg.models)
            raise ChatError(
                f"Unknown model {model!r}. Pick one of: {known}.", code="invalid", status=422
            )
        return spec.id

    async def delete(
        self, principal: Principal, conversation_id: str, *, discard_orders: bool
    ) -> None:
        conv = self._owned(principal, conversation_id)
        running = self.store.running_in(conv.id)
        if running is not None:
            await self.runtime.stop(running.id)
        for item in self.store.queued(conv.id):
            self.store.set_queue_state(item.id, "dropped", reason="deleted")
        if discard_orders:  # CHAT-GENUI-22: the person chose to discard its drafts too
            with self._ctx.state() as state, state.transaction():
                withdraw_for_conversation(
                    state,
                    principal.user_id,
                    conv.id,
                    actor=principal.actor,
                    note="Withdrawn with its conversation",
                )
        days = self.config.deleted_retention_days
        self.store.update(
            conv.id,
            deleted_at=now_iso(),
            purge_after=now_iso(datetime.now(UTC) + timedelta(days=days)),
            queue_hold=None,
        )
        self.events.close_conversation(conv.id)

    def restore(self, principal: Principal, conversation_id: str) -> ConversationView:
        conv = self._owned(principal, conversation_id, live=False)
        if conv.deleted_at is None:
            return self._view(conv)
        self.store.update(conv.id, deleted_at=None, purge_after=None, updated_at=now_iso())
        self.events.append(conv.id, ChatEvent("conversation", {"restored": True}))
        return self._view(self.store.get(principal.user_id, conv.id))

    def mark_seen(self, principal: Principal, conversation_id: str, seq: int) -> None:
        conv = self._owned(principal, conversation_id, live=False)
        self.store.mark_seen(conv.id, seq)

    def search(self, principal: Principal, q: str, *, cursor: str | None) -> SearchPage:
        require(principal, Permission.READ)
        before = int(cursor) if cursor and cursor.isdigit() else None
        limit = 20
        rows = self.store.search(principal.user_id, q, before_id=before, limit=limit + 1)
        hits: list[SearchHitView] = []
        for r in rows[:limit]:
            raw = str(r["snip"] or "")
            start = raw.find("\x02")
            end = raw.find("\x03")
            text = raw.replace("\x02", "").replace("\x03", "")
            hits.append(
                SearchHitView(
                    conversation_id=r["conversation_id"],
                    conversation_title=r["title"] or "New chat",
                    message_id=int(r["id"]),
                    snippet=text,
                    match_start=max(0, start),
                    match_end=max(0, end - 1) if end > start >= 0 else 0,
                )
            )
        next_cursor = str(rows[limit - 1]["id"]) if len(rows) > limit else None
        return SearchPage(items=hits, next_cursor=next_cursor)

    def prompt_history(
        self,
        principal: Principal,
        window: PageWindow,
        *,
        q: str = "",
        scope: str = "all",
        conversation_id: str | None = None,
    ) -> Page[PromptHistoryItem]:
        """Your own sent prompts, newest first, repeats in a row merged. The
        newest ``PROMPT_HISTORY_CAP`` are paged (the composer keeps 200)."""
        require(principal, Permission.READ)
        cid = None
        if scope == "chat":
            if conversation_id is None:
                raise ChatError("Name the chat to search.", code="invalid", status=422)
            cid = self._owned(principal, conversation_id, live=False).id
        rows = self.store.prompt_history(
            principal.user_id, query=q, conversation_id=cid, limit=PROMPT_HISTORY_CAP
        )
        items = [
            PromptHistoryItem(
                text=r["text"],
                conversation_id=r["conversation_id"],
                title=r["title"] or "New chat",
                sent_at=datetime.fromisoformat(r["sent_at"]),
            )
            for r in rows
        ]
        return page_of(items, window)

    async def btw(self, principal: Principal, conversation_id: str, text: str) -> BtwView:
        """A side question answered from the chat's context: no tools,
        nothing saved. While another answer holds the model it says so
        (``waiting``) instead of queueing."""
        conv = self._owned(principal, conversation_id)
        self._configured()
        self._running_runtime()
        if self.store.running_turn(principal.user_id) is not None:
            return BtwView(waiting=True)
        self._charge_message(principal.user_id)
        from stonks.assistant.chat_loop import btw_messages
        from stonks.assistant.model import ModelTurn

        path = self.store.path(conv.id, conv.active_leaf_id)
        messages = btw_messages(path, text, context_tokens=self.config_for(conv).num_ctx)
        model = await self._model(False, self.config_for(conv))
        parts: list[str] = []
        final: str | None = None
        try:
            with anyio.fail_after(BTW_SECONDS):
                async with self.runtime.scheduler.slot("interactive", owner=principal.user_id):
                    async for chunk in model.stream(
                        messages, [], max_tokens=self.config.max_tokens, temperature=0.3
                    ):
                        if isinstance(chunk, str):
                            parts.append(chunk)
                        elif isinstance(chunk, ModelTurn):
                            final = chunk.text
        except TimeoutError:
            raise ChatError(
                "The side answer took too long. Ask again in a moment.",
                code="model_first_byte_timeout",
                status=504,
            ) from None
        answer = "".join(parts) or (final or "")
        return BtwView(text=answer.strip())

    # ---- the event stream -------------------------------------------------------------

    async def open_events(
        self,
        principal: Principal,
        conversation_id: str,
        *,
        after_seq: int | None,
        visible: bool,
        disconnected: Callable[[], Awaitable[bool]],
    ) -> AsyncIterator[str]:
        conv = self._owned(principal, conversation_id, live=False)
        owner = principal.user_id
        if conv.deleted_at is not None:
            return self._closed_stream(conv.id, after_seq)
        cap = self.config.max_streams_per_user
        if self._streams.get(owner, 0) >= cap:
            raise ChatError(
                f"Too many open chat streams (at most {cap}). Close a tab and try again.",
                code="too_many_streams",
                status=429,
                headers={"Retry-After": "5"},
            )
        self._streams[owner] = self._streams.get(owner, 0) + 1
        sub = self.events.open(conv.id, after_seq)

        async def frames() -> AsyncIterator[str]:
            try:
                # server time at once, so expiries and timestamps use the
                # server clock from the first frame on (CHAT-FAIL-23)
                yield heartbeat_frame(_now_ms())
                while True:
                    try:
                        body = await sub.next(wait_seconds=HEARTBEAT_SECONDS)
                    except TimeoutError:
                        if await disconnected():
                            return
                        yield heartbeat_frame(_now_ms())
                        continue
                    if body is None:
                        return
                    yield sse_frame(body)
            finally:
                sub.close()
                self._streams[owner] = max(0, self._streams.get(owner, 1) - 1)

        return frames()

    async def _closed_stream(
        self, conversation_id: str, after_seq: int | None
    ) -> AsyncIterator[str]:
        """A deleted chat: what is stored after ``after_seq``, then a reset."""
        for body in self.events.replay(conversation_id, after_seq or 0) or []:
            yield sse_frame(body)
        yield sse_frame(
            {
                "type": "CUSTOM",
                "name": "stonks.reset",
                "value": {"reason": "deleted"},
                "timestamp": _now_ms(),
            }
        )

    # ---- sending ----------------------------------------------------------------------

    def _charge_message(self, owner_id: str) -> None:
        """Count one message against the person's daily allowance, or raise
        the 429 ``quota_exceeded``. Called once a request is known to be good,
        so a refused one costs nothing."""
        quotas_for(self._ctx).charge(owner_id, MESSAGE_QUOTA)

    def _refund_messages(self, items: Sequence[QueueRow]) -> None:
        """A queued message taken back before it started was never answered."""
        quotas = quotas_for(self._ctx)
        for item in items:
            day = datetime.fromisoformat(item.created_at).astimezone(UTC).date()
            quotas.refund(item.owner_id, MESSAGE_QUOTA, day.isoformat())

    def send(self, principal: Principal, conversation_id: str, body: MessageSend) -> SendResult:
        conv = self._owned(principal, conversation_id)
        self._configured()
        self._running_runtime()
        owner = principal.user_id
        self._principals[owner] = principal
        existing = self.store.message_by_client(conv.id, body.client_message_id)
        if existing is not None:
            turn = next(
                (t for t in self.store.turns_of(conv.id) if t.user_message_id == existing.id), None
            )
            return SendResult(
                message=message_view(existing),
                turn=TurnRefView(id=turn.id, kind=turn.kind, status=turn.status) if turn else None,
            )
        queued = self.store.queue_item_by_client(owner, body.client_message_id)
        if queued is not None and queued.state in ("queued", "starting"):
            return SendResult(message=None, queue_item=self._queue_item(conv.id, queued.id))
        if not body.text.strip() and not body.attachment_ids:
            raise ChatError("Write a message first.", code="empty", status=422)
        self._check_file_count(body.attachment_ids)
        for att_id in body.attachment_ids:
            if self.attachments.get(owner, att_id) is None:
                raise ChatError(
                    "An attachment is missing; attach it again.", code="invalid", status=422
                )
        if body.edit_of is not None:
            edited = self.store.message(body.edit_of)
            if edited is None or edited.conversation_id != conv.id or edited.role != "user":
                raise ChatError("That message cannot be edited.", code="invalid", status=422)
            parent_id = edited.parent_id
            withdraw = self._confirmed_withdrawals(conv, edited.id, body.withdraw_draft_ids)
            version = versions_of.next_version(
                self.store, conv.id, parent_id=parent_id, role="user"
            )
        else:
            parent_id = body.parent_id if body.parent_id is not None else conv.active_leaf_id
            withdraw, version = [], 0
        #: a queued message chains on the leaf when it starts, unless it edits
        explicit_parent = body.edit_of is not None or body.parent_id is not None
        refs = self.resolve_refs(principal, [r.model_dump() for r in body.context_refs])
        if not self.runtime.draining and self.store.paused_for_update(owner):
            self._dispatch(owner)  # the paused turn goes first, this one waits for it
        busy = (
            self.store.running_turn(owner) is not None
            or bool(self.store.queued(conv.id))
            or conv.queue_hold is not None
            or bool(self.store.paused_for_update(owner))
        )
        if busy and body.deliver == "steer" and body.edit_of is None:
            return self._steer(principal, conv, body, refs)
        if busy:
            if len(self.store.queued(conv.id)) >= self.config.queue_cap:
                raise ChatError(
                    f"At most {self.config.queue_cap} messages can wait in one chat.",
                    code="queue_full",
                    status=409,
                )
            self._charge_message(owner)
            item = self.store.enqueue(
                conv.id,
                owner,
                body.client_message_id,
                body.text,
                body.attachment_ids,
                refs,
                parent_id if explicit_parent else None,
            )
            self._withdraw_replaced(principal, withdraw, version, None)
            self.runtime.emit_queue(conv.id)
            return SendResult(message=None, queue_item=self._queue_item(conv.id, item.id))
        kind = "edit" if body.edit_of is not None else "message"
        self._charge_message(owner)
        message, turn_id = self._start_user_turn(
            principal,
            conv,
            body.client_message_id,
            body.text,
            body.attachment_ids,
            refs,
            parent_id,
            kind,
        )
        self._withdraw_replaced(principal, withdraw, version, turn_id)
        return SendResult(
            message=message_view(message),
            turn=TurnRefView(id=turn_id, kind=kind, status="running"),
        )

    def _steer(
        self,
        principal: Principal,
        conv: ConversationRow,
        body: MessageSend,
        refs: list[dict[str, Any]],
    ) -> SendResult:
        """ "Send now": the message waits in the queue and joins the running
        turn at its next step, with every queued message. A turn writing its
        final answer stops, and a new turn starts with them. With no turn
        running in this chat it is an ordinary queued message."""
        owner = principal.user_id
        if len(self.store.queued(conv.id)) >= self.config.queue_cap:
            raise ChatError(
                f"At most {self.config.queue_cap} messages can wait in one chat.",
                code="queue_full",
                status=409,
            )
        self._charge_message(owner)
        item = self.store.enqueue(
            conv.id, owner, body.client_message_id, body.text, body.attachment_ids, refs, None
        )
        running = self.store.running_in(conv.id)
        if running is not None:
            self.runtime.steer(running.id)
        self.runtime.emit_queue(conv.id)
        return SendResult(message=None, queue_item=self._queue_item(conv.id, item.id))

    def _queue_item(self, conversation_id: str, item_id: str) -> QueueItemView | None:
        snap = self.runtime.queue_snapshot(conversation_id)
        for item in snap["items"]:
            if item["id"] == item_id:
                return queue_item_view(item)
        return None

    def _start_user_turn(
        self,
        principal: Principal,
        conv: ConversationRow,
        client_message_id: str,
        text: str,
        attachment_ids: list[str],
        refs: list[dict[str, Any]],
        parent_id: int | None,
        kind: str,
        **extra: Any,
    ) -> tuple[MessageRow, str]:
        """``model`` in ``extra`` runs this one turn on another model."""
        owner = principal.user_id
        model = self.config_for(conv, extra.get("model")).model_name
        recorded = self._turn_versions(owner, conv)
        catalog = catalog_version()  # may build the tool list: before the write lock
        title = "" if conv.title else fallback_title(text)
        # All or nothing: a turn row without its message, or the other way
        # round, would hold every chat of this person.
        with self._ctx.one_state(), self._ctx.state() as state, state.transaction():
            turn_id = self.store.start_turn(
                conv.id,
                owner,
                kind=kind,
                user_message_id=None,
                model=model,
                prompt_version=PROMPT_VERSION,
                thinking=conv.thinking,
                catalog_version=catalog,
                **recorded,
            )
            mid = self.store.add_message(
                conv.id,
                "user",
                text,
                parent_id=parent_id,
                turn_id=turn_id,
                client_message_id=client_message_id,
                attachments=attachment_ids,
                context_refs=refs,
            )
            self.store.link_user_message(turn_id, mid)
            if title:
                self.store.update(conv.id, title=title, title_source="fallback")
            message = self.store.message(mid)
        assert message is not None
        with self._or_undone(turn_id, conv.active_leaf_id):
            if title:
                self.events.append(conv.id, ChatEvent("conversation", {"title": title}))
            self.events.append(
                conv.id,
                ChatEvent(
                    "user_message",
                    {
                        "messageId": mid,
                        "clientMessageId": client_message_id,
                        "parentId": parent_id,
                        "text": text,
                        "attachmentIds": list(attachment_ids),
                        "createdAt": _now_ms(),
                    },
                ),
            )
            if extra.get("model"):
                self._turn_models[conv.id] = (turn_id, extra["model"])
            self._launch(principal, conv.id, turn_id, kind, mid, mid, **extra)
        return message, turn_id

    @contextmanager
    def _or_undone(self, turn_id: str, leaf_id: int | None) -> Iterator[None]:
        """The rest of a start, once its row is stored. When it fails the row
        is closed and its messages go, so nothing waits for a turn that never
        runs. If even that fails, the sweep closes the row."""
        try:
            yield
        except BaseException:
            for conversation_id, (asked, _model) in list(self._turn_models.items()):
                if asked == turn_id:
                    del self._turn_models[conversation_id]
            try:
                self.store.undo_start(turn_id, leaf_id)
            except Exception as exc:
                _log.error("assistant.undo_start_failed", turn_id=turn_id, error=str(exc))
            raise

    def _launch(
        self,
        principal: Principal,
        conversation_id: str,
        turn_id: str,
        kind: str,
        user_message_id: int | None,
        parent_id: int | None,
        *,
        parent_turn_id: str | None = None,
        **extra: Any,
    ) -> None:
        if not extra.get("unattended"):  # the person's own next message keeps their rights
            self._principals[principal.user_id] = principal
        self.runtime.launch(
            TurnPlan(
                conversation_id=conversation_id,
                owner_id=principal.user_id,
                turn_id=turn_id,
                kind=kind,
                user_message_id=user_message_id,
                parent_id=parent_id,
                parent_turn_id=parent_turn_id,
                extra={"principal": principal, **extra},
            )
        )

    def _turn_versions(self, owner_id: str, conv: ConversationRow) -> dict[str, Any]:
        """The versions a turn records (CHAT-OBS-2): the chat's skill and its
        version, and the version of the person's own instructions."""
        skill = None
        if conv.skill_id:
            try:
                skill = self.skill_store.get(owner_id, conv.skill_id)
            except Exception as exc:  # a missing figure, never a refused turn
                _log.warning("assistant.skill_version_failed", error=type(exc).__name__)
        try:
            prefs_version = int(self.store.prefs(owner_id)["instructions_version"])
        except Exception as exc:
            _log.warning("assistant.prefs_version_failed", error=type(exc).__name__)
            prefs_version = None
        return {
            "skill_id": conv.skill_id,
            "skill_version": getattr(skill, "version", None),
            "prefs_version": prefs_version,
        }

    def _begin(
        self,
        principal: Principal,
        conv: ConversationRow,
        kind: str,
        *,
        user_message_id: int | None,
        parent_id: int | None,
        parent_turn_id: str | None = None,
        **extra: Any,
    ) -> TurnAccepted:
        """Start a follow-up run (retry, continue, resume, ...). ``model`` in
        ``extra`` runs this one turn on another model (CHAT-MSG-9). A new
        answer (:data:`COUNTED_KINDS`) counts as a message."""
        self._configured()
        self._running_runtime()
        quotas = quotas_for(self._ctx)
        if kind in COUNTED_KINDS:
            quotas.check(principal.user_id, MESSAGE_QUOTA)
        try:
            turn_id = self.store.start_turn(
                conv.id,
                principal.user_id,
                kind=kind,
                user_message_id=user_message_id,
                model=self.config_for(conv, extra.get("model")).model_name,
                prompt_version=PROMPT_VERSION,
                thinking=conv.thinking,
                parent_turn_id=parent_turn_id,
                catalog_version=catalog_version(),
                **self._turn_versions(principal.user_id, conv),
            )
        except TurnBusy:
            raise ChatError(
                "Another answer is still running. Stop it or wait for it.",
                code="busy",
                status=409,
            ) from None
        with self._or_undone(turn_id, conv.active_leaf_id):
            if kind in COUNTED_KINDS:
                quotas.record(principal.user_id, MESSAGE_QUOTA)
            if extra.get("model"):
                self._turn_models[conv.id] = (turn_id, extra["model"])
            else:
                self._turn_models.pop(conv.id, None)
            self._launch(
                principal,
                conv.id,
                turn_id,
                kind,
                user_message_id,
                parent_id,
                parent_turn_id=parent_turn_id,
                **extra,
            )
        return TurnAccepted(turn=TurnRefView(id=turn_id, kind=kind, status="running"))

    # ---- the turn worker --------------------------------------------------------------

    def _current_principal(self, principal: Principal) -> Principal:
        """The principal with the person's role as stored now. A queued,
        resumed or follow-up turn starts later than the request that made
        it, so a role the person lost meanwhile never runs (scopes are
        clamped to the new role, never widened)."""
        if principal.kind != "human":
            return principal
        role = self.store.user_role(principal.user_id)
        if role is None or role == principal.role.value:
            return principal
        from stonks.accounts import Role

        return Principal.create(
            user_id=principal.user_id,
            kind=principal.kind,
            role=Role(role),
            scopes=principal.scopes,
            mfa_fresh=False,
            via=principal.via,
            credential_id=principal.credential_id,
            toolsets=principal.toolsets,
        )

    async def _build_turn(
        self, plan: TurnPlan, emit: Callable[[ChatEvent], None], slot: Callable[[], Any]
    ) -> tuple[ChatTurn, Callable[[], Awaitable[None]]]:
        principal = self._current_principal(plan.extra["principal"])
        conv = self.store.conversation(plan.conversation_id)
        assert conv is not None
        asked = plan.extra.get("model")
        cfg = self.config_for(conv, asked)
        cfg = slow_mode(cfg, self._placement(cfg))
        with self._ctx.state() as state:
            gate = guard.gate_for(
                state,
                principal.user_id,
                cfg.envelope,
                # a viewer gets no write tool at all, research writes included,
                # whatever mode the chat was left in (CHAT-SAFE-25)
                research_only=conv.research_only or principal.role.value == "viewer",
                mode=conv.mode,
            )
        bridge = self._bridge(principal)
        info = await self._model_info(cfg.model_name)
        if _choice_not_installed(asked or conv.model, cfg, self.config, info):
            # the chat's model left the server: the default answers, and the
            # transcript says so (CHAT-FAIL-24). A model asked for one answer
            # only (CHAT-MSG-9) leaves the chat's own choice alone.
            requested = cfg.default_spec.label
            if asked:
                self._turn_models.pop(conv.id, None)
                self.store.update_turn_model(plan.turn_id, self.config_for(conv).model_name)
            else:
                self.store.update(conv.id, model=None)
            conv = self.store.conversation(plan.conversation_id) or conv
            cfg = self.config_for(conv)
            info = await self._model_info(cfg.model_name)
            emit(
                ChatEvent(
                    "notice",
                    {
                        "kind": "model_fallback",
                        "data": {"requested": requested, "used": cfg.default_spec.label},
                    },
                    run_id=plan.turn_id,
                )
            )
        spec = cfg.default_spec
        thinking = (
            bool(conv.thinking)
            and cfg.thinking_allowed
            and (spec.supports_thinking or cfg.find(spec.id) is None)
            and (
                _capable(cfg.thinking, "thinking", info.capabilities)
                if info is not None and info.installed
                else cfg.thinking is not False
            )
        )

        #: The principal as stored now, and the turn once built (CHAT-SAFE-10).
        who: list[Principal] = [principal]
        built: list[ChatTurn] = []

        async def session_check() -> None:
            if not self.store.user_active(principal.user_id):
                raise SessionRevoked()
            now = self._current_principal(principal)
            if now.role != who[0].role:  # a role change applies at the next tool call
                who[0] = now
                bridge.use_principal(now)
                if now.role.value == "viewer" and built:
                    built[0].input.research_only = True
                _log.info("assistant.role_changed", user_id=principal.user_id, role=now.role.value)

        user_text = ""
        if plan.user_message_id is not None:
            row = self.store.message(plan.user_message_id)
            user_text = row.content if row is not None else ""
        write_intent = catalog.write_intent(user_text)

        pinned: str | None = None
        pin_note = ""
        if conv.portfolio_id:
            pin = self._portfolio_ref(conv.owner_id, conv.portfolio_id)
            if not pin.gone:  # CHAT-CONV-16: tools default to the pinned book
                pinned = pin.id
                pin_note = (
                    f"\nThis chat is pinned to the portfolio {pin.name} ({pin.id}, {pin.stamp})."
                    " Tools that take a portfolio id use it unless the person names another."
                )
        choices = () if pinned else self._portfolio_choices(principal.user_id)
        system_extra, system_tail, skill = self.turn_context(
            principal.user_id,
            conv.skill_id,
            portfolio_id=pinned,
            memory=not (conv.memory_off or conv.temporary),  # CHAT-PRIV-9
        )
        system_tail += pin_note
        context_tokens = effective_context(
            cfg.num_ctx, info.context_length if info is not None else None
        )
        reserve = cfg.max_tokens + (cfg.reasoning_budget if thinking else 0)
        self._turn_context[plan.turn_id] = (
            context_tokens,
            reserve,
            self.instructions_version(principal.user_id),
        )
        # the picked skill brings the tools it names and keeps to them (CHAT-SKILL-15)
        skill_tools = (skill.allowed_tools or None) if skill is not None else None
        allowed = set(skill_tools) if skill_tools is not None else None
        vision = info is not None and _capable(cfg.vision, "vision", info.capabilities)
        attachments = self.attachments

        def offered(infos: dict[str, Any], state: TurnState) -> dict[str, Any]:
            out = catalog.turn_offer(
                infos,
                names=catalog.offered(
                    conv_now().tool_categories,
                    order_tools=gate.order_tools,
                    skill_tools=skill_tools,
                ),
                research_only=gate.research_only or conv.research_only,
                allowed=allowed,
                # the loop drops writes after outside text itself, unless the
                # person's own message asked for a change (CHAT-SAFE-5)
                external_seen=False,
            )
            if who[0].role.value == "viewer":  # CHAT-SAFE-10, CHAT-SAFE-25
                out = {n: i for n, i in out.items() if i.read_only}
            return out

        def conv_now() -> Any:
            return self.store.conversation(plan.conversation_id) or conv

        limiter = guard.write_limiter(
            principal.user_id, cfg.envelope, clock=lambda: datetime.now(UTC)
        )

        def cross_user(_tool: str, arguments: dict[str, Any]) -> tuple[bool, str | None]:
            """An admin's call on another person's portfolio (CHAT-SAFE-9)."""
            if who[0].role.value != "admin":
                return False, None  # the REST routes refuse anyone else's book
            return across_users(self._ctx, who[0].user_id, arguments, user_text)

        def write_check(tool_call_id: str, tool: str) -> str | None:
            """The envelope's write rate (a burst freezes the assistant)."""
            return self.store.reserve_write(
                principal.user_id, plan.conversation_id, tool_call_id, tool, limiter
            )

        def images_for(message: Any) -> tuple[list[str], tuple[bytes, ...]]:
            return attachments.for_model(plan.owner_id, list(message.attachments), vision=vision)

        def suggest(
            draft_id: str, tool_call_id: str, message_id: int | None, sources: list[str]
        ) -> dict[str, Any] | None:
            from stonks.app.order_drafts import submit_window_opens

            env = cfg.envelope
            risk = self._risk(principal, draft_id)
            with self._ctx.state() as state:
                suggested.link(
                    state,
                    draft_id,
                    conversation_id=plan.conversation_id,
                    turn_id=plan.turn_id,
                    message_id=message_id,
                    user_message_id=plan.user_message_id,
                )
                return suggested.card(
                    state,
                    draft_id,
                    settings=self._ctx.settings,
                    tool_call_id=tool_call_id,
                    max_order_notional=env.max_order_notional,
                    max_day_notional=env.max_day_notional,
                    risk=risk,
                    sources=sources,
                    user_zone=self._prefs_view(plan.owner_id).time_zone,
                    submit_window=lambda at: submit_window_opens(self._ctx.settings, at),
                )

        def confirm_details(name: str, arguments: dict[str, Any]) -> dict[str, Any] | None:
            """The server's preview on a confirm card (CHAT-GENUI-15, 21)."""
            with self._ctx.state() as state:
                if name == "create_price_alert":  # a change keeps its own argument lines
                    return assistant_previews.price_alert_preview(
                        state, principal.user_id, arguments, lake=self._ctx.lake
                    )
                if name in catalog.HEAVY_JOBS:
                    return assistant_previews.heavy_job_preview(
                        state, name, arguments, research_max_trials=cfg.research.max_trials
                    )
            return None

        turn = ChatTurn(
            TurnInput(
                conversation_id=plan.conversation_id,
                owner_id=plan.owner_id,
                turn_id=plan.turn_id,
                kind=plan.kind,
                parent_id=plan.parent_id,
                user_message_id=plan.user_message_id,
                thinking=thinking,
                ask_before_change=conv.mode == "ask",
                research_only=conv.research_only or conv.mode == "research",
                allowed_tools=self.store.allowed_tools(conv.id),
                portfolio_id=pinned,
                write_intent=write_intent,
                skill_steps=skill.steps if skill is not None else (),
                skill_tools=skill_tools,
                portfolio_choices=choices,
                resume=plan.extra.get("resume"),
                continue_text=plan.extra.get("continue_text"),
                notes=(*plan.extra.get("notes", ()), *self._standing_notes(plan)),
                extra_steps=int(plan.extra.get("extra_steps", 0)),
                carried=plan.extra.get("carried"),
                unattended=bool(plan.extra.get("unattended")),
            ),
            store=self.store,
            model=await self._model(thinking, cfg),
            bridge=bridge,
            config=cfg,
            gate=gate,
            emit=emit,
            slot=slot,
            session_check=session_check,
            offered=offered,
            system_extra=system_extra,
            system_tail=system_tail,
            context_tokens=context_tokens,
            vision=vision,
            images_for=images_for,
            suggest=suggest,
            write_check=write_check,
            cross_user=cross_user,
            skill_loader=self.skill_loader(principal.user_id),
            confirm_details=confirm_details,
            names_for=self._company_names,
            looks=AssistantLooks(self._ctx, principal),
        )
        built.append(turn)
        return turn, bridge.aclose

    def _company_names(self, tickers: Sequence[str]) -> dict[str, str]:
        with self._ctx.lake() as lake:
            return company_names(lake, tickers)

    def _standing_notes(self, plan: TurnPlan) -> tuple[str, ...]:
        """Changes earlier versions made still stand: tell the model, so it
        does not make them again, and keep the count for the answer's notice
        (CHAT-QUEUE-12). Jobs of this chat that ended since are named too
        (CHAT-FAIL-37)."""
        turns = versions_of.earlier_turns(
            self.store, plan.conversation_id, plan.user_message_id, plan.kind, plan.turn_id
        )
        changes = versions_of.standing_changes(self.store, turns)
        ended = ended_jobs_note(self.store, plan.conversation_id, plan.user_message_id)
        if not changes:
            return ended
        plan.extra["standing"] = len(changes)
        return (versions_of.standing_note(changes), *ended)

    async def _finished(
        self,
        plan: TurnPlan,
        state: TurnState,
        ending: str,
        emit: Callable[[ChatEvent], None],
    ) -> None:
        """Keep the turn's ending and changes on its last assistant message."""
        asked = self._turn_models.get(plan.conversation_id)
        if asked is not None and asked[0] == plan.turn_id:
            del self._turn_models[plan.conversation_id]  # CHAT-MSG-9: that one turn only
        if ending == PAUSED_UPDATE:
            return  # the second half, after the update, writes them once
        window, reserve, instructions = self._turn_context.pop(
            plan.turn_id, (self.config.num_ctx, self.config.max_tokens, None)
        )
        if ending == "answered" and summary_due(state.last_prompt_tokens, window, reserve):
            # CHAT-MEM-6: past 70% of the budget the older half is summarised,
            # when that frees at least a tenth of it
            self._spawn_summary(
                plan.owner_id,
                plan.conversation_id,
                auto=True,
                min_tokens=prompt_budget(window, reserve) // 10,
            )
        mid = state.text_message_id or state.step_message_id
        if mid is None:
            return
        meta: dict[str, Any] = {"ending": ending}
        if state.changes:
            meta["changes"] = state.changes
        if state.not_checked:
            meta["notChecked"] = state.unchecked()
        standing = plan.extra.get("standing")
        if standing:
            notice = {"kind": "standing_changes", "data": {"count": int(standing)}}
            meta["notices"] = [notice]
            emit(ChatEvent("notice", {**notice, "messageId": mid}, run_id=plan.turn_id))
        tps = (
            round(state.completion_tokens / (state.eval_ms / 1000), 1)
            if state.eval_ms and state.completion_tokens
            else None
        )
        row = self.store.turn(plan.turn_id)
        served = row.model if row is not None else self.config.model_name
        spec = self.config.find(served)
        meta["info"] = {
            "model": served,
            # The model that answered, shown on the answer (CHAT-MODEL-10).
            "modelLabel": spec.label if spec is not None else served,
            "thinking": bool(row.thinking) if row is not None else False,
            "tokensPerSecond": tps,
            # "first token 1.9 s" in the answer's info popover (CHAT-OBS-3)
            "firstTokenMs": state.ttft_ms,
            "totalTokens": (state.prompt_tokens + state.completion_tokens) or None,
            "promptVersion": PROMPT_VERSION,
        }
        x = row.extra if row is not None else {}
        if x.get("skill_id"):
            meta["info"]["skill"] = x["skill_id"]
            if x.get("skill_version") is not None:
                meta["info"]["skillVersion"] = x["skill_version"]
        if instructions is not None:
            meta["info"]["instructionsVersion"] = instructions
        elif x.get("prefs_version"):
            meta["info"]["instructionsVersion"] = x["prefs_version"]
        if state.last_prompt_tokens and window:
            pct = round(min(100.0, 100.0 * state.last_prompt_tokens / window), 1)
            meta["info"]["contextPct"] = pct
            self.store.update(plan.conversation_id, context_pct=pct)
        if state.context_truncated:
            meta["info"]["contextTruncated"] = True
        # what shaped the answer, for its info popover (CHAT-SAFE-30): the
        # skill's name replaces its id, the versions the turn ran with stay
        for key, value in shaped_by(self, plan, state).items():
            if key in ("skillVersion", "instructionsVersion") and key in meta["info"]:
                continue
            meta["info"][key] = value
        if state.changes or state.draft_ids:
            outcome = {
                "runId": plan.turn_id,
                "changes": [
                    {
                        "summary": c["summary"],
                        "toolCallId": c["toolCallId"],
                        "undo": bool(c.get("undo")),
                        **({"link": c["link"]} if c.get("link") else {}),
                    }
                    for c in state.changes
                ],
                "suggestedOrders": len(state.draft_ids),
                "ordersPlaced": 0,
            }
            meta["outcome"] = outcome
            emit(ChatEvent("outcome", outcome, run_id=plan.turn_id))
        if disclaimer.needs_disclaimer(state.text, drafted=bool(state.draft_ids)):
            # A draft or a buy or sell view repeats the first screen's line (CHAT-CONV-25).
            notice = {"kind": disclaimer.NOTICE_KIND, "messageId": mid, "data": {}}
            meta["notices"] = [*meta.get("notices", ()), notice]
            emit(ChatEvent("notice", notice, run_id=plan.turn_id))
        if ending == "answered" and state.text.strip():
            chips = self._follow_ups(plan.conversation_id, state)
            if chips:  # CHAT-CONV-17: tap to put in the composer, never sent
                meta["followUps"] = chips
                emit(
                    ChatEvent("follow_ups", {"messageId": mid, "items": chips}, run_id=plan.turn_id)
                )
        self.store.update_message(mid, meta=meta)
        if ending == "answered":
            self.maybe_title(plan.conversation_id, plan.owner_id)
        if plan.extra.get("unattended"):
            return  # who started it tells the person, or stays silent
        try:
            opted_in = bool(self.store.prefs(plan.owner_id)["notify_on_ready"])
        except Exception as exc:  # a notice never harms the turn
            _log.warning("assistant.ready_prefs_failed", error=type(exc).__name__)
            opted_in = False
        self.ready_notices.after_turn(
            owner=plan.owner_id,
            conversation_id=plan.conversation_id,
            message_id=mid,
            turn_id=plan.turn_id,
            ending=ending,
            drafts=len(state.draft_ids),
            opted_in=opted_in,
            open_streams=self._streams.get(plan.owner_id, 0),
        )

    def _publish_notice(self, event: Any) -> None:
        from stonks.notify.router import configured_router

        with self._ctx.state() as state:
            configured_router(state).publish(event)

    def report_presence(self, principal: Principal, body: PresenceSet) -> None:
        """A tab of this person's console came into sight or left it."""
        require(principal, Permission.READ)
        self.ready_notices.report(principal.user_id, body.client_id, visible=body.visible)

    def _may_run(self, owner_id: str, principal: Principal | None) -> bool:
        """The person's account is active and the session or token their
        turn came in on is not revoked (CHAT-SAFE-24)."""
        credential = principal.credential_id if principal is not None else None
        return self.store.user_active(owner_id) and self.store.credential_active(credential)

    def _dispatch(self, owner_id: str) -> None:
        """The person's slot is free: go on with a turn an update paused,
        else start their oldest queued message. While the app prepares to
        restart one of them is kept as paused, and the rest wait behind it.
        A disabled account or a revoked session drops every queued message
        with that reason instead, and ends the paused turn (CHAT-SAFE-24)."""
        if self.store.running_turn(owner_id) is not None:
            return
        if not self._may_run(owner_id, self._principals.get(owner_id)):
            for cid in self.store.drop_queue_of(owner_id, QUEUE_DROP_REVOKED):
                self.runtime.emit_queue(cid)
            self.stop_paused(owner_id)
            return
        if self.store.paused_for_update(owner_id) and (
            self.runtime.draining or self.continue_paused(owner_id)
        ):
            return
        item = self.store.next_queued_for(owner_id)
        if item is None:
            return
        principal = self._principals.get(owner_id)
        conv = self.store.conversation(item.conversation_id)
        if principal is None or conv is None:
            self.store.set_hold(item.conversation_id, "error")
            self.runtime.emit_queue(item.conversation_id)
            return
        if not self.store.set_queue_state(item.id, "starting", only_from="queued"):
            return
        parent = item.parent_id if item.parent_id is not None else conv.active_leaf_id
        try:
            self._start_user_turn(
                principal,
                conv,
                item.client_message_id,
                item.text,
                item.attachment_ids,
                item.context_refs,
                parent,
                "message",
            )
        except TurnBusy:
            self.store.set_queue_state(item.id, "queued")
            return
        except Exception as exc:
            _log.error("assistant.dispatch_start_failed", error=type(exc).__name__)
            self.store.set_queue_state(item.id, "queued")
            self.store.set_hold(conv.id, "error")
            self.runtime.emit_queue(conv.id)
            return
        self.store.set_queue_state(item.id, "done")
        self.runtime.emit_queue(conv.id)

    def research_place(self, limit: float) -> AbstractAsyncContextManager[None]:
        """A place behind people for one model call of the research loop."""
        return place_from_outside(self.runtime.scheduler, self._loop, "research", limit=limit)

    def _on_sweep(self) -> None:
        """With every sweep of the runtime: erase idle temporary chats
        (CHAT-PRIV-9), and start a message that waits while nothing of its
        person runs. After a restart that is only for people who were back
        since: until then nothing starts by itself."""
        try:
            self.purge_temporary()
        finally:
            for owner_id in self.store.waiting_owners():
                if owner_id in self._principals:
                    self.person_is_free(owner_id)

    # ---- versions and branches ---------------------------------------------------------

    def branch_impact(
        self, principal: Principal, conversation_id: str, from_message_id: int
    ) -> BranchImpactView:
        conv = self._owned(principal, conversation_id)
        path = self.store.path(conv.id, conv.active_leaf_id)
        ids = [m.id for m in path]
        if from_message_id not in ids:
            raise ChatError("That message is not on this branch.", code="invalid", status=422)
        after = path[ids.index(from_message_id) :]
        turn_ids = sorted({m.turn_id for m in after if m.turn_id})
        writes = [
            WriteRefView(
                tool=r["tool"],
                summary=r["change_summary"] or catalog.label(r["tool"]),
                tool_call_id=r["tool_call_id"] or "",
            )
            for r in self.store.audit_rows(turn_ids=turn_ids)
            if r["write"] and r["status"] == "done" and r["tool"] != "draft_order"
        ]
        drafts = self.store.drafts_of_turns(turn_ids)
        pending = [
            DraftRefView(draft_id=d["id"], ticker=d["ticker"], side=d["side"], status=d["status"])
            for d in drafts
            if d["status"] in ("pending", "needs_recheck")
        ]
        approved = [
            DraftRefView(draft_id=d["id"], ticker=d["ticker"], side=d["side"], status=d["status"])
            for d in drafts
            if d["status"] == "placed"
        ]
        return BranchImpactView(pending_orders=pending, approved_orders=approved, writes=writes)

    def set_active_version(
        self, principal: Principal, conversation_id: str, message_id: int
    ) -> ConversationDetailView:
        conv = self._owned(principal, conversation_id)
        message = self.store.message(message_id)
        if message is None or message.conversation_id != conv.id:
            raise ChatError("No such version.", code="not_found", status=404)
        if self.store.running_in(conv.id) is not None:
            raise ChatError("Wait for the answer to finish first.", code="busy", status=409)
        leaf = self.store.newest_leaf_under(conv.id, message_id)
        self.store.update(conv.id, active_leaf_id=leaf)
        self.events.append(conv.id, ChatEvent("conversation", {"activeLeafId": leaf}))
        return self.detail(principal, conv.id, before_id=None, limit=40, focus_message_id=None)

    def regenerate(
        self, principal: Principal, message_id: int, body: RegenerateRequest
    ) -> TurnAccepted:
        message = self.store.message(message_id)
        if message is None or message.role != "assistant":
            raise ChatError("No such answer.", code="not_found", status=404)
        conv = self._owned(principal, message.conversation_id)
        user_id = self._user_message_of(message)
        model = self._regenerate_model(body.model)
        withdraw = self._confirmed_withdrawals(conv, message.id, body.withdraw_draft_ids)
        version = versions_of.next_version(self.store, conv.id, parent_id=user_id, role="assistant")
        accepted = self._begin(
            principal,
            conv,
            "regenerate",
            user_message_id=user_id,
            parent_id=user_id,
            parent_turn_id=message.turn_id,
            model=model,
        )
        turn_id = accepted.turn.id if accepted.turn is not None else None
        self._withdraw_replaced(principal, withdraw, version, turn_id)
        return accepted

    def _confirmed_withdrawals(
        self, conv: ConversationRow, from_message_id: int, confirmed: list[str]
    ) -> list[str]:
        """The open suggested orders a new version from ``from_message_id``
        replaces. Each must be confirmed for withdrawal first, so one request
        never has two pending drafts (CHAT-QUEUE-13)."""
        open_drafts = versions_of.open_drafts_after(self.store, conv, from_message_id)
        if any(d["id"] not in set(confirmed) for d in open_drafts):
            raise ChatError(
                "This answer drafted an order. Withdraw it to answer again, or keep it.",
                code="drafts_pending",
                status=409,
            )
        return [d["id"] for d in open_drafts]

    def _withdraw_replaced(
        self, principal: Principal, draft_ids: list[str], version: int, turn_id: str | None
    ) -> None:
        """Withdraw the confirmed drafts and mark their cards "Replaced by
        version N" in the chat and on the stored message."""
        if not draft_ids:
            return
        with self._ctx.state() as state:
            done = versions_of.withdraw_replaced(
                state,
                principal.user_id,
                draft_ids,
                actor=principal.actor,
                version=version,
                turn_id=turn_id,
            )
            rows = (
                state.sql(
                    "SELECT id, conversation_id, message_id FROM order_drafts"
                    f" WHERE id IN ({', '.join('?' * len(done))})",
                    done,
                )
                if done
                else []
            )
        for r in rows:
            value = {
                **suggested.status_event(r["id"], "withdrawn"),
                "replacedByVersion": version,
            }
            if r["message_id"] is not None:
                self.store.set_card_status(
                    int(r["message_id"]), r["id"], value["status"], replaced_by_version=version
                )
            if r["conversation_id"]:
                self.events.append(r["conversation_id"], ChatEvent("order_status", value))

    def _regenerate_model(self, asked: str | None) -> str | None:
        """Another model for one answer version (CHAT-MSG-9): a catalog id,
        refused while an admin keeps every chat on the default (CHAT-MODEL-38)."""
        if asked is None:
            return None
        model = self._catalog_id(asked)
        cfg = self.config
        if cfg.lock_to_default and model != cfg.default_spec.id:
            raise ChatError(
                f"Your admin set {cfg.default_spec.label} for all chats.",
                code="locked",
                status=409,
            )
        return model

    def _user_message_of(self, message: MessageRow) -> int | None:
        if message.turn_id:
            turn = self.store.turn(message.turn_id)
            if turn is not None and turn.user_message_id:
                return turn.user_message_id
        cursor = message
        while cursor.parent_id is not None:
            parent = self.store.message(cursor.parent_id)
            if parent is None:
                break
            if parent.role == "user":
                return parent.id
            cursor = parent
        return None

    def branch_to_new(self, principal: Principal, message_id: int) -> ConversationView:
        """The chat up to a message, as a new chat. A suggested order stays
        with the chat it was made in: a copy of its card would never hear
        that the order was approved, rejected or ran out."""
        message = self.store.message(message_id)
        if message is None:
            raise ChatError("No such message.", code="not_found", status=404)
        conv = self._owned(principal, message.conversation_id)
        path = self.store.path(conv.id, conv.active_leaf_id)
        ids = [m.id for m in path]
        if message_id not in ids:
            path = self.store.path(conv.id, message_id)
            ids = [m.id for m in path]
        copy = path[: ids.index(message_id) + 1]
        # the whole copy or none of it
        with self._ctx.one_state(), self._ctx.state() as state, state.transaction():
            new = self.store.create(
                principal.user_id,
                (conv.title or "New chat")[:70] + " (branch)",
                research_only=conv.research_only,
                skill_id=conv.skill_id,
                portfolio_id=conv.portfolio_id,
                thinking=conv.thinking,
                source=(conv.id, message_id),
                temporary=conv.temporary,
            )
            parent: int | None = None
            for m in copy:
                parent = self.store.add_message(
                    new.id,
                    m.role,
                    m.content,
                    parent_id=parent,
                    status="complete" if m.status == "streaming" else m.status,
                    tool_calls=m.tool_calls,
                    tool_call_id=m.tool_call_id,
                    tool_name=m.tool_name,
                    attachments=m.attachments,
                    context_refs=m.context_refs,
                    meta={k: v for k, v in m.meta.items() if k != CARDS_KEY},
                )
        return self._view(self.store.get(principal.user_id, new.id))

    def feedback(self, principal: Principal, message_id: int, body: FeedbackSet) -> MessageView:
        message = self.store.message(message_id)
        if message is None or message.role != "assistant":
            raise ChatError("No such answer.", code="not_found", status=404)
        conv = self._owned(principal, message.conversation_id, live=False)
        if body.share_for_review and conv.temporary:
            # a temporary chat never feeds the review set or evals (CHAT-PRIV-9)
            raise ChatError(
                "A temporary chat is not kept, so it cannot be shared for review.",
                code="temporary",
                status=409,
            )
        self.store.set_feedback(message_id, body.rating, body.note)
        if body.share_for_review:
            self.share_case(principal.user_id, message_id)
        updated = self.store.message(message_id)
        assert updated is not None
        return message_view(updated)

    def tool_result(self, principal: Principal, tool_call_id: str) -> ToolResultView:
        row = self.store.tool_result(tool_call_id)
        if row is None:
            raise ChatError("No stored result for that tool call.", code="not_found", status=404)
        conversation_id, content, shown, total = row
        self._owned(principal, conversation_id, live=False)
        return ToolResultView(
            tool_call_id=tool_call_id, content=content, shown_chars=shown, total_chars=total
        )

    def created_objects(self, principal: Principal, kind: CreatedKind) -> list[CreatedObjectView]:
        """Your objects of one kind that a chat created, each with the chat
        to link back to (CHAT-TOOL-10). Chats in Recently deleted are left out."""
        require(principal, Permission.READ)
        return [
            CreatedObjectView(
                kind=kind,
                object_id=r.object_id,
                conversation_id=r.conversation_id,
                conversation_title=r.title,
                tool_call_id=r.tool_call_id,
                created_at=r.created_at,
            )
            for r in self.store.created_objects(principal.user_id, kind)
        ]

    async def undo_tool_call(
        self, principal: Principal, conversation_id: str, tool_call_id: str
    ) -> ToolUndoView:
        """Undo a change the assistant made, by running its inverse as the
        person, once (CHAT-TOOL-9). The click is the person's own decision,
        so it asks nothing more; the API still checks every permission."""
        require(principal, Permission.READ)
        self._owned(principal, conversation_id)
        row = self.store.tool_message(conversation_id, tool_call_id)
        if row is None:
            raise ChatError("No such tool call.", code="not_found", status=404)
        try:
            payload = json.loads(row.content)
        except ValueError:
            payload = {}
        stored = self.store.tool_result(tool_call_id)
        result = stored[1].get("result") if stored and isinstance(stored[1], dict) else None
        if result is None and isinstance(payload, dict):
            result = payload.get("result")
        ok = isinstance(payload, dict) and payload.get("ok") is True
        inverse = catalog.undo_call(row.tool_name or "", result) if ok else None
        if inverse is None:
            raise ChatError("This change cannot be undone.", code="cannot_undo", status=409)
        if not self.store.claim_undo(row.id):
            raise ChatError("This change was already undone.", code="already_undone", status=409)
        name, arguments = inverse
        bridge = self._bridge(principal)
        try:
            outcome = await bridge.call(name, arguments)
        except Exception as exc:  # a crashed tool is a failed undo, never a 500
            outcome = ToolOutcome(ok=False, error=f"the tool failed ({type(exc).__name__})")
        finally:
            await bridge.aclose()
        self.store.audit(
            user_id=principal.user_id,
            conversation_id=row.conversation_id,
            turn_id=row.turn_id,
            tool_call_id=tool_call_id,
            tool=name,
            arguments_sha256=arguments_hash(arguments),
            status="done" if outcome.ok else "failed",
            duration_ms=0,
            write=True,
            change_summary="Undo" if outcome.ok else None,
        )
        if not outcome.ok:
            self.store.release_undo(row.id)
            raise ChatError(
                f"Not undone: {outcome.error or 'the tool failed'}",
                code="undo_failed",
                status=409,
            )
        summary = self._mark_undone(row.conversation_id, tool_call_id)
        return ToolUndoView(tool_call_id=tool_call_id, undone=True, summary=summary)

    def _mark_undone(self, conversation_id: str, tool_call_id: str) -> str:
        """The change line and the turn's change list stop offering Undo."""
        summary = ""
        for m in self.store.all_messages(conversation_id):
            if m.role != "assistant":
                continue
            tools = [t for t in m.meta.get("tools", []) if t.get("toolCallId") == tool_call_id]
            if tools and isinstance(tools[-1].get("change"), dict):
                change = {**tools[-1]["change"], "undo": False, "undone": True}
                summary = str(change.get("summary") or "")
                self.store.update_message(m.id, meta={"tools": [{**tools[-1], "change": change}]})
            outcome = m.meta.get("outcome")
            if isinstance(outcome, dict) and any(
                c.get("toolCallId") == tool_call_id for c in outcome.get("changes", [])
            ):
                changes = [
                    {**c, "undo": False, "undone": True}
                    if c.get("toolCallId") == tool_call_id
                    else c
                    for c in outcome["changes"]
                ]
                self.store.update_message(m.id, meta={"outcome": {**outcome, "changes": changes}})
        return summary

    # ---- stop and follow-ups -----------------------------------------------------------

    def _owned_turn(self, principal: Principal, turn_id: str) -> Any:
        require(principal, Permission.READ)
        turn = self.store.turn(turn_id, principal.user_id)
        if turn is None:
            raise ChatError("No such turn.", code="not_found", status=404)
        return turn

    async def stop(self, principal: Principal, turn_id: str) -> TurnStopView:
        """Stop a turn (idempotent): a stopped or finished turn answers too.
        It returns once the stop is acknowledged (``stonks.stop_ack``); the
        run's RUN_FINISHED ends it."""
        turn = self._owned_turn(principal, turn_id)
        # Stop on a turn paused for an update: it does not go on.
        self.store.settle_paused(turn_id, status="stopped", outcome="stopped")
        if turn.status != "running":
            return TurnStopView(turn_id=turn_id, stopping=False)
        stopped = await self.runtime.stop(turn_id, wait=False)
        left = self.store.turn(turn_id)
        if not stopped and left is not None and left.status == "running":
            # a row left running without a task (it cannot run): close it, and
            # nothing else would start the person's next message
            close_turn(self.store, self.events, left, ending="stopped")
            if self.store.queued(turn.conversation_id):
                self.store.set_hold(turn.conversation_id, "stopped")
                self.runtime.emit_queue(turn.conversation_id)
            self.person_is_free(turn.owner_id)
        return TurnStopView(turn_id=turn_id, stopping=True)

    def follow_up(
        self, principal: Principal, turn_id: str, kind: str, client_message_id: str | None
    ) -> TurnAccepted:
        turn = self._owned_turn(principal, turn_id)
        if turn.status == "running":
            raise ChatError("That answer is still running.", code="busy", status=409)
        # Checked first: over the allowance, a paused turn stays paused.
        quotas_for(self._ctx).check(principal.user_id, MESSAGE_QUOTA)
        # A person who asks again takes the paused turn's place.
        self.store.settle_paused(turn.id, status="paused", outcome="continued")
        conv = self._owned(principal, turn.conversation_id)
        if kind in ("retry", "refresh"):
            notes = ()
            if kind == "refresh":
                notes = ("Read every figure again with tools; do not reuse earlier results.",)
            accepted = self._begin(
                principal,
                conv,
                kind,
                user_message_id=turn.user_message_id,
                parent_id=turn.user_message_id,
                parent_turn_id=turn.id,
                notes=notes,
            )
            if kind == "retry" and conv.queue_hold == "error":
                self.store.set_hold(conv.id, None)
            return accepted
        leaf = conv.active_leaf_id
        if kind == "continue":
            last = self.store.message(leaf) if leaf else None
            text = last.content if last and last.role == "assistant" else ""
            return self._begin(
                principal,
                conv,
                kind,
                user_message_id=turn.user_message_id,
                parent_id=leaf,
                parent_turn_id=turn.id,
                continue_text=text,
                carried=_carried(turn),
            )
        if kind == "keep_going":
            return self._begin(
                principal,
                conv,
                kind,
                user_message_id=turn.user_message_id,
                parent_id=leaf,
                parent_turn_id=turn.id,
                extra_steps=self.config.max_steps,
                carried=_carried(turn),
            )
        raise ChatError(f"Unknown follow-up {kind!r}.", code="invalid", status=422)

    def resume(
        self, principal: Principal, turn_id: str, body: AssistantResumeRequest
    ) -> TurnAccepted:
        turn = self._owned_turn(principal, turn_id)
        conv = self._owned(principal, turn.conversation_id)
        card = self.store.interrupt(body.interrupt_id)
        if card is None or card.turn_id != turn.id:
            raise ChatError("No such card.", code="not_found", status=404)
        if card.status != "open":
            raise ChatError("This card was already answered.", code="already_answered", status=409)
        expired = datetime.fromisoformat(card.expires_at) <= datetime.now(UTC)
        decision = body.decision
        # A question past its window still resumes as a new run with the same
        # context (CHAT-TOOL-22): an answer changes nothing by itself. A change
        # card past its window is released, so a stale confirm never runs.
        if expired and card.kind == "confirm" and decision in ("confirm", "accept"):
            self.store.answer_interrupt(card.id, "expired_released", None)
            # the released card no longer holds the chat (CHAT-OBS-15): the
            # next message runs, and its history answers the open call
            if conv.queue_hold in ("card", "question") and not self.store.open_interrupts(conv.id):
                self._principals[principal.user_id] = principal
                self.store.set_hold(conv.id, None)
                self.runtime.emit_queue(conv.id)
                self._dispatch(principal.user_id)
            raise ChatError(
                "This card expired. Ask again to get a fresh one.", code="card_expired", status=410
            )
        status = "answered" if decision in ("confirm", "accept") else "cancelled"
        answer = {"decision": decision, "answer": body.answer}
        remembered = None
        if body.remember == "tool" and card.kind == "confirm" and decision == "confirm":
            tool = str(card.payload.get("tool") or "")
            # never for a suggested order: it always goes to Approvals
            if not catalog.can_remember(tool):
                raise ChatError("This action asks every time.", code="cannot_remember", status=422)
            remembered = tool
        if not self.store.answer_interrupt(card.id, status, answer):
            raise ChatError("This card was already answered.", code="already_answered", status=409)
        if remembered is not None:
            self.store.allow_tool(conv.id, remembered)
        payload = card.payload
        resume = {
            "kind": card.kind,
            "toolCallId": card.tool_call_id,
            "tool": payload.get("tool", "ask_user" if card.kind == "question" else ""),
            "arguments": payload.get("arguments", {}),
            "decision": decision,
            "answer": body.answer,
        }
        if card.kind == "question":
            # the chips, so the run names the pick, and the call that waits for
            # it: a portfolio (CHAT-TOOL-7) or a listing (CHAT-TOOL-21)
            for key in ("choices", "pick", "listing"):
                if payload.get(key) is not None:
                    resume[key] = payload[key]
        if not self.store.open_interrupts(conv.id):
            self.store.set_hold(conv.id, None)
        return self._begin(
            principal,
            conv,
            "resume",
            user_message_id=turn.user_message_id,
            parent_id=conv.active_leaf_id,
            parent_turn_id=turn.id,
            resume=resume,
            carried=_carried(turn),
        )

    def trace(self, principal: Principal, turn_id: str) -> TurnTraceView:
        turn = self._owned_turn(principal, turn_id)
        x = turn.extra
        flags: dict[str, Any] = x.get("flags") or {}
        admin = principal.role.value == "admin"
        return TurnTraceView(
            turn_id=turn.id,
            kind=turn.kind,
            model=turn.model,
            model_digest=x.get("model_digest"),
            prompt_version=turn.prompt_version,
            outcome=turn.outcome,
            error_code=turn.error_code,
            error_detail=turn.error_detail if admin else None,
            thinking=turn.thinking,
            skill_id=x.get("skill_id"),
            skill_version=x.get("skill_version"),
            catalog_version=x.get("catalog_version"),
            prefs_version=x.get("prefs_version"),
            grounding_outcome=x.get("grounding_outcome"),
            unverified_share=x.get("unverified_share"),
            attachment_hashes=[str(h) for h in flags.get("attachment_hashes") or []],
            regenerated=bool(flags.get("regenerate")) or turn.kind == "regenerate",
            edited=bool(flags.get("edit")) or turn.kind == "edit",
            stopped=bool(flags.get("stopped")),
            ttft_ms=x.get("ttft_ms"),
            load_ms=x.get("load_ms"),
            prompt_tokens=x.get("prompt_tokens"),
            completion_tokens=x.get("completion_tokens"),
            tokens_per_second=x.get("tokens_per_second"),
            model_calls=int(x.get("model_calls") or 0),
            tool_ms=int(x.get("tool_ms") or 0),
            steps=[TraceStepView.model_validate(s) for s in x.get("trace", [])],
            started_at=datetime.fromisoformat(turn.started_at),
            finished_at=datetime.fromisoformat(turn.finished_at) if turn.finished_at else None,
        )

    # ---- the queue --------------------------------------------------------------------

    def queue(self, principal: Principal, conversation_id: str) -> QueueSnapshotView:
        conv = self._owned(principal, conversation_id)
        return queue_view(self.runtime.queue_snapshot(conv.id))

    def _owned_item(self, conv: ConversationRow, item_id: str) -> Any:
        item = self.store.queue_item(item_id)
        if item is None or item.conversation_id != conv.id:
            raise ChatError("No such queued message.", code="not_found", status=404)
        if item.state != "queued":
            raise ChatError("That message already started.", code="queue_item_started", status=409)
        return item

    def update_queue_item(
        self, principal: Principal, conversation_id: str, item_id: str, body: QueueItemUpdate
    ) -> QueueItemView:
        conv = self._owned(principal, conversation_id)
        self._owned_item(conv, item_id)
        self._check_file_count(body.attachment_ids or ())
        for att_id in body.attachment_ids or ():
            if self.attachments.get(principal.user_id, att_id) is None:
                raise ChatError(
                    "An attachment is missing; attach it again.", code="invalid", status=422
                )
        if not self.store.edit_queue_item(
            item_id, text=body.text, attachment_ids=body.attachment_ids
        ):
            raise ChatError("That message already started.", code="queue_item_started", status=409)
        self._principals[principal.user_id] = principal
        self.runtime.emit_queue(conv.id)
        view = self._queue_item(conv.id, item_id)
        assert view is not None
        self._dispatch(principal.user_id)
        return view

    def hold_queue_item(
        self, principal: Principal, conversation_id: str, item_id: str
    ) -> QueueItemView:
        """Hold a queued row while it is open for editing (CHAT-QUEUE-2). The
        hold is a lease: a closed tab lets the queue go on by itself."""
        conv = self._owned(principal, conversation_id)
        self._owned_item(conv, item_id)
        until = datetime.now(UTC) + timedelta(seconds=QUEUE_EDIT_HOLD_SECONDS)
        if not self.store.set_queue_edit_hold(item_id, now_iso(until)):
            raise ChatError("That message already started.", code="queue_item_started", status=409)
        self._principals[principal.user_id] = principal
        self._redispatch_later(principal.user_id, QUEUE_EDIT_HOLD_SECONDS + 1)
        self.runtime.emit_queue(conv.id)
        view = self._queue_item(conv.id, item_id)
        assert view is not None
        return view

    def release_queue_item(self, principal: Principal, conversation_id: str, item_id: str) -> None:
        """Let a held row go without a change; it starts when its turn comes."""
        conv = self._owned(principal, conversation_id)
        item = self.store.queue_item(item_id)
        if item is None or item.conversation_id != conv.id:
            raise ChatError("No such queued message.", code="not_found", status=404)
        self.store.set_queue_edit_hold(item_id, None)
        self._principals[principal.user_id] = principal
        self.runtime.emit_queue(conv.id)
        self._dispatch(principal.user_id)

    def _redispatch_later(self, owner_id: str, seconds: float) -> None:
        """When an edit hold lapses, try the queue again (never stall on a closed tab)."""
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        loop.call_later(seconds, self.person_is_free, owner_id)

    def person_is_free(self, owner_id: str) -> None:
        """Start the person's next message if nothing of theirs runs."""
        try:
            self._dispatch(owner_id)
        except Exception as exc:
            _log.error("assistant.redispatch_failed", error=type(exc).__name__)

    def remove_queue_item(self, principal: Principal, conversation_id: str, item_id: str) -> None:
        conv = self._owned(principal, conversation_id)
        item = self._owned_item(conv, item_id)
        if not self.store.set_queue_state(item_id, "removed", only_from="queued"):
            raise ChatError("That message already started.", code="queue_item_started", status=409)
        self._refund_messages([item])
        self._principals[principal.user_id] = principal
        self.runtime.emit_queue(conv.id)
        self._dispatch(principal.user_id)

    def return_queue(self, principal: Principal, conversation_id: str) -> list[QueueItemView]:
        conv = self._owned(principal, conversation_id)
        snapshot = self.runtime.queue_snapshot(conv.id)
        rows = self.store.take_queue(conv.id)
        taken = {i.id for i in rows}
        self._refund_messages(rows)
        self.store.set_hold(conv.id, None)
        self.runtime.emit_queue(conv.id)
        return [
            queue_item_view({**i, "state": "queued"}) for i in snapshot["items"] if i["id"] in taken
        ]

    def release_queue(self, principal: Principal, conversation_id: str) -> None:
        conv = self._owned(principal, conversation_id)
        if conv.queue_hold in ("card", "question") and self.store.open_interrupts(conv.id):
            raise ChatError(
                "Answer the card first, or move on from it.", code="card_open", status=409
            )
        self._principals[principal.user_id] = principal
        self.store.set_hold(conv.id, None)
        self.runtime.emit_queue(conv.id)
        self._dispatch(principal.user_id)

    # ---- later phases -----------------------------------------------------------------

    def summarize(
        self,
        principal: Principal,
        conversation_id: str,
        *,
        from_message_id: int | None = None,
        upto_message_id: int | None = None,
        note: str | None = None,
    ) -> None:
        """Summarise turns in the background (lowest priority but titles):
        the oldest half, or Rewind's from or up to a message."""
        conv = self._owned(principal, conversation_id)
        if from_message_id is not None and upto_message_id is not None:
            raise ChatError(
                "Summarize from a message or up to one, not both.", code="invalid", status=422
            )
        ids = {m.id for m in self.store.path(conv.id, conv.active_leaf_id)}
        for mid in (from_message_id, upto_message_id):
            if mid is not None and mid not in ids:
                raise ChatError("That message is not in this chat.", code="not_found", status=404)
        self._configured()
        self._running_runtime()
        self._spawn_summary(
            principal.user_id,
            conv.id,
            from_message_id=from_message_id,
            upto_message_id=upto_message_id,
            note=note,
        )

    def _spawn_summary(
        self,
        owner: str,
        conversation_id: str,
        *,
        from_message_id: int | None = None,
        upto_message_id: int | None = None,
        note: str | None = None,
        auto: bool = False,
        min_tokens: int | None = None,
    ) -> None:
        """The summary job (lowest priority but titles). An automatic one
        starts only when no other runs for the chat. Its notice carries the
        text, so the divider can show it (CHAT-MEM-6)."""
        if auto and conversation_id in self._summarizing:
            return

        @asynccontextmanager
        async def slot() -> AsyncIterator[None]:
            async with self.runtime.scheduler.slot("briefing", owner=owner):
                yield

        async def job() -> None:
            from stonks.assistant import summaries

            try:
                conv = self.store.conversation(conversation_id)
                cfg = self.side_config(conv)
                model = await self._model(False, cfg)
                result = await summaries.summarize(
                    self.store,
                    model,
                    conversation_id,
                    slot=slot,
                    from_message_id=from_message_id,
                    upto_message_id=upto_message_id,
                    note=note,
                    context_tokens=cfg.num_ctx,
                    min_tokens=min_tokens,
                )
            finally:
                self._summarizing.discard(conversation_id)
            if result is not None:
                self.events.append(
                    conversation_id,
                    ChatEvent(
                        "notice",
                        {
                            "kind": "summarized",
                            "data": {"upToMessageId": result[0], "summary": result[1]},
                        },
                    ),
                )

        self._summarizing.add(conversation_id)
        try:
            self.runtime.spawn(job, "summary")
        except Exception:
            self._summarizing.discard(conversation_id)
            raise


__all__ = ["AssistantChatService", "ref_views"]
