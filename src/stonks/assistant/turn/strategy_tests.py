"""What the chat says around a test of a strategy (REQ-FLOW-AI-4, -5, -6).

The count and the results come from the app through :data:`Looks`, never from
the model: the count before a test runs, a card once the assistant tested one
strategy often enough in a day, and under an answer with figures the count,
the sentence about luck and every test the assistant ran.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from stonks.assistant import last_answer
from stonks.assistant.figures.facts import ToolData
from stonks.assistant.model import ToolCall
from stonks.assistant.turn.branch import Branch
from stonks.assistant.turn.context import TurnContext, log
from stonks.assistant.turn.types import BeforeTest, Looks
from stonks.assistant.turn.writer import AnswerWriter

#: A figure of a test: a percentage, or a number near a word for a result.
_FIGURE = re.compile(r"\d\s?%|\d[.,]\d")
_ABOUT_RESULTS = re.compile(
    r"\b(?:returns?|sharpe|drawdowns?|drops?|profits?|gains?|loss(?:es)?|backtests?|tests?)\b"
    r"|(?:απόδοσ|αποδόσ|κέρδ|κερδ|ζημι|πτώσ|δοκιμ|τεστ)",
    re.IGNORECASE,
)


def _ended(tool: ToolData) -> bool:
    """Whether the call read a test that is over, not one that just started."""
    result = tool.result
    if isinstance(result, Mapping):
        result = result.get("result", result)  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
    if not isinstance(result, Mapping):
        return False
    status = result.get("status")  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
    reads = tool.tool.startswith("run_") or "job_id" in tool.arguments
    return reads and status in ("succeeded", "failed")


class StrategyTests:
    """Without :data:`Looks` it says and stops nothing."""

    def __init__(
        self, ctx: TurnContext, *, writer: AnswerWriter, branch: Branch, looks: Looks | None
    ) -> None:
        self.ctx = ctx
        self._writer = writer
        self._branch = branch
        self._looks = looks

    def _before(self, name: str, arguments: dict[str, Any]) -> BeforeTest | None:
        if self._looks is None:
            return None
        try:
            return self._looks.before(name, arguments)
        except Exception as exc:  # fails closed: the person decides
            log.error("assistant.looks_failed", tool=name, error=type(exc).__name__)
            return BeforeTest(
                en="The checks of this strategy could not be counted.",
                el="Οι έλεγχοι αυτής της στρατηγικής δεν μετρήθηκαν.",
                must_ask=True,
            )

    def announce(self, calls: tuple[ToolCall, ...] | list[ToolCall]) -> None:
        """Say how often a strategy was checked before the calls test it."""
        said: dict[str, None] = {}
        for call in calls:
            before = self._before(call.name, call.arguments)
            if before is not None:
                said[self._own_language(before.en, before.el)] = None
        for text in said:
            gap = "\n\n" if self.ctx.state.text.strip() else ""
            self._writer.text(f"{gap}{text}")

    def must_ask(self, name: str, arguments: dict[str, Any]) -> bool:
        before = self._before(name, arguments)
        return before is not None and before.must_ask

    def note(self) -> None:
        """End an answer that gives figures of a strategy, or follows a test
        of one, with what they are worth. An answer without a figure gets it
        too when a test ended, so a bad one is never left out (REQ-FLOW-AI-5).
        The text goes on the answer itself, so it stays with it."""
        text = self.ctx.state.text
        if self._looks is None:
            return
        try:
            tools = self._branch.turn_data()[0]
            figures = _FIGURE.search(text) is not None
            if not figures:
                tools = [t for t in tools if _ended(t)]
            said = self._looks.after(tools) if tools else None
            if said is None and figures and _ABOUT_RESULTS.search(text):
                said = self._looks.after(self._branch.all_data())
        except Exception as exc:
            log.error("assistant.looks_failed", tool="answer", error=type(exc).__name__)
            return
        if said is not None:
            note = f"\n\n> {self._own_language(said.en, said.el)}"
            self.ctx.state.server_note = note
            self._writer.text(note)

    def _own_language(self, en: str, el: str) -> str:
        greek = any(last_answer.is_greek(t) for t in self._branch.own_words())
        return el if greek else en
