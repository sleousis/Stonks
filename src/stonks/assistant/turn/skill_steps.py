"""A skill's fixed steps (CHAT-SKILL-9)."""

from __future__ import annotations

import re
from typing import Any

from stonks.assistant import catalog
from stonks.assistant.model import ChatMessage, ModelTurn, ToolCall
from stonks.assistant.turn.context import TurnContext
from stonks.assistant.turn.offers import Offers
from stonks.assistant.turn.tool_steps import ToolSteps
from stonks.assistant.turn.words import SKILL_STEPS_NOTE
from stonks.assistant.turn.writer import AnswerWriter


class SkillSteps:
    """Runs the picked skill's reads in order, then leaves the summary to the model."""

    def __init__(
        self, ctx: TurnContext, *, writer: AnswerWriter, offers: Offers, tools: ToolSteps
    ) -> None:
        self.ctx = ctx
        self._writer = writer
        self._offers = offers
        self._tools = tools

    def due(self) -> bool:
        i = self.ctx.input
        return (
            bool(i.skill_steps)
            and i.continue_text is None
            and i.carried is None
            and i.extra_steps == 0
            and i.kind not in ("continue", "keep_going")
        )

    def held(self) -> int | None:
        """The number of the skill step a question held, when this run
        answers it: the steps after it still run."""
        call_id = str((self.ctx.input.resume or {}).get("toolCallId") or "")
        held = re.fullmatch(r"skill-.+-(\d+)", call_id)
        return int(held[1]) if held and self.ctx.input.skill_steps else None

    async def run(self, *, after: int = 0) -> None:
        """Run the picked skill's read steps in order, as the code's own tool
        calls through the same checks as the model's (offered tools, the
        research-only rule, the audit), with a checklist card the console
        shows like a plan. The model then writes only the summary. ``after``
        is the step a question held: the rest go on from there, and none run
        when the person did not answer it."""
        infos = self._offers.offered(self.ctx.infos)
        steps = self.ctx.input.skill_steps
        items: list[dict[str, Any]] = [
            {"id": f"step-{n}", "text": catalog.label(tool), "status": "pending"}
            for n, tool in enumerate(steps, start=1)
        ]
        card: int | None = None
        unanswered = False
        if after:
            held = str((self.ctx.input.resume or {}).get("toolCallId") or "")
            unanswered = self.ctx.calls.status.get(held) != "done"
            for item in items[:after]:
                item["status"] = "done"
            if unanswered:
                for item in items[after - 1 :]:
                    item["status"] = "skipped"

        def show() -> None:
            value = {
                "runId": self.ctx.input.turn_id,
                "items": [dict(x) for x in items],
                "fixed": True,
            }
            self.ctx.state.plan = value["items"]
            self.ctx.emit("plan", value)
            if card is not None:
                self.ctx.store.update_message(card, meta={"plan": value})

        for n, tool in enumerate(steps):
            if n < after or unanswered:
                continue
            info = infos.get(tool)
            if info is not None and not info.read_only:
                items[n]["status"] = "skipped"  # a step only ever reads
                continue
            items[n]["status"] = "active"
            parent = self._writer.ensure_message()
            card = card if card is not None else parent
            show()
            call = ToolCall(f"skill-{self.ctx.input.turn_id}-{n + 1}", tool, {})
            name = f"skill_step:{n + 1}"
            self.ctx.emit("step_started", {"stepName": name})
            await self._tools.step(ModelTurn(text="", tool_calls=(call,)), infos)
            self.ctx.emit("step_finished", {"stepName": name})
            items[n]["status"] = (
                "done" if self.ctx.calls.status.get(call.id) == "done" else "skipped"
            )
            if self.ctx.state.ending:
                show()
                return
        if card is not None:
            show()
        self.ctx.summary_only = True
        self.ctx.next_extra = (ChatMessage("system", SKILL_STEPS_NOTE),)
