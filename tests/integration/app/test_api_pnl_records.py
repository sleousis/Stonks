"""``/api/pnl`` carries the as-of day, the stale marker, the cost split and
the corrections (REQ-PORT-PNL-13, 15, 19); ``/api/portfolio/construction``
shows the latest run's knobs (REQ-PORT-CON-16)."""

from __future__ import annotations

from stonks.store.state import SqliteState
from tests.integration.app.test_api import AUTH


def test_pnl_carries_as_of_stale_costs_and_corrections(client, settings):
    with SqliteState(settings.state.path) as state:
        # A later snapshot corrects the seeded 2026-03-20 day.
        state.execute(
            "INSERT INTO portfolio_snapshots (tick_id, as_of, taken_at, cash, positions_json,"
            " total_value, portfolio_id) SELECT NULL, as_of, '2026-03-23T09:00:00Z', cash,"
            " positions_json, total_value + 7, portfolio_id FROM portfolio_snapshots"
        )
    body = client.get("/api/pnl", headers=AUTH).json()
    assert body["as_of"] == "2026-03-20"
    assert body["stale"] is True  # March is long gone
    assert body["day_change"]["stale"] is True
    assert body["live"] is False  # the PAPER or LIVE stamp of the chat's P&L card (CHAT-GENUI-7)
    costs = body["costs"]
    assert set(costs) == {"market", "fees", "financing", "slippage", "total"}
    [fix] = body["corrections"]
    assert fix["day"] == "2026-03-20" and fix["change"] == 7


def test_shadow_pnl_carries_as_of_and_stale(client, settings):
    with SqliteState(settings.state.path) as state:
        sid = state.sql("SELECT id FROM strategies LIMIT 1")[0]["id"]
        state.execute("DELETE FROM shadow_portfolio_snapshots WHERE strategy_id = ?", [sid])
        state.execute(
            "INSERT INTO shadow_portfolio_snapshots (tick_id, strategy_id, as_of, taken_at, cash,"
            " positions_json, total_value) SELECT id, ?, '2026-03-20', '2026-03-20T21:00:00Z',"
            " 100, '{}', 100 FROM tick_runs LIMIT 1",
            [sid],
        )
    body = client.get(f"/api/shadow/strategies/{sid}/pnl", headers=AUTH).json()
    assert body["as_of"] == "2026-03-20"
    assert body["stale"] is True
    assert body["live"] is None  # a shadow book is never money


def test_construction_of_the_seeded_book(client):
    body = client.get("/api/portfolio/construction", headers=AUTH).json()
    assert body["portfolio_id"] == "pf_default"
    assert body["recorded"] is True
    assert body["method"] == "single_winner"
    names = {k["name"] for k in body["knobs"]}
    assert "buffer_fraction" in names
    assert body["previous_tick_id"] is None
