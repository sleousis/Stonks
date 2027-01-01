"""The tool calls of one step, each from the model's words to its answer."""

from __future__ import annotations

from typing import Any

from stonks.assistant import catalog
from stonks.assistant.model import ModelTurn, ToolCall
from stonks.assistant.tools import SERVER_ARGUMENTS, ToolInfo
from stonks.assistant.turn.arguments import call_key
from stonks.assistant.turn.cards import Cards
from stonks.assistant.turn.closing import Closing
from stonks.assistant.turn.context import TurnContext
from stonks.assistant.turn.fill import Fill
from stonks.assistant.turn.offers import Offers
from stonks.assistant.turn.own_tools import OwnTools
from stonks.assistant.turn.results import Results
from stonks.assistant.turn.rules import Rules
from stonks.assistant.turn.strategy_tests import StrategyTests
from stonks.assistant.turn.tool_run import ToolRunner
from stonks.assistant.turn.types import SessionCheck
from stonks.assistant.turn.words import BAD_JSON, SKIPPED
from stonks.assistant.turn.writer import AnswerWriter

LOOP_REPEATS = 3


class ToolSteps:
    """Takes a step's calls in order until one waits or ends the turn."""

    def __init__(
        self,
        ctx: TurnContext,
        *,
        writer: AnswerWriter,
        offers: Offers,
        rules: Rules,
        fill: Fill,
        own: OwnTools,
        cards: Cards,
        results: Results,
        runner: ToolRunner,
        closing: Closing,
        session_check: SessionCheck | None,
        tests: StrategyTests,
    ) -> None:
        self.ctx = ctx
        self._writer = writer
        self._offers = offers
        self._rules = rules
        self._fill = fill
        self._own = own
        self._cards = cards
        self._results = results
        self._runner = runner
        self._closing = closing
        self._session_check = session_check
        self._tests = tests

    async def step(self, turn: ModelTurn, infos: dict[str, ToolInfo]) -> None:
        s = self.ctx.state
        parent = self._writer.ensure_message()
        self.ctx.store.update_message(parent, tool_calls=turn.tool_calls)
        self._tests.announce(turn.tool_calls)
        self._writer.close_text(status="complete")
        for call in turn.tool_calls:
            s.open_calls[call.id] = call.name
            self.ctx.calls.parent[call.id] = parent
        shown = [c for c in turn.tool_calls if c.name not in catalog.HIDDEN_TOOLS]
        for i, call in enumerate(shown, start=1):
            self.ctx.calls.place[call.id] = (i, len(shown))
        waiting = False
        for call in turn.tool_calls:
            if waiting:
                self._results.refuse(call, SKIPPED)
                continue
            if self._session_check is not None:
                await self._session_check()
            waiting = await self._handle(call, infos, parent)
            if s.ending:
                break
        self._writer.new_step()
        if waiting and not s.ending:
            s.ending = self._cards.waiting_for()
        if s.ending == "loop_detected":
            await self._closing.last_answer("loop_detected")

    async def _handle(self, call: ToolCall, infos: dict[str, ToolInfo], parent: int) -> bool:
        """Run or refuse one call; True when it waits for the person."""
        s = self.ctx.state
        name = call.name
        arguments = {k: v for k, v in call.arguments.items() if k not in SERVER_ARGUMENTS}
        arguments = self._fill.pinned_portfolio(infos.get(name), arguments)
        if name == catalog.UPDATE_PLAN:
            self._own.plan(call, arguments, parent)
            return False
        if call.id not in self.ctx.calls.named:
            self._writer.tools_part()
        self.ctx.emit(
            "tool_call",
            {
                "toolCallId": call.id,
                "toolCallName": name,
                "parentMessageId": parent,
                "arguments": arguments,
                **({"startSent": True} if call.id in self.ctx.calls.named else {}),
            },
        )
        info = infos.get(name)
        if info is None and name not in catalog.META_TOOLS:
            info = self._offers.bring_back(name)
        writes = info is not None and not info.read_only
        badge = "changes" if writes else "reads"
        key = call_key(name, arguments)
        self.ctx.calls.seen[key] = self.ctx.calls.seen.get(key, 0) + 1
        if self.ctx.calls.seen[key] >= LOOP_REPEATS:
            self._results.refuse(call, "loop detected", reason="loop_detected", badge=badge)
            s.ending = "loop_detected"
            return False
        if name == "ask_user":
            return self._cards.question(call, arguments)
        if name in catalog.META_TOOLS:
            outcome = self._own.result(call)
            self._results.outcome(call, outcome, badge="reads", duration_ms=0)
            return False
        if info is None:
            msg, badge = self._offers.refusal(name, arguments, badge)
            self._results.refuse(call, msg, badge=badge)
            return False
        if "_raw" in arguments:
            self._results.refuse(call, BAD_JSON, badge=badge)
            return False
        return await self.checked(call, info, arguments)

    async def checked(self, call: ToolCall, info: ToolInfo, arguments: dict[str, Any]) -> bool:
        """Every check between an offered call and its run, then the run. A
        call that waited for a question comes back through here with the
        person's pick, so nothing is skipped the second time. True when the
        call waits for the person."""
        writes = not info.read_only
        badge = "changes" if writes else "reads"
        if not writes and self._cards.portfolio_unclear(info, arguments):
            return self._cards.ask_portfolio(call, info, arguments)
        arguments = self._fill.retry_key(call, info, arguments)
        arguments = self._fill.asked(info, arguments)
        refusal = self._rules.refusal(info, arguments)
        if refusal is not None:
            self._results.refuse(call, refusal, badge=badge)
            return False
        if self._cards.listing_question(call, arguments, badge=badge):
            return True
        self._fill.research_model(info, arguments)
        if writes and self._rules.needs_confirm(info, arguments):
            self._cards.confirm(call, info, arguments)
            return True
        if not writes:
            self._fill.past_day(info, arguments)
        await self._runner.run(call, info, arguments, writes=writes)
        return False
