"""What goes into a chat turn, what comes out, and the seams it calls."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from stonks.assistant.chat_store import MessageRow
from stonks.assistant.events import ChatEvent
from stonks.assistant.figures.facts import ToolData
from stonks.assistant.tools import ToolInfo

Emit = Callable[[ChatEvent], None]
#: Waits for the model slot; called with a callback for the queue position.
SlotFactory = Callable[[], Any]
#: Raises when the person was disabled or the session revoked (CHAT-SAFE-24).
SessionCheck = Callable[[], Awaitable[None]]
#: Whether the chat's model is in memory now (``/api/ps``); None when unknown.
ModelLoaded = Callable[[], Awaitable[bool | None]]
#: Messages sent with "send now" join the running turn: they become user
#: rows chained on the given leaf; their ids, oldest first.
TakeSteered = Callable[[int | None], list[int]]
#: ``(tool_call_id, tool) -> refusal``: counts one write against the person's
#: write rate (the envelope's freeze), or refuses it. None means go ahead.
WriteCheck = Callable[[str, str], str | None]
#: ``(tool, arguments) -> preview``: the server's lines (and job estimate) for
#: a confirm card, or None to show the arguments (CHAT-GENUI-15, 21).
ConfirmDetails = Callable[[str, dict[str, Any]], dict[str, Any] | None]
#: ``(tool, arguments) -> (across_users, refusal)``: whether a call reaches
#: another person's portfolio, and the refusal when the person did not name
#: them (CHAT-SAFE-9). Only an admin's turn has one.
CrossUser = Callable[[str, dict[str, Any]], tuple[bool, str | None]]
#: ``(every tool, state) -> the tools a step may see``.
Offered = Callable[[dict[str, ToolInfo], "TurnState"], dict[str, ToolInfo]]
#: The text and pictures of a message's files, as the model reads them.
ImagesFor = Callable[[MessageRow], tuple[list[str], tuple[bytes, ...]]]
#: ``(draft id, tool call id, message id, sources) -> card`` for a draft.
Suggest = Callable[[str, str, int | None, list[str]], dict[str, Any] | None]
#: A skill's body by its name, or None (CHAT-SKILL-6).
SkillLoader = Callable[[str], str | None]
#: The company names of tickers, for the figure check.
NamesFor = Callable[[Sequence[str]], Mapping[str, str]]


@dataclass(frozen=True)
class BeforeTest:
    """What the chat says before a tool tests a strategy (REQ-FLOW-AI-4)."""

    en: str
    el: str
    #: The assistant tested it often enough today: the person says yes first.
    must_ask: bool = False


class InBoth(Protocol):
    """One text in both console languages."""

    @property
    def en(self) -> str: ...
    @property
    def el(self) -> str: ...


class Looks(Protocol):
    """How often strategies were checked, and what their tests showed."""

    def before(self, tool: str, arguments: Mapping[str, Any]) -> BeforeTest | None: ...
    def after(self, tools: Sequence[ToolData]) -> InBoth | None: ...


#: The ending of a turn the app paused to restart (REQ-OPS-CD-53).
PAUSED_UPDATE = "paused_update"


class SessionRevoked(RuntimeError):
    """The person was disabled or signed out while the turn ran."""


class TurnDeadline(RuntimeError):
    """The time for this model call ran out (:class:`TurnTime`)."""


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
    #: What the first half of a turn paused for an update had done
    #: (:meth:`TurnState.carry`).
    carried: dict[str, Any] | None = None
    #: Tools the person allowed for the rest of this chat ("don't ask again").
    allowed_tools: frozenset[str] = frozenset()
    #: The portfolio the chat is pinned to (CHAT-CONV-16): a tool call that
    #: takes a portfolio id and names none gets this one.
    portfolio_id: str | None = None
    #: The server read the person's own message as asking for a change,
    #: before the first model call (CHAT-SAFE-5).
    write_intent: bool = False
    #: The picked skill's fixed read steps (CHAT-SKILL-9): code runs them in
    #: order before the first model call, then the model writes only the summary.
    skill_steps: tuple[str, ...] = ()
    #: The tools the picked skill names, or None (CHAT-SKILL-15). Only the
    #: words of a refusal need them: ``offered`` decides what a step may see.
    skill_tools: tuple[str, ...] | None = None
    #: The person's portfolios as ``(id, name)`` when the chat is not pinned:
    #: with more than one, a call that names none asks which (CHAT-TOOL-7).
    portfolio_choices: tuple[tuple[str, str], ...] = ()
    #: Nobody is there to answer (a task, a briefing): a question is refused
    #: with what to do instead, never shown (CHAT-TASK-3).
    unattended: bool = False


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
    #: Milliseconds from the turn's start to its first token, set when it ends.
    ttft_ms: int | None = None
    #: Seconds of the turn's own time to the first text of an answer. The
    #: first token is often a thought, so ``ttft_ms`` says less about the wait.
    first_answer_seconds: float | None = None
    model_calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    load_ms: int | None = None
    eval_ms: int = 0
    tool_ms: int = 0
    steps: int = 0
    #: Loop steps that ran tool calls (CHAT-STREAM-11).
    tool_steps: int = 0
    trace: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])
    tool_payloads: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])
    #: Tools the turn had no time left to call (CHAT-FAIL-1).
    not_started: list[str] = field(default_factory=list[str])
    #: Calls that failed, timed out or were declined, each with what it was
    #: about (CHAT-TOOL-17).
    not_checked: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])
    #: The portfolio the person picked for this turn (CHAT-TOOL-7).
    portfolio_id: str | None = None
    #: The listings the person picked in this turn (CHAT-TOOL-21).
    listings: list[str] = field(default_factory=list[str])
    draft_ids: list[str] = field(default_factory=list[str])
    changes: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])
    external_seen: bool = False
    #: What the server added at the end of the answer. The figure check reads
    #: the model's own text without it.
    server_note: str = ""
    model_digest: str | None = None
    context_dropped: int = 0
    #: The next reasoning segment of the turn, and the open one's start.
    next_segment: int = 0
    segment: int = 0
    segment_from: int = 0
    segment_after: int = -1
    #: The answer's parts so far (a text part or a run of tool rows), as the
    #: console counts them: a reasoning segment says which part it follows.
    parts: int = 0
    last_part: str | None = None
    #: A write runs now (Stop lets it finish).
    write_running: bool = False
    #: The plan the model set (update_plan), as rows.
    plan: list[dict[str, str]] = field(default_factory=list[dict[str, str]])
    #: The last live usage sent.
    usage: dict[str, Any] | None = None
    #: The prompt tokens of the last model call (context use).
    last_prompt_tokens: int = 0
    #: Answers the claim check flagged in this run (CHAT-OBS-16).
    claims_flagged: int = 0
    #: Read calls of the turn and the as_of each used (CHAT-GRND-9).
    pit: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])
    #: The grounding check's turn columns (admin metrics), once it ran.
    grounding_metrics: dict[str, Any] = field(default_factory=dict[str, Any])
    #: The server read fewer prompt tokens than were sent (CHAT-MEM-8).
    context_truncated: bool = False

    def carry(self) -> dict[str, Any]:
        """What the second half of a paused turn must still know, as plain
        JSON: the tools that answered (the claim check), the changes and
        drafts (the outcome line), and that external text was read (reads
        only from then on, CHAT-SAFE-5). Never a tool's result."""
        return {
            "external_seen": self.external_seen,
            "tools": [{k: p[k] for k in ("toolCallId", "tool")} for p in self.tool_payloads],
            "changes": self.changes,
            "not_checked": self.not_checked,
            "draft_ids": self.draft_ids,
            "pit": self.pit,
            "portfolio_id": self.portfolio_id,
            "listings": self.listings,
        }

    def carry_on(self) -> dict[str, Any]:
        """What a run that goes on from this one must still know: after a
        card or a question, Continue and Keep going. The changes and drafts
        so far stay on the answer that made them, never listed twice."""
        return {k: v for k, v in self.carry().items() if k not in ("changes", "draft_ids")}

    def unchecked(self) -> list[dict[str, str]]:
        """The "Not checked" items to show, each once."""
        out: list[dict[str, str]] = []
        for n in self.not_checked:
            item = {"what": str(n["what"]), "reason": str(n["reason"])}
            if item not in out:
                out.append(item)
        return out

    @classmethod
    def start(cls, leaf_id: int | None, carried: dict[str, Any] | None = None) -> TurnState:
        c = carried or {}
        return cls(
            leaf_id=leaf_id,
            external_seen=bool(c.get("external_seen")),
            tool_payloads=list(c.get("tools", [])),
            changes=list(c.get("changes", [])),
            not_checked=list(c.get("not_checked", [])),
            draft_ids=list(c.get("draft_ids", [])),
            pit=list(c.get("pit", [])),
            portfolio_id=c.get("portfolio_id"),
            listings=list(c.get("listings", [])),
        )
