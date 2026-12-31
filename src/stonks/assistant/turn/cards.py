"""Cards that wait for the person: a confirm, a question, a choice."""

from __future__ import annotations

from typing import Any

from stonks.assistant import catalog, listings
from stonks.assistant.chat_store import epoch_ms
from stonks.assistant.model import ToolCall
from stonks.assistant.tools import ToolInfo
from stonks.assistant.turn.branch import Branch
from stonks.assistant.turn.context import TurnContext, log
from stonks.assistant.turn.results import Results
from stonks.assistant.turn.types import ConfirmDetails
from stonks.assistant.turn.words import NAME_EACH_PORTFOLIO, NOBODY_ANSWERS, WHICH_PORTFOLIO

#: The argument a read names its portfolio by, and the question asked when
#: it names none and the person has several (CHAT-TOOL-7).
PICK_PORTFOLIO = "portfolio_id"
PORTFOLIO_CHIPS = 8


def _interrupt_view(
    interrupt_id: str, reason: str, tool_call_id: str, expires_at: str, payload: dict[str, Any]
) -> dict[str, Any]:
    return {
        "id": interrupt_id,
        "reason": reason,
        "toolCallId": tool_call_id,
        "expiresAt": epoch_ms(expires_at),
        "payload": payload,
    }


class Cards:
    """Shows a card. The run ends, and an answer starts a new one (D5)."""

    def __init__(
        self, ctx: TurnContext, *, results: Results, branch: Branch, details: ConfirmDetails | None
    ) -> None:
        self.ctx = ctx
        self._results = results
        self._branch = branch
        self._details = details

    def confirm(self, call: ToolCall, info: ToolInfo, arguments: dict[str, Any]) -> None:
        payload = catalog.confirm_payload(info.name, arguments, self._preview(info.name, arguments))
        row = self.ctx.store.add_interrupt(
            self.ctx.input.turn_id,
            self.ctx.input.conversation_id,
            "confirm",
            call.id,
            {**payload, "arguments": arguments},
            wait_seconds=self.ctx.cfg.structured_wait_seconds,
        )
        self.ctx.emit(
            "tool_meta",
            {
                "toolCallId": call.id,
                "tool": info.name,
                "label": catalog.label(info.name),
                "badge": "changes",
                "status": "waiting",
            },
        )
        self.ctx.state.interrupts.append(
            _interrupt_view(row.id, "confirm", call.id, row.expires_at, payload)
        )

    def _preview(self, name: str, arguments: dict[str, Any]) -> dict[str, Any] | None:
        """The server's preview for a confirm card (resolved instrument and
        channels, trial budget and duration). A failing preview never blocks
        the card: it falls back to the arguments."""
        if self._details is None:
            return None
        try:
            return self._details(name, dict(arguments))
        except Exception as exc:
            log.warning("assistant.confirm_preview_failed", tool=name, error=str(exc))
            return None

    def question(self, call: ToolCall, arguments: dict[str, Any]) -> bool:
        problem = catalog.question_problem(arguments)
        if problem is not None:
            self._results.refuse(call, problem)
            return False
        if self.ctx.input.unattended:
            self._results.refuse(call, NOBODY_ANSWERS)
            return False
        return self._ask(call, catalog.question_payload(arguments), badge="reads")

    def _ask(self, call: ToolCall, payload: dict[str, Any], *, badge: str) -> bool:
        """Show a question card for ``call``, which now waits for the person."""
        row = self.ctx.store.add_interrupt(
            self.ctx.input.turn_id,
            self.ctx.input.conversation_id,
            "question",
            call.id,
            payload,
            wait_seconds=self.ctx.cfg.structured_wait_seconds,
        )
        self.ctx.emit(
            "tool_meta",
            {
                "toolCallId": call.id,
                "tool": call.name,
                "label": catalog.label(call.name),
                "badge": badge,
                "status": "waiting",
            },
        )
        self.ctx.state.interrupts.append(
            _interrupt_view(row.id, "question", call.id, row.expires_at, payload)
        )
        return True

    def portfolio_unclear(self, info: ToolInfo, arguments: dict[str, Any]) -> bool:
        """A read that takes a portfolio, names none, in a chat with no pin,
        for a person with more than one: the tool would pick one itself. A
        tool that reads every portfolio when none is named never asks."""
        if self.ctx.input.portfolio_id or arguments.get(PICK_PORTFOLIO):
            return False
        if len(self.ctx.input.portfolio_choices) < 2:
            return False
        properties = (info.parameters or {}).get("properties") or {}
        return catalog.defaults_to_own_book(properties.get(PICK_PORTFOLIO))

    def ask_portfolio(self, call: ToolCall, info: ToolInfo, arguments: dict[str, Any]) -> bool:
        """Ask which portfolio with chips instead of guessing (CHAT-TOOL-7).
        The answer runs this same call with the chosen portfolio."""
        if self.ctx.input.unattended:
            choices = ", ".join(f"{pid} ({name})" for pid, name in self.ctx.input.portfolio_choices)
            self._results.refuse(call, NAME_EACH_PORTFOLIO.format(choices=choices))
            return False
        payload: dict[str, Any] = {
            "prompt": WHICH_PORTFOLIO,
            "kind": "choices",
            "choices": [
                {"id": pid, "label": name[:120]}
                for pid, name in self.ctx.input.portfolio_choices[:PORTFOLIO_CHIPS]
            ],
            "tool": info.name,
            "arguments": arguments,
            "pick": PICK_PORTFOLIO,
        }
        return self._ask(call, payload, badge="reads")

    def listing_question(self, call: ToolCall, arguments: dict[str, Any], *, badge: str) -> bool:
        """Ask which listing when the call names one of a company's several
        listings the person has not chosen between: never pick by vendor
        order (CHAT-TOOL-21). True when the call now waits. With nobody
        there the listing the model named is read."""
        if self.ctx.input.unattended or not listings.named(arguments):
            return False
        shown, chosen = self._branch.listings()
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

    def waiting_for(self) -> str:
        asks = any(i["reason"] == "question" for i in self.ctx.state.interrupts)
        return "awaiting_input" if asks else "awaiting_confirm"
