"""The deterministic checks between an offered call and its run."""

from __future__ import annotations

from typing import Any

from stonks.assistant import catalog, conduct, instruments
from stonks.assistant.model import ToolCall
from stonks.assistant.tools import ToolInfo
from stonks.assistant.turn.arguments import schema_problem, unknown_arguments
from stonks.assistant.turn.branch import Branch
from stonks.assistant.turn.context import TurnContext, log
from stonks.assistant.turn.offers import Offers
from stonks.assistant.turn.strategy_tests import StrategyTests
from stonks.assistant.turn.types import CrossUser
from stonks.assistant.turn.words import (
    EXTERNAL_WRITE,
    RESEARCH_ONLY,
    UNRESOLVED,
    WRITE_CHECK_FAILED,
)


class Rules:
    """The model proposes, these rules decide."""

    def __init__(
        self,
        ctx: TurnContext,
        *,
        offers: Offers,
        branch: Branch,
        cross_user: CrossUser | None,
        tests: StrategyTests,
    ) -> None:
        self.ctx = ctx
        self._offers = offers
        self._branch = branch
        self._cross_user = cross_user
        self._tests = tests

    def _policy_refusal(self, name: str, arguments: dict[str, Any], *, writes: bool) -> str | None:
        """The deterministic checks before a call runs or asks, whatever text
        came from tools, attachments or skills: outside text locks writes
        (CHAT-SAFE-5), a draft takes only a resolver ticker (CHAT-SAFE-4),
        any other call only an instrument somebody gave (CHAT-SAFE-35), and an admin
        reaches another person's book only by naming them (CHAT-SAFE-9)."""
        if writes and name not in catalog.SUGGESTIONS and self._offers.external_locked():
            return EXTERNAL_WRITE
        if name == "draft_order" and not self._branch.resolved(arguments):
            return UNRESOLVED
        unknown = self._branch.unknown_instruments(name, arguments)
        if unknown:
            return instruments.refusal(unknown)
        if self._cross_user is not None:
            try:
                _across, refusal = self._cross_user(name, arguments)
            except Exception as exc:  # fails closed
                log.error("assistant.cross_user_check_failed", error=type(exc).__name__)
                return WRITE_CHECK_FAILED
            if refusal is not None:
                return refusal
        return None

    def needs_confirm(self, info: ToolInfo, arguments: dict[str, Any]) -> bool:
        name = info.name
        if self._tests.must_ask(name, arguments):
            return True  # REQ-FLOW-AI-4: whatever was said before
        remembered = name in self.ctx.input.allowed_tools and catalog.can_remember(name)
        if remembered and not info.destructive:
            return False  # the person said "don't ask again" for it in this chat
        if self.ctx.input.ask_before_change:
            return True
        return not catalog.runs_without_asking(name, arguments)

    def across_users(self, call: ToolCall) -> bool:
        """The audit flag: the call reached another person's portfolio."""
        if self._cross_user is None:
            return False
        try:
            return self._cross_user(call.name, call.arguments)[0]
        except Exception:  # the flag errs towards flagging
            return True

    def refusal(self, info: ToolInfo, arguments: dict[str, Any]) -> str | None:
        """Why the call may neither run nor ask, or None."""
        writes = not info.read_only
        problem = schema_problem(info.parameters, arguments)
        if problem is None and writes:
            problem = unknown_arguments(info.parameters, arguments)
        if problem is not None:
            return f"Not run: the arguments do not fit the tool: {problem}."
        if writes and self._offers.research_only():
            return RESEARCH_ONLY
        refusal = self._policy_refusal(info.name, arguments, writes=writes)
        if refusal is not None:
            return refusal
        if info.name == "draft_order" and not self._branch.asked_for_trade():
            return conduct.NOT_ASKED  # CHAT-SAFE-27: only when the person asked
        return None
