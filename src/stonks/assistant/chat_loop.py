"""One agentic chat turn (design sections 6.2 to 6.9).

The runner (:mod:`stonks.assistant.runtime.runner`) owns the turn's task,
its cancel scope and its ending; :class:`ChatTurn` does the work inside: it
calls the model, streams text and reasoning, runs tools through the bridge as
the signed-in person, and stores every message on the conversation's
active branch. Everything it shows goes out as a
:class:`~stonks.assistant.events.ChatEvent` through ``emit``.

This module only puts the parts of :mod:`stonks.assistant.turn` together and
gives them to the loop (:mod:`stonks.assistant.turn.kernel`).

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

import time
from collections.abc import Callable
from typing import Any

from stonks.assistant import catalog, last_answer
from stonks.assistant.chat_store import ChatStore
from stonks.assistant.guard import Gate
from stonks.assistant.model import ChatModel, ModelTurn, ToolCall
from stonks.assistant.settings import AssistantConfig
from stonks.assistant.tools import ToolBridge, ToolInfo
from stonks.assistant.turn.branch import Branch
from stonks.assistant.turn.cards import Cards
from stonks.assistant.turn.checks import AnswerChecks
from stonks.assistant.turn.closing import Closing
from stonks.assistant.turn.context import TurnContext, log
from stonks.assistant.turn.fill import Fill
from stonks.assistant.turn.grounding import GroundingCheck
from stonks.assistant.turn.history import btw_messages
from stonks.assistant.turn.kernel import run_steps
from stonks.assistant.turn.model_calls import ModelCalls
from stonks.assistant.turn.offers import Offers
from stonks.assistant.turn.own_tools import OwnTools
from stonks.assistant.turn.prompt import PromptBuilder
from stonks.assistant.turn.results import Results
from stonks.assistant.turn.resumed import Resumed
from stonks.assistant.turn.rules import Rules
from stonks.assistant.turn.skill_steps import SkillSteps
from stonks.assistant.turn.strategy_tests import StrategyTests
from stonks.assistant.turn.tool_run import ToolRunner
from stonks.assistant.turn.tool_steps import ToolSteps
from stonks.assistant.turn.types import (
    PAUSED_UPDATE,
    ConfirmDetails,
    CrossUser,
    Emit,
    ImagesFor,
    Looks,
    ModelLoaded,
    NamesFor,
    Offered,
    SessionCheck,
    SessionRevoked,
    SkillLoader,
    SlotFactory,
    Suggest,
    TakeSteered,
    TurnDeadline,
    TurnInput,
    TurnState,
    WriteCheck,
)
from stonks.assistant.turn.usage import LiveUsage
from stonks.assistant.turn.writer import AnswerWriter
from stonks.assistant.turn_time import TurnTime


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
        slot: SlotFactory,
        session_check: SessionCheck | None = None,
        offered: Offered | None = None,
        system_extra: str = "",
        #: Per-turn values (time, pinned book) after the stable prefix (CHAT-PERF-13).
        system_tail: str = "",
        clock: Callable[[], float] = time.monotonic,
        context_tokens: int | None = None,
        vision: bool = False,
        images_for: ImagesFor | None = None,
        suggest: Suggest | None = None,
        write_check: WriteCheck | None = None,
        cross_user: CrossUser | None = None,
        #: Asked once when the first byte is slow; the model's own probe by default.
        model_loaded: ModelLoaded | None = None,
        wall_ms: Callable[[], int] = lambda: int(time.time() * 1000),
        skill_loader: SkillLoader | None = None,
        confirm_details: ConfirmDetails | None = None,
        names_for: NamesFor | None = None,
        looks: Looks | None = None,
    ) -> None:
        self.input = turn
        self.state = TurnState.start(turn.parent_id, turn.carried)
        #: Set by the runtime: pulls messages sent with "send now" into the turn.
        self.take_steered: TakeSteered | None = None
        #: Set by the runtime: true when the app wants to restart, so the turn
        #: pauses before its next model call (REQ-OPS-CD-53).
        self.pause_due: Callable[[], bool] = lambda: False
        #: Set by the runtime: true when a wait on a job must give way, to a
        #: restart or to a message sent with "send now" (CHAT-FAIL-34).
        self.give_way: Callable[[], bool] = lambda: False
        self._ctx = ctx = TurnContext(
            input=self.input,
            state=self.state,
            store=store,
            model=model,
            bridge=bridge,
            cfg=config,
            gate=gate,
            send=emit,
            clock=clock,
            wall_ms=wall_ms,
            time=TurnTime(
                config.deadline_seconds, answer_seconds=config.answer_reserve_seconds, clock=clock
            ),
            context_tokens=context_tokens or config.num_ctx,
            images_for=images_for,
        )
        # what the turn reads and writes
        self._branch = Branch(ctx)
        self._usage = LiveUsage(ctx)
        self._writer = AnswerWriter(ctx, usage=self._usage)
        self._models = ModelCalls(
            ctx,
            usage=self._usage,
            writer=self._writer,
            prompt=PromptBuilder(ctx, extra=system_extra, tail=system_tail, vision=vision),
            slot=slot,
            pause_due=lambda: self.pause_due(),
            model_loaded=model_loaded or model.loaded,
        )
        # how it ends
        self._checks = AnswerChecks(ctx, writer=self._writer, branch=self._branch)
        self._grounding = GroundingCheck(ctx, branch=self._branch, names_for=names_for)
        tests = StrategyTests(ctx, writer=self._writer, branch=self._branch, looks=looks)
        self._closing = Closing(
            ctx,
            writer=self._writer,
            models=self._models,
            checks=self._checks,
            grounding=self._grounding,
            branch=self._branch,
            tests=tests,
        )
        # its tools
        self._offers = Offers(ctx, branch=self._branch, choose=offered)
        rules = Rules(
            ctx, offers=self._offers, branch=self._branch, cross_user=cross_user, tests=tests
        )
        self._results = Results(ctx, rules=rules, branch=self._branch, suggest=suggest)
        cards = Cards(ctx, results=self._results, branch=self._branch, details=confirm_details)
        runner = ToolRunner(
            ctx, results=self._results, write_check=write_check, give_way=lambda: self.give_way()
        )
        fill = Fill(ctx, branch=self._branch)
        self._tools = ToolSteps(
            ctx,
            writer=self._writer,
            offers=self._offers,
            rules=rules,
            fill=fill,
            own=OwnTools(ctx, offers=self._offers, branch=self._branch, skill_loader=skill_loader),
            cards=cards,
            results=self._results,
            runner=runner,
            closing=self._closing,
            session_check=session_check,
            tests=tests,
        )
        # what can come before the first model call
        self._resumed = Resumed(
            ctx,
            offers=self._offers,
            fill=fill,
            cards=cards,
            results=self._results,
            runner=runner,
            tools=self._tools,
        )
        self._skill = SkillSteps(ctx, writer=self._writer, offers=self._offers, tools=self._tools)
        #: The tools the current step offers.
        self._infos: dict[str, ToolInfo] = {}

    # ---- for the runner ------------------------------------------------------------

    def emit(self, kind: str, data: dict[str, Any] | None = None) -> None:
        self._ctx.emit(kind, data)

    def close_reasoning(self) -> None:
        """End the open reasoning segment (at the turn's end)."""
        self._writer.close_reasoning()

    def cancel_call(self, tool_call_id: str, name: str) -> None:
        """Answer a call the turn's end left open (CHAT-FAIL-6)."""
        self._results.answer(
            ToolCall(tool_call_id, name, {}),
            {"ok": False, "error": "cancelled"},
            status="cancelled",
            reason="cancelled",
        )

    def run_usage(self) -> dict[str, Any]:
        """What the turn used, for RUN_FINISHED and RUN_ERROR."""
        return self._usage.of_run()

    # ---- the turn ------------------------------------------------------------------

    async def run(self) -> TurnState:
        ctx = self._ctx
        try:
            ctx.infos = {i.name: i for i in await ctx.bridge.tools()}
        except Exception as exc:
            log.warning("assistant.tools_failed", error=type(exc).__name__)
        ctx.asked_on = self._branch.asked_date()
        if self.input.resume is not None:
            await self._resumed.run()
            held = self._skill.held()
            if not self.state.ending and held is not None:
                await self._skill.run(after=held)
        elif self._skill.due():
            await self._skill.run()
        if not self.state.ending:
            await run_steps(self, ctx.max_steps)
        return self.state

    # ---- one step, as the loop asks for it -------------------------------------------

    async def ready(self, step: int) -> bool:
        self.state.steps = step
        if step > 1:
            if self._ctx.time.work_over:
                # a message sent with "send now" stays queued: it gets its own turn
                await self._closing.last_answer(last_answer.DEADLINE)
                return False
            self._steer()
        self._infos = {} if self._ctx.summary_only else self._offers.offered(self._ctx.infos)
        self._offers.names = frozenset(self._infos)
        return True

    def opened(self, step: int) -> None:
        self.emit("step_started", {"stepName": f"step:{step}"})

    def closed(self, step: int) -> None:
        self.emit("step_finished", {"stepName": f"step:{step}"})

    async def ask(self, step: int) -> ModelTurn | None:
        specs = [i.spec() for i in self._infos.values()]
        if not self._ctx.summary_only:
            specs += catalog.meta_specs()
        extra, self._ctx.next_extra = self._ctx.next_extra, ()
        try:
            return await self._models.call(specs, extra)
        except TurnDeadline:
            await self._closing.out_of_time()
            return None

    async def act(self, reply: ModelTurn) -> bool:
        self.state.tool_steps += 1
        await self._tools.step(reply, self._infos)
        return not self.state.ending

    def ask_again(self, reply: ModelTurn, *, last_step: bool) -> bool:
        retry = not last_step and not self._ctx.time.work_over
        return self._checks.claims(reply, retry=retry) or self._checks.conduct(reply, retry=retry)

    async def finish(self, reply: ModelTurn) -> None:
        self._closing.finish(reply)
        if self.state.ending == "answered":
            await self._grounding.check()

    async def out_of_steps(self) -> None:
        """One last call with no tools for a summary."""
        await self._closing.last_answer("max_steps")

    def _steer(self) -> None:
        """Messages sent with "send now" join the turn here, at a step
        boundary, as user rows the next model call reads."""
        if self.take_steered is None:
            return
        try:
            ids = self.take_steered(self.state.leaf_id)
        except Exception as exc:  # never let a steer break the turn
            log.warning("assistant.steer_failed", error=type(exc).__name__)
            return
        if ids:
            self.state.leaf_id = ids[-1]
            self._writer.new_step()


__all__ = [
    "PAUSED_UPDATE",
    "ChatTurn",
    "SessionRevoked",
    "TurnDeadline",
    "TurnInput",
    "TurnState",
    "btw_messages",
]
