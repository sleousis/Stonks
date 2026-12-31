"""The figure check of a finished answer (CHAT-GRND)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime
from typing import Any

import anyio
from anyio import to_thread

from stonks.assistant.chat_grounding import ToolData, build_grounding, grounding_metrics, timed_out
from stonks.assistant.figures.facts import tickers_in
from stonks.assistant.figures.files import read_parts
from stonks.assistant.turn.branch import Branch
from stonks.assistant.turn.context import TurnContext, log
from stonks.assistant.turn.types import NamesFor

#: The grounding check's budget once the answer is written (a cold exchange
#: calendar takes about 3.5 s to load once per process).
GROUNDING_SECONDS = 8.0
#: The longest wait for the company names the check reads the answer with.
NAMES_SECONDS = 1.0


class GroundingCheck:
    """Checks the answer's figures, dates and data age."""

    def __init__(self, ctx: TurnContext, *, branch: Branch, names_for: NamesFor | None) -> None:
        self.ctx = ctx
        self._branch = branch
        self._names_for = names_for

    async def check(self) -> None:
        """Check the answer's figures, dates and data age, and send the
        ``stonks.grounding`` event the console marks them with. A check that
        fails or runs long sends ``timed_out``: every figure then reads as
        not checked. Never breaks the turn."""
        s = self.ctx.state
        mid = s.text_message_id
        if mid is None:
            return
        stored = self.ctx.store.message(mid)
        text = stored.content if stored is not None else s.text
        text = text.removesuffix(s.server_note)
        if not text.strip():
            return
        try:
            tools, users = self._branch.turn_data()
            now = datetime.fromtimestamp(self.ctx.wall_ms() / 1000, UTC)
            cutoff = self._model_cutoff()
            company_names = await self._company_names(tools)

            def check() -> dict[str, Any]:
                return build_grounding(
                    text,
                    tools,
                    message_id=mid,
                    now=now,
                    user_texts=users,
                    settings=self.ctx.cfg.grounding,
                    model_cutoff=cutoff,
                    asked_on=self.ctx.asked_on,
                    pit=s.pit,
                    not_checked=s.unchecked(),
                    files=self._attached_files(),
                    company_names=company_names,
                )

            with anyio.fail_after(GROUNDING_SECONDS):
                value = await to_thread.run_sync(check, abandon_on_cancel=True)
        except Exception as exc:
            log.warning("assistant.grounding_failed", error=type(exc).__name__)
            value = timed_out(mid)
        s.grounding_metrics = grounding_metrics(value)
        self.ctx.store.update_message(mid, meta={"grounding": value})
        self.ctx.emit("grounding", value)

    def _attached_files(self) -> list[tuple[str, str]]:
        """The name and text of each file the person attached so far, as the
        model read it: a figure may come from one (CHAT-GRND-1)."""
        if self.ctx.images_for is None:
            return []
        path = self.ctx.store.path(self.ctx.input.conversation_id, self.ctx.state.leaf_id)
        sent = (m for m in path if m.role == "user" and m.attachments)
        return [part for m in sent for part in read_parts(self.ctx.images_for(m)[0])]

    async def _company_names(self, tools: Sequence[ToolData]) -> Mapping[str, str]:
        """What people call the tickers of the turn (CHAT-GRND-1). A lookup
        that fails or is slow gives none: the check then knows the codes and
        the names the results hold, and the answer never waits for it."""
        tickers = tickers_in(tools) if self._names_for is not None else []
        if self._names_for is None or not tickers:
            return {}
        try:
            with anyio.move_on_after(NAMES_SECONDS):
                return await to_thread.run_sync(self._names_for, tickers, abandon_on_cancel=True)
        except Exception as exc:
            log.warning("assistant.company_names_failed", error=type(exc).__name__)
        return {}

    def _model_cutoff(self) -> date | None:
        if self.ctx.cfg.model_cutoff is not None:
            return self.ctx.cfg.model_cutoff
        spec = (
            self.ctx.cfg.find(getattr(self.ctx.model, "name", "") or "")
            or self.ctx.cfg.default_spec
        )
        return spec.cutoff
