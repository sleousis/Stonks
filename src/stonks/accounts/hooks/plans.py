"""Regular investing plans: the person's plans, their versions, their dates
and the lists they marked, the tickers a plan stopped buying, its paper
days and the changes that wait for the person."""

from __future__ import annotations

from typing import ClassVar

from stonks.accounts.hooks.base import AccountDataHook, EraseContext


class PlansHook(AccountDataHook):
    area = "plans"
    personal: ClassVar[tuple[tuple[str, str], ...]] = (
        ("invest_plan_drafts", "owner_id"),
        ("invest_plan_stops", "owner_id"),
        ("invest_plan_whole_funds", "owner_id"),
        ("invest_plan_paper_days", "owner_id"),
        ("invest_plan_lines", "owner_id"),
        ("invest_plan_dates", "owner_id"),
        ("invest_plan_versions", "owner_id"),
        ("invest_plans", "owner_id"),
    )

    def stop(self, ctx: EraseContext) -> None:
        """No deposit, buy or reminder for a person who is leaving. A plan
        is paused, so it can be resumed when a sign-in cancels the request."""
        ctx.state.execute(
            "UPDATE invest_plans SET status = 'paused', updated_at = ?"
            " WHERE owner_id = ? AND status = 'active'",
            [ctx.now, ctx.user_id],
        )
