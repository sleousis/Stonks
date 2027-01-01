"""Which tools a step may see, and why one is not offered."""

from __future__ import annotations

import json
from typing import Any

from stonks.assistant import catalog
from stonks.assistant.tools import ToolInfo
from stonks.assistant.turn.branch import Branch
from stonks.assistant.turn.context import TurnContext, log
from stonks.assistant.turn.types import Offered
from stonks.assistant.turn.words import EXTERNAL_WRITE, NOT_RUN, RESEARCH_ONLY


class Offers:
    """The tools the chat offers now."""

    def __init__(self, ctx: TurnContext, *, branch: Branch, choose: Offered | None) -> None:
        self.ctx = ctx
        self._branch = branch
        self._choose = choose
        #: The tool names the current step offers (find_tools reports them).
        self.names: frozenset[str] = frozenset()

    def offered(self, infos: dict[str, ToolInfo]) -> dict[str, ToolInfo]:
        if self._choose is not None:
            out = self._choose(infos, self.ctx.state)
        else:
            names = catalog.offered(
                self.ctx.store.get(
                    self.ctx.input.owner_id, self.ctx.input.conversation_id
                ).tool_categories,
                order_tools=self.ctx.gate.order_tools,
            )
            research_only = self.research_only()
            out = {
                n: i for n, i in infos.items() if n in names and (i.read_only or not research_only)
            }
        if self.external_locked():  # CHAT-SAFE-5: after outside text, reads only
            out = {n: i for n, i in out.items() if i.read_only or n in catalog.SUGGESTIONS}
        return out

    def research_only(self) -> bool:
        return bool(self.ctx.gate.research_only or self.ctx.input.research_only)

    def external_locked(self) -> bool:
        """Text from an outside source arrived in this turn and the person's
        own message asked for no change: writes stay off (CHAT-SAFE-5)."""
        return self.ctx.state.external_seen and not self.ctx.input.write_intent

    def bring_back(self, name: str) -> ToolInfo | None:
        """A tool whose category is on but was set aside to keep the request
        short (CHAT-MCP-2): its category becomes the newest again and the
        call runs, so a category the person turned on keeps working."""
        conv = self.ctx.store.get(self.ctx.input.owner_id, self.ctx.input.conversation_id)
        category = catalog.category_of(name)
        if category is None or category not in conv.tool_categories:
            return None
        on = catalog.effective_categories(
            conv.tool_categories, order_tools=self.ctx.gate.order_tools
        )
        if category in on:
            return None
        current = [c for c in conv.tool_categories if c != category] + [category]
        self.ctx.store.update(
            self.ctx.input.conversation_id, tool_categories_json=json.dumps(current)
        )
        offered = self.offered(self.ctx.infos)
        self.names = frozenset(offered)
        return offered.get(name)

    def _why_not(self, name: str, arguments: dict[str, Any] | None = None) -> str:
        """The refusal for a tool this step does not offer, with the reason
        and what turns it on (find_tools and the refusal agree)."""
        conv = self.ctx.store.get(self.ctx.input.owner_id, self.ctx.input.conversation_id)
        on = catalog.effective_categories(
            conv.tool_categories, order_tools=self.ctx.gate.order_tools
        )
        hidden = self.ctx.infos.get(name)
        category = catalog.category_of(name)
        if hidden is None and category is not None and category in on:
            # the category is on, yet the bridge never listed the tool: say so in
            # the log, with what the turn saw (2026-12-12, cnv_a556)
            log.warning(
                "assistant.tool_missing",
                tool=name,
                category=category,
                bridge_tools=len(self.ctx.infos),
                offered=len(self.names),
                turn_id=self.ctx.input.turn_id,
            )
        why = catalog.why_not_offered(
            name,
            on,
            order_tools=self.ctx.gate.order_tools,
            research_only=self.research_only(),
            known=hidden is not None,
            read_only=hidden is None or hidden.read_only,
            arguments=self._with_run_id(arguments or {}),
            skill_tools=self.ctx.input.skill_tools,
        )
        return NOT_RUN + why

    def _with_run_id(self, arguments: dict[str, Any]) -> dict[str, Any]:
        if arguments.get("run_id"):
            return arguments
        run_id = self._branch.recent_run_id()
        return {**arguments, "run_id": run_id} if run_id else arguments

    def refusal(self, name: str, arguments: dict[str, Any], badge: str) -> tuple[str, str]:
        """``(sentence, badge)`` for a call this step does not offer."""
        msg = self._why_not(name, arguments)
        hidden = self.ctx.infos.get(name)
        if hidden is not None and not hidden.read_only and self.research_only():
            # research hides writes; name the real reason (CHAT-SAFE-33)
            msg, badge = RESEARCH_ONLY, "changes"
        elif hidden is not None and not hidden.read_only and self.external_locked():
            msg, badge = EXTERNAL_WRITE, "changes"  # the real reason (CHAT-SAFE-5)
        return msg, badge
