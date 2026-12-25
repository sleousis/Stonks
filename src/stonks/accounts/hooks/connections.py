"""Broker connections and their sealed credentials. The broker portfolio a
connection fed stays with its orders and fills."""

from __future__ import annotations

from typing import ClassVar

from stonks.accounts.hooks.base import AccountDataHook, EraseContext


class ConnectionsHook(AccountDataHook):
    area = "connections"
    #: After the imports, which point at a connection.
    order = 70
    personal: ClassVar[tuple[tuple[str, str], ...]] = (
        ("withdrawal_confirmations", "user_id"),
        ("broker_connections", "user_id"),
    )
    handles: ClassVar[tuple[str, ...]] = ("broker_credentials",)

    def erase(self, ctx: EraseContext) -> None:
        # Credentials first, so they go even if a row holds the connection.
        ctx.delete(
            "broker_credentials",
            "connection_id IN (SELECT id FROM broker_connections WHERE user_id = ?)",
            [ctx.user_id],
        )
        super().erase(ctx)
