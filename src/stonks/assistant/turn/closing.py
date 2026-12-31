"""How a turn ends: its answer, or the last one when time or steps are over
(CHAT-FAIL-1)."""

from __future__ import annotations

from stonks.assistant import catalog, last_answer
from stonks.assistant.model import ChatMessage, ModelError, ModelTurn
from stonks.assistant.turn.branch import Branch
from stonks.assistant.turn.checks import AnswerChecks
from stonks.assistant.turn.context import TurnContext, log
from stonks.assistant.turn.grounding import GroundingCheck
from stonks.assistant.turn.model_calls import ModelCalls
from stonks.assistant.turn.strategy_tests import StrategyTests
from stonks.assistant.turn.types import TurnDeadline
from stonks.assistant.turn.writer import AnswerWriter


class Closing:
    """Ends the answer. A turn never ends without one."""

    def __init__(
        self,
        ctx: TurnContext,
        *,
        writer: AnswerWriter,
        models: ModelCalls,
        checks: AnswerChecks,
        grounding: GroundingCheck,
        branch: Branch,
        tests: StrategyTests,
    ) -> None:
        self.ctx = ctx
        self._writer = writer
        self._models = models
        self._checks = checks
        self._grounding = grounding
        self._branch = branch
        self._tests = tests

    def finish(self, turn: ModelTurn) -> None:
        s = self.ctx.state
        if turn.finish_reason == "length" and s.text.strip():
            self._tests.note()
            self._writer.close_text(status="cut_off")
            s.ending = "length"
            return
        if not s.text.strip():
            self._writer.ensure_message()
            self._writer.close_text(status="complete")
            s.ending = (
                "empty_reasoning"
                if s.reasoning.strip() or turn.finish_reason == "length"
                else "answered"
            )
            return
        self._tests.note()
        self._writer.close_text(status="complete")
        s.ending = "answered"

    async def out_of_time(self) -> None:
        """A model call hit its time limit. An answer cut at the deadline is
        kept as it is; otherwise the model gets the time kept for a last one."""
        s = self.ctx.state
        self._writer.close_reasoning()
        self._drop_cut_calls()
        if self.ctx.time.over and s.text.strip():
            self._tests.note()
            self._writer.close_text(status="cut_off")
            await self._grounding.check()
            s.ending = last_answer.DEADLINE
            return
        self._writer.close_text(status="complete")
        await self.last_answer(last_answer.DEADLINE)

    def _drop_cut_calls(self) -> None:
        """Calls the stream named but never finished: their rows end."""
        for call_id, name in self.ctx.calls.named.items():
            if call_id not in self.ctx.calls.status and call_id not in self.ctx.state.open_calls:
                self.ctx.calls.status[call_id] = "not_run"
                self.ctx.emit(
                    "tool_meta",
                    {
                        "toolCallId": call_id,
                        "tool": name,
                        "label": catalog.label(name),
                        "status": "not_run",
                        "reason": last_answer.OUT_OF_TIME_REASON,
                    },
                )

    async def last_answer(self, ending: str) -> None:
        """One call without tools for what was found and what is missing. A
        model that gives nothing leaves it to the code, so the turn never
        ends without an answer."""
        s = self.ctx.state
        self._writer.new_step()
        open_items = last_answer.missing(s.trace, s.tool_payloads, s.not_started)
        note = ChatMessage("user", last_answer.request(ending, open_items))
        turn: ModelTurn | None = None
        cut = False
        try:
            turn = await self._models.call([], (note,), last=True)
        except (ModelError, TimeoutError, TurnDeadline) as exc:
            cut = True
            log.warning(
                "assistant.last_answer_failed",
                turn_id=self.ctx.input.turn_id,
                ending=ending,
                error=type(exc).__name__,
            )
            self._writer.close_reasoning()
        if s.text.strip():
            if turn is not None:
                self._checks.claims(turn, retry=False)
                self._checks.conduct(turn, retry=False)
                cut = turn.finish_reason == "length"
            self._tests.note()
            self._writer.close_text(status="cut_off" if cut else "complete")
        else:
            greek = any(last_answer.is_greek(t) for t in self._branch.own_words())
            read = last_answer.done(s.tool_payloads)
            self._writer.text(last_answer.by_code(ending, read, open_items, greek=greek))
            self._writer.close_text(status="complete")
        await self._grounding.check()
        s.ending = ending
