"""Follows: every follow goes off first, so no tick trades for a person
who is leaving (REQ-ACCT-REG-9, REQ-QUAL-OPEN-15)."""

from __future__ import annotations

from typing import ClassVar

from stonks.accounts.hooks.base import AccountDataHook, EraseContext, ExportContext, Rows


class FollowsHook(AccountDataHook):
    area = "follows"
    order = 10
    kept: ClassVar[tuple[tuple[str, str], ...]] = (
        ("strategy_stops", "user_id"),
        ("retirement_choices", "owner_id"),
    )
    handles: ClassVar[tuple[str, ...]] = ("subscriptions",)

    def stop(self, ctx: EraseContext) -> None:
        ctx.state.execute(
            "UPDATE subscriptions SET enabled = 0, updated_at = ? WHERE user_id = ? AND enabled = 1",
            [ctx.now, ctx.user_id],
        )

    def erase(self, ctx: EraseContext) -> None:
        ctx.delete("subscriptions", "user_id = ?", [ctx.user_id])

    def export(self, ctx: ExportContext) -> dict[str, Rows]:
        out = super().export(ctx)
        out["subscriptions"] = ctx.rows("subscriptions", "user_id = ?", [ctx.user_id])
        return out
