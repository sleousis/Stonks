"""The journal with trades from outside Stonks, through the REST API.

- REQ-BOOKS-JRN-14: synced and imported trades pair like fills, marked by source.
- REQ-BOOKS-JRN-23: their ids never meet a fill's, so a review stays put.
- REQ-BOOKS-JRN-24: an import undo leaves the review orphaned, listed, and
  never on another trade.
- REQ-BOOKS-JRN-26: an open leg carries the day of its mark and stays out
  of results and the calendar.
- REQ-BOOKS-INT-2: a retired strategy keeps its name and sleeve.
- REQ-BOOKS-INT-6: a manual order from the ticket is in the journal at once.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from stonks.accounts import PortfolioRepository, Role, Scope
from stonks.app.manual_orders import ManualOrdersService
from stonks.connections.outside_trades import ACTIVITY_ID_BASE
from stonks.registry.store import StrategyRegistry
from stonks.store.state import SqliteState
from stonks.strategies.examples.buy_and_hold import BuyAndHold
from tests.fixtures.governance import seed_status

CSV = """Date,Action,Symbol,Quantity,Price,Amount,Commission,Currency
2026-03-02,BUY,UP,10,100.00,-1000.00,0,USD
2026-03-10,SELL,UP,4,110.00,440.00,0,USD
"""
MAPPING = {
    "date": "Date",
    "type": "Action",
    "symbol": "Symbol",
    "quantity": "Quantity",
    "price": "Price",
    "amount": "Amount",
    "fee": "Commission",
    "currency": "Currency",
    "types": {"BUY": "trade", "SELL": "trade"},
    "sell_values": ["SELL"],
}
NOW = datetime(2026, 3, 31, 15, 0, tzinfo=UTC)


def _book(settings, user_id: str, name: str = "Book") -> str:
    with SqliteState(settings.state.path) as state:
        return (
            PortfolioRepository(state)
            .create(Scope(user_id=user_id, role=Role.TRADER), name=name, initial_cash=10_000.0)
            .id
        )


def _fill(state, pf, cid, ticker, side, qty, price, ts, *, strategy=None) -> int:
    state.execute(
        "INSERT INTO orders (client_id, strategy_id, ticker, side, quantity, order_type, status,"
        " created_at, updated_at, portfolio_id, origin)"
        " VALUES (?, ?, ?, ?, ?, 'market', 'filled', ?, ?, ?, ?)",
        [cid, strategy, ticker, side, qty, ts, ts, pf, "strategy" if strategy else "manual"],
    )
    cur = state.execute(
        "INSERT INTO fills (order_client_id, ticker, quantity, price, fee, filled_at, portfolio_id)"
        " VALUES (?, ?, ?, ?, 0, ?, ?)",
        [cid, ticker, qty, price, ts, pf],
    )
    return int(cur.lastrowid or 0)


def _trades(client, headers, pid, **params):
    got = client.get("/api/journal/trades", params={"portfolio_id": pid, **params}, headers=headers)
    assert got.status_code == 200, got.text
    return got.json()["items"]


def test_an_imported_trade_shares_no_id_with_a_fill_and_keeps_its_own_review(
    client, people, settings
):
    alice = people["alice"]
    pid = _book(settings, alice["id"])
    with SqliteState(settings.state.path) as state:
        fill_id = _fill(state, pid, "m1", "UP.US", "buy", 10, 100.0, "2026-03-02T15:00:00+00:00")
        state.execute(
            "INSERT INTO broker_connections (id, user_id, provider, status, created_at,"
            " updated_at) VALUES ('con_csv1', ?, 'csv', 'active', '2026-01-01', '2026-01-01')",
            [alice["id"]],
        )
        # the activity's own row id equals the fill's id
        state.execute(
            "INSERT INTO broker_activities (id, connection_id, portfolio_id, external_account_id,"
            " provider_activity_id, kind, raw_symbol, ticker, quantity, price, amount, fee,"
            " currency, trade_date, synced_at) VALUES (?, 'con_csv1', ?, 'csv', 'row:1', 'trade',"
            " 'FLAT', 'FLAT.US', 5, 50.0, -250, 0, 'USD', '2026-03-03', '2026-03-04')",
            [fill_id, pid],
        )
    review = client.put(
        f"/api/journal/trades/{fill_id}/review",
        params={"portfolio_id": pid},
        json={"tags": ["mine"], "review": "my own entry"},
        headers=alice["headers"],
    )
    assert review.status_code == 200, review.text
    legs = {leg["trade_id"]: leg for leg in _trades(client, alice["headers"], pid)}
    assert set(legs) == {fill_id, ACTIVITY_ID_BASE + fill_id}
    stonks, imported = legs[fill_id], legs[ACTIVITY_ID_BASE + fill_id]
    assert (stonks["source"], stonks["ticker"], stonks["tags"]) == ("stonks", "UP.US", ["mine"])
    assert (imported["source"], imported["ticker"], imported["sleeve"]) == (
        "import",
        "FLAT.US",
        "manual",
    )
    assert imported["tags"] == [] and imported["review"] is None
    theirs = client.put(
        f"/api/journal/trades/{ACTIVITY_ID_BASE + fill_id}/review",
        params={"portfolio_id": pid},
        json={"tags": ["imported"]},
        headers=alice["headers"],
    )
    assert theirs.status_code == 200, theirs.text
    detail = client.get(
        f"/api/journal/trades/{fill_id}", params={"portfolio_id": pid}, headers=alice["headers"]
    ).json()
    assert detail["tags"] == ["mine"] and detail["review"] == "my own entry"


def test_a_synced_trade_pairs_with_fills_and_a_copy_of_a_fill_is_not_counted(
    client, people, settings
):
    alice = people["alice"]
    pid = _book(settings, alice["id"])
    with SqliteState(settings.state.path) as state:
        _fill(state, pid, "m1", "UP.US", "buy", 10, 100.0, "2026-03-02T15:00:00+00:00")
        state.execute(
            "INSERT INTO broker_connections (id, user_id, provider, status, created_at,"
            " updated_at) VALUES ('con_ib1', ?, 'ibkr', 'active', '2026-01-01', '2026-01-01')",
            [alice["id"]],
        )
        rows = [
            # the broker's copy of the Stonks fill above: not a second trade
            ("exec:1", 10, 100.0, "2026-03-02"),
            # a sell placed at the broker: closes the lot the fill opened
            ("exec:2", -10, 108.0, "2026-03-05"),
        ]
        for ext, qty, price, day in rows:
            state.execute(
                "INSERT INTO broker_activities (connection_id, portfolio_id, external_account_id,"
                " provider_activity_id, kind, raw_symbol, ticker, quantity, price, amount, fee,"
                " currency, trade_date, synced_at) VALUES ('con_ib1', ?, 'U1', ?, 'trade', 'UP',"
                " 'UP.US', ?, ?, ?, 0, 'USD', ?, '2026-03-06')",
                [pid, ext, qty, price, -qty * price, day],
            )
    [leg] = _trades(client, alice["headers"], pid)
    assert leg["source"] == "stonks" and not leg["is_open"]
    assert leg["exit_client_id"].startswith("activity:")
    assert leg["pnl"] == pytest.approx(80.0)


def test_an_import_undo_leaves_the_review_orphaned_and_on_no_other_trade(client, people):
    alice = people["alice"]["headers"]
    made = client.post(
        "/api/statement-imports",
        json={"content": CSV, "mapping": MAPPING, "new_portfolio": "Old broker"},
        headers=alice,
    )
    assert made.status_code == 201, made.text
    pid = made.json()["portfolio_id"]
    legs = _trades(client, alice, pid)
    assert len(legs) == 2 and {leg["source"] for leg in legs} == {"import"}
    [trade_id] = {leg["trade_id"] for leg in legs}
    assert trade_id > ACTIVITY_ID_BASE
    saved = client.put(
        f"/api/journal/trades/{trade_id}/review",
        params={"portfolio_id": pid},
        json={"tags": ["breakout"], "review": "sold too early"},
        headers=alice,
    )
    assert saved.status_code == 200, saved.text
    assert client.get("/api/journal/orphaned-reviews", params={"portfolio_id": pid},
                      headers=alice).json()["items"] == []  # fmt: skip

    # the review depends on the import, so the undo asks first (REQ-BOOKS-IMP-16)
    undo = f"/api/statement-imports/{made.json()['id']}/undo"
    assert client.post(undo, headers=alice).status_code == 409
    undone = client.post(undo, params={"confirm": True}, headers=alice)
    assert undone.status_code == 200, undone.text
    assert _trades(client, alice, pid) == []
    gone = client.get(
        f"/api/journal/trades/{trade_id}", params={"portfolio_id": pid}, headers=alice
    )
    assert gone.status_code == 404
    [orphan] = client.get(
        "/api/journal/orphaned-reviews", params={"portfolio_id": pid}, headers=alice
    ).json()["items"]
    assert orphan["trade_id"] == trade_id and orphan["ticker"] == "UP.US"
    assert orphan["entry_at"].startswith("2026-03-02")
    assert orphan["exit_at"] is None  # still partly open when reviewed
    assert orphan["review"] == "sold too early" and orphan["tags"] == ["breakout"]

    # the same file again: new trades, and the old review is not on them
    again = client.post(
        "/api/statement-imports",
        json={"content": CSV, "mapping": MAPPING, "portfolio_id": pid},
        headers=alice,
    )
    assert again.status_code == 201, again.text
    legs = _trades(client, alice, pid)
    assert {leg["trade_id"] for leg in legs} != {trade_id}
    assert all(leg["review"] is None and leg["tags"] == [] for leg in legs)
    still = client.get(
        "/api/journal/orphaned-reviews", params={"portfolio_id": pid}, headers=alice
    ).json()["items"]
    assert [o["trade_id"] for o in still] == [trade_id]
    # another person's portfolio is not found
    other = client.get(
        "/api/journal/orphaned-reviews",
        params={"portfolio_id": pid},
        headers=people["bob"]["headers"],
    )
    assert other.status_code == 404


def test_an_open_leg_shows_its_mark_day_and_stays_out_of_results(client, people, settings):
    alice = people["alice"]
    pid = _book(settings, alice["id"])
    with SqliteState(settings.state.path) as state:
        _fill(state, pid, "m1", "UP.US", "buy", 10, 100.0, "2026-03-02T15:00:00+00:00")
        _fill(state, pid, "m2", "FLAT.US", "buy", 4, 50.0, "2026-03-02T15:00:00+00:00")
        _fill(state, pid, "m3", "FLAT.US", "sell", 4, 52.0, "2026-03-04T15:00:00+00:00")
    legs = {leg["ticker"]: leg for leg in _trades(client, alice["headers"], pid)}
    still_open = legs["UP.US"]
    assert still_open["is_open"]
    # the seeded lake's last close is 2026-04-01
    assert still_open["mark_date"] == "2026-04-01"
    assert legs["FLAT.US"]["mark_date"] is None
    cal = client.get(
        "/api/journal/calendar", params={"portfolio_id": pid}, headers=alice["headers"]
    ).json()
    assert cal["trades"] == 1 and cal["total"] == pytest.approx(8.0)
    [group] = client.get(
        "/api/journal/breakdown", params={"portfolio_id": pid}, headers=alice["headers"]
    ).json()["groups"]
    assert (group["trades"], group["wins"], group["open"]) == (1, 1, 1)
    assert group["win_rate"] == pytest.approx(1.0)
    assert group["pnl"] == pytest.approx(8.0)


def test_a_retired_strategy_keeps_its_name_and_sleeve(client, people, settings):
    alice = people["alice"]
    pid = _book(settings, alice["id"])
    with SqliteState(settings.state.path) as state:
        registry = StrategyRegistry(state=state, artifacts_dir=settings.registry.artifacts_dir)
        registry.register(BuyAndHold({"ticker": "UP.US"}), reports=[], strategy_id="starter_trend")
        seed_status(registry, "starter_trend", "active")
        _fill(
            state,
            pid,
            "s1",
            "UP.US",
            "buy",
            10,
            100.0,
            "2026-03-02T15:00:00+00:00",
            strategy="starter_trend",
        )
        _fill(
            state,
            pid,
            "s2",
            "UP.US",
            "sell",
            10,
            104.0,
            "2026-03-05T15:00:00+00:00",
            strategy="starter_trend",
        )
        seed_status(registry, "starter_trend", "retired")
        assert [h.id for h in registry.list_all("retired")] == ["starter_trend"]
    [leg] = _trades(client, alice["headers"], pid)
    assert leg["sleeve"] == "starter_trend" and leg["sleeve_name"]
    tca = client.get(
        "/api/tca/journal", params={"portfolio_id": pid}, headers=alice["headers"]
    ).json()
    assert {e["strategy_id"] for e in tca["items"]} == {"starter_trend"}
    assert all(e["strategy_name"] == leg["sleeve_name"] for e in tca["items"])


def test_a_manual_order_from_the_ticket_is_in_the_journal_at_once(app, client, people, settings):
    """REQ-BOOKS-INT-6: the journal is built from the fills on every read,
    so the next read after the fill has it, well inside a minute."""
    services = app.state.services
    services.manual_orders = ManualOrdersService(services.context, clock=lambda: NOW)
    alice = people["alice"]
    pid = _book(settings, alice["id"])
    placed = client.post(
        "/api/orders/manual",
        json={
            "portfolio_id": pid,
            "ticker": "UP.US",
            "side": "buy",
            "quantity": 5,
            "reason": "my own idea",
        },
        headers=alice["headers"],
    )
    assert placed.status_code == 200, placed.text
    assert placed.json()["status"] == "filled"
    [leg] = _trades(client, alice["headers"], pid)
    assert (leg["sleeve"], leg["origin"], leg["source"]) == ("manual", "manual", "stonks")
    assert leg["entry_client_id"] == placed.json()["client_id"]
    with SqliteState(settings.state.path) as state:
        [row] = state.sql("SELECT filled_at FROM fills WHERE portfolio_id = ?", [pid])
    filled_at = datetime.fromisoformat(row["filled_at"])
    entry_at = datetime.fromisoformat(leg["entry_at"])
    assert abs((entry_at - filled_at).total_seconds()) < 60
