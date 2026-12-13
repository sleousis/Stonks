"""Portfolios: every portfolio's orders and fills stay under the
pseudonymous id for the tax and journal history (Owner ACCT5). Simulated
ones are archived and renamed ``Deleted portfolio <id>``; a broker
portfolio keeps its name for the broker's statements.

Export holds the portfolios and every table keyed by ``portfolio_id``
that no other hook answers for (orders, fills, snapshots, tickets, ...).
"""

from __future__ import annotations

from typing import ClassVar

from stonks.accounts.hooks.base import AccountDataHook, EraseContext, ExportContext, Rows


class PortfoliosHook(AccountDataHook):
    area = "portfolios"
    order = 90
    kept: ClassVar[tuple[tuple[str, str], ...]] = (("portfolios", "owner_id"),)

    def erase(self, ctx: EraseContext) -> None:
        for row in ctx.portfolios():
            if row["kind"] == "simulated":
                ctx.state.execute(
                    "UPDATE portfolios SET status = 'archived', name = ? WHERE id = ?",
                    [f"Deleted portfolio {row['id']}", row["id"]],
                )

    def export(self, ctx: ExportContext) -> dict[str, Rows]:
        out = super().export(ctx)
        tables = [
            r["name"]
            for r in ctx.state.sql(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
                " ORDER BY name"
            )
        ]
        for table in tables:
            if table in ctx.claimed or table in out:
                continue
            cols = ctx.columns(table)
            if "portfolio_id" in cols and not ({"user_id", "owner_id"} & cols):
                out[table] = ctx.by_portfolio(table)
        return out
