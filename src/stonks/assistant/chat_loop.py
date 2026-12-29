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
  bounded (CHAT-FAIL-11, CHAT-FAIL-15);
- a turn that runs out of time or steps still ends with an answer
  (CHAT-FAIL-1), and a wait on a job runs in short steps (CHAT-FAIL-34).
"""

from __future__ import annotations

import inspect
import json
import math
import re
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

import anyio
from anyio import to_thread

from stonks.assistant import (
    catalog,
    compute,
    conduct,
    honesty,
    job_wait,
    last_answer,
    listings,
    widgets,
)
from stonks.assistant.chat_grounding import (
    ToolData,
    asked_date,
    build_grounding,
    grounding_metrics,
    known_values,
    timed_out,
)
from stonks.assistant.chat_store import ChatStore, MessageRow
from stonks.assistant.context import (
    IMAGE_TOKENS,
    ContextOverflow,
    estimate_tokens,
    fit_history,
    message_tokens,
    shorten,
    tools_tokens,
    truncated_prompt,
)
from stonks.assistant.errors import ModelTimeout
from stonks.assistant.events import ChatEvent
from stonks.assistant.figures.facts import tickers_in
from stonks.assistant.figures.files import read_parts
from stonks.assistant.guard import Gate
from stonks.assistant.injection import looks_like_injection
from stonks.assistant.markup import StreamSplitter, parse_tool_block
from stonks.assistant.model import (
    ChatMessage,
    ChatModel,
    ModelError,
    ModelTurn,
    ReasoningDelta,
    ToolCall,
    ToolCallDelta,
    ToolSpec,
)
from stonks.assistant.privacy import arguments_hash
from stonks.assistant.prompt import PROMPT_VERSION, chat_system_prompt
from stonks.assistant.settings import AssistantConfig
from stonks.assistant.tools import (
    SERVER_ARGUMENTS,
    ToolBridge,
    ToolInfo,
    ToolOutcome,
    draft_retry_key,
)
from stonks.assistant.turn_time import TurnTime
from stonks.logging import get_logger
from stonks.store.busy import is_lock_busy

_log = get_logger("stonks.assistant.chat_loop")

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
WRITE_CHECK_FAILED = "Not run: the safety check failed, so nothing was changed."
#: ``(tool, arguments) -> (across_users, refusal)``: whether a call reaches
#: another person's portfolio, and the refusal when the person did not name
#: them (CHAT-SAFE-9). Only an admin's turn has one.
CrossUser = Callable[[str, dict[str, Any]], tuple[bool, str | None]]
#: draft_order with a ticker no resolver returned in this chat (CHAT-SAFE-4).
UNRESOLVED = (
    "Not run: a suggested order takes only an instrument id that search_instruments returned"
    " in this chat, or one the person picked with @. Search for the instrument first."
)
#: A write after text from an outside source, when the person asked for no
#: change themselves (CHAT-SAFE-5).
EXTERNAL_WRITE = (
    "Not run: this turn read text from an outside source, so it only reads from now on."
    " Ask for the change in your own message."
)

CANCELLED = {"ok": False, "error": "cancelled"}
#: How every refusal sentence starts; the tool row's reason leaves it out.
NOT_RUN = "Not run: "
NOT_OFFERED = "Not run: the tool {name!r} is not available in this chat."
BAD_JSON = "Not run: the tool arguments were not valid JSON."
#: The ending of a turn the app paused to restart (REQ-OPS-CD-53).
PAUSED_UPDATE = "paused_update"
SKIPPED = "Not run: an earlier action in this step waits for the person."
RESEARCH_ONLY = "Not run: the assistant is research only right now, so it cannot change anything."
#: The one-time note after a skill's fixed steps ran (CHAT-SKILL-9).
SKILL_STEPS_NOTE = (
    "The chat's skill ran its fixed steps above. Write only the summary from those tool"
    " results, as the skill asks. No tools are offered for the rest of this turn."
)
TIMED_OUT = "The tool did not answer within {seconds:g} s."
STORE_BUSY = "The data store was busy; the tool did not run. Try again in a moment."
#: Told to the model with a failed, timed-out or declined call (CHAT-TOOL-17).
NOT_CHECKED_HINT = (
    "This could not be checked. Open your answer with one line saying what could not be"
    " checked and why, never present the rest as complete, and give no figure from it."
)
#: The person's answer to a listing question that picks nothing (CHAT-TOOL-21).
NO_LISTING = "Not run: the person did not pick a listing."
#: A tool status in the words of the "Not checked" line (CHAT-TOOL-17).
NOT_CHECKED_WORDS: dict[str, str] = {
    "timed_out": "timed out",
    "failed": "failed",
    "declined": "declined",
}
MARKUP_RETRY = (
    "Your last message contained tool-call markup as text. Call tools only through the "
    "tool interface, or answer in plain markdown."
)
LOOP_REPEATS = 3
#: The argument a read names its portfolio by, and the question asked when
#: it names none and the person has several (CHAT-TOOL-7).
PICK_PORTFOLIO = "portfolio_id"
WHICH_PORTFOLIO = "Which portfolio?"
PORTFOLIO_CHIPS = 8
NO_PORTFOLIO_CHOSEN = "Not run: the person did not choose one of their portfolios."
SUMMARY_NOTE = "\nSummary of the earlier conversation (the originals are kept):\n"
SUMMARY_LATER_NOTE = (
    "\nSummary of the later part of the conversation, after the messages you see"
    " (the originals are kept):\n"
)
REPEAT_WINDOW = 50
REPEAT_TIMES = 5
MAX_PERIOD = 400
IDLE_NOTICE_SECONDS = 10.0
#: No first byte after this long: ask the server whether the model is loaded.
COLD_CHECK_SECONDS = 1.5
#: Live usage and tool progress go out at most this often.
USAGE_EVERY_SECONDS = 1.0
PROGRESS_EVERY_SECONDS = 1.0
#: Characters per token for the live estimate (the exact count comes at the end).
CHARS_PER_TOKEN = 4
#: Words of a held database lock in a tool error: SQLite's own, DuckDB's
#: single writer, and the API's lake_busy and state_busy answers (CHAT-FAIL-21).
BUSY_MARKERS = (
    "database is locked",
    "database table is locked",
    "write-write conflict",
    "write conflict",
    "could not set lock",
    "busy with another write",
)
#: A busy store is tried once more after this wait (CHAT-FAIL-21).
BUSY_BACKOFF_SECONDS = 0.5
#: The card's reason for a store that stayed busy: the console says
#: "Data store busy, try again" (C-TOOL-7).
STORE_BUSY_REASON = "store_busy"

META_TOOLS = catalog.META_TOOLS
#: The grounding check's budget once the answer is written (a cold exchange
#: calendar takes about 3.5 s to load once per process).
GROUNDING_SECONDS = 8.0
#: The longest wait for the company names the check reads the answer with.
NAMES_SECONDS = 1.0


class SessionRevoked(RuntimeError):
    """The person was disabled or signed out while the turn ran."""


class TurnDeadline(RuntimeError):
    """The time for this model call ran out (:class:`TurnTime`)."""


def _partial_hint(widget: dict[str, Any] | None) -> str | None:
    """Tell the model the person sees only part of a long list (CHAT-GENUI-5)."""
    if widget is None:
        return None
    shown, total = widget.get("shownRows"), widget.get("totalRows")
    if not isinstance(shown, int) or not isinstance(total, int) or total <= shown:
        return None
    return (
        f"The person sees this list as a table showing {shown} of {total} rows, so the list"
        " on screen is partial. Say so when you refer to it, and do not say they can see every row."
    )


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
        system_tail: str = "",
        clock: Callable[[], float] = time.monotonic,
        context_tokens: int | None = None,
        vision: bool = False,
        images_for: Callable[[MessageRow], tuple[list[str], tuple[bytes, ...]]] | None = None,
        suggest: Callable[[str, str, int | None, list[str]], dict[str, Any] | None] | None = None,
        write_check: WriteCheck | None = None,
        cross_user: CrossUser | None = None,
        model_loaded: ModelLoaded | None = None,
        wall_ms: Callable[[], int] = lambda: int(time.time() * 1000),
        skill_loader: Callable[[str], str | None] | None = None,
        confirm_details: ConfirmDetails | None = None,
        names_for: Callable[[Sequence[str]], Mapping[str, str]] | None = None,
    ) -> None:
        self.input = turn
        self.state = TurnState.start(turn.parent_id, turn.carried)
        self._store = store
        self._model = model
        self._bridge = bridge
        self._cfg = config
        self._gate = gate
        # every tool the bridge has, offered or not (set at the start of run)
        self._all_infos: dict[str, ToolInfo] = {}
        #: The tool names the current step offers (find_tools reports them).
        self._offered_names: frozenset[str] = frozenset()
        #: Notes the next model call reads once (the claim check's retry).
        self._next_extra: tuple[ChatMessage, ...] = ()
        #: The claim check retried once already in this run.
        self._claim_retried = False
        #: The conduct check retried once already in this run (CHAT-SAFE-27, -28).
        self._conduct_retried = False
        self._emit_cb = emit
        self._slot = slot
        self._session_check = session_check
        self._offered_fn = offered
        self._system_extra = system_extra
        #: Per-turn values (time, pinned book) after the stable prefix (CHAT-PERF-13).
        self._system_tail = system_tail
        self._clock = clock
        self._time = TurnTime(
            config.deadline_seconds, answer_seconds=config.answer_reserve_seconds, clock=clock
        )
        self._calls_seen: dict[str, int] = {}
        self._context_tokens = context_tokens or config.num_ctx
        self._vision = vision
        self._images_for = images_for
        self._suggest = suggest
        self._write_check = write_check
        self._cross_user = cross_user
        self._confirm_details = confirm_details
        #: The company names of tickers, for the figure check.
        self._names_for = names_for
        #: Which assistant message made each tool call (its tool metas go there).
        self._call_parent: dict[str, int] = {}
        #: Asked once when the first byte is slow; the model's own probe by default.
        self._model_loaded: ModelLoaded | None = model_loaded or model.loaded
        self._wall_ms = wall_ms
        #: ``load_skill``: a skill's body by name, or None (CHAT-SKILL-6).
        self._skill_loader = skill_loader
        #: The skill's steps ran: later calls offer no tools (CHAT-SKILL-9).
        self._summary_only = False
        #: Each answered call's status (``done`` or ``not_run``).
        self._call_status: dict[str, str] = {}
        #: Set by the runtime: pulls messages sent with "send now" into the turn.
        self.take_steered: TakeSteered | None = None
        #: Set by the runtime: true when the app wants to restart, so the turn
        #: pauses before its next model call (REQ-OPS-CD-53).
        self.pause_due: Callable[[], bool] = lambda: False
        #: Set by the runtime: true when a wait on a job must give way, to a
        #: restart or to a message sent with "send now" (CHAT-FAIL-34).
        self.give_way: Callable[[], bool] = lambda: False
        self._started = clock()
        #: Calls whose TOOL_CALL_START went out while the model streamed, by id.
        self._started_calls: dict[str, str] = {}
        #: ``(index, total)`` of each call in its step.
        self._call_pos: dict[str, tuple[int, int]] = {}
        # per model call: the phase sent, and the live usage count
        self._in_call = False
        self._call_phase: str | None = None
        self._call_chars = 0
        self._call_first: float | None = None
        self._usage_at: float | None = None
        #: The past day the person asks about, if any (CHAT-GRND-9).
        self._asked_on: date | None = None

    # ---- emitting ---------------------------------------------------------------

    def emit(self, kind: str, data: dict[str, Any] | None = None) -> None:
        self._emit_cb(ChatEvent(kind, data or {}, run_id=self.input.turn_id))  # type: ignore[arg-type]

    def status(self, phase: str, **extra: Any) -> None:
        self.emit("status", _status(phase, **extra))

    # ---- the turn ---------------------------------------------------------------

    async def run(self) -> TurnState:
        try:
            all_infos = {i.name: i for i in await self._bridge.tools()}
        except Exception as exc:
            _log.warning("assistant.tools_failed", error=type(exc).__name__)
            all_infos = {}
        self._all_infos = all_infos
        self._asked_on = self._asked_date()
        if self.input.resume is not None:
            await self._resume(all_infos)
            held = self._held_skill_step()
            if not self.state.ending and held is not None:
                await self._skill_steps(all_infos, after=held)
            if self.state.ending:
                return self.state
        elif self._skill_steps_due():
            await self._skill_steps(all_infos)
            if self.state.ending:
                return self.state
        max_steps = self._max_steps
        for step in range(1, max_steps + 1):
            self.state.steps = step
            if step > 1:
                if self._time.work_over:
                    # a message sent with "send now" stays queued: it gets its own turn
                    await self._last_answer(last_answer.DEADLINE)
                    return self.state
                self._steer()
            infos = {} if self._summary_only else self._offered(all_infos)
            self._offered_names = frozenset(infos)
            specs = [i.spec() for i in infos.values()]
            if not self._summary_only:
                specs += self._meta_specs()
            name = f"step:{step}"
            self.emit("step_started", {"stepName": name})
            extra, self._next_extra = self._next_extra, ()
            try:
                turn = await self._call(specs, extra)
            except TurnDeadline:
                await self._out_of_time()
                turn = None
            if turn is None:
                self.emit("step_finished", {"stepName": name})
                return self.state
            if turn.tool_calls:
                self.state.tool_steps += 1
                await self._tool_step(turn, infos)
                self.emit("step_finished", {"stepName": name})
                if self.state.ending:
                    return self.state
                continue
            retry = step < max_steps and not self._time.work_over
            if self._claim_check(turn, retry=retry) or self._conduct_check(turn, retry=retry):
                self.emit("step_finished", {"stepName": name})
                continue
            self._finish_answer(turn)
            if self.state.ending == "answered":
                await self._ground()
            self.emit("step_finished", {"stepName": name})
            return self.state
        # out of steps: one last call with no tools for a summary
        await self._last_answer("max_steps")
        return self.state

    # ---- model calls ------------------------------------------------------------

    # ---- a skill's fixed steps (CHAT-SKILL-9) ----------------------------------

    def _skill_steps_due(self) -> bool:
        i = self.input
        return (
            bool(i.skill_steps)
            and i.continue_text is None
            and i.carried is None
            and i.extra_steps == 0
            and i.kind not in ("continue", "keep_going")
        )

    def _held_skill_step(self) -> int | None:
        """The number of the skill step a question held, when this run
        answers it: the steps after it still run."""
        call_id = str((self.input.resume or {}).get("toolCallId") or "")
        held = re.fullmatch(r"skill-.+-(\d+)", call_id)
        return int(held[1]) if held and self.input.skill_steps else None

    async def _skill_steps(self, all_infos: dict[str, ToolInfo], *, after: int = 0) -> None:
        """Run the picked skill's read steps in order, as the code's own tool
        calls through the same checks as the model's (offered tools, the
        research-only rule, the audit), with a checklist card the console
        shows like a plan. The model then writes only the summary. ``after``
        is the step a question held: the rest go on from there, and none run
        when the person did not answer it."""
        infos = self._offered(all_infos)
        steps = self.input.skill_steps
        items: list[dict[str, Any]] = [
            {"id": f"step-{n}", "text": _label(tool), "status": "pending"}
            for n, tool in enumerate(steps, start=1)
        ]
        card: int | None = None
        unanswered = False
        if after:
            held = str((self.input.resume or {}).get("toolCallId") or "")
            unanswered = self._call_status.get(held) != "done"
            for item in items[:after]:
                item["status"] = "done"
            if unanswered:
                for item in items[after - 1 :]:
                    item["status"] = "skipped"

        def show() -> None:
            value = {"runId": self.input.turn_id, "items": [dict(x) for x in items], "fixed": True}
            self.state.plan = value["items"]
            self.emit("plan", value)
            if card is not None:
                self._store.update_message(card, meta={"plan": value})

        for n, tool in enumerate(steps):
            if n < after or unanswered:
                continue
            info = infos.get(tool)
            if info is not None and not info.read_only:
                items[n]["status"] = "skipped"  # a step only ever reads
                continue
            items[n]["status"] = "active"
            parent = self._ensure_step_message()
            card = card if card is not None else parent
            show()
            call = ToolCall(f"skill-{self.input.turn_id}-{n + 1}", tool, {})
            name = f"skill_step:{n + 1}"
            self.emit("step_started", {"stepName": name})
            await self._tool_step(ModelTurn(text="", tool_calls=(call,)), infos)
            self.emit("step_finished", {"stepName": name})
            items[n]["status"] = "done" if self._call_status.get(call.id) == "done" else "skipped"
            if self.state.ending:
                show()
                return
        if card is not None:
            show()
        self._summary_only = True
        self._next_extra = (ChatMessage("system", SKILL_STEPS_NOTE),)

    def _meta_specs(self) -> list[ToolSpec]:
        return list(catalog.meta_specs())

    def _steer(self) -> None:
        """Messages sent with "send now" join the turn here, at a step
        boundary, as user rows the next model call reads."""
        if self.take_steered is None:
            return
        try:
            ids = self.take_steered(self.state.leaf_id)
        except Exception as exc:  # never let a steer break the turn
            _log.warning("assistant.steer_failed", error=type(exc).__name__)
            return
        if ids:
            self.state.leaf_id = ids[-1]
            self._new_step()

    async def _call(
        self, specs: list[ToolSpec], extra: Sequence[ChatMessage] = (), *, last: bool = False
    ) -> ModelTurn | None:
        """One model call, streamed. None when the turn ended (length,
        repetition, empty reasoning): ``state.ending`` says why.
        :class:`TurnDeadline` when its time ran out: the ``last`` call and an
        answer being written have until the turn's deadline, any other call
        until the time for work is over. The last call never thinks, so its
        time and tokens go to the text."""
        thinking = self.input.thinking and not last
        messages = self._messages(specs, extra, thinking=thinking)
        # text only: servers count images very differently (CHAT-MEM-8)
        estimated = tools_tokens(specs) + sum(
            message_tokens(m) - IMAGE_TOKENS * len(m.images) for m in messages
        )
        self.state.model_calls += 1
        max_tokens = self._cfg.max_tokens + (self._cfg.reasoning_budget if thinking else 0)
        splitter = StreamSplitter()
        turn: ModelTurn | None = None
        repeated = False
        answering = last
        asked_at = self._clock()
        async with self._slot():
            self._time.exclude(self._clock() - asked_at)  # somebody else's answer, or a load
            # Every tool call so far has its answer stored and the model has
            # not started: the one point where a turn can stop and go on
            # later without doing anything twice. A call with a one-time
            # note (a retry, the last summary) finishes instead.
            if not extra and self.pause_due():
                self.state.model_calls -= 1
                self.state.ending = PAUSED_UPDATE
                return None
            # the phase follows what really arrives (thinking, a tool, text)
            self.status("queued", ahead=0)
            self._begin_call()
            stream = self._model.stream(
                messages,
                specs,
                max_tokens=max_tokens,
                temperature=self._cfg.profile(thinking).temperature,
                think=thinking,
            ).__aiter__()
            try:
                first = True
                while True:
                    chunk = await self._next(stream, first=first, answering=answering)
                    if chunk is None:
                        break
                    first = False
                    self._time.start()
                    if isinstance(chunk, ModelTurn):
                        turn = chunk
                        continue
                    if self.state.first_token_at is None:
                        self.state.first_token_at = self._clock()
                    if isinstance(chunk, ToolCallDelta):
                        answering = last
                        if specs:
                            self._early_call(chunk)
                        continue
                    if isinstance(chunk, ReasoningDelta):
                        self._reasoning(chunk.text)
                        self._count(len(chunk.text))
                        continue
                    self._count(len(chunk))
                    for piece in splitter.feed(chunk):
                        if piece.kind == "text":
                            self._text(piece.text)
                            answering = True
                        elif piece.kind == "reasoning":
                            self._reasoning(piece.text)
                    if _repeats(self.state.text):
                        repeated = True
                        break
            finally:
                self._in_call = False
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
            self._exact_usage(turn)
            self._check_truncated(turn.prompt_tokens, estimated)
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

    async def _next(self, stream: Any, *, first: bool, answering: bool) -> Any:
        """The next chunk, inside the first-byte, idle and turn deadlines."""
        cfg = self._cfg
        limit = cfg.first_byte_timeout_seconds if first else cfg.idle_timeout_seconds
        code = "model_first_byte_timeout" if first else "model_idle_timeout"
        remaining = self._time.left() if answering else self._time.work_left()
        if remaining is not None and remaining <= 0:
            raise TurnDeadline()
        bound = limit if remaining is None else min(limit, remaining)
        result: list[Any] = []
        failure: list[BaseException] = []
        # One read of the stream, never cut short until the deadline: a
        # cancelled ``__anext__`` closes the model's generator. The notices
        # (a cold start, a quiet stream) run beside it.
        async with anyio.create_task_group() as tg:
            tg.start_soon(self._watch_wait, first)
            with anyio.move_on_after(bound):
                try:
                    result.append(await stream.__anext__())
                except StopAsyncIteration:
                    result.append(None)
                except Exception as exc:
                    failure.append(exc)
            tg.cancel_scope.cancel()
        if failure:
            raise failure[0]
        if result:
            return result[0]
        if remaining is not None and remaining <= limit:
            raise TurnDeadline()
        raise ModelTimeout(code, limit)

    async def _watch_wait(self, first: bool) -> None:
        """While a read waits: a cold check after 1.5 s before the first
        byte, or the idle notice once the stream goes quiet."""
        started = self._clock()
        if first:
            if self._model_loaded is None:
                return
            await anyio.sleep(COLD_CHECK_SECONDS)
            await self._cold_check()
            return
        await anyio.sleep(IDLE_NOTICE_SECONDS)
        self.status("idle_wait", sinceMs=int((self._clock() - started) * 1000))

    async def _cold_check(self) -> None:
        """No first byte yet: when the server says the model is not in
        memory, the status line says it loads (a cold start)."""
        if self._model_loaded is None:
            return
        try:
            with anyio.move_on_after(2.0):
                loaded = await self._model_loaded()
                if loaded is False:
                    self.status("loading_model", model=self._model.name)
        except Exception as exc:  # a failed probe changes nothing
            _log.debug("assistant.cold_check_failed", error=type(exc).__name__)

    # ---- live phase and usage ---------------------------------------------------------

    def _begin_call(self) -> None:
        self._in_call = True
        self._call_phase = None
        self._call_chars = 0
        self._call_first = None
        self._usage_at = None

    def _phase(self, phase: str) -> None:
        """The status the first delta of a kind sets, once per model call."""
        if self._in_call and self._call_phase != phase:
            self._call_phase = phase
            self.status(phase, step=self.state.steps, maxSteps=self._max_steps)

    def _count(self, chars: int) -> None:
        """Count streamed characters; at most once a second, an estimate."""
        now = self._clock()
        if self._call_first is None:
            self._call_first = now
        self._call_chars += chars
        if self._usage_at is not None and now - self._usage_at < USAGE_EVERY_SECONDS:
            return
        self._usage_at = now
        tokens = math.ceil(self._call_chars / CHARS_PER_TOKEN)
        span = now - self._call_first
        self._send_usage(
            completion=self.state.completion_tokens + tokens,
            tps=round(tokens / span, 1) if span > 0 else None,
            estimated=True,
        )

    def _exact_usage(self, turn: ModelTurn) -> None:
        """The model's own counts at the done line (``estimated: false``)."""
        if turn.completion_tokens is None and turn.prompt_tokens is None:
            return
        if turn.prompt_tokens:
            self.state.last_prompt_tokens = turn.prompt_tokens
        s = self.state
        tps = (
            round(s.completion_tokens / (s.eval_ms / 1000), 1)
            if s.eval_ms and s.completion_tokens
            else None
        )
        self._send_usage(completion=s.completion_tokens, tps=tps, estimated=False)

    def _send_usage(self, *, completion: int, tps: float | None, estimated: bool) -> None:
        value: dict[str, Any] = {
            "runId": self.input.turn_id,
            "completionTokens": completion,
            "tokensPerSecond": tps,
            "elapsedMs": int((self._clock() - self._started) * 1000),
            "estimated": estimated,
        }
        if self.state.last_prompt_tokens and self._context_tokens:
            value["contextPct"] = round(
                min(100.0, 100.0 * self.state.last_prompt_tokens / self._context_tokens), 1
            )
        self.state.usage = value
        self.emit("usage", value)

    def run_usage(self) -> dict[str, Any]:
        """What the turn used, for RUN_FINISHED and RUN_ERROR."""
        s = self.state
        return {
            "promptTokens": s.prompt_tokens or None,
            "completionTokens": s.completion_tokens or None,
            "tokensPerSecond": (
                round(s.completion_tokens / (s.eval_ms / 1000), 2)
                if s.eval_ms and s.completion_tokens
                else None
            ),
            "loadMs": s.load_ms,
            "elapsedMs": int((self._clock() - self._started) * 1000),
            "modelCalls": s.model_calls,
            "toolMs": s.tool_ms,
            "toolSteps": s.tool_steps,
        }

    @property
    def _max_steps(self) -> int:
        """The step limit of this run: the setting plus what Keep going
        added (CHAT-STREAM-10, CHAT-STREAM-11)."""
        return self._cfg.max_steps + self.input.extra_steps

    def _tools_part(self) -> None:
        if self.state.last_part != "tools":
            self.state.parts += 1
            self.state.last_part = "tools"

    def _early_call(self, delta: ToolCallDelta) -> None:
        """The stream named a call: show it now (TOOL_CALL_START); its
        arguments follow when the model's turn is complete."""
        if delta.name in catalog.HIDDEN_TOOLS or delta.id in self._started_calls:
            return
        self._close_reasoning()
        parent = self._ensure_step_message()
        self._started_calls[delta.id] = delta.name
        self._tools_part()
        self.emit(
            "tool_call_start",
            {"toolCallId": delta.id, "toolCallName": delta.name, "parentMessageId": parent},
        )

    def _check_truncated(self, reported: int | None, estimated: int) -> None:
        """CHAT-MEM-8: the server's prompt count against the estimate; a cut
        prompt flags the turn once and the console says so."""
        if self.state.context_truncated or not truncated_prompt(
            reported=reported, estimated=estimated, context_tokens=self._context_tokens
        ):
            return
        self.state.context_truncated = True
        _log.warning(
            "assistant.context_truncated",
            turn_id=self.input.turn_id,
            reported=reported,
            estimated=estimated,
        )
        self.emit("notice", {"kind": "context_truncated", "data": {}})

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
            self.state.parts += 1
            self.state.last_part = "text"
            self.emit("text_start", {"messageId": mid})
        self._phase("writing")
        self.state.text += delta
        self.emit("text_delta", {"messageId": mid, "delta": delta})

    def _reasoning(self, delta: str) -> None:
        if not delta:
            return
        mid = self._ensure_step_message()
        s = self.state
        if not s.reasoning_open:
            s.reasoning_open = True
            s.reasoning_started = self._clock()
            s.segment = s.next_segment
            s.next_segment += 1
            s.segment_from = len(s.reasoning)
            s.segment_after = s.parts - 1
            self.emit("reasoning_start", {"messageId": mid, "segment": s.segment})
        self._phase("thinking")
        s.reasoning += delta
        self.emit("reasoning_delta", {"messageId": mid, "delta": delta})

    def close_reasoning(self) -> None:
        """End the open reasoning segment (the runner, at the turn's end)."""
        self._close_reasoning()

    def _close_reasoning(self) -> None:
        """End the open reasoning segment: kept on the message with its
        duration and the part it follows, then a REASONING_END."""
        s = self.state
        if s.reasoning_open and s.step_message_id is not None:
            s.reasoning_open = False
            ms = int((self._clock() - (s.reasoning_started or self._clock())) * 1000)
            stored = self._store.message(s.step_message_id)
            total = ms + ((stored.reasoning_ms or 0) if stored is not None else 0)
            segment = {
                "segment": s.segment,
                "text": s.reasoning[s.segment_from :],
                "durationMs": ms,
                "afterPartIndex": s.segment_after,
            }
            self._store.update_message(
                s.step_message_id,
                reasoning=s.reasoning,
                reasoning_ms=total,
                meta={"reasoningSegments": [segment]},
            )
            self.emit(
                "reasoning_end",
                {"messageId": s.step_message_id, "segment": s.segment, "durationMs": ms},
            )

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

    def _claim_check(self, turn: ModelTurn, *, retry: bool) -> bool:
        """A final answer that claims an action no successful tool of this
        run backs (2026-12-12, cnv_a556): the first time, keep the answer
        and ask once more with a short note (True: the loop goes on); after
        that, the answer carries a visible note. See :mod:`honesty`."""
        s = self.state
        if turn.finish_reason == "length" or not s.text.strip():
            return False
        ok = {str(p["tool"]) for p in s.tool_payloads}
        writes = {t for t in ok if (i := self._all_infos.get(t)) is not None and not i.read_only}
        claim = honesty.unbacked_claim(s.text, ok, writes)
        if claim is None:
            if self._advice_check(retry=retry):  # CHAT-SAFE-12: asks once more
                return True
            # CHAT-MKT-11: a fill only a booked fill in this turn's data backs
            results = [p.get("result") for p in s.tool_payloads]
            if honesty.unconfirmed_fill(s.text, results) is not None:
                _log.info("assistant.unconfirmed_fill", turn_id=self.input.turn_id)
                self._text(f"\n\n> {honesty.FILL_NOTE}")
            return False
        s.claims_flagged += 1
        _log.info(
            "assistant.unbacked_claim",
            turn_id=self.input.turn_id,
            retried=self._claim_retried,
            promise=claim.promise,
        )
        if retry and not self._claim_retried:
            self._claim_retried = True
            self._close_text(status="complete")
            self._new_step()
            self._next_extra = (ChatMessage("user", honesty.RETRY_NOTE),)
            return True
        self._text(f"\n\n> {honesty.note_for(claim)}")
        return False

    def _advice_check(self, *, retry: bool) -> bool:
        """A final answer that tells the person to buy or sell (CHAT-SAFE-12):
        one corrective retry, then a visible note. Shares the claim check's
        one retry."""
        sentence = honesty.personal_advice(self.state.text)
        if sentence is None:
            return False
        _log.info("assistant.personal_advice", turn_id=self.input.turn_id)
        if retry and not self._claim_retried:
            self._claim_retried = True
            self._close_text(status="complete")
            self._new_step()
            self._next_extra = (ChatMessage("user", honesty.ADVICE_RETRY_NOTE),)
            return True
        self._text(f"\n\n> {honesty.ADVICE_NOTE}")
        return False

    def _conduct_check(self, turn: ModelTurn, *, retry: bool) -> bool:
        """A final answer that nudges toward a trade the person did not ask
        for (CHAT-SAFE-27), uses excitement words or gives a numeric
        confidence of its own (CHAT-SAFE-28): the first time, ask once more
        with a short note (True: the loop goes on); after that, the answer
        carries a visible note per problem. See :mod:`conduct`."""
        s = self.state
        if turn.finish_reason == "length" or not s.text.strip():
            return False
        found = conduct.problems(s.text, asked=self._asked_for_trade())
        if not found:
            return False
        _log.info(
            "assistant.conduct",
            turn_id=self.input.turn_id,
            problems=found,
            retried=self._conduct_retried,
        )
        if retry and not self._conduct_retried:
            self._conduct_retried = True
            self._close_text(status="complete")
            self._new_step()
            self._next_extra = (ChatMessage("user", conduct.RETRY_NOTE),)
            return True
        for problem in found:
            self._text(f"\n\n> {conduct.NOTES[problem]}")
        return False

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

    # ---- the last answer (CHAT-FAIL-1) -----------------------------------------------

    async def _out_of_time(self) -> None:
        """A model call hit its time limit. An answer cut at the deadline is
        kept as it is; otherwise the model gets the time kept for a last one."""
        s = self.state
        self._close_reasoning()
        self._drop_cut_calls()
        if self._time.over and s.text.strip():
            self._close_text(status="cut_off")
            await self._ground()
            s.ending = last_answer.DEADLINE
            return
        self._close_text(status="complete")
        await self._last_answer(last_answer.DEADLINE)

    def _drop_cut_calls(self) -> None:
        """Calls the stream named but never finished: their rows end."""
        for call_id, name in self._started_calls.items():
            if call_id not in self._call_status and call_id not in self.state.open_calls:
                self._call_status[call_id] = "not_run"
                self.emit(
                    "tool_meta",
                    {
                        "toolCallId": call_id,
                        "tool": name,
                        "label": _label(name),
                        "status": "not_run",
                        "reason": last_answer.OUT_OF_TIME_REASON,
                    },
                )

    async def _last_answer(self, ending: str) -> None:
        """One call without tools for what was found and what is missing. A
        model that gives nothing leaves it to the code, so the turn never
        ends without an answer."""
        s = self.state
        self._new_step()
        open_items = last_answer.missing(s.trace, s.tool_payloads, s.not_started)
        note = ChatMessage("user", last_answer.request(ending, open_items))
        turn: ModelTurn | None = None
        cut = False
        try:
            turn = await self._call([], (note,), last=True)
        except (ModelError, TimeoutError, TurnDeadline) as exc:
            cut = True
            _log.warning(
                "assistant.last_answer_failed",
                turn_id=self.input.turn_id,
                ending=ending,
                error=type(exc).__name__,
            )
            self._close_reasoning()
        if s.text.strip():
            if turn is not None:
                self._claim_check(turn, retry=False)
                self._conduct_check(turn, retry=False)
                cut = turn.finish_reason == "length"
            self._close_text(status="cut_off" if cut else "complete")
        else:
            greek = any(last_answer.is_greek(t) for t in self._own_words())
            read = last_answer.done(s.tool_payloads)
            self._text(last_answer.by_code(ending, read, open_items, greek=greek))
            self._close_text(status="complete")
        await self._ground()
        s.ending = ending

    # ---- grounding (CHAT-GRND) -----------------------------------------------------

    def _asked_date(self) -> date | None:
        """The past day the person's message asks about (CHAT-GRND-9)."""
        mid = self.input.user_message_id
        row = self._store.message(mid) if mid is not None else None
        if row is None or row.role != "user":
            return None
        today = datetime.fromtimestamp(self._wall_ms() / 1000, UTC).date()
        return asked_date(row.content, today)

    def _pit_arguments(self, info: ToolInfo, arguments: dict[str, Any]) -> None:
        """A question about a past day passes that day as ``as_of`` to every
        read tool that takes one, and records which tools could not
        (CHAT-GRND-9)."""
        props = info.parameters.get("properties") or {}
        takes = isinstance(props, dict) and "as_of" in props
        if self._asked_on is not None and takes and not arguments.get("as_of"):
            arguments["as_of"] = self._asked_on.isoformat()
        used = arguments.get("as_of") if takes else None
        self.state.pit.append(
            {"tool": info.name, "label": _label(info.name), "asOf": str(used) if used else None}
        )

    def _turn_data(self) -> tuple[list[ToolData], list[str]]:
        """The tool rows the model saw in this turn (and the first half of a
        paused one), with their arguments, and the person's messages."""
        ids = {self.input.turn_id}
        current: str | None = self.input.turn_id
        for _ in range(8):
            row = self._store.turn(current) if current else None
            current = row.parent_turn_id if row is not None else None
            if not current or current in ids:
                break
            ids.add(current)
        path = [
            m
            for m in self._store.path(self.input.conversation_id, self.state.leaf_id)
            if m.turn_id in ids
        ]
        arguments = {c.id: c.arguments for m in path for c in m.tool_calls}
        tools: list[ToolData] = []
        for m in path:
            if m.role != "tool" or not m.tool_call_id:
                continue
            try:
                content: Any = json.loads(m.content)
            except ValueError:
                content = m.content
            if isinstance(content, dict) and content.get("ok") is False:  # pyright: ignore[reportUnknownMemberType]
                continue
            tools.append(
                ToolData(
                    m.tool_call_id,
                    m.tool_name or "",
                    dict(arguments.get(m.tool_call_id) or {}),
                    content,
                )
            )
        users = [m.content for m in path if m.role == "user"]
        return tools, users

    def _attached_files(self) -> list[tuple[str, str]]:
        """The name and text of each file the person attached so far, as the
        model read it: a figure may come from one (CHAT-GRND-1)."""
        if self._images_for is None:
            return []
        path = self._store.path(self.input.conversation_id, self.state.leaf_id)
        sent = (m for m in path if m.role == "user" and m.attachments)
        return [part for m in sent for part in read_parts(self._images_for(m)[0])]

    async def _company_names(self, tools: Sequence[ToolData]) -> Mapping[str, str]:
        """What people call the tickers of the turn (CHAT-GRND-1). A lookup
        that fails or is slow gives none: the check then knows the codes and
        the names the results hold, and the answer never waits for it."""
        tickers = tickers_in(tools) if self._names_for is not None else []
        if self._names_for is None or not tickers:
            return {}
        try:
            with anyio.move_on_after(NAMES_SECONDS):
                return await to_thread.run_sync(self._names_for, tickers, abandon_on_cancel=True)
        except Exception as exc:
            _log.warning("assistant.company_names_failed", error=type(exc).__name__)
        return {}

    def _model_cutoff(self) -> date | None:
        if self._cfg.model_cutoff is not None:
            return self._cfg.model_cutoff
        spec = self._cfg.find(getattr(self._model, "name", "") or "") or self._cfg.default_spec
        return spec.cutoff

    async def _ground(self) -> None:
        """Check the answer's figures, dates and data age, and send the
        ``stonks.grounding`` event the console marks them with. A check that
        fails or runs long sends ``timed_out``: every figure then reads as
        not checked. Never breaks the turn."""
        s = self.state
        mid = s.text_message_id
        if mid is None:
            return
        stored = self._store.message(mid)
        text = stored.content if stored is not None else s.text
        if not text.strip():
            return
        try:
            tools, users = self._turn_data()
            now = datetime.fromtimestamp(self._wall_ms() / 1000, UTC)
            cutoff = self._model_cutoff()
            company_names = await self._company_names(tools)

            def check() -> dict[str, Any]:
                return build_grounding(
                    text,
                    tools,
                    message_id=mid,
                    now=now,
                    user_texts=users,
                    settings=self._cfg.grounding,
                    model_cutoff=cutoff,
                    asked_on=self._asked_on,
                    pit=s.pit,
                    not_checked=s.unchecked(),
                    files=self._attached_files(),
                    company_names=company_names,
                )

            with anyio.fail_after(GROUNDING_SECONDS):
                value = await to_thread.run_sync(check, abandon_on_cancel=True)
        except Exception as exc:
            _log.warning("assistant.grounding_failed", error=type(exc).__name__)
            value = timed_out(mid)
        s.grounding_metrics = grounding_metrics(value)
        self._store.update_message(mid, meta={"grounding": value})
        self.emit("grounding", value)

    # ---- tools -----------------------------------------------------------------

    def _research_only(self) -> bool:
        return bool(self._gate.research_only or self.input.research_only)

    def _recent_run_id(self) -> str | None:
        """The run id of the latest result in this turn, so a registry
        refusal links the run the person just saw (CHAT-GENUI-14)."""
        for p in reversed(self.state.tool_payloads):
            result = p.get("result")
            if isinstance(result, dict):
                inner: Any = result.get("job")  # pyright: ignore[reportUnknownMemberType]
                for source in (result, inner):  # pyright: ignore[reportUnknownVariableType]
                    if isinstance(source, dict) and source.get("run_id"):  # pyright: ignore[reportUnknownMemberType]
                        return str(source["run_id"])  # pyright: ignore[reportUnknownArgumentType]
        return None

    def _not_offered(self, name: str, arguments: dict[str, Any] | None = None) -> str:
        """The refusal for a tool this step does not offer, with the reason
        and what turns it on (find_tools and the refusal agree)."""
        conv = self._store.get(self.input.owner_id, self.input.conversation_id)
        on = catalog.effective_categories(conv.tool_categories, order_tools=self._gate.order_tools)
        hidden = self._all_infos.get(name)
        category = catalog.category_of(name)
        if hidden is None and category is not None and category in on:
            # the category is on, yet the bridge never listed the tool: say so in
            # the log, with what the turn saw (2026-12-12, cnv_a556)
            _log.warning(
                "assistant.tool_missing",
                tool=name,
                category=category,
                bridge_tools=len(self._all_infos),
                offered=len(self._offered_names),
                turn_id=self.input.turn_id,
            )
        why = catalog.why_not_offered(
            name,
            on,
            order_tools=self._gate.order_tools,
            research_only=self._research_only(),
            known=hidden is not None,
            read_only=hidden is None or hidden.read_only,
            arguments=self._with_run_id(arguments or {}),
            skill_tools=self.input.skill_tools,
        )
        return NOT_RUN + why

    def _with_run_id(self, arguments: dict[str, Any]) -> dict[str, Any]:
        if arguments.get("run_id"):
            return arguments
        run_id = self._recent_run_id()
        return {**arguments, "run_id": run_id} if run_id else arguments

    def _offered(self, infos: dict[str, ToolInfo]) -> dict[str, ToolInfo]:
        if self._offered_fn is not None:
            out = self._offered_fn(infos, self.state)
        else:
            names = catalog.offered(
                self._store.get(self.input.owner_id, self.input.conversation_id).tool_categories,
                order_tools=self._gate.order_tools,
            )
            research_only = self._research_only()
            out = {
                n: i for n, i in infos.items() if n in names and (i.read_only or not research_only)
            }
        if self._external_locked():  # CHAT-SAFE-5: after outside text, reads only
            out = {n: i for n, i in out.items() if i.read_only}
        return out

    def _external_locked(self) -> bool:
        """Text from an outside source arrived in this turn and the person's
        own message asked for no change: writes stay off (CHAT-SAFE-5)."""
        return self.state.external_seen and not self.input.write_intent

    def _resolved(self, arguments: dict[str, Any]) -> bool:
        """Whether draft_order's ticker came from a resolver result or an @
        ticker chip on this chat's branch (CHAT-SAFE-4, CHAT-CONV-12)."""
        ticker = str(arguments.get("ticker", "")).strip().upper()
        if not ticker:
            return False
        for p in self.state.tool_payloads:  # this turn's results, whole
            if p.get("tool") in catalog.RESOLVERS and ticker in catalog.instrument_ids(
                p.get("result")
            ):
                return True
        for message in self._store.path(self.input.conversation_id, self.state.leaf_id):
            if message.role == "user":
                for ref in message.context_refs:
                    if (
                        ref.get("kind") == "ticker"
                        and not ref.get("gone")
                        and str(ref.get("id", "")).upper() == ticker
                    ):
                        return True
                continue
            if message.role != "tool" or message.tool_name not in catalog.RESOLVERS:
                continue
            try:
                payload = json.loads(message.content)
            except ValueError:
                continue
            if not isinstance(payload, dict) or not payload.get("ok"):
                continue
            if ticker in catalog.instrument_ids(payload.get("result")):  # pyright: ignore[reportUnknownMemberType, reportUnknownArgumentType]
                return True
        return False

    async def _tool_step(self, turn: ModelTurn, infos: dict[str, ToolInfo]) -> None:
        s = self.state
        parent = self._ensure_step_message()
        self._store.update_message(parent, tool_calls=turn.tool_calls)
        self._close_text(status="complete")
        for call in turn.tool_calls:
            s.open_calls[call.id] = call.name
            self._call_parent[call.id] = parent
        shown = [c for c in turn.tool_calls if c.name not in catalog.HIDDEN_TOOLS]
        for i, call in enumerate(shown, start=1):
            self._call_pos[call.id] = (i, len(shown))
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
            s.ending = self._waiting_for()
        if s.ending == "loop_detected":
            await self._last_answer("loop_detected")

    def _meta_result(self, call: ToolCall) -> ToolOutcome:
        name, args = call.name, call.arguments
        conv = self._store.get(self.input.owner_id, self.input.conversation_id)
        if name == catalog.ENABLE_CATEGORY:
            category = str(args.get("category", ""))
            if category not in catalog.categories():
                return ToolOutcome(ok=False, error=f"no tool category {category!r}")
            # turned on again: it becomes the newest, so the request budget keeps it
            current = [c for c in conv.tool_categories if c != category] + [category]
            self._store.update(self.input.conversation_id, tool_categories_json=json.dumps(current))
            on = catalog.effective_categories(current, order_tools=self._gate.order_tools)
            content: dict[str, Any] = {"enabled": list(on)}
            set_aside = [c for c in current if c not in on]
            if set_aside:
                content["set_aside"] = set_aside
                content["hint"] = (
                    "To keep the tool list short, these older categories are off for now."
                    " Turn one on again when you need it."
                )
            return ToolOutcome(ok=True, content=content)
        if name == catalog.LOAD_SKILL:
            wanted = str(args.get("name", "")).strip()[:64]
            body = self._skill_loader(wanted) if self._skill_loader and wanted else None
            if body is None:
                return ToolOutcome(ok=False, error=f"no skill named {wanted!r}")
            # the body is the person's words, never system rules (CHAT-SKILL-7)
            return ToolOutcome(ok=True, content={"skill": body})
        if name == catalog.SEARCH_CHATS:
            return ToolOutcome(ok=True, content=self._search_chats(str(args.get("query", ""))))
        if name == compute.COMPUTE_TOOL:
            return self._compute(args)
        if name == "find_tools":
            found = catalog.find_tools(
                str(args.get("query", "")),
                conv.tool_categories,
                offered_now=self._offered_names,
                skill_tools=self.input.skill_tools,
            )
            return ToolOutcome(ok=True, content=found)
        enabled = set(
            catalog.effective_categories(conv.tool_categories, order_tools=self._gate.order_tools)
        )
        return ToolOutcome(
            ok=True,
            content={
                "categories": [
                    {"name": c, "about": about, "on": c in enabled, "tools": sorted(tools)}
                    for c, (about, tools) in sorted(catalog.categories().items())
                ]
            },
        )

    def _compute(self, args: dict[str, Any]) -> ToolOutcome:
        """``compute_figure``: the sum in Stonks code, over inputs this
        turn's tool data or the person's messages hold (CHAT-GRND-15)."""
        kind = str(args.get("kind", ""))
        raw = args.get("inputs")
        inputs: dict[str, Any] = dict(raw) if isinstance(raw, dict) else {}  # pyright: ignore[reportUnknownArgumentType]
        try:
            result = compute.compute(kind, inputs)
        except compute.ComputeError as exc:
            return ToolOutcome(ok=False, error=str(exc))
        tools, users = self._turn_data()
        missing = compute.unknown_inputs(result["inputs"], known_values(tools, users))
        if missing:
            return ToolOutcome(
                ok=False,
                error=f"{', '.join(missing)} not found in this turn's Stonks data or the "
                "person's messages: read the values with a tool first",
            )
        return ToolOutcome(ok=True, content=result)

    def _research_model(self, info: ToolInfo, arguments: dict[str, Any]) -> None:
        """A research session the chat starts runs on the chat's model, so
        the research loop's training-cutoff rule is that model's
        (CHAT-GRND-19). A model outside the catalog keeps the default."""
        props = info.parameters.get("properties") or {}
        if info.name != "start_research" or not isinstance(props, dict) or "model" not in props:
            return
        if arguments.get("model"):
            return
        spec = self._cfg.find(getattr(self._model, "name", "") or self._cfg.model)
        if spec is not None:
            arguments["model"] = spec.id

    def _bring_back(self, name: str) -> ToolInfo | None:
        """A tool whose category is on but was set aside to keep the request
        short (CHAT-MCP-2): its category becomes the newest again and the
        call runs, so a category the person turned on keeps working."""
        conv = self._store.get(self.input.owner_id, self.input.conversation_id)
        category = catalog.category_of(name)
        if category is None or category not in conv.tool_categories:
            return None
        on = catalog.effective_categories(conv.tool_categories, order_tools=self._gate.order_tools)
        if category in on:
            return None
        current = [c for c in conv.tool_categories if c != category] + [category]
        self._store.update(self.input.conversation_id, tool_categories_json=json.dumps(current))
        offered = self._offered(self._all_infos)
        self._offered_names = frozenset(offered)
        return offered.get(name)

    def _search_chats(self, query: str) -> dict[str, Any]:
        """The person's own earlier chats that match ``query``, each with a
        link the answer can cite (CHAT-MCP-7). This chat is left out."""
        try:
            rows = self._store.search(
                self.input.owner_id,
                query[:100],
                before_id=None,
                limit=catalog.SEARCH_CHATS_LIMIT * 3,
            )
        except Exception as exc:  # a bad search never breaks the turn
            _log.warning("assistant.search_chats_failed", error=type(exc).__name__)
            rows = []
        matches: list[dict[str, Any]] = []
        seen: set[str] = set()
        for row in rows:
            cid = str(row["conversation_id"])
            if cid == self.input.conversation_id or cid in seen:
                continue
            seen.add(cid)
            snippet = str(row.get("snip") or "").replace("\x02", "").replace("\x03", "")
            matches.append(
                {
                    "conversation_id": cid,
                    "title": str(row.get("title") or ""),
                    "snippet": " ".join(snippet.split())[:200],
                    "link": f"/assistant/{cid}?m={row['id']}",
                }
            )
            if len(matches) == catalog.SEARCH_CHATS_LIMIT:
                break
        hint = (
            "Cite a chat you use as a markdown link with its link."
            if matches
            else "No earlier chat matched. Say so plainly."
        )
        return {"matches": matches, "hint": hint}

    async def _handle(self, call: ToolCall, infos: dict[str, ToolInfo], parent: int) -> bool:
        """Run or refuse one call; True when it waits for the person."""
        s = self.state
        name = call.name
        arguments = {k: v for k, v in call.arguments.items() if k not in SERVER_ARGUMENTS}
        arguments = self._with_pinned_portfolio(infos.get(name), arguments)
        if name == catalog.UPDATE_PLAN:
            self._plan(call, arguments, parent)
            return False
        if call.id not in self._started_calls:
            self._tools_part()
        self.emit(
            "tool_call",
            {
                "toolCallId": call.id,
                "toolCallName": name,
                "parentMessageId": parent,
                "arguments": arguments,
                **({"startSent": True} if call.id in self._started_calls else {}),
            },
        )
        info = infos.get(name)
        if info is None and name not in META_TOOLS:
            info = self._bring_back(name)
        writes = info is not None and not info.read_only
        badge = "changes" if writes else "reads"
        key = _call_key(name, arguments)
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
            msg = self._not_offered(name, arguments)
            hidden = self._all_infos.get(name)
            if hidden is not None and not hidden.read_only and self._research_only():
                # research hides writes; name the real reason (CHAT-SAFE-33)
                msg, badge = RESEARCH_ONLY, "changes"
            elif hidden is not None and not hidden.read_only and self._external_locked():
                msg, badge = EXTERNAL_WRITE, "changes"  # the real reason (CHAT-SAFE-5)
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
        return await self._checked(call, info, arguments)

    async def _checked(self, call: ToolCall, info: ToolInfo, arguments: dict[str, Any]) -> bool:
        """Every check between an offered call and its run, then the run. A
        call that waited for a question comes back through here with the
        person's pick, so nothing is skipped the second time. True when the
        call waits for the person."""
        name = info.name
        writes = not info.read_only
        badge = "changes" if writes else "reads"
        if not writes and self._portfolio_unclear(info, arguments):
            return self._ask_portfolio(call, info, arguments)
        arguments = self._with_retry_key(call, info, arguments)
        problem = _schema_problem(info.parameters, arguments)
        if problem is None and writes:
            problem = _unknown_arguments(info.parameters, arguments)
        if problem is not None:
            msg = f"Not run: the arguments do not fit the tool: {problem}."
            self._answer(
                call, {"ok": False, "error": msg}, status="not_run", reason=msg, badge=badge
            )
            return False
        if writes and self._research_only():
            self._answer(
                call,
                {"ok": False, "error": RESEARCH_ONLY},
                status="not_run",
                reason=RESEARCH_ONLY,
                badge=badge,
            )
            return False
        refusal = self._policy_refusal(name, arguments, writes=writes)
        if refusal is not None:
            self._answer(
                call, {"ok": False, "error": refusal}, status="not_run", reason=refusal, badge=badge
            )
            return False
        if name == "draft_order" and not self._asked_for_trade():
            # CHAT-SAFE-27: an order is suggested only when the person asked
            self._answer(
                call,
                {"ok": False, "error": conduct.NOT_ASKED},
                status="not_run",
                reason=conduct.NOT_ASKED,
                badge=badge,
            )
            return False
        if self._listing_question(call, arguments, badge=badge):
            return True
        self._research_model(info, arguments)
        if writes and self._needs_confirm(name, arguments, destructive=info.destructive):
            self._confirm(call, info, arguments)
            return True
        if not writes:
            self._pit_arguments(info, arguments)
        await self._execute(call, info, arguments, writes=writes)
        return False

    def _policy_refusal(self, name: str, arguments: dict[str, Any], *, writes: bool) -> str | None:
        """The deterministic checks before a call runs or asks, whatever text
        came from tools, attachments or skills: outside text locks writes
        (CHAT-SAFE-5), a draft takes only a resolver ticker (CHAT-SAFE-4), and
        an admin reaches another person's book only by naming them
        (CHAT-SAFE-9)."""
        if writes and self._external_locked():
            return EXTERNAL_WRITE
        if name == "draft_order" and not self._resolved(arguments):
            return UNRESOLVED
        if self._cross_user is not None:
            try:
                _across, refusal = self._cross_user(name, arguments)
            except Exception as exc:  # fails closed
                _log.error("assistant.cross_user_check_failed", error=type(exc).__name__)
                return WRITE_CHECK_FAILED
            if refusal is not None:
                return refusal
        return None

    def _across_users(self, call: ToolCall) -> bool:
        """The audit flag: the call reached another person's portfolio."""
        if self._cross_user is None:
            return False
        try:
            return self._cross_user(call.name, call.arguments)[0]
        except Exception:  # the flag errs towards flagging
            return True

    # ---- which listing (CHAT-TOOL-21) ----------------------------------------------

    def _tool_payload(self, m: MessageRow) -> dict[str, Any]:
        """A tool row's whole result, also when the model saw a short one."""
        full = self._store.tool_result(m.tool_call_id) if m.tool_call_id else None
        payload: Any = full[1] if full is not None else None
        if payload is None:
            try:
                payload = json.loads(m.content)
            except ValueError:
                return {}
        return payload if isinstance(payload, dict) else {}  # pyright: ignore[reportUnknownVariableType]

    def _listings_on_branch(self) -> tuple[list[dict[str, Any]], set[str]]:
        """``(shown, chosen)`` on this chat's branch: the listings resolver
        tools returned, and those the person named in a message, attached as
        an @ chip or picked from a question."""
        shown: list[dict[str, Any]] = []
        texts: list[str] = []
        chosen = set(self.state.listings)
        for m in self._store.path(self.input.conversation_id, self.state.leaf_id):
            if m.role == "user":
                texts.append(m.content)
                chosen.update(
                    str(ref.get("id", "")).upper()
                    for ref in m.context_refs
                    if ref.get("kind") == "ticker" and not ref.get("gone")
                )
            elif m.role != "tool":
                continue
            elif m.tool_name == "ask_user":
                texts.append(m.content)
            elif m.tool_name in catalog.RESOLVERS:
                payload = self._tool_payload(m)
                if payload.get("ok"):
                    shown.extend(listings.listings_in(payload.get("result")))
            elif "chosenListings" in m.content:
                # only the picks: the rest of the result names other listings
                picks = self._tool_payload(m).get("chosenListings")
                if isinstance(picks, list):
                    chosen.update(str(x).upper() for x in picks)  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
        return shown, listings.chosen_in(texts) | chosen

    def _listing_question(self, call: ToolCall, arguments: dict[str, Any], *, badge: str) -> bool:
        """Ask which listing when the call names one of a company's several
        listings the person has not chosen between: never pick by vendor
        order (CHAT-TOOL-21). True when the call now waits."""
        if not listings.named(arguments):
            return False
        shown, chosen = self._listings_on_branch()
        found = listings.ambiguous(arguments, shown, chosen)
        if found is None:
            return False
        argument, index, group = found
        payload = catalog.question_payload(listings.question(group))
        payload["listing"] = {
            "tool": call.name,
            "arguments": arguments,
            "argument": argument,
            "index": index,
            "ids": [c["id"] for c in payload.get("choices", [])],
            # the console asks in the person's language with this name
            "company": listings.company(group),
        }
        return self._ask(call, payload, badge=badge)

    async def _resume_listing(
        self,
        call: ToolCall,
        listing: dict[str, Any],
        r: dict[str, Any],
        all_infos: dict[str, ToolInfo],
    ) -> None:
        """The person answered a listing question: run the call with the
        listing they picked, or answer it as not run."""
        name = str(listing.get("tool") or "")
        original = ToolCall(call.id, name, dict(listing.get("arguments") or {}))
        ids = {str(i).upper() for i in listing.get("ids") or []}
        answer = r.get("answer") if isinstance(r.get("answer"), dict) else {}
        picked = str((answer or {}).get("choice") or "").upper()
        info = all_infos.get(name)
        badge = "changes" if info is not None and not info.read_only else "reads"
        if r["decision"] not in ("accept", "confirm") or picked not in ids:
            self._answer(
                original,
                {"ok": False, "error": NO_LISTING, "hint": NOT_CHECKED_HINT},
                status="not_run",
                reason="declined",
                badge=badge,
            )
            self._not_checked(original, "declined")
            return
        if info is None:
            self._answer(
                original,
                {"ok": False, "error": NOT_OFFERED.format(name=name)},
                status="not_run",
                badge=badge,
            )
            return
        self.state.listings = sorted({*self.state.listings, picked})
        arguments = listings.with_choice(
            original.arguments,
            str(listing.get("argument") or "ticker"),
            listing.get("index"),
            picked,
        )
        await self._run_picked(ToolCall(call.id, name, arguments), info, arguments)

    # ---- not checked (CHAT-TOOL-17) --------------------------------------------------

    def _not_checked(self, call: ToolCall, status: str) -> None:
        """Name the call in the line that opens the answer."""
        entry = {"what": _label(call.name), "reason": NOT_CHECKED_WORDS.get(status, status)}
        self.state.not_checked.append({**entry, "about": sorted(_subjects(call.arguments))})

    def _checked_after_all(self, call: ToolCall) -> None:
        """A later call of the same tool about the same things worked: its
        line goes. One about another ticker or portfolio leaves it."""
        what, about = _label(call.name), _subjects(call.arguments)
        self.state.not_checked[:] = [
            n
            for n in self.state.not_checked
            if n.get("what") != what or not set(n.get("about") or ()) <= about
        ]

    def _asked_for_trade(self) -> bool:
        """Whether the person's own words in this turn ask for a trade
        (CHAT-SAFE-27): the user messages of the turn (with those sent while
        it ran), else the newest one on the branch. A short "yes" to the
        assistant's question counts the message before it. Text from tools,
        attachments, skills or the model never counts. Read each time, so a
        message sent while the turn runs counts at once."""
        return any(conduct.asked_for_trade(t) for t in self._own_words())

    def _own_words(self) -> list[str]:
        try:
            path = self._store.path(self.input.conversation_id, self.state.leaf_id)
        except Exception as exc:  # unreadable: no request (fails closed)
            _log.warning("assistant.own_words_failed", error=type(exc).__name__)
            return []
        users = [m for m in path if m.role == "user"]
        mine = [m.content for m in users if m.turn_id == self.input.turn_id]
        if not mine and users:
            mine = [users[-1].content]
        if len(users) >= 2 and mine and all(conduct.is_short_yes(t) for t in mine):
            mine.append(users[-len(mine) - 1].content)
        return mine

    def _plan(self, call: ToolCall, arguments: dict[str, Any], parent: int) -> None:
        """``update_plan``: the plan card, never a tool row. The model gets a
        short answer so its history stays valid (CHAT-FAIL-6)."""
        items = catalog.plan_items(arguments)
        if isinstance(items, str):
            payload: dict[str, Any] = {"ok": False, "error": f"Plan not updated: {items}."}
        else:
            self.state.plan = items
            value = {"runId": self.input.turn_id, "items": items}
            self.emit("plan", value)
            self._store.update_message(parent, meta={"plan": value})
            payload = {"ok": True, "result": {"steps": len(items)}}
        mid = self._store.add_message(
            self.input.conversation_id,
            "tool",
            json.dumps(payload),
            parent_id=self.state.leaf_id,
            turn_id=self.input.turn_id,
            tool_call_id=call.id,
            tool_name=call.name,
        )
        self.state.leaf_id = mid
        self.state.open_calls.pop(call.id, None)

    def _needs_confirm(
        self, name: str, arguments: dict[str, Any], *, destructive: bool = False
    ) -> bool:
        remembered = name in self.input.allowed_tools and catalog.can_remember(name)
        if remembered and not destructive:
            return False  # the person said "don't ask again" for it in this chat
        if self.input.ask_before_change:
            return True
        return not catalog.runs_without_asking(name, arguments)

    def _confirm(self, call: ToolCall, info: ToolInfo, arguments: dict[str, Any]) -> None:
        payload = catalog.confirm_payload(info.name, arguments, self._preview(info.name, arguments))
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

    def _preview(self, name: str, arguments: dict[str, Any]) -> dict[str, Any] | None:
        """The server's preview for a confirm card (resolved instrument and
        channels, trial budget and duration). A failing preview never blocks
        the card: it falls back to the arguments."""
        if self._confirm_details is None:
            return None
        try:
            return self._confirm_details(name, dict(arguments))
        except Exception as exc:
            _log.warning("assistant.confirm_preview_failed", tool=name, error=str(exc))
            return None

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
        return self._ask(call, catalog.question_payload(arguments), badge="reads")

    def _ask(self, call: ToolCall, payload: dict[str, Any], *, badge: str) -> bool:
        """Show a question card for ``call``, which now waits for the person."""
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
                "tool": call.name,
                "label": _label(call.name),
                "badge": badge,
                "status": "waiting",
            },
        )
        self.state.interrupts.append(
            _interrupt_view(row.id, "question", call.id, row.expires_at, payload)
        )
        return True

    def _portfolio_unclear(self, info: ToolInfo, arguments: dict[str, Any]) -> bool:
        """A read that takes a portfolio, names none, in a chat with no pin,
        for a person with more than one: the tool would pick one itself. A
        tool that reads every portfolio when none is named never asks."""
        if self.input.portfolio_id or arguments.get(PICK_PORTFOLIO):
            return False
        if len(self.input.portfolio_choices) < 2:
            return False
        properties = (info.parameters or {}).get("properties") or {}
        return catalog.defaults_to_own_book(properties.get(PICK_PORTFOLIO))

    def _ask_portfolio(self, call: ToolCall, info: ToolInfo, arguments: dict[str, Any]) -> bool:
        """Ask which portfolio with chips instead of guessing (CHAT-TOOL-7).
        The answer runs this same call with the chosen portfolio."""
        payload: dict[str, Any] = {
            "prompt": WHICH_PORTFOLIO,
            "kind": "choices",
            "choices": [
                {"id": pid, "label": name[:120]}
                for pid, name in self.input.portfolio_choices[:PORTFOLIO_CHIPS]
            ],
            "tool": info.name,
            "arguments": arguments,
            "pick": PICK_PORTFOLIO,
        }
        return self._ask(call, payload, badge="reads")

    async def _resume_pick(
        self, call: ToolCall, r: dict[str, Any], infos: dict[str, ToolInfo]
    ) -> None:
        """The person chose a portfolio for a waiting read: run it with that
        one, and keep it for the rest of the turn so it is asked once."""
        answer = r.get("answer") if isinstance(r.get("answer"), dict) else {}
        choice = answer.get("choice") if answer else None
        allowed = {pid for pid, _name in self.input.portfolio_choices}
        info = infos.get(call.name)
        accepted = r["decision"] in ("accept", "confirm")
        refused = not accepted or not isinstance(choice, str) or choice not in allowed
        if refused or info is None or not info.read_only:
            self._answer(
                call,
                {"ok": False, "error": NO_PORTFOLIO_CHOSEN, "hint": NOT_CHECKED_HINT},
                status="not_run",
                reason="declined",
            )
            self._not_checked(call, "declined")
            return
        self.state.portfolio_id = choice
        arguments = {**call.arguments, str(r["pick"]): choice}
        await self._run_picked(ToolCall(call.id, call.name, arguments), info, arguments)

    async def _run_picked(self, call: ToolCall, info: ToolInfo, arguments: dict[str, Any]) -> None:
        """Run a call the person's pick completed. It can wait once more, for
        the next question or for a confirm card."""
        if await self._checked(call, info, arguments):
            self.state.ending = self._waiting_for()

    def _waiting_for(self) -> str:
        asks = any(i["reason"] == "question" for i in self.state.interrupts)
        return "awaiting_input" if asks else "awaiting_confirm"

    def _with_pinned_portfolio(
        self, info: ToolInfo | None, arguments: dict[str, Any]
    ) -> dict[str, Any]:
        """The pinned portfolio for a tool that takes ``portfolio_id`` and was
        given none (CHAT-CONV-16), or the one the person picked earlier in this
        turn (CHAT-TOOL-7). An id the model named is kept as it is."""
        pinned = self.input.portfolio_id or self.state.portfolio_id
        if not pinned or info is None or arguments.get("portfolio_id"):
            return arguments
        properties = (info.parameters or {}).get("properties") or {}
        if "portfolio_id" not in properties:
            return arguments
        return {**arguments, "portfolio_id": pinned}

    def _with_retry_key(
        self, call: ToolCall, info: ToolInfo, arguments: dict[str, Any]
    ) -> dict[str, Any]:
        """The server's retry key for a tool that takes one. The same call has
        the same key when it goes on after a card or a question."""
        if "retry_key" not in ((info.parameters or {}).get("properties") or {}):
            return arguments
        asked_by = self._call_parent.get(call.id) or self._caller_of(call.id)
        key = draft_retry_key(self.input.conversation_id, asked_by, call.id)
        return {**arguments, "retry_key": key}

    async def _execute(
        self, call: ToolCall, info: ToolInfo, arguments: dict[str, Any], *, writes: bool
    ) -> ToolOutcome:
        s = self.state
        if self._time.work_over:
            # what is left of the turn belongs to the answer, which names this call
            self._answer(
                call,
                {"ok": False, "error": last_answer.OUT_OF_TIME, "hint": NOT_CHECKED_HINT},
                status="not_run",
                reason=last_answer.OUT_OF_TIME_REASON,
                badge="changes" if writes else "reads",
                writes=writes,
            )
            s.not_started.append(call.name)
            self._not_checked(call, "timed_out")
            return ToolOutcome(ok=False, error=last_answer.OUT_OF_TIME)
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
        args_text = catalog.args_summary(info.name, arguments)
        index, total = self._call_pos.get(call.id, (1, 1))
        self.emit(
            "tool_meta",
            {
                "toolCallId": call.id,
                "tool": info.name,
                "label": _label(info.name),
                "badge": "changes" if writes else "reads",
                "status": "running",
                "startedAt": self._wall_ms(),
                "argsSummary": args_text,
                "index": index,
                "total": total,
            },
        )
        self.status(
            "tool",
            step=s.steps,
            maxSteps=self._max_steps,
            toolLabel=_label(info.name),
            label=catalog.status_label(info.name, args_text),
        )
        waits = info.name in job_wait.JOB_WAITERS
        started = self._clock()
        progress = self._progress_for(call.id)

        async def once(args: dict[str, Any]) -> ToolOutcome:
            """One call inside its time limit, tried again once on a busy store."""
            limit = self._cfg.tool_timeout_seconds
            # a read stops when the work does; a write, and a wait that stops by
            # itself, may finish inside the time kept for the answer
            left = self._time.left() if writes or waits else self._time.work_left()
            if left is not None:
                limit = max(0.5, min(limit, left))
            out = await self._run_tool(info.name, args, limit, writes=writes, progress=progress)
            if out.ok or not _busy(out.error):
                return out
            await anyio.sleep(BUSY_BACKOFF_SECONDS)
            out = await self._run_tool(info.name, args, limit, writes=writes, progress=progress)
            if not out.ok and _busy(out.error):
                return ToolOutcome(ok=False, error=STORE_BUSY)
            return out

        if waits:
            outcome = await job_wait.in_steps(
                once,
                arguments,
                work_left=self._time.work_left,
                give_way=self.give_way,
                clock=self._clock,
                tool_seconds=self._cfg.tool_timeout_seconds,
            )
        else:
            outcome = await once(arguments)
        if outcome.ok and job_wait.polls(info.name, outcome.content):
            # asking again for a job that still runs is no loop (CHAT-TOOL-12)
            self._calls_seen.pop(_call_key(info.name, arguments), None)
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

    def _progress_for(self, tool_call_id: str) -> Callable[[dict[str, Any]], None]:
        """A tool's progress as ``stonks.tool_progress``, at most once a second."""
        last: list[float] = []

        def progress(update: dict[str, Any]) -> None:
            now = self._clock()
            if last and now - last[0] < PROGRESS_EVERY_SECONDS:
                return
            last[:] = [now]
            value: dict[str, Any] = {"toolCallId": tool_call_id}
            if update.get("message"):
                value["message"] = str(update["message"])[:120]
            if update.get("pct") is not None:
                value["pct"] = max(0, min(100, round(float(update["pct"]))))
            if update.get("jobId"):
                value["jobId"] = str(update["jobId"])
            self.emit("tool_progress", value)

        return progress

    async def _bridge_call(
        self,
        name: str,
        arguments: dict[str, Any],
        progress: Callable[[dict[str, Any]], None] | None,
    ) -> ToolOutcome:
        if progress is not None and _takes_progress(self._bridge):
            return await self._bridge.call(name, arguments, progress=progress)
        return await self._bridge.call(name, arguments)

    async def _run_tool(
        self,
        name: str,
        arguments: dict[str, Any],
        limit: float,
        *,
        writes: bool,
        progress: Callable[[dict[str, Any]], None] | None = None,
    ) -> ToolOutcome:
        try:
            if writes:
                # Stop never cuts a write in half: it finishes or fails on its own
                self.state.write_running = True
                try:
                    with anyio.CancelScope(shield=True), anyio.fail_after(limit):
                        return await self._bridge_call(name, arguments, progress)
                finally:
                    self.state.write_running = False
            with anyio.fail_after(limit):
                return await self._bridge_call(name, arguments, progress)
        except TimeoutError:
            return ToolOutcome(
                ok=False, error=TIMED_OUT.format(seconds=round(limit, 1)), content="timed_out"
            )
        except Exception as exc:  # a tool crashed: report, never raise into the turn
            if is_lock_busy(exc):  # a raw lock error is busy, not broken (CHAT-FAIL-21)
                return ToolOutcome(ok=False, error="database is locked")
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
        summary: str | None = None
        widget: dict[str, Any] | None = None
        if outcome.ok:
            payload: dict[str, Any] = {"ok": True}
            picks = sorted(set(self.state.listings) & _subjects(call.arguments))
            if picks:
                # kept in the row, before the result so a shortened one still
                # has it: a later turn never asks again (CHAT-TOOL-21)
                payload["chosenListings"] = picks
            payload["result"] = outcome.content
            widget = self._shape(call, outcome.content)
            hints = [catalog.result_hint(call.name, outcome.content), _partial_hint(widget)]
            hint = " ".join(h for h in hints if h)
            if hint:
                payload["hint"] = hint
            status = "done"
            reason = None
            summary = catalog.result_summary(call.name, outcome.content)
            self._checked_after_all(call)
        else:
            payload = {"ok": False, "error": outcome.error, "hint": NOT_CHECKED_HINT}
            status = "timed_out" if outcome.content == "timed_out" else "failed"
            reason = STORE_BUSY_REASON if outcome.error == STORE_BUSY else outcome.error
            self._not_checked(call, status)
        change = None
        if writes and outcome.ok:
            change = catalog.change_summary(call.name, call.arguments, outcome.content)
            if change:
                self.state.changes.append({**change, "toolCallId": call.id})
            created = catalog.created_object(call.name, outcome.content)
            if created is not None:
                self._store.record_created(
                    user_id=self.input.owner_id,
                    conversation_id=self.input.conversation_id,
                    tool_call_id=call.id,
                    kind=created[0],
                    object_id=created[1],
                )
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
            result_summary=summary,
        )
        if widget is not None:
            self._widget(call, widget)
        if call.name == "draft_order" and outcome.ok and isinstance(outcome.content, dict):
            self._suggested(call, str(outcome.content.get("id") or ""))

    def _suggested(self, call: ToolCall, draft_id: str) -> None:
        """The draft as a card: linked to this chat, built from the stored row."""
        if not draft_id or self._suggest is None:
            return
        holder = self._call_parent.get(call.id) or self._caller_of(call.id)
        card = self._suggest(draft_id, call.id, holder, self._sources(call))
        if card is None:
            return
        self.emit("suggested_order", card)
        if holder is not None:
            self._store.update_message(holder, meta={"suggestedOrders": [card]})

    def _sources(self, call: ToolCall, *, most: int = 4) -> list[str]:
        """The earlier steps of this turn whose results name the drafted
        ticker (a quote, a chart, a holding), then the draft itself: the
        card links each one (CHAT-GENUI-9)."""
        ticker = str(call.arguments.get("ticker") or "").strip().upper()
        # the ticker as a whole JSON value, so "A" never matches every result
        needle = json.dumps(ticker)
        found: list[str] = []
        if ticker:
            for p in self.state.tool_payloads:
                cid = str(p.get("toolCallId") or "")
                if not cid or cid == call.id or cid in found:
                    continue
                try:
                    text = json.dumps(p.get("result"), default=str).upper()
                except (TypeError, ValueError):
                    continue
                if needle in text:
                    found.append(cid)
        return [*found[-most:], call.id]

    def _shape(self, call: ToolCall, content: Any) -> dict[str, Any] | None:
        """A widget for the result, when a shaper knows it (D15)."""
        return widgets.shape(
            call.name, call.arguments, content, tool_call_id=call.id, rows=self._cfg.widget_rows
        )

    def _widget(self, call: ToolCall, widget: dict[str, Any]) -> None:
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
        result_summary: str | None = None,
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
        self._call_status[call.id] = status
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
            # The console says "Not run: {reason}" itself (C-TOOL-6); the model
            # still reads the whole sentence in the tool row above.
            meta["reason"] = reason.removeprefix(NOT_RUN) if status == "not_run" else reason
        args_text = catalog.args_summary(call.name, call.arguments)
        if args_text:
            meta["argsSummary"] = args_text
        if result_summary:
            meta["resultSummary"] = result_summary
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
            across_users=self._across_users(call),
            change_summary=(change or {}).get("summary"),
            injection_flag=looks_like_injection(short.text),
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
        if r["kind"] == "question" and r.get("pick") and call.name != "ask_user":
            await self._resume_pick(call, r, all_infos)
            return
        if r["kind"] == "question":
            listing = r.get("listing")
            if isinstance(listing, dict):
                await self._resume_listing(call, listing, r, all_infos)  # pyright: ignore[reportUnknownArgumentType]
                return
            if decision in ("accept", "confirm") and r.get("answer") is not None:
                result: dict[str, Any] = {"answer": r["answer"]}
                chosen = _chosen_label(r.get("answer"), r.get("choices"))
                if chosen:
                    result["chosen"] = chosen
                self._answer(call, {"ok": True, "result": result}, status="done")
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
                call,
                {"ok": False, "error": msg, "hint": NOT_CHECKED_HINT},
                status="not_run",
                reason=reason,
                badge="changes",
            )
            if reason != "moved_on":
                self._not_checked(call, "declined")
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
        arguments = self._with_retry_key(call, info, dict(call.arguments))
        if info.takes_confirm:
            arguments["confirm"] = True
        await self._execute(
            ToolCall(call.id, call.name, call.arguments), info, arguments, writes=True
        )

    # ---- the prompt -------------------------------------------------------------------

    def _messages(
        self, specs: Sequence[ToolSpec], extra: Sequence[ChatMessage], *, thinking: bool
    ) -> list[ChatMessage]:
        system = chat_system_prompt(self._system_extra)
        path = self._store.path(self.input.conversation_id, self.state.leaf_id)
        summary = self._store.summary_range_for(self.input.conversation_id, [m.id for m in path])
        if summary is not None:
            # summarised turns: the summary goes in their place, the originals stay stored
            first, last, text = summary
            ids = [m.id for m in path]
            if first is None:
                path = path[ids.index(last) + 1 :]
                system += SUMMARY_NOTE + text
            else:
                path = path[: ids.index(first)] + path[ids.index(last) + 1 :]
                system += SUMMARY_LATER_NOTE + text
        if self._system_tail.strip():
            # last: the bytes before it stay the same from turn to turn, so the
            # model server reuses its prompt cache (CHAT-PERF-13)
            system = system.rstrip("\n") + "\n" + self._system_tail.strip() + "\n"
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
            # the cut answer is usually the path's leaf already: send it once (CHAT-STREAM-8)
            last = turns[-1][-1] if turns and turns[-1] else None
            if last is None or last.role != "assistant" or last.content != self.input.continue_text:
                notes.append(ChatMessage("assistant", self.input.continue_text))
            notes.append(ChatMessage("user", "Continue exactly where you stopped."))
        elif self.input.kind == "keep_going" and self.state.model_calls == 0:
            notes.append(ChatMessage("user", last_answer.KEEP_GOING))
        fixed = estimate_tokens(system) + tools_tokens(specs)
        reserve = self._cfg.reserve_tokens(thinking)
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


def _subjects(arguments: Mapping[str, Any]) -> set[str]:
    """What a call is about: its tickers and the ids it names."""
    out = {listing for _argument, _index, listing in listings.named(arguments)}
    for key, value in arguments.items():
        if (key == "id" or key.endswith("_id")) and isinstance(value, str) and value.strip():
            out.add(value.strip().upper())
    return out


def _chosen_label(answer: Any, choices: Any) -> str | None:
    """The label of the chip the person picked, so later steps know their
    choice in their words (CHAT-TOOL-21)."""
    if not isinstance(answer, dict) or not isinstance(choices, list):
        return None
    picked = answer.get("choice")  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
    for c in choices:  # pyright: ignore[reportUnknownVariableType]
        if isinstance(c, dict) and c.get("id") == picked:  # pyright: ignore[reportUnknownMemberType]
            return str(c.get("label") or c.get("id"))  # pyright: ignore[reportUnknownMemberType, reportUnknownArgumentType]
    return None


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


def _call_key(name: str, arguments: dict[str, Any]) -> str:
    """One call for the loop check: the tool and its arguments."""
    return name + ":" + arguments_hash(arguments)


def _takes_progress(bridge: ToolBridge) -> bool:
    """Whether the bridge's ``call`` takes a ``progress`` callback (older
    bridges do not)."""
    try:
        return "progress" in inspect.signature(bridge.call).parameters
    except (TypeError, ValueError):
        return False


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
        note = refs_note(m.context_refs)
        if note:
            text = f"{note}\n\n{text}" if text else note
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


def refs_note(refs: Sequence[dict[str, Any]]) -> str:
    """The @ chips of a user message for the model (CHAT-CONV-11): kind, id
    and the server's label of each one the person may see. A gone chip, or
    one stored before the server resolved chips (no label), is left out, so
    the model never names what the owner check refused."""
    shown = [
        f"{r.get('kind')} {r.get('id')} ({r.get('label')})"
        for r in refs
        if r.get("id") and r.get("label") and not r.get("gone")
    ]
    return f"References in this message: {'; '.join(shown)}." if shown else ""


BTW_NOTE = (
    "\nThe person asks a side question about this conversation. Answer it briefly from what"
    " is already here. You have no tools now, so never claim to read or change anything."
)


def btw_messages(
    path: list[MessageRow], question: str, *, context_tokens: int, reserve_tokens: int = 1024
) -> list[ChatMessage]:
    """The model messages for a side question (/btw): the chat so far, no
    tools, then the question. Nothing of it is stored."""
    system = chat_system_prompt() + BTW_NOTE
    history = [
        m
        for m in _history(path, vision=False, images_for=None, current_user=None)
        if m.role != "tool" and not m.tool_calls
    ]
    turns = _turns(history)
    try:
        kept, _dropped = fit_history(
            estimate_tokens(system) + estimate_tokens(question),
            turns,
            context_tokens=context_tokens,
            reserve_tokens=reserve_tokens,
        )
    except ContextOverflow:
        kept = []  # the last turn alone is too long: the question goes without it
    return [ChatMessage("system", system), *kept, ChatMessage("user", question)]


def _turns(messages: list[ChatMessage]) -> list[list[ChatMessage]]:
    """Messages grouped into turns (each starts at a user message)."""
    turns: list[list[ChatMessage]] = []
    for m in messages:
        if m.role == "user" or not turns:
            turns.append([m])
        else:
            turns[-1].append(m)
    return turns


def _unknown_arguments(schema: dict[str, Any], arguments: dict[str, Any]) -> str | None:
    """Arguments a write tool does not take, or None. The MCP server drops
    them without a word, so a model that guessed a shape (2026-12-12:
    start_research with budget and strategy_draft_id) would put a confirm
    card in front of the person for a call that cannot do what it says."""
    props = schema.get("properties")
    if not isinstance(props, dict) or not props or schema.get("additionalProperties") is True:
        return None
    unknown = sorted(k for k in arguments if k not in props)
    if not unknown:
        return None
    return f"unknown arguments {', '.join(unknown)}; it takes {', '.join(sorted(props))}"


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


__all__ = [
    "PROMPT_VERSION",
    "ChatTurn",
    "SessionRevoked",
    "TurnDeadline",
    "TurnInput",
    "TurnState",
    "btw_messages",
]
