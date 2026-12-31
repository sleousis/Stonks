"""One trade that a statement import and a broker sync both brought counts
once (REQ-BOOKS-IMP-12), also when one of them lists the order and the
other the executions it filled in."""

from __future__ import annotations

import pytest

from stonks.connections.activity_match import matched_import_ids

PORTFOLIO = "pf_default"
DAY = "2026-03-02"

Row = tuple[str, float, float]  # ticker, quantity, price


@pytest.fixture
def bring(state):
    [owner] = state.sql("SELECT owner_id FROM portfolios WHERE id = ?", [PORTFOLIO])
    for cid, provider in (("con_csv", "csv"), ("con_sync", "ibkr")):
        state.execute(
            "INSERT INTO broker_connections (id, user_id, provider, status, created_at,"
            " updated_at) VALUES (?, ?, ?, 'active', ?, ?)",
            [cid, owner["owner_id"], provider, DAY, DAY],
        )

    def put(connection: str, rows: list[Row], day: str = DAY) -> list[int]:
        ids = []
        for ticker, quantity, price in rows:
            [n] = state.sql("SELECT COUNT(*) AS n FROM broker_activities")
            cur = state.execute(
                "INSERT INTO broker_activities (connection_id, portfolio_id,"
                " external_account_id, provider_activity_id, kind, raw_symbol, ticker, quantity,"
                " price, amount, currency, trade_date, synced_at)"
                " VALUES (?, ?, 'U1', ?, 'trade', ?, ?, ?, ?, ?, 'USD', ?, ?)",
                [connection, PORTFOLIO, f"a{n['n']}", ticker, ticker, quantity, price,
                 -quantity * price, day, day],
            )  # fmt: skip
            ids.append(int(cur.lastrowid))
        return ids

    return put


AAPL = "AAPL.US"


@pytest.mark.parametrize(
    ("statement", "sync"),
    [
        ([(AAPL, 200, 200.0)], [(AAPL, 100, 200.0), (AAPL, 100, 200.0)]),
        ([(AAPL, 100, 200.0), (AAPL, 100, 200.0)], [(AAPL, 200, 200.0)]),
        ([(AAPL, 200, 200.005)], [(AAPL, 50, 199.99), (AAPL, 150, 200.01)]),
        ([(AAPL, 200, 200.0), (AAPL, 100, 200.0)], [(AAPL, 100, 200.0)] * 3),
        ([(AAPL, -200, 200.0)], [(AAPL, -100, 200.0), (AAPL, -100, 200.0)]),
    ],
    ids=[
        "an order here, its fills there",
        "fills here, the order there",
        "fills at two prices",
        "two orders, one filled whole",
        "a sale",
    ],
)
def test_an_order_and_its_fills_are_one_trade(state, bring, statement, sync):
    imported = bring("con_csv", statement)
    bring("con_sync", sync)
    assert matched_import_ids(state, PORTFOLIO) == set(imported)


@pytest.mark.parametrize(
    ("statement", "sync"),
    [
        ([(AAPL, 200, 200.0)], [(AAPL, 100, 200.0)]),
        ([(AAPL, 200, 200.0)], [(AAPL, 100, 210.0), (AAPL, 100, 210.0)]),
        ([(AAPL, 200, 200.0)], [(AAPL, -100, 200.0), (AAPL, -100, 200.0)]),
        ([(AAPL, 200, 200.0)], [("MSFT.US", 100, 200.0), ("MSFT.US", 100, 200.0)]),
    ],
    ids=["half of it", "another price", "the other side", "another instrument"],
)
def test_trades_that_differ_both_count(state, bring, statement, sync):
    bring("con_csv", statement)
    bring("con_sync", sync)
    assert matched_import_ids(state, PORTFOLIO) == set()


def test_fills_of_another_day_are_another_trade(state, bring):
    bring("con_csv", [(AAPL, 200, 200.0)])
    bring("con_sync", [(AAPL, 100, 200.0)] * 2, day="2026-03-03")
    assert matched_import_ids(state, PORTFOLIO) == set()
