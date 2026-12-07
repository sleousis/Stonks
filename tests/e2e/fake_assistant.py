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

import asyncio
import itertools
import re
from collections.abc import AsyncIterator, Sequence

from stonks.assistant.model import (
    ChatMessage,
    ChatModel,
    ModelChunk,
    ModelError,
    ModelTurn,
    ReasoningDelta,
    ToolCall,
    ToolSpec,
)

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
    "long": "about 12 s of markdown, for queue, stop and scroll journeys",
    "scroll": "about 40 s of markdown, so a slow runner is still mid-turn when it scrolls up",
    "down": "the model server refuses the call (a plain error, the page stays usable)",
}

#: The scenarios :class:`KeywordChatModel` plays today; the others fall back
#: to the keyword answers.
PLAYED = frozenset(
    {"plain", "long", "scroll", "thinking", "tool_read", "suggest_order", "down", "kitchen_sink"}
)
_SCENARIO = re.compile(r"\[\[scenario:([a-z_0-9]+)\]\]")
#: Seconds between streamed pieces.
CHUNK_PAUSE = 0.04
TITLE = "E2E chat"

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

    @staticmethod
    def _scenario(messages: Sequence[ChatMessage]) -> tuple[str | None, int]:
        """The scenario named by the last user message, and how many tool
        results came after it (the step of a scripted multi-step turn)."""
        steps = 0
        for m in reversed(messages):
            if m.role == "tool":
                steps += 1
            if m.role == "user":
                found = _SCENARIO.search(m.content)
                name = found.group(1) if found else None
                return (name if name in PLAYED else None), steps
        return None, steps

    def _script(self, name: str, step: int) -> ModelTurn:
        if name == "tool_read":
            if step == 0:
                return ModelTurn(text="Let me look.", tool_calls=(self._call("get_portfolio", {}),))
            return ModelTurn(text=READ_ANSWER + "\n\n" + long_text(40))
        if name == "suggest_order":
            if step == 0:
                return ModelTurn(
                    text="Let me find the listing.",
                    tool_calls=(self._call("search_instruments", {"q": "AAA.US"}),),
                )
            if step == 1:
                return ModelTurn(
                    text="Here is a draft for you to review.",
                    tool_calls=(
                        self._call(
                            "draft_order",
                            {
                                "ticker": "AAA.US",
                                "side": "buy",
                                "quantity": 1,
                                "reason": "Asked in the chat",
                                "retry_key": f"e2e-{next(self._ids)}",
                            },
                        ),
                    ),
                )
            return ModelTurn(text="The draft waits for you in Approvals.")
        if name == "kitchen_sink":
            return ModelTurn(text=KITCHEN_SINK)
        seconds = {"plain": 4.0, "long": 18.0, "scroll": 40.0, "thinking": 3.0}.get(name, 4.0)
        return ModelTurn(text=long_text(int(seconds / CHUNK_PAUSE)))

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
        if max_tokens <= 32 and not tools:  # the automatic title call
            yield TITLE
            yield ModelTurn(text=TITLE, finish_reason="stop")
            return
        name, step = self._scenario(messages)
        if name == "down":
            raise ModelError("connection refused")
        if name is None:
            turn = self._reply(messages)
            for i, word in enumerate(turn.text.split(" ")):
                yield word if i == 0 else f" {word}"
            yield ModelTurn(text=turn.text, tool_calls=turn.tool_calls, finish_reason="stop")
            return
        turn = self._script(name, step)
        if name == "thinking":
            for i in range(20):
                await asyncio.sleep(CHUNK_PAUSE)
                yield ReasoningDelta(f"Weighing point {i + 1}. ")
        pieces = _pieces(turn.text)
        for piece in pieces:
            await asyncio.sleep(CHUNK_PAUSE if len(pieces) > 12 else 0.1)
            yield piece
        yield ModelTurn(text=turn.text, tool_calls=turn.tool_calls, finish_reason="stop")


def _pieces(text: str) -> list[str]:
    words = text.split(" ")
    return [w if i == 0 else f" {w}" for i, w in enumerate(words)]


def long_text(words: int) -> str:
    """Markdown of about ``words`` words, each paragraph different (the
    repetition guard stops a stream that repeats itself)."""
    out: list[str] = []
    count = 0
    n = 0
    while count < words:
        n += 1
        para = (
            f"Paragraph {n} looks at Alpha Arcs from angle {n * 7}: the close moved "
            f"{n % 9}.{n % 10} percent over {n + 2} sessions, and volume ran near "
            f"{n * 13} thousand shares."
        )
        out.append(para)
        count += len(para.split(" "))
    return "\n\n".join(out)


KITCHEN_SINK = (
    "## Summary\n\nA list:\n\n- one\n- two with `inline code`\n\n"
    "| Ticker | Close | Change | Volume | Notes about the move |\n"
    "|---|---|---|---|---|\n"
    "| AAA.US | 101.20 | 1.2% | 120000 | a very long note that should scroll inside the table "
    "rather than widen the page on a phone |\n\n"
    "```python\nprint('a long line of code that must scroll inside its own block and never "
    "widen the page')\n```\n\n"
    "See [the docs](https://example.com/a/very/long/path/that/should/wrap/nicely)."
)
