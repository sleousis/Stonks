"""IBKR Activity Statement and eToro statement imports through the REST API
(REQ-BOOKS-IMP-12): found from their headers, and a row a broker sync
already brought is a duplicate, not a second copy. The files are made up."""

from __future__ import annotations

from pathlib import Path

import pytest

from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures"


def _file(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


@pytest.fixture
def isins(settings):
    lake = DuckDBLake(settings.lake.path)
    try:
        lake.con.execute(
            "INSERT INTO instruments (id, asset_class, exchange, currency, isin) VALUES"
            " ('AAPL.US', 'equity', 'NASDAQ', 'USD', 'US0378331005'),"
            " ('ASML.AS', 'equity', 'AS', 'EUR', 'NL0010273215')"
            " ON CONFLICT DO NOTHING"
        )
    finally:
        lake.close()


def test_presets_list_ibkr_and_etoro(client, people):
    got = client.get("/api/statement-imports/presets", headers=people["vic"]["headers"])
    by_id = {p["id"]: p for p in got.json()}
    assert by_id["ibkr_activity"]["broker"] == "Interactive Brokers"
    assert by_id["etoro_account_activity"]["broker"] == "eToro"


@pytest.mark.parametrize("fills", [(10,), (4, 6)], ids=["in one fill", "in two fills"])
def test_an_ibkr_statement_comes_in_and_a_synced_trade_is_not_doubled(
    client, people, isins, settings, fills
):
    alice = people["alice"]
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO broker_connections (id, user_id, provider, status, created_at,"
            " updated_at) VALUES ('con_sync1', ?, 'ibkr', 'active', '2025-01-01', '2025-01-01')",
            [alice["id"]],
        )
        for i, quantity in enumerate(fills):
            state.execute(
                "INSERT INTO broker_activities (connection_id, external_account_id,"
                " provider_activity_id, kind, raw_symbol, ticker, quantity, price, amount, fee,"
                " currency, trade_date, synced_at) VALUES ('con_sync1', 'U1', ?, 'trade',"
                " 'AAPL', 'AAPL.US', ?, 180.5, ?, 1, 'USD', '2025-01-02', '2025-01-03')",
                [f"exec:{i}", quantity, -180.5 * quantity],
            )
    body = {"content": _file("ibkr_activity/activity_statement.csv"), "new_portfolio": "IBKR",
            "currency": "EUR"}  # fmt: skip
    preview = client.post("/api/statement-imports/preview", json=body, headers=alice["headers"])
    assert preview.status_code == 200, preview.text
    p = preview.json()
    assert p["preset"] == "ibkr_activity"
    assert p["duplicate"] == 1 and p["new"] >= 8
    done = client.post("/api/statement-imports", json=body, headers=alice["headers"])
    assert done.status_code == 201, done.text
    assert done.json()["rows_duplicate"] == 1


def test_an_etoro_statement_comes_in(client, people):
    body = {"content": _file("etoro/account_activity.csv"), "new_portfolio": "eToro",
            "currency": "USD"}  # fmt: skip
    preview = client.post(
        "/api/statement-imports/preview", json=body, headers=people["alice"]["headers"]
    )
    assert preview.status_code == 200, preview.text
    p = preview.json()
    assert p["preset"] == "etoro_account_activity"
    assert (p["new"], p["duplicate"]) == (7, 0)
