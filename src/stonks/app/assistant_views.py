"""Request and response views of the agentic chat routes (design: docs/design/assistant-chat.md).

Every view speaks camelCase JSON, like the AG-UI events on the event stream
(``web/src/app/api/assistant-events.ts``), so the console sees one naming
style. Python code uses the snake_case attribute names.
"""

from __future__ import annotations

from typing import Any, ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic.alias_generators import to_camel

from stonks.app.errors import AppError
from stonks.app.serialize import UtcDatetime, UtcText


class Camel(BaseModel):
    """camelCase on the wire, snake_case in Python."""

    model_config = ConfigDict(
        alias_generator=to_camel, populate_by_name=True, serialize_by_alias=True
    )


class CamelIn(Camel):
    """A request body: unknown keys are refused."""

    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
        serialize_by_alias=True,
        extra="forbid",
    )


class ChatError(AppError):
    """An assistant chat refusal with its own machine code and HTTP status.

    ``extensions`` go into the problem body next to ``code`` (for example
    ``resetsAt`` on a cap, or ``current`` on a skill conflict)."""

    title = "Assistant"
    code: ClassVar[str] = "assistant"

    def __init__(
        self,
        message: str,
        *,
        code: str,
        status: int = 400,
        extensions: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.http_status = status
        self.code = code  # type: ignore[misc]  # per instance, read by the API handler
        self._extensions = dict(extensions or {})
        if headers:
            self.headers = headers

    def problem_extensions(self) -> dict[str, Any]:
        return self._extensions


class SuggestedOrderStatusView(Camel):
    """A suggested order's card status now (CHAT-GENUI-19): the draft's, or
    once approved its order's."""

    draft_id: str
    status: Literal[
        "pending",
        "needs_recheck",
        "approved",
        "rejected",
        "expired",
        "withdrawn",
        "voided",
        "submitted",
        "working",
        "filled",
        "cancelled",
    ]


class PurgeResult(Camel):
    purged: int


class MentionView(Camel):
    """One thing the @ picker can insert (CHAT-CONV-11)."""

    kind: Literal[
        "ticker",
        "portfolio",
        "strategy",
        "watchlist",
        "universe",
        "lab_run",
        "screen",
        "factor",
        "chat",
    ]
    id: str
    label: str


class MentionPage(Camel):
    items: list[MentionView]
    #: Kinds whose lookup failed or timed out this time.
    skipped: list[str] = Field(default_factory=list[str])


def not_implemented(what: str) -> ChatError:
    return ChatError(f"{what} is not built yet", code="not_implemented", status=501)


# ---- status -------------------------------------------------------------------------


class CapabilitiesView(Camel):
    tools: bool = True
    vision: bool = False
    thinking: bool = False


class StatusWarningView(Camel):
    code: str = Field(description="context_floor, gpu_share, ollama_version, unverified_model, ...")
    admin_fix: str | None = Field(default=None, description="Admins only: how to fix it.")


class ToolRefView(Camel):
    tool: str
    label: str


class EnvelopeView(Camel):
    mode: Literal["research_only", "can_suggest", "frozen"]
    #: The chat modes the person may pick now (a viewer, a freeze or a halt
    #: leaves research only).
    chat_modes: list[Literal["ask", "auto", "research"]] = Field(
        default_factory=lambda: ["ask", "auto", "research"]
    )
    frozen_until: UtcDatetime | None = None
    reason: str | None = None
    live_suggestions: bool = False
    research_writes: list[ToolRefView] = Field(default_factory=list[ToolRefView])
    cap_currency: str = "EUR"


class AssistantHaltView(Camel):
    scope: str
    reason: str
    since: UtcDatetime | None = None


class LimitsView(Camel):
    max_file_bytes: int
    max_files: int
    max_image_side: int
    max_video_seconds: int
    max_frames: int


class RemoteModelView(Camel):
    host: str
    accepted: bool


class EvalStatusView(Camel):
    verified: bool
    last_run_at: UtcDatetime | None = None
    pass_rate: float | None = None


class AssistantStatusView(Camel):
    """What the chat page needs to know before the first send."""

    configured: bool = Field(description="True when a model endpoint is configured.")
    model: str | None = None
    model_digest: str | None = Field(default=None, description="Admins only.")
    reachable: bool = False
    loaded: bool = False
    loading: bool = Field(
        default=False,
        description="A load of the model runs now (a warm-up or a switch); it is never cut short.",
    )
    loading_since: UtcDatetime | None = Field(
        default=None, description="When the running load started; null when none runs."
    )
    load_estimate_seconds: float | None = Field(
        default=None,
        description="The usual load time of the model (median of recent loads);"
        " null until enough loads were seen (CHAT-STREAM-6).",
    )
    gpu_share: float | None = Field(default=None, description="size_vram / size, 0 to 1.")
    context_tokens: int | None = None
    effective_context: int | None = Field(
        default=None,
        description="The context the loaded model really has, else the configured one.",
    )
    context_floor_ok: bool = True
    capabilities: CapabilitiesView = Field(default_factory=CapabilitiesView)
    vision_models_installed: list[str] = Field(default_factory=list[str])
    ollama_version: str | None = None
    warnings: list[StatusWarningView] = Field(default_factory=list[StatusWarningView])
    envelope: EnvelopeView
    halts: list[AssistantHaltView] = Field(default_factory=list[AssistantHaltView])
    limits: LimitsView
    remote_model: RemoteModelView | None = None
    eval: EvalStatusView = Field(default_factory=lambda: EvalStatusView(verified=False))
    role: str
    is_admin: bool = False
    max_steps: int = 8
    prompt_version: str = ""


# ---- starters and tools -----------------------------------------------------------------


class StarterView(Camel):
    id: str
    text: str = Field(description="The starter in English, values filled in.")
    kind: str = Field(description="portfolio, research, data, learn, ...")
    template: str = Field(
        default="",
        description="The English catalogue text with {named} values, for translation.",
    )
    params: dict[str, str] = Field(
        default_factory=dict[str, str], description="The values the template takes."
    )


class ToolView(Camel):
    name: str
    label: str
    verb: str
    badge: Literal["reads", "changes"]
    category: str | None = None
    mode: str | None = Field(
        default=None,
        description="research_write, confirm, vendor_budget, heavy_job or suggest_order "
        "for writes; None for reads.",
    )
    research_write: bool = False
    enabled: bool = True
    external: bool = False


class ToolCategoryView(Camel):
    name: str
    about: str
    enabled: bool
    tools: list[str]


class ToolCatalogView(Camel):
    catalog_version: str
    categories: list[ToolCategoryView]
    tools: list[ToolView]
    research_writes: list[ToolRefView]


# ---- conversations ----------------------------------------------------------------------


class SkillRefView(Camel):
    id: str
    name: str
    deleted: bool = False


class PortfolioRefView(Camel):
    id: str
    name: str
    stamp: Literal["PAPER", "LIVE"]
    gone: bool = False


class ContextRef(CamelIn):
    kind: str = Field(max_length=32, description="ticker, portfolio, strategy, run, universe")
    id: str = Field(max_length=200)


class ContextRefView(Camel):
    kind: str
    id: str
    label: str
    gone: bool = False


#: What the assistant may do in one chat (docs/design/assistant-chat.md, Live events).
ChatMode = Literal["ask", "auto", "research"]


class ConversationView(Camel):
    id: str
    title: str
    title_source: Literal["auto", "user", "fallback"] = "auto"
    pinned: bool = False
    archived: bool = False
    deleted: bool = False
    purge_after: UtcDatetime | None = None
    research_only: bool = False
    skill: SkillRefView | None = None
    portfolio: PortfolioRefView | None = None
    thinking: bool = False
    ask_before_change: bool = False
    mode: ChatMode = Field(
        default="auto",
        description="What the assistant may do here: ask before changes, change research data"
        " without asking, or research only. askBeforeChange is true for ask.",
    )
    tool_categories: list[str] = Field(default_factory=list[str])
    model: str | None = None
    running: bool = Field(default=False, description="A turn runs in this chat now.")
    unread: bool = Field(default=False, description="Events after the last one you saw.")
    pending_orders: int = 0
    waiting_card: bool = False
    last_seq: int = 0
    source_conversation_id: str | None = Field(
        default=None, description="Branched from this chat (Branch in new chat)."
    )
    source_message_id: int | None = Field(
        default=None, description="The message in the source chat the branch was copied up to."
    )
    memory_off: bool = Field(
        default=False, description="This chat leaves your saved memories out (CHAT-MEM-12)."
    )
    context_pct: float | None = Field(
        default=None,
        description="Share of the model's context the last answer used, in percent (CHAT-MEM-5).",
    )
    temporary: bool = Field(
        default=False,
        description="A temporary chat: never listed, searched, exported or shared for review,"
        " and erased a few minutes after its last answer.",
    )
    created_at: UtcDatetime
    updated_at: UtcDatetime


class ConversationCreate(CamelIn):
    title: str = Field(default="", max_length=80)
    research_only: bool = Field(
        default=False, description="Offer no write tool at all in this conversation."
    )
    skill_id: str | None = Field(default=None, max_length=80)
    portfolio_id: str | None = Field(default=None, max_length=80)
    thinking: bool = False
    model: str | None = Field(
        default=None,
        max_length=80,
        description="A model id from the catalog for this chat; null: the default.",
    )
    mode: ChatMode | None = Field(
        default=None, description="The chat's mode; null keeps Ask before changes off (auto)."
    )
    temporary: bool = Field(
        default=False,
        description="A temporary chat: never listed, searched, exported or shared for review,"
        " and erased once its last turn ended longer ago than the reattach window.",
    )


class ConversationUpdate(CamelIn):
    title: str | None = Field(default=None, min_length=1, max_length=80)
    pinned: bool | None = None
    archived: bool | None = None
    skill_id: str | None = Field(default=None, max_length=80)
    clear_skill: bool = False
    portfolio_id: str | None = Field(default=None, max_length=80)
    clear_portfolio: bool = False
    thinking: bool | None = None
    model: str | None = Field(
        default=None,
        max_length=80,
        description="Pick a model from the catalog for this chat (CHAT-MODEL-9).",
    )
    clear_model: bool = Field(default=False, description="Back to the default model.")
    ask_before_change: bool | None = None
    mode: ChatMode | None = Field(
        default=None,
        description="ask, auto or research. Role, freeze and halt limits still win: a viewer"
        " or a frozen or halted desk stays at research.",
    )
    tool_categories: list[str] | None = Field(default=None, max_length=40)
    memory_off: bool | None = Field(
        default=None, description="Leave your saved memories out of this chat (CHAT-MEM-12)."
    )


class MemoryView(Camel):
    """A note you asked the assistant to keep (CHAT-MEM-12)."""

    id: str
    text: str
    source_conversation_id: str | None = None
    created_at: UtcDatetime
    updated_at: UtcDatetime


class MemoryCreate(CamelIn):
    text: str = Field(min_length=1, max_length=500)
    conversation_id: str | None = Field(
        default=None,
        max_length=80,
        description="The chat you saved it from: it shows Saved to memory there.",
    )

    @field_validator("text")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        text = " ".join(value.split())
        if not text:
            raise ValueError("a memory needs some text")
        return text


class MemoryUpdate(CamelIn):
    text: str = Field(min_length=1, max_length=500)

    @field_validator("text")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        text = " ".join(value.split())
        if not text:
            raise ValueError("a memory needs some text")
        return text


class AttachmentView(Camel):
    id: str
    kind: Literal["text", "image", "video"]
    name: str
    mime: str
    size_bytes: int
    width: int | None = None
    height: int | None = None
    meta: dict[str, Any] = Field(default_factory=dict[str, Any])
    created_at: UtcDatetime


class ToolCallView(Camel):
    id: str
    name: str
    arguments: dict[str, Any]


class MessageView(Camel):
    id: int
    parent_id: int | None = None
    role: Literal["user", "assistant", "tool", "system"]
    content: str
    status: str = "complete"
    reasoning: str | None = None
    reasoning_ms: int | None = None
    tool_calls: list[ToolCallView] = Field(default_factory=list[ToolCallView])
    tool_call_id: str | None = None
    tool_name: str | None = None
    attachments: list[AttachmentView] = Field(default_factory=list[AttachmentView])
    context_refs: list[ContextRefView] = Field(default_factory=list[ContextRefView])
    meta: dict[str, Any] = Field(
        default_factory=dict[str, Any],
        description="Stored grounding, outcome, notices, widgets, tool metas and the "
        "suggested order of this message, in the event stream's shapes.",
    )
    feedback: Literal["up", "down"] | None = None
    turn_id: str | None = None
    client_message_id: str | None = None
    created_at: UtcDatetime


class VersionInfoView(Camel):
    """A branch point: the sibling user messages (edits) or the answers
    (regenerates) under one parent."""

    message_id: int = Field(description="The message shown on the active path.")
    index: int = Field(description="1-based position of the shown version.")
    count: int
    sibling_ids: list[int]
    changed_data: list[bool] = Field(
        description="Per sibling: whether its turns wrote anything (2/3, changed data)."
    )


class QueueItemView(Camel):
    id: str
    client_message_id: str
    text: str
    attachment_ids: list[str] = Field(default_factory=list[str])
    context_refs: list[ContextRefView] = Field(default_factory=list[ContextRefView])
    state: Literal["queued", "held", "waiting_other_chat", "waiting_edit", "starting"]
    other_conversation: dict[str, str] | None = None
    created_at: int = Field(description="Server epoch ms.")


class QueueSnapshotView(Camel):
    conversation_id: str
    items: list[QueueItemView] = Field(default_factory=list[QueueItemView])
    hold: Literal["card", "question", "stopped", "error", "suggested_order"] | None = None


class InterruptView(Camel):
    id: str
    reason: Literal["confirm", "question"]
    tool_call_id: str
    expires_at: int = Field(description="Server epoch ms.")
    expired: bool = False
    turn_id: str
    payload: dict[str, Any]


AwayKind = Literal[
    "answer_finished",
    "answer_failed",
    "draft_expired",
    "draft_approved",
    "draft_rejected",
    "lab_finished",
    "lab_failed",
    "halt_opened",
]


class AwayItemView(Camel):
    """One thing that happened in or for a chat while you were away (CHAT-FAIL-25)."""

    kind: AwayKind
    at: UtcDatetime
    label: str | None = Field(
        default=None, description="What it was about: a ticker, a strategy or a halt's scope."
    )
    ref: str | None = Field(default=None, description="The turn, draft, lab run or halt id.")


class WhileAwayView(Camel):
    """What happened since you last saw this chat (CHAT-FAIL-25), oldest first."""

    since_seq: int = Field(description="The last event you saw.")
    seen_at: UtcDatetime = Field(description="When you last saw the chat.")
    after_message_id: int | None = Field(
        default=None,
        description="The last message you saw: the lines show after it. None: before the first.",
    )
    items: list[AwayItemView] = Field(default_factory=list[AwayItemView])


class RunningTurnView(Camel):
    id: str
    started_at: UtcDatetime
    kind: str
    start_seq: int | None = Field(
        default=None,
        description="The seq of the run's RUN_STARTED: replay from startSeq - 1 rebuilds it.",
    )
    status: dict[str, Any] | None = Field(
        default=None, description="The run's last stonks.status value (the true phase)."
    )
    usage: dict[str, Any] | None = Field(
        default=None, description="The run's last stonks.usage value."
    )


class ConversationDetailView(ConversationView):
    messages: list[MessageView] = Field(description="One page of the active path, oldest first.")
    has_more: bool = False
    versions: list[VersionInfoView] = Field(default_factory=list[VersionInfoView])
    active_leaf_id: int | None = None
    while_away: WhileAwayView | None = None
    stale_refs: list[ContextRefView] = Field(default_factory=list[ContextRefView])
    pending_interrupt: InterruptView | None = None
    queue: QueueSnapshotView
    running_turn: RunningTurnView | None = None


class PromptHistoryItem(Camel):
    """One prompt you sent, for Up and the history search."""

    text: str
    conversation_id: str
    title: str
    sent_at: UtcDatetime


class SummarizeRequest(CamelIn):
    """Rewind's summaries; no body summarises the oldest half."""

    from_message_id: int | None = Field(
        default=None, description="Summarise this message and every later one."
    )
    upto_message_id: int | None = Field(
        default=None, description="Summarise everything before this message."
    )
    note: str | None = Field(default=None, max_length=300, description="What to keep.")


class BtwRequest(CamelIn):
    text: str = Field(min_length=1, max_length=2000)


class BtwView(Camel):
    """A side answer from the chat's context, with no tools, never saved."""

    text: str | None = None
    waiting: bool = Field(
        default=False, description="Another answer holds the model: ask again in a moment."
    )


class SeenSet(CamelIn):
    seq: int = Field(ge=0)


class SearchHitView(Camel):
    conversation_id: str
    conversation_title: str
    message_id: int
    snippet: str
    match_start: int
    match_end: int


class SearchPage(Camel):
    items: list[SearchHitView]
    next_cursor: str | None = None


# ---- sending and turns ------------------------------------------------------------------


class MessageSend(CamelIn):
    client_message_id: str = Field(min_length=8, max_length=64)
    text: str = Field(default="", max_length=8000)
    attachment_ids: list[str] = Field(default_factory=list[str], max_length=5)
    context_refs: list[ContextRef] = Field(default_factory=list[ContextRef], max_length=10)
    parent_id: int | None = Field(
        default=None, description="Edit: the edited message's parent. None: the active leaf."
    )
    edit_of: int | None = None
    withdraw_draft_ids: list[str] = Field(default_factory=list[str], max_length=20)
    deliver: Literal["queue", "steer"] = Field(
        default="queue",
        description="While a turn runs: queue waits for it to end; steer joins it at the next"
        " step, with every queued message.",
    )


class TurnRefView(Camel):
    id: str
    kind: str
    status: str


class SendResult(Camel):
    message: MessageView | None = Field(
        default=None, description="The stored user message; None while it waits in the queue."
    )
    turn: TurnRefView | None = None
    queue_item: QueueItemView | None = None


class TurnAccepted(Camel):
    turn: TurnRefView | None = None
    queue_item: QueueItemView | None = None


class TurnStopView(Camel):
    """A stop was taken. The run's RUN_FINISHED (ending ``stopped``) ends it."""

    turn_id: str
    stopping: bool = Field(
        description="True when the turn was running and is now stopping; "
        "False when it had already ended."
    )


class DraftRefView(Camel):
    draft_id: str
    ticker: str
    side: str
    status: str


class WriteRefView(Camel):
    tool: str
    summary: str
    tool_call_id: str


class BranchImpactView(Camel):
    pending_orders: list[DraftRefView]
    approved_orders: list[DraftRefView]
    writes: list[WriteRefView]


class ActiveVersionSet(CamelIn):
    message_id: int


class RegenerateRequest(CamelIn):
    client_message_id: str = Field(min_length=8, max_length=64)
    withdraw_draft_ids: list[str] = Field(default_factory=list[str], max_length=20)
    #: Another installed model for this one version (CHAT-MSG-9). None: the chat's own.
    model: str | None = Field(default=None, max_length=120)


class RetryRequest(CamelIn):
    client_message_id: str = Field(min_length=8, max_length=64)


class AssistantResumeRequest(CamelIn):
    interrupt_id: str
    decision: Literal["confirm", "cancel", "accept", "decline"]
    answer: dict[str, Any] | None = None
    remember: Literal["tool"] | None = Field(
        default=None,
        description="With confirm: run this tool without asking for the rest of the chat."
        " Never for a suggested order, the kill switch or a delete.",
    )


class FeedbackSet(CamelIn):
    rating: Literal["up", "down"] | None
    note: str | None = Field(default=None, max_length=2000)
    share_for_review: bool = False


class JournalSave(CamelIn):
    """Save an answer to the journal on one ticker or one of your playbooks (CHAT-MSG-10)."""

    ticker: str | None = Field(default=None, min_length=1, max_length=64)
    playbook_id: str | None = Field(default=None, min_length=1, max_length=64)


class JournalSavedView(Camel):
    note_id: str
    subject_kind: Literal["ticker", "playbook"]
    subject: str
    subject_name: str


class ToolResultView(Camel):
    tool_call_id: str
    content: Any
    shown_chars: int
    total_chars: int


#: What an object the assistant created can be (CHAT-TOOL-10).
CreatedKind = Literal["price_alert", "strategy_draft", "job", "watchlist"]


class CreatedObjectView(Camel):
    """An object a chat created, and the chat to link back to (CHAT-TOOL-10)."""

    kind: CreatedKind
    object_id: str
    conversation_id: str
    conversation_title: str
    tool_call_id: str
    created_at: UtcText


class ToolUndoView(Camel):
    """A change the assistant made, undone by its inverse (CHAT-TOOL-9)."""

    tool_call_id: str
    undone: bool
    summary: str


class TraceStepView(Camel):
    tool: str
    arguments_sha256: str
    status: str
    duration_ms: int


class TurnTraceView(Camel):
    """Trace metadata of one turn: never message text or tool payloads."""

    turn_id: str
    kind: str
    model: str
    model_digest: str | None = None
    prompt_version: str
    outcome: str | None = None
    error_code: str | None = None
    error_detail: str | None = Field(default=None, description="Admins only.")
    thinking: bool = False
    skill_id: str | None = None
    skill_version: int | None = None
    catalog_version: str | None = None
    prefs_version: int | None = Field(
        default=None, description="The version of the person's own instructions the turn used."
    )
    grounding_outcome: str | None = Field(
        default=None, description="ok, flagged, timed_out or no_figures (CHAT-OBS-2)."
    )
    unverified_share: float | None = Field(
        default=None, description="Share of the answer's figures no tool returned."
    )
    attachment_hashes: list[str] = Field(
        default_factory=list[str], description="SHA-256 of each file sent with the turn."
    )
    regenerated: bool = False
    edited: bool = False
    stopped: bool = False
    ttft_ms: int | None = None
    load_ms: int | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    tokens_per_second: float | None = None
    model_calls: int = 0
    tool_ms: int = 0
    steps: list[TraceStepView] = Field(default_factory=list[TraceStepView])
    started_at: UtcDatetime
    finished_at: UtcDatetime | None = None


class QueueItemUpdate(CamelIn):
    text: str | None = Field(default=None, max_length=8000)
    attachment_ids: list[str] | None = Field(default=None, max_length=5)


# ---- skills -----------------------------------------------------------------------------


class SkillView(Camel):
    id: str
    source: Literal["builtin", "user"]
    name: str
    description: str
    body: str | None = None
    allowed_tools: list[str] | None = None
    version: int
    read_only: bool
    deleted: bool = False
    updated_at: UtcDatetime | None = None
    owner: str = Field(default="stonks", description="stonks for a built-in, else the owner.")
    argument_hint: str | None = Field(
        default=None, description="What to type after the name in the / menu (CHAT-SKILL-8)."
    )
    steps: list[str] = Field(
        default_factory=list,
        description="Read tools code runs in order before the model writes (CHAT-SKILL-9).",
    )


class SkillWrite(CamelIn):
    name: str = Field(min_length=1, max_length=64)
    description: str = Field(min_length=1, max_length=1024)
    body: str = Field(min_length=1, max_length=20_000)
    allowed_tools: list[str] | None = Field(default=None, max_length=40)
    base_version: int | None = Field(
        default=None, description="The version this edit started from (updates only)."
    )


class SkillVersionView(Camel):
    version: int
    description: str
    created_at: UtcDatetime


class SkillImport(CamelIn):
    text: str = Field(min_length=1, max_length=40_000)


class SkillDryRun(CamelIn):
    """A skill as the editor holds it, not saved (CHAT-SKILL-14)."""

    allowed_tools: list[str] | None = Field(default=None, max_length=40)
    conversation_id: str | None = Field(
        default=None, max_length=80, description="Check against this chat's tools and mode."
    )


class SkillToolOutView(Camel):
    """A tool the skill names that a turn would not offer, and why."""

    tool: str
    label: str
    reason: Literal[
        "never", "order_tools_off", "category_off", "research_only", "not_available", "unknown"
    ]
    category: str | None = None


class SkillDryRunView(Camel):
    """The tools a skill would offer in a turn now, and why the others are out."""

    offered: list[ToolRefView]
    not_offered: list[SkillToolOutView] = Field(
        default_factory=list, description="Tools the skill names that a turn would not offer."
    )
    any_tool: bool = Field(description="True when the skill names no tools.")
    research_only: bool


# ---- prefs and admin --------------------------------------------------------------------


class PrefsView(Camel):
    instructions: str = ""
    instructions_version: int = 0
    first_visit_done: bool = False
    single_key_shortcuts: bool = True
    notify_on_ready: bool = False
    retention_days: int | None = None
    #: The zone on the account (``PUT /api/auth/me/timezone``), unless one
    #: was set for the assistant alone.
    time_zone: str = "UTC"


class PrefsUpdate(CamelIn):
    instructions: str | None = Field(default=None, max_length=4000)
    base_instructions_version: int | None = None
    first_visit_done: bool | None = None
    single_key_shortcuts: bool | None = None
    notify_on_ready: bool | None = None
    retention_days: int | None = Field(default=None, ge=0, le=3650)
    time_zone: str | None = Field(default=None, max_length=64)


class PresenceSet(CamelIn):
    """One tab of the console came into sight or left it (CHAT-PHONE-10)."""

    client_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    visible: bool


class RemoteModelAccept(CamelIn):
    host: str = Field(min_length=1, max_length=255)


class MetricsRowView(Camel):
    model: str
    prompt_version: str
    turns: int
    thumbs_down_rate: float | None = None
    unverified_share: float | None = None
    ttft_p50_ms: float | None = None
    #: The same with the model already in memory, against the goal of
    #: CHAT-PERF-14. ``warm_on_goal`` is null while there are too few answers.
    warm_answers: int = 0
    warm_ttft_p50_ms: float | None = None
    warm_ttft_p95_ms: float | None = None
    warm_on_goal: bool | None = None
    tokens_per_second: float | None = None
    failed_share: float | None = None


class PersonUsageView(Camel):
    """One person's assistant use over the last 30 days (CHAT-PRIV-10):
    counts only, never message text."""

    user_id: str
    name: str
    tool_calls: int = 0
    writes: int = Field(default=0, description="Write tools that ran.")
    refused: int = Field(default=0, description="Tool calls refused or not run.")
    injection_flags: int = Field(
        default=0, description="Tool results that read like instructions to the model."
    )
    freezes: int = 0
    shared_cases: int = Field(default=0, description="Answers the person shared for review.")


class AssistantMetricsView(Camel):
    rows: list[MetricsRowView]
    people: list[PersonUsageView] = Field(default_factory=list[PersonUsageView])


class ChatShareCreate(CamelIn):
    """Make a read-only link to one chat (CHAT-LIST-9)."""

    show_tool_data: bool = Field(
        default=False,
        description="Include tool arguments and results, masked. Tool names show either way.",
    )


class ChatShareView(Camel):
    """The chat's share link, without its token: the token is shown once."""

    created_at: UtcDatetime
    show_tool_data: bool
    messages: int = Field(description="Messages the link shows.")


class ChatShareCreated(ChatShareView):
    token: str
    path: str = Field(description="The console path that opens the link.")


class SharedToolCallView(Camel):
    name: str
    arguments: dict[str, Any] | None = Field(
        default=None, description="Masked arguments, or null when tool data is hidden."
    )


class SharedMessageView(Camel):
    role: Literal["user", "assistant", "tool"]
    content: str
    created_at: UtcDatetime
    tool_calls: list[SharedToolCallView] = Field(default_factory=list[SharedToolCallView])
    tool_name: str | None = None


class SharedChatView(Camel):
    """A shared chat as it was when the link was made, read only."""

    title: str
    shared_at: UtcDatetime
    show_tool_data: bool
    messages: list[SharedMessageView]


class CaseView(Camel):
    id: str
    message_id: int | None
    status: Literal["new", "stripped", "promoted", "dismissed"]
    created_at: UtcDatetime


class CaseMessageView(Camel):
    role: str
    content: str
    tool_calls: list[str] = Field(default_factory=list[str], description="Tool names only.")


class CaseDetailView(CaseView):
    """A shared answer for review: the frozen path with personal data
    scrubbed, the model, the prompt version and the skill (CHAT-OBS-6)."""

    messages: list[CaseMessageView]
    model: str | None = None
    prompt_version: str | None = None
    skill_id: str | None = None
    skill_version: int | None = None


class EvalCandidateView(Camel):
    """A model with a recorded eval (CHAT-OBS-8), best passing first."""

    model: str
    pass_rate: float
    tool_call_validity: float
    run_at: UtcText
    passes: bool = Field(description="Scores no lower than the current default.")
    current: bool = Field(description="The default model now.")


class DefaultModelSet(CamelIn):
    model: str = Field(min_length=1, max_length=200)
