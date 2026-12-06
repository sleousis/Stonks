"""A keyword-driven :class:`ChatModel` for the e2e stack, so the assistant
journeys run without a model server.

It answers the last message:

- a question with "stop trading" turns on the risk tools and asks for the
  kill switch (a write, so the chat asks the person first);
- a question with "portfolio" reads the portfolio;
- a tool result gets a one-line answer (declined, refused or read);
- anything else gets a greeting.

Text streams word by word, like a real endpoint.
"""

from __future__ import annotations

import itertools
from collections.abc import AsyncIterator, Sequence

from stonks.assistant.model import ChatMessage, ChatModel, ModelChunk, ModelTurn, ToolCall, ToolSpec

#: Scripted behaviours for the agentic chat e2e tests (design section 13.2):
#: a user message containing ``[[scenario:NAME]]`` makes the fake model follow
#: that script. Console e2e tests use these names; keep them stable.
SCENARIOS: dict[str, str] = {
    "plain": "about 5 KB of markdown in 50 chunks over 2 s",
    "kitchen_sink": "headings, lists, a table, links, inline and fenced code, an unclosed fence",
    "xss": "the XSS corpus as answer text",
    "thinking": "3 s of reasoning deltas, then text",
    "empty_reasoning": "reasoning only, then length",
    "length": "text then done_reason length",
    "tool_read": "one read tool (get_portfolio), then grounded figures",
    "tool_fail": "a tool that fails, then an answer citing it",
    "tool_slow": "a read tool that takes 40 s (timeout at 30)",
    "confirm_alert": "create_price_alert needing Confirm",
    "suggest_order": "resolver with one listing, then draft_order on a PAPER portfolio",
    "listings": "resolver with three listings (question card)",
    "question_portfolio": "ask_user for a portfolio",
    "widget_chart": "a price history result that shapes into a chart widget",
    "widget_positions": "a positions result that shapes into a positions widget",
    "run_card": "a lab run result that shapes into a run card",
    "lab_run": "run_lab heavy job with progress",
    "max_steps": "hit max steps",
    "loop": "the same tool with the same arguments three times",
    "repeat": "the repetition guard",
    "slow_first_token": "first byte after 12 s",
    "stall": "stops sending for 35 s mid-answer",
    "unverified": "figures that match nothing",
    "claim": "says 'I created an alert' with no tool call",
    "long_answer_500": "builds a conversation of 500 messages",
}

GREETING = "Hello. Ask me about your portfolio."
READ_ANSWER = "I read your portfolio: it holds only cash for now."
DECLINED_ANSWER = "Understood. I left trading as it is."
REFUSED_ANSWER = "I could not do that here, so nothing changed."


class KeywordChatModel(ChatModel):
    name = "e2e-keyword"

    def __init__(self) -> None:
        self._ids = itertools.count(1)

    def _call(self, name: str, arguments: dict[str, object]) -> ToolCall:
        return ToolCall(id=f"call_{name}_{next(self._ids)}", name=name, arguments=dict(arguments))

    def _reply(self, messages: Sequence[ChatMessage]) -> ModelTurn:
        last = messages[-1] if messages else None
        if last is None:
            return ModelTurn(text=GREETING)
        if last.role == "tool":
            content = last.content.lower()
            if "declined" in content:
                return ModelTurn(text=DECLINED_ANSWER)
            if '"ok": false' in content or '"ok":false' in content:
                return ModelTurn(text=REFUSED_ANSWER)
            return ModelTurn(text=READ_ANSWER)
        text = last.content.lower()
        if "stop trading" in text:
            return ModelTurn(
                text="I will ask you before I stop anything.",
                tool_calls=(
                    self._call("enable_tool_category", {"category": "risk"}),
                    self._call(
                        "engage_kill_switch", {"scope": "user", "reason": "Asked in the chat"}
                    ),
                ),
            )
        if "portfolio" in text:
            return ModelTurn(text="Let me look.", tool_calls=(self._call("get_portfolio", {}),))
        return ModelTurn(text=GREETING)

    async def stream(
        self,
        messages: Sequence[ChatMessage],
        tools: Sequence[ToolSpec],
        *,
        max_tokens: int,
        temperature: float,
        think: bool = False,
    ) -> AsyncIterator[ModelChunk]:
        turn = self._reply(messages)
        for i, word in enumerate(turn.text.split(" ")):
            yield word if i == 0 else f" {word}"
        yield ModelTurn(text=turn.text, tool_calls=turn.tool_calls, finish_reason="stop")
