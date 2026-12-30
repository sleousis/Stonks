"""A run that starts with the person's answer to a card."""

from __future__ import annotations

from typing import Any

from stonks.assistant import listings
from stonks.assistant.model import ToolCall
from stonks.assistant.tools import ToolInfo
from stonks.assistant.turn.cards import Cards
from stonks.assistant.turn.context import TurnContext
from stonks.assistant.turn.fill import Fill
from stonks.assistant.turn.offers import Offers
from stonks.assistant.turn.results import Results
from stonks.assistant.turn.tool_run import ToolRunner
from stonks.assistant.turn.tool_steps import ToolSteps
from stonks.assistant.turn.words import (
    NO_LISTING,
    NO_PORTFOLIO_CHOSEN,
    NOT_CHECKED_HINT,
    NOT_OFFERED,
    RESEARCH_ONLY,
)


def _chosen_label(answer: Any, choices: Any) -> str | None:
    """The label of the chip the person picked, so later steps know their
    choice in their words (CHAT-TOOL-21)."""
    if not isinstance(answer, dict) or not isinstance(choices, list):
        return None
    picked = answer.get("choice")  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
    for c in choices:  # pyright: ignore[reportUnknownVariableType]
        if isinstance(c, dict) and c.get("id") == picked:  # pyright: ignore[reportUnknownMemberType]
            return str(c.get("label") or c.get("id"))  # pyright: ignore[reportUnknownMemberType, reportUnknownArgumentType]
    return None


class Resumed:
    """Goes on from a confirm card or a question."""

    def __init__(
        self,
        ctx: TurnContext,
        *,
        offers: Offers,
        fill: Fill,
        cards: Cards,
        results: Results,
        runner: ToolRunner,
        tools: ToolSteps,
    ) -> None:
        self.ctx = ctx
        self._offers = offers
        self._fill = fill
        self._cards = cards
        self._results = results
        self._runner = runner
        self._tools = tools

    async def run(self) -> None:
        all_infos = self.ctx.infos
        r = self.ctx.input.resume or {}
        call = ToolCall(r["toolCallId"], r["tool"], dict(r.get("arguments") or {}))
        decision = r["decision"]
        if r["kind"] == "question" and r.get("pick") and call.name != "ask_user":
            await self._portfolio(call, r, all_infos)
            return
        if r["kind"] == "question":
            listing = r.get("listing")
            if isinstance(listing, dict):
                await self._listing(call, listing, r, all_infos)  # pyright: ignore[reportUnknownArgumentType]
                return
            if decision in ("accept", "confirm") and r.get("answer") is not None:
                result: dict[str, Any] = {"answer": r["answer"]}
                chosen = _chosen_label(r.get("answer"), r.get("choices"))
                if chosen:
                    result["chosen"] = chosen
                self._results.answer(call, {"ok": True, "result": result}, status="done")
            else:
                self._results.answer(
                    call,
                    {"ok": False, "error": "The person did not answer."},
                    status="not_run",
                    reason="declined",
                )
            return
        if decision in ("cancel", "decline"):
            reason = r.get("reason") or "declined"
            msg = (
                "Not run: the person moved on."
                if reason == "moved_on"
                else "The person declined this action. It was not run."
            )
            self._results.answer(
                call,
                {"ok": False, "error": msg, "hint": NOT_CHECKED_HINT},
                status="not_run",
                reason=reason,
                badge="changes",
            )
            if reason != "moved_on":
                self._results.not_checked(call, "declined")
            return
        info = all_infos.get(call.name)
        if info is None:
            self._results.answer(
                call,
                {"ok": False, "error": NOT_OFFERED.format(name=call.name)},
                status="not_run",
                badge="changes",
            )
            return
        if self._offers.research_only():
            self._results.refuse(call, RESEARCH_ONLY, badge="changes")
            return
        arguments = self._fill.retry_key(call, info, dict(call.arguments))
        if info.takes_confirm:
            arguments["confirm"] = True
        await self._runner.run(
            ToolCall(call.id, call.name, call.arguments), info, arguments, writes=True
        )

    async def _listing(
        self,
        call: ToolCall,
        listing: dict[str, Any],
        r: dict[str, Any],
        all_infos: dict[str, ToolInfo],
    ) -> None:
        """The person answered a listing question: run the call with the
        listing they picked, or answer it as not run."""
        name = str(listing.get("tool") or "")
        original = ToolCall(call.id, name, dict(listing.get("arguments") or {}))
        ids = {str(i).upper() for i in listing.get("ids") or []}
        answer = r.get("answer") if isinstance(r.get("answer"), dict) else {}
        picked = str((answer or {}).get("choice") or "").upper()
        info = all_infos.get(name)
        badge = "changes" if info is not None and not info.read_only else "reads"
        if r["decision"] not in ("accept", "confirm") or picked not in ids:
            self._results.answer(
                original,
                {"ok": False, "error": NO_LISTING, "hint": NOT_CHECKED_HINT},
                status="not_run",
                reason="declined",
                badge=badge,
            )
            self._results.not_checked(original, "declined")
            return
        if info is None:
            self._results.answer(
                original,
                {"ok": False, "error": NOT_OFFERED.format(name=name)},
                status="not_run",
                badge=badge,
            )
            return
        self.ctx.state.listings = sorted({*self.ctx.state.listings, picked})
        arguments = listings.with_choice(
            original.arguments,
            str(listing.get("argument") or "ticker"),
            listing.get("index"),
            picked,
        )
        await self._run_picked(ToolCall(call.id, name, arguments), info, arguments)

    async def _portfolio(
        self, call: ToolCall, r: dict[str, Any], infos: dict[str, ToolInfo]
    ) -> None:
        """The person chose a portfolio for a waiting read: run it with that
        one, and keep it for the rest of the turn so it is asked once."""
        answer = r.get("answer") if isinstance(r.get("answer"), dict) else {}
        choice = answer.get("choice") if answer else None
        allowed = {pid for pid, _name in self.ctx.input.portfolio_choices}
        info = infos.get(call.name)
        accepted = r["decision"] in ("accept", "confirm")
        refused = not accepted or not isinstance(choice, str) or choice not in allowed
        if refused or info is None or not info.read_only:
            self._results.answer(
                call,
                {"ok": False, "error": NO_PORTFOLIO_CHOSEN, "hint": NOT_CHECKED_HINT},
                status="not_run",
                reason="declined",
            )
            self._results.not_checked(call, "declined")
            return
        self.ctx.state.portfolio_id = choice
        arguments = {**call.arguments, str(r["pick"]): choice}
        await self._run_picked(ToolCall(call.id, call.name, arguments), info, arguments)

    async def _run_picked(self, call: ToolCall, info: ToolInfo, arguments: dict[str, Any]) -> None:
        """Run a call the person's pick completed. It can wait once more, for
        the next question or for a confirm card."""
        if await self._tools.checked(call, info, arguments):
            self.ctx.state.ending = self._cards.waiting_for()
