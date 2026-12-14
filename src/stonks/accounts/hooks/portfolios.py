"""Portfolios: every portfolio's orders and fills stay under the
pseudonymous id for the tax and journal history (Owner ACCT5). Simulated
ones are archived and renamed ``Deleted portfolio <id>``; a broker
portfolio keeps its name for the broker's statements.

Export holds the portfolios and every table keyed by ``portfolio_id`` or
``connection_id`` that no other hook answers for (orders, fills,
snapshots, broker accounts and activities, ...). A broker account in no
portfolio yet is theirs through its connection.
"""

from __future__ import annotations

from typing import ClassVar

from stonks.accounts.hooks.base import AccountDataHook, EraseContext, ExportContext, Rows

#: The column that makes a row the person's, and the ids they own.
_THROUGH = {
    "portfolio_id": "SELECT id FROM portfolios WHERE owner_id = ?",
    "connection_id": "SELECT id FROM broker_connections WHERE user_id = ?",
}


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
            if {"user_id", "owner_id"} & cols:
                continue
            parts = [f"{c} IN ({owned})" for c, owned in _THROUGH.items() if c in cols]
            if parts:
                out[table] = ctx.rows(table, " OR ".join(parts), [ctx.user_id] * len(parts))
        return out
