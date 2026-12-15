"""Portfolio shares: a person's own shares go with the account, and so does
every share that names their email, so the next holder of the address reads
nothing (REQ-EXEC-TKT-18)."""

from __future__ import annotations

from typing import ClassVar

from stonks.accounts.hooks.base import AccountDataHook, EraseContext


class PortfolioSharesHook(AccountDataHook):
    area = "portfolio_shares"
    portfolio_text: ClassVar[tuple[str, ...]] = ("portfolio_shares",)

    def erase(self, ctx: EraseContext) -> None:
        super().erase(ctx)
        ctx.delete(
            "portfolio_shares", "email = (SELECT email FROM users WHERE id = ?)", [ctx.user_id]
        )
