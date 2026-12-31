"""Arguments the server fills in itself."""

from __future__ import annotations

from typing import Any

from stonks.assistant import catalog
from stonks.assistant.model import ToolCall
from stonks.assistant.tools import ToolInfo, draft_retry_key
from stonks.assistant.turn.branch import Branch
from stonks.assistant.turn.context import TurnContext


class Fill:
    """Adds what the model left out: the portfolio, the model, the past day,
    a draft's retry key."""

    def __init__(self, ctx: TurnContext, *, branch: Branch) -> None:
        self.ctx = ctx
        self._branch = branch

    def pinned_portfolio(self, info: ToolInfo | None, arguments: dict[str, Any]) -> dict[str, Any]:
        """The pinned portfolio for a tool that takes ``portfolio_id`` and was
        given none (CHAT-CONV-16), or the one the person picked earlier in this
        turn (CHAT-TOOL-7). An id the model named is kept as it is."""
        pinned = self.ctx.input.portfolio_id or self.ctx.state.portfolio_id
        if not pinned or info is None or arguments.get("portfolio_id"):
            return arguments
        properties = (info.parameters or {}).get("properties") or {}
        if "portfolio_id" not in properties:
            return arguments
        return {**arguments, "portfolio_id": pinned}

    def retry_key(
        self, call: ToolCall, info: ToolInfo, arguments: dict[str, Any]
    ) -> dict[str, Any]:
        """The server's retry key for a tool that takes one. The same call has
        the same key when it goes on after a card or a question."""
        if "retry_key" not in ((info.parameters or {}).get("properties") or {}):
            return arguments
        asked_by = self._branch.message_of(call.id)
        key = draft_retry_key(self.ctx.input.conversation_id, asked_by, call.id)
        return {**arguments, "retry_key": key}

    def asked(self, info: ToolInfo, arguments: dict[str, Any]) -> dict[str, Any]:
        """The person's own newest words for a tool that checks them, so what
        they asked for is never the model's version of it (REQ-FLOW-AI-2)."""
        if "asked" not in ((info.parameters or {}).get("properties") or {}):
            return arguments
        words = "\n".join(self._branch.own_words())
        return {**arguments, "asked": words[-8_000:]} if words else arguments

    def research_model(self, info: ToolInfo, arguments: dict[str, Any]) -> None:
        """A research session the chat starts runs on the chat's model, so
        the research loop's training-cutoff rule is that model's
        (CHAT-GRND-19). A model outside the catalog keeps the default."""
        props = info.parameters.get("properties") or {}
        if info.name != "start_research" or not isinstance(props, dict) or "model" not in props:
            return
        if arguments.get("model"):
            return
        spec = self.ctx.cfg.find(getattr(self.ctx.model, "name", "") or self.ctx.cfg.model)
        if spec is not None:
            arguments["model"] = spec.id

    def past_day(self, info: ToolInfo, arguments: dict[str, Any]) -> None:
        """A question about a past day passes that day as ``as_of`` to every
        read tool that takes one, and records which tools could not
        (CHAT-GRND-9)."""
        props = info.parameters.get("properties") or {}
        takes = isinstance(props, dict) and "as_of" in props
        if self.ctx.asked_on is not None and takes and not arguments.get("as_of"):
            arguments["as_of"] = self.ctx.asked_on.isoformat()
        used = arguments.get("as_of") if takes else None
        self.ctx.state.pit.append(
            {
                "tool": info.name,
                "label": catalog.label(info.name),
                "asOf": str(used) if used else None,
            }
        )
