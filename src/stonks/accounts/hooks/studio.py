"""Strategy Studio drafts the person never registered. A registered
strategy stays in the shared catalog."""

from __future__ import annotations

from typing import ClassVar

from stonks.accounts.hooks.base import AccountDataHook, EraseContext, ExportContext, Rows


class StudioHook(AccountDataHook):
    area = "studio"
    handles: ClassVar[tuple[str, ...]] = ("strategy_drafts",)

    def erase(self, ctx: EraseContext) -> None:
        if not ctx.has("strategy_drafts"):
            return
        cols = ctx.columns("strategy_drafts")
        where = "owner_id = ?"
        if "registered_id" in cols:
            where += " AND registered_id IS NULL"
        elif "strategy_id" in cols:
            where += " AND strategy_id IS NULL"
        ctx.delete("strategy_drafts", where, [ctx.user_id])

    def export(self, ctx: ExportContext) -> dict[str, Rows]:
        return {"strategy_drafts": ctx.rows("strategy_drafts", "owner_id = ?", [ctx.user_id])}
