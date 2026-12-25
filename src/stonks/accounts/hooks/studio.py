"""Strategy Studio drafts the person never registered. A registered
strategy stays in the shared catalog."""

from __future__ import annotations

from typing import ClassVar

from stonks.accounts.hooks.base import AccountDataHook, EraseContext, ExportContext, Rows


class StudioHook(AccountDataHook):
    area = "studio"
    handles: ClassVar[tuple[str, ...]] = ("strategy_drafts", "flow_lineages")

    def erase(self, ctx: EraseContext) -> None:
        # how often they checked each strategy goes with the person
        ctx.delete("flow_lineages", "owner_id = ?", [ctx.user_id])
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
        mine = "lineage_id IN (SELECT id FROM flow_lineages WHERE owner_id = ?)"
        looks = ctx.rows("flow_looks", mine, [ctx.user_id])
        return {
            "strategy_drafts": ctx.rows("strategy_drafts", "owner_id = ?", [ctx.user_id]),
            "strategy_draft_versions": ctx.rows(
                "draft_revisions",
                "draft_id IN (SELECT id FROM strategy_drafts WHERE owner_id = ?)",
                [ctx.user_id],
            ),
            "strategy_lineages": ctx.rows("flow_lineages", "owner_id = ?", [ctx.user_id]),
            "strategy_checks": [{k: v for k, v in r.items() if k != "returns"} for r in looks],
            "practice_end_moves": ctx.rows("flow_practice_moves", mine, [ctx.user_id]),
        }
