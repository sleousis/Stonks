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
    #: The claim row stays, so a gateway that may still hold this person's
    #: login is never offered to another (``connections/gateway_claims.py``).
    kept: ClassVar[tuple[tuple[str, str], ...]] = (("gateway_claims", "user_id"),)
    handles: ClassVar[tuple[str, ...]] = ("broker_credentials",)

    def erase(self, ctx: EraseContext) -> None:
        # Credentials first, so they go even if a row holds the connection.
        ctx.delete(
            "broker_credentials",
            "connection_id IN (SELECT id FROM broker_connections WHERE user_id = ?)",
            [ctx.user_id],
        )
        ctx.update(
            "gateway_claims",
            "account_id = '', released_at = COALESCE(released_at, ?)",
            "user_id = ?",
            [ctx.now, ctx.user_id],
        )
        super().erase(ctx)
