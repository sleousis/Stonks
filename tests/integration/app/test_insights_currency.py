"""Insights of a book in several currencies: every sum, weight and risk
figure is in the portfolio's base currency (REQ-PORT-PNL-18)."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta

import pandas as pd
import pytest

from stonks.accounts import PortfolioRepository, Role
from stonks.accounts.models import DEFAULT_OWNER_ID
from stonks.accounts.scope import Scope
from stonks.auth.principal import Principal
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState

TODAY = datetime.now(UTC).date()
#: Dollars per unit: 1 EUR is 1.25 USD, 200 JPY are 1.25 USD.
USD_PER = {"EUR": 1.25, "JPY": 0.00625, "GBP": 1.5}
#: (ticker, currency the lake quotes it in, sector, close)
LISTED = [
    ("AAPL.US", "USD", "Technology", 200.0),
    ("7203.TSE", "JPY", "Autos", 3_000.0),
    ("VOD.LSE", "GBX", "Telecoms", 80.0),
]


def _rates(settings, per: dict[str, float], day: date = TODAY) -> None:
    with DuckDBLake(settings.lake.path) as lake:
        lake.upsert_fx_rates(
            pd.DataFrame(
                [
                    {
                        "base_currency": code,
                        "quote_currency": "USD",
                        "observation_date": day,
                        "rate": rate,
                        "source": "fake",
                    }
                    for code, rate in per.items()
                ]
            )
        )


@pytest.fixture
def lake_rows(settings, seeded):
    """Three listings in three currencies, with a close today."""
    with DuckDBLake(settings.lake.path) as lake:
        for ticker, currency, sector, close in LISTED:
            lake.con.execute(
                "INSERT INTO instruments (id, asset_class, sector, currency)"
                " VALUES (?, 'equity', ?, ?)",
                [ticker, sector, currency],
            )
            lake.con.execute(
                "INSERT INTO bars (ticker, timestamp, interval, open, high, low, close,"
                " adj_close, volume) VALUES (?, ?, '1d', ?, ?, ?, ?, ?, 1000)",
                [ticker, datetime.combine(TODAY, datetime.min.time()), *[close] * 5],
            )
    return settings


def _book(
    settings, base: str, cash: float, held: dict[str, float], owner: str = DEFAULT_OWNER_ID
) -> str:
    with SqliteState(settings.state.path) as state:
        scope = Scope(user_id=owner, role=Role.TRADER)
        pid = PortfolioRepository(state).create(scope, name=f"{base} book", kind="simulated").id
        state.execute("UPDATE portfolios SET base_currency = ? WHERE id = ?", [base, pid])
        state.execute(
            "INSERT INTO portfolio_snapshots (taken_at, as_of, cash, positions_json, total_value,"
            " portfolio_id, source) VALUES (?, ?, ?, ?, ?, ?, 'tick')",
            [f"{TODAY}T21:00:00+00:00", TODAY.isoformat(), cash, json.dumps(held), cash, pid],
        )
    return pid


def _weights(slices) -> dict[str, float]:
    return {s.key: s.weight for s in slices}


#: 10,000 EUR cash, 10,000 USD (8,000 EUR) of Apple and 1,500,000 JPY
#: (7,500 EUR) of Toyota: 25,500 EUR.
HELD = {"AAPL.US": 50.0, "7203.TSE": 500.0}


@pytest.fixture
def mixed(lake_rows) -> str:
    _rates(lake_rows, USD_PER)
    return _book(lake_rows, "EUR", 10_000.0, HELD)


def test_every_weight_is_a_share_of_the_value_in_the_base_currency(services, mixed):
    view = services.insights.insights(mixed)
    assert view.currency == "EUR"
    assert view.total_value == pytest.approx(25_500.0)
    assert view.total_value_base == pytest.approx(25_500.0)
    want = {"cash": 10_000 / 25_500, "Technology": 8_000 / 25_500, "Autos": 7_500 / 25_500}
    assert _weights(view.allocation.sector) == pytest.approx(want)
    assert _weights(view.allocation.currency) == pytest.approx(
        {"EUR": want["cash"], "USD": want["Technology"], "JPY": want["Autos"]}
    )
    assert view.exposure.long_value == pytest.approx(15_500.0)
    assert view.exposure.gross == pytest.approx(15_500 / 25_500)
    assert view.risk.concentration.largest == "AAPL.US"
    assert view.risk.concentration.top_weight == pytest.approx(8_000 / 15_500)


def test_look_through_reads_the_same_values(services, mixed):
    view = services.insights.look_through(mixed)
    assert view.currency == "EUR" and view.total_value == pytest.approx(25_500.0)
    values = {n.key: n.value for n in view.look_through.names}
    assert values == pytest.approx({"AAPL.US": 8_000.0, "7203.TSE": 7_500.0})


def test_the_portfolio_weights_use_the_base_currency(services, mixed):
    view = services.portfolio.current(mixed)
    weights = {p.ticker: p.weight for p in view.positions}
    assert weights == pytest.approx({"AAPL.US": 8_000 / 25_500, "7203.TSE": 7_500 / 25_500})
    assert {p.ticker: p.market_value for p in view.positions} == pytest.approx(
        {"AAPL.US": 10_000.0, "7203.TSE": 1_500_000.0}
    )  # each still in its own currency


def test_a_currency_with_no_rate_is_left_out_and_named(services, lake_rows):
    _rates(lake_rows, {"EUR": 1.25})
    pid = _book(lake_rows, "EUR", 10_000.0, {**HELD, "GONE.US": 1.0})
    view = services.insights.insights(pid)
    assert view.total_value == pytest.approx(18_000.0)
    assert view.total_value_base is None and view.fx_missing == ["JPY"]
    assert view.unconverted == ["7203.TSE"] and view.unpriced == ["GONE.US"]
    assert _weights(view.allocation.sector) == pytest.approx(
        {"cash": 10_000 / 18_000, "Technology": 8_000 / 18_000}
    )
    assert view.risk.concentration.holdings == 1
    note = "JPY holdings are left out of the EUR total until an exchange rate is loaded."
    assert note in view.notes
    through = services.insights.look_through(pid)
    assert through.unconverted == ["7203.TSE"] and note in through.notes
    weights = {p.ticker: p.weight for p in services.portfolio.current(pid).positions}
    assert weights == {
        "AAPL.US": pytest.approx(8_000 / 18_000),
        "7203.TSE": None,
        "GONE.US": None,
    }


def test_an_old_rate_is_used_and_dated(services, lake_rows):
    old = TODAY - timedelta(days=30)
    _rates(lake_rows, USD_PER, old)
    pid = _book(lake_rows, "EUR", 10_000.0, HELD)
    view = services.insights.insights(pid)
    assert view.total_value == pytest.approx(25_500.0)
    assert view.fx_as_of == old and view.fx_stale_day == old
    assert services.insights.look_through(pid).fx_stale_day == old


@pytest.mark.parametrize("base", ["GBP", "EUR"])
def test_a_london_holding_counts_in_pounds(services, lake_rows, base):
    _rates(lake_rows, USD_PER)
    pid = _book(lake_rows, base, 0.0, {"VOD.LSE": 1_000.0})  # 80p each: 800 GBP
    view = services.insights.insights(pid)
    assert view.total_value == pytest.approx({"GBP": 800.0, "EUR": 960.0}[base])
    assert [s.key for s in view.allocation.currency] == ["GBP"]


def _synced(settings, base: str, rows: list[tuple]) -> str:
    """A synced account: (symbol, ticker, quantity, price, value, currency)."""
    pid = _book(settings, base, 100.0, {})
    with SqliteState(settings.state.path) as state:
        state.execute(
            "UPDATE portfolio_snapshots SET source = 'sync' WHERE portfolio_id = ?", [pid]
        )
        snap = state.sql("SELECT id FROM portfolio_snapshots WHERE portfolio_id = ?", [pid])
        for row in rows:
            state.execute(
                "INSERT INTO broker_positions (snapshot_id, portfolio_id, raw_symbol, ticker,"
                " quantity, price, market_value, currency) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                [snap[0]["id"], pid, *row],
            )
    return pid


def test_a_synced_account_converts_each_row_from_its_own_currency(services, lake_rows):
    """The broker's own code counts (pence too), and a row the broker did
    not price takes the latest close in the currency of that close."""
    _rates(lake_rows, USD_PER)
    pid = _synced(
        lake_rows,
        "EUR",
        [
            ("AAPL", "AAPL.US", 5, 200.0, 1_000.0, "usd"),
            ("VOD", "VOD.LSE", 1_000, 80.0, 80_000.0, "GBp"),
            ("BT", None, 1_000, 120.0, 120_000.0, "GBX"),
            ("7203", "7203.TSE", 100, None, None, None),
        ],
    )
    view = services.insights.insights(pid)
    values = {s.key: s.value for s in view.allocation.ticker}
    assert values == pytest.approx(
        {"cash": 100.0, "AAPL.US": 800.0, "VOD.LSE": 960.0, "BT": 1_440.0, "7203.TSE": 1_500.0}
    )


def test_a_row_the_broker_did_not_price_is_never_read_as_pence(services, lake_rows):
    _rates(lake_rows, USD_PER)
    pid = _synced(lake_rows, "GBP", [("VOD", "VOD.LSE", 1_000, None, None, "GBP")])
    assert services.insights.insights(pid).total_value == pytest.approx(900.0)  # 80p, not 80


# ---- the admin totals ----------------------------------------------------------------


@pytest.fixture
def admin() -> Principal:
    return Principal.create(
        user_id=DEFAULT_OWNER_ID,
        kind="human",
        role=Role.ADMIN,
        scopes=["read", "admin"],
        mfa_fresh=True,
        via="session",
    )


def test_the_admin_totals_add_books_in_one_currency(services, lake_rows, admin):
    _rates(lake_rows, USD_PER)
    before = services.insights.totals(admin)
    base = {s.key: s.value for s in before.asset_class}
    _book(lake_rows, "GBP", 1_000.0, {"AAPL.US": 10.0})  # 1,000 GBP and 2,000 USD
    after = services.insights.totals(admin)
    now = {s.key: s.value for s in after.asset_class}
    assert after.currency == "EUR"
    assert now["cash"] - base["cash"] == pytest.approx(1_200.0)
    assert now["equity"] - base["equity"] == pytest.approx(1_600.0)
    assert after.paper.total_value - before.paper.total_value == pytest.approx(2_800.0)
    assert now["cash"] + now["equity"] == pytest.approx(after.paper.total_value)


def test_the_admin_totals_leave_out_and_name_what_has_no_rate(services, lake_rows, admin):
    _rates(lake_rows, {"EUR": 1.25})
    before = {s.key: s.value for s in services.insights.totals(admin).asset_class}
    _book(lake_rows, "GBP", 1_000.0, {})  # the whole book
    _book(lake_rows, "EUR", 100.0, {"7203.TSE": 1.0})  # one holding of it
    view = services.insights.totals(admin)
    now = {s.key: s.value for s in view.asset_class}
    assert now["cash"] - before["cash"] == pytest.approx(100.0)
    assert now["equity"] == pytest.approx(before["equity"])
    assert view.fx_missing == ["GBP", "JPY"]
