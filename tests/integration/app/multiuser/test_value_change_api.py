"""Why the value changed, over HTTP (REQ-PORT-PNL-22): a paper book that
really ticked, a synced account in another currency, and who may see it."""

from __future__ import annotations

import json
from datetime import date

import pandas as pd
import pytest

from stonks.app.context import AppContext
from stonks.app.value_change import ValueChangeService
from stonks.production.pnl import load_pnl
from stonks.production.tick import TickSettings, run_tick
from stonks.registry.store import StrategyRegistry
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState
from tests.integration.app.multiuser.test_insights_api import _portfolio, _snapshot
from tests.integration.app.test_api import AUTH
from tests.integration.test_production_tick_late_corporate_actions import _dividend, _split

URL = "/api/insights/value-change"
PARTS = (
    "price",
    "exchange_rates",
    "trades",
    "dividends",
    "costs",
    "cash",
    "deposits",
    "unexplained",
)


def adds_up(body: dict) -> None:
    parts = body["parts"]
    assert parts["total"] == pytest.approx(body["change"])
    assert sum(parts[p] for p in PARTS) == pytest.approx(body["change"])
    rows = [*(h["parts"] for h in body["holdings"]), body["account"]]
    for p in PARTS:
        assert sum(r[p] for r in rows) == pytest.approx(parts[p], abs=1e-6)
    assert body["gain"] == pytest.approx(body["change"] - parts["deposits"])
    left = body["unexplained"]
    assert left["shares"] + left["cash"] + left["prices"] == pytest.approx(
        parts["unexplained"], abs=1e-6
    )


@pytest.mark.parametrize("dated_again", [False, True])
def test_a_paper_book_that_ticked_is_explained_to_the_cent(client, settings, seeded, dated_again):
    """A purchase, a split and a dividend, all written by real runs. Nothing
    may be left over, also when another vendor later gives the split the book
    already booked a neighbouring date."""
    split, paid = date(2026, 3, 25), date(2026, 3, 27)
    with DuckDBLake(settings.lake.path) as lake, SqliteState(settings.state.path) as state:
        after = lake.sql("SELECT * FROM prices WHERE ticker = 'UP.US' AND date >= ?", [split])
        for column in ("open", "high", "low", "close", "adj_close"):
            after[column] = after[column] / 2
        lake.upsert_prices(after[["ticker", "date", "open", "high", "low", "close", "adj_close", "volume"]])  # fmt: skip
        _split(lake, "UP.US", split, 2.0)
        _dividend(lake, "UP.US", paid, 0.5)
        registry = StrategyRegistry(state=state, artifacts_dir=settings.registry.artifacts_dir)
        for day in pd.bdate_range("2026-03-23", "2026-03-31"):
            run_tick(
                state,
                lake,
                registry,
                TickSettings(universe=["UP.US"], initial_cash=10_000.0),
                as_of=day.date(),
            )
        [last] = state.sql(
            "SELECT positions_json, total_value FROM portfolio_snapshots ORDER BY id DESC LIMIT 1"
        )
        assert json.loads(last["positions_json"])["UP.US"] > 0
        [fill] = state.sql("SELECT quantity FROM fills")
        # the order met the market a dollar below its fill
        state.execute("UPDATE fills SET arrival_price = price - 1")
    if dated_again:
        with DuckDBLake(settings.lake.path) as lake:
            lake.con.execute("DELETE FROM stock_splits WHERE ticker = 'UP.US'")
            _split(lake, "UP.US", date(2026, 3, 26), 2.0)
    # the day before the run that bought: cash alone
    _snapshot(settings.state.path, "pf_default", "2026-03-19", 10_000.0, "{}", 10_000.0)
    body = client.get(URL, headers=AUTH).json()
    adds_up(body)
    assert body["start_day"] == "2026-03-19" and body["end_day"] == "2026-03-31"
    assert body["change"] == pytest.approx(last["total_value"] - 10_000.0)
    assert body["parts"]["unexplained"] == pytest.approx(0.0, abs=0.005)
    for where in ("shares", "cash", "prices"):
        assert body["unexplained"][where] == pytest.approx(0.0, abs=0.005)
    assert body["parts"]["trades"] > 0  # bought in the period, and UP.US only rises
    assert body["parts"]["dividends"] > 0
    assert body["costs"]["slippage"] == pytest.approx(-fill["quantity"])
    assert body["parts"]["price"] == 0
    # from a day it already held them, the same rise is price
    week = client.get(URL, params={"period": "1w"}, headers=AUTH).json()
    adds_up(week)
    assert week["parts"]["price"] > 0
    assert week["parts"]["unexplained"] == pytest.approx(0.0, abs=0.005)


def test_a_late_split_and_dividend_change_no_day_they_did_not_happen(client, settings, seeded):
    """Both rows reach the lake days after their ex-date (REQ-PORT-PNL-19).
    The last day explains the change its returns row shows, with neither the
    new shares nor the cash in it."""
    split, paid = date(2026, 3, 25), date(2026, 3, 27)
    with DuckDBLake(settings.lake.path) as lake, SqliteState(settings.state.path) as state:
        after = lake.sql("SELECT * FROM prices WHERE ticker = 'UP.US' AND date >= ?", [split])
        for column in ("open", "high", "low", "close", "adj_close"):
            after[column] = after[column] / 2
        lake.upsert_prices(after[["ticker", "date", "open", "high", "low", "close", "adj_close", "volume"]])  # fmt: skip
        registry = StrategyRegistry(state=state, artifacts_dir=settings.registry.artifacts_dir)
        for day in pd.bdate_range("2026-03-23", "2026-03-31"):
            if day.date() == date(2026, 3, 31):
                _split(lake, "UP.US", split, 2.0)
                _dividend(lake, "UP.US", paid, 0.5)
            run_tick(
                state,
                lake,
                registry,
                TickSettings(universe=["UP.US"], initial_cash=10_000.0),
                as_of=day.date(),
            )
        assert state.sql("SELECT COUNT(*) AS n FROM pnl_restatements")[0]["n"] > 0
        pnl = {r.day: r.total_value for r in load_pnl(state)}
    body = client.get(URL, params={"period": "1d"}, headers=AUTH).json()
    adds_up(body)
    assert body["start_day"] == "2026-03-30" and body["end_day"] == "2026-03-31"
    assert body["start_value"] == pytest.approx(pnl[date(2026, 3, 30)])
    assert body["change"] == pytest.approx(pnl[date(2026, 3, 31)] - pnl[date(2026, 3, 30)])
    assert body["parts"]["dividends"] == 0
    assert body["parts"]["unexplained"] == pytest.approx(0.0, abs=0.005)
    assert body["parts"]["price"] == pytest.approx(body["change"], abs=0.005)


@pytest.fixture
def synced(settings, people) -> str:
    """A EUR account holding a USD share, with a buy, a dividend, a fee and a
    deposit between its two syncs."""
    path = settings.state.path
    pid = _portfolio(path, people["alice"]["id"], "Broker", kind="broker")
    with DuckDBLake(settings.lake.path) as lake:
        lake.upsert_fx_rates(
            pd.DataFrame(
                [
                    ("EUR", "USD", date(2026, 3, 2), 1.25, "test"),
                    ("EUR", "USD", date(2026, 3, 10), 1.00, "test"),
                    ("EUR", "USD", date(2026, 3, 20), 1.60, "test"),
                ],
                columns=["base_currency", "quote_currency", "observation_date", "rate", "source"],
            )
        )
    # 10 at $100 at 0.80, then 15 at $120 at 0.625. Bought 5 at $110 at 1.00
    # with a $2 fee, a $10 dividend and a EUR 100 deposit at 1.00.
    cash = 1_000.0 - 550.0 - 2.0 + 10.0 + 100.0 - 3.0
    first = _snapshot(path, pid, "2026-03-02", 1_000.0, '{"UP.US": 10}', 1_800.0, source="sync")
    last = _snapshot(
        path, pid, "2026-03-20", cash, '{"UP.US": 15}', cash + 15 * 120 * 0.625, source="sync"
    )
    with SqliteState(path) as state:
        state.execute("UPDATE portfolios SET base_currency = 'EUR' WHERE id = ?", [pid])
        for snap, qty, price in ((first, 10, 100.0), (last, 15, 120.0)):
            state.execute(
                "INSERT INTO broker_positions (snapshot_id, portfolio_id, raw_symbol, ticker,"
                " quantity, price, market_value, currency)"
                " VALUES (?, ?, 'UP', 'UP.US', ?, ?, ?, 'USD')",
                [snap, pid, qty, price, qty * price],
            )
        state.execute(
            "INSERT INTO broker_connections (id, user_id, provider, label, status, created_at, updated_at)"
            " VALUES ('bc_t', ?, 'fake', 'Fake', 'active', '2026-03-01', '2026-03-01')",
            [people["alice"]["id"]],
        )
        for i, (kind, qty, price, amount, fee, ccy, ticker) in enumerate(
            [
                ("trade", 5, 110.0, -552.0, 2.0, "USD", "UP.US"),
                ("dividend", None, None, 10.0, None, "USD", "UP.US"),
                ("deposit", None, None, 100.0, None, "EUR", None),
                ("fee", None, None, -3.0, None, "EUR", None),
            ]
        ):
            state.execute(
                "INSERT INTO broker_activities (connection_id, portfolio_id, external_account_id,"
                " provider_activity_id, kind, raw_symbol, ticker, quantity, price, amount, fee,"
                " currency, trade_date, synced_at) VALUES ('bc_t', ?, 'acc', ?, ?, ?, ?, ?, ?, ?,"
                " ?, ?, '2026-03-10', '2026-03-20')",
                [pid, f"a{i}", kind, ticker and "UP", ticker, qty, price, amount, fee, ccy],
            )
    return pid


def test_a_synced_account_in_another_currency(client, people, synced):
    body = client.get(
        URL, params={"portfolio_id": synced}, headers=people["alice"]["headers"]
    ).json()
    adds_up(body)
    parts = body["parts"]
    assert body["currency"] == "EUR"
    assert parts["price"] == pytest.approx(10 * 20 * 0.8)
    assert parts["trades"] == pytest.approx(5 * 10 * 1.0)
    assert parts["exchange_rates"] == pytest.approx(
        10 * 120 * (0.625 - 0.8) + 5 * 120 * (0.625 - 1.0)
    )
    assert parts["dividends"] == pytest.approx(10)
    assert parts["costs"] == pytest.approx(-5)
    assert body["costs"]["fees"] == pytest.approx(-2)
    assert body["costs"]["other"] == pytest.approx(-3)
    assert parts["deposits"] == pytest.approx(100)
    assert parts["unexplained"] == pytest.approx(0, abs=1e-6)
    assert body["fx_missing"] == [] and body["notes"] == []


def test_a_currency_with_no_rate_is_named_and_never_guessed(client, settings, people, synced):
    with DuckDBLake(settings.lake.path) as lake:
        lake.con.execute("DELETE FROM fx_rates")
        for table in ("fx_rate_versions", "fx_rates_versions"):
            if lake.sql(
                "SELECT 1 FROM information_schema.tables WHERE table_name = ?", [table]
            ).shape[0]:
                lake.con.execute(f"DELETE FROM {table}")
    body = client.get(
        URL, params={"portfolio_id": synced}, headers=people["alice"]["headers"]
    ).json()
    adds_up(body)
    assert body["fx_missing"] == ["USD"] and body["unpriced"] == ["UP.US"]
    assert body["parts"]["price"] == body["parts"]["exchange_rates"] == 0
    assert body["parts"]["deposits"] == pytest.approx(100)
    assert any("USD" in n for n in body["notes"])


def _deposit(path, pid: str, day: str, amount: float, currency: str) -> None:
    with SqliteState(path) as state:
        state.execute(
            "INSERT INTO broker_activities (connection_id, portfolio_id, external_account_id,"
            " provider_activity_id, kind, amount, currency, trade_date, synced_at)"
            " VALUES ('bc_t', ?, 'acc', ?, 'deposit', ?, ?, ?, '2026-03-20')",
            [pid, f"d{day}{currency}", amount, currency, day],
        )


def test_a_deposit_with_no_rate_is_never_read_as_a_gain(client, settings, people, synced):
    """The deposits that can be converted still count, and with one that
    cannot there is no gain to quote: the money would be inside it."""
    _deposit(settings.state.path, synced, "2026-03-12", 5_000.0, "JPY")
    body = client.get(
        URL, params={"portfolio_id": synced}, headers=people["alice"]["headers"]
    ).json()
    assert body["parts"]["deposits"] == pytest.approx(100)
    assert body["parts"]["total"] == pytest.approx(body["change"])
    assert body["gain"] is None
    assert body["fx_missing"] == ["JPY"]
    assert any("deposit" in n for n in body["notes"])


def test_cash_nobody_listed_is_no_deposit_and_no_gain(client, settings, people, synced):
    """REQ-LEAD-CASH-5: it stays in what is left over, and no gain is quoted
    with it inside."""
    with SqliteState(settings.state.path) as state:
        state.execute("UPDATE portfolios SET broker_connection_id = 'bc_t' WHERE id = ?", [synced])
        state.execute(
            "UPDATE portfolio_snapshots SET cash = cash + 500, total_value = total_value + 500"
            " WHERE portfolio_id = ? AND as_of LIKE '2026-03-20%'",
            [synced],
        )
    body = client.get(
        URL, params={"portfolio_id": synced}, headers=people["alice"]["headers"]
    ).json()
    assert body["parts"]["deposits"] == pytest.approx(100)
    assert body["unexplained"]["cash"] == pytest.approx(500)
    assert body["gain"] is None and body["unconfirmed"] == pytest.approx(500, abs=15)
    assert any("not confirmed as a deposit" in n for n in body["notes"])


def test_an_old_deposit_with_no_rate_does_not_touch_a_later_period(
    client, settings, people, synced
):
    _deposit(settings.state.path, synced, "2025-01-10", 5_000.0, "JPY")
    body = client.get(
        URL, params={"portfolio_id": synced}, headers=people["alice"]["headers"]
    ).json()
    adds_up(body)
    assert body["parts"]["deposits"] == pytest.approx(100)
    assert body["fx_missing"] == [] and body["notes"] == []


def test_a_trade_the_broker_never_reported_is_left_over_and_named(client, settings, people, synced):
    with SqliteState(settings.state.path) as state:
        state.execute("DELETE FROM broker_activities WHERE kind = 'trade'")
    body = client.get(
        URL, params={"portfolio_id": synced}, headers=people["alice"]["headers"]
    ).json()
    adds_up(body)
    assert body["unexplained"]["shares"] == pytest.approx(5 * 120 * 0.625)
    assert body["unexplained"]["cash"] == pytest.approx(-552)


def test_one_day_of_history_explains_nothing(client, settings, people):
    pid = _portfolio(settings.state.path, people["bob"]["id"], "New")
    headers = people["bob"]["headers"]
    empty = client.get(URL, params={"portfolio_id": pid}, headers=headers).json()
    assert empty["parts"] is None and empty["change"] is None and empty["end_day"] is None
    _snapshot(settings.state.path, pid, "2026-03-30", 5_000.0, "{}", 5_000.0)
    one = client.get(URL, params={"portfolio_id": pid}, headers=headers).json()
    assert one["parts"] is None and one["end_value"] == 5_000.0 and one["notes"]


def test_the_change_is_the_one_the_returns_table_shows(client, people, synced):
    headers = people["alice"]["headers"]
    pnl = client.get("/api/insights", params={"portfolio_id": synced}, headers=headers).json()[
        "pnl"
    ]
    for row in pnl:
        got = client.get(
            URL, params={"portfolio_id": synced, "period": row["period"]}, headers=headers
        ).json()
        assert got["change"] == row["change"], row["period"]
        assert got["start_day"] == row["start_day"], row["period"]


@pytest.mark.parametrize("who", ["bob", "vic", "ada"])
def test_other_peoples_values_are_not_found(client, people, synced, who):
    resp = client.get(URL, params={"portfolio_id": synced}, headers=people[who]["headers"])
    assert resp.status_code == 404
    assert "UP.US" not in resp.text


def test_a_row_the_broker_left_unpriced_takes_the_close_in_its_own_currency(
    client, settings, people, synced
):
    """The row says EUR, the close Stonks has is in dollars."""
    with SqliteState(settings.state.path) as state:
        state.execute(
            "UPDATE broker_positions SET price = NULL, market_value = NULL, currency = 'EUR'"
        )
    with DuckDBLake(settings.lake.path) as lake:
        lake.con.execute("UPDATE instruments SET currency = 'USD' WHERE id = 'UP.US'")
        close = lake.sql(
            "SELECT close FROM prices WHERE ticker = 'UP.US' AND date <= '2026-03-20'"
            " ORDER BY date DESC LIMIT 1"
        )["close"].iloc[0]
    body = client.get(
        URL, params={"portfolio_id": synced}, headers=people["alice"]["headers"]
    ).json()
    adds_up(body)
    [held] = body["holdings"]
    assert held["end_value"] == pytest.approx(15 * close * 0.625)


def test_a_simulated_book_says_when_it_ignores_currency(services, settings):
    """The service, without HTTP: a EUR paper book counts dollars as euros."""
    path = settings.state.path
    with DuckDBLake(settings.lake.path) as lake:
        lake.con.execute("UPDATE instruments SET currency = 'USD' WHERE id = 'UP.US'")
    with SqliteState(path) as state:
        state.execute("UPDATE portfolios SET base_currency = 'EUR' WHERE id = 'pf_default'")
    _snapshot(path, "pf_default", "2026-03-30", 0.0, '{"UP.US": 1}', 198.0)
    _snapshot(path, "pf_default", "2026-03-31", 0.0, '{"UP.US": 1}', 199.0)
    view = ValueChangeService(AppContext(settings)).explain("pf_default", "1d")
    assert view.parts is not None and view.parts.exchange_rates == 0
    assert any("one for one" in n for n in view.notes)
