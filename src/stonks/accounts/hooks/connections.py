"""Broker connections and their sealed credentials. A connection a kept
broker portfolio still points at stays without its secrets."""

from __future__ import annotations

from typing import ClassVar

from stonks.accounts.hooks.base import AccountDataHook, EraseContext


class ConnectionsHook(AccountDataHook):
    area = "connections"
    order = 70
    kept: ClassVar[tuple[tuple[str, str], ...]] = ()
    handles: ClassVar[tuple[str, ...]] = ("broker_connections", "broker_credentials")
    personal: ClassVar[tuple[tuple[str, str], ...]] = (("broker_connections", "user_id"),)

    def erase(self, ctx: EraseContext) -> None:
        if not ctx.has("broker_connections"):
            return
        ids = [
            r["id"]
            for r in ctx.state.sql(
                "SELECT id FROM broker_connections WHERE user_id = ?", [ctx.user_id]
            )
        ]
        for cid in ids:
            ctx.delete("broker_credentials", "connection_id = ?", [cid])
            if ctx.delete("broker_connections", "id = ?", [cid]):
                continue
            # Referenced by a kept broker portfolio: drop the secrets.
            cols = ctx.columns("broker_connections")
            secret = [c for c in cols if "enc" in c or "secret" in c or "token" in c]
            if secret:
                ctx.update(
                    "broker_connections", ", ".join(f"{c} = NULL" for c in secret), "id = ?", [cid]
                )
