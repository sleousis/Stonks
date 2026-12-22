"""A broker-synced book names its last sync (CHAT-GRND-20): the trading
modes answer carries the connection's last sync time and status, so every
MCP result about that book does too and the chat can state it."""

from __future__ import annotations

from stonks.mcp.book_stamp import book_of
from stonks.store.state import SqliteState
from tests.fixtures.paper import link_connection
from tests.integration.app.multiuser.test_manual_orders_api import _book

SYNCED = "2026-12-14T21:30:00+00:00"


def test_a_synced_book_carries_its_last_sync_and_a_simulated_one_none(client, people, settings):
    alice = people["alice"]
    synced = _book(settings, alice["id"], name="At broker", kind="broker")
    plain = _book(settings, alice["id"], name="Paper")
    with SqliteState(settings.state.path) as state:
        cid = link_connection(state, synced)
        state.execute(
            "UPDATE broker_connections SET last_sync_at = ?, last_sync_status = 'error'"
            " WHERE id = ?",
            [SYNCED, cid],
        )
    modes = client.get("/api/portfolios/trading-modes", headers=alice["headers"]).json()
    by_id = {m["portfolio_id"]: m for m in modes["items"]}
    assert by_id[synced]["last_sync_at"] == SYNCED
    assert by_id[synced]["last_sync_status"] == "error"
    assert by_id[plain]["last_sync_at"] is None and by_id[plain]["last_sync_status"] is None
    stamp = book_of(modes, synced)
    assert stamp is not None
    assert stamp["last_sync_at"] == SYNCED and stamp["last_sync_status"] == "error"
    bare = book_of(modes, plain)
    assert bare is not None and "last_sync_at" not in bare
