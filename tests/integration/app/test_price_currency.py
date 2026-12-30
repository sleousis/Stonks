"""Every price and amount names its currency (REQ-UX-MONEY-10): orders,
fills, trade costs, charts, model books, backtests and price alerts carry
the instrument's currency, and never a guessed dollar."""

from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from stonks.app.charts import ChartService
from stonks.app.errors import ValidationError
from stonks.app.lab import BacktestRequest, StrategyRef
from stonks.app.price_currency import model_book_currencies
from stonks.app.tca import TcaService
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState

BUY_AND_HOLD = "stonks.strategies.examples.buy_and_hold:BuyAndHold"


def _quote_in(settings, ticker: str, currency: str | None) -> None:
    lake = DuckDBLake(settings.lake.path)
    lake.con.execute("UPDATE instruments SET currency = ? WHERE id = ?", [currency, ticker])
    lake.close()


def _book_in(settings, currency: str) -> None:
    with SqliteState(settings.state.path) as state:
        state.execute("UPDATE portfolios SET base_currency = ? WHERE id = 'pf_default'", [currency])


def _decide(settings, seeded, ticker: str) -> None:
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO shadow_decisions (tick_id, strategy_id, as_of, ticker, side, quantity,"
            " price, status, created_at) VALUES (?, ?, '2026-03-20', ?, 'buy', 1, 50, 'filled',"
            " '2026-03-20T00:00:00+00:00')",
            [seeded["tick_id"], seeded["shadow_id"], ticker],
        )


def _orders(services):
    return services.orders.orders(limit=50, offset=0, portfolio_id="pf_default").items


def _fills(services):
    return services.orders.fills(limit=50, offset=0, portfolio_id="pf_default").items


def test_orders_fills_and_costs_are_in_the_instruments_currency(settings, seeded, services):
    _quote_in(settings, "UP.US", "EUR")
    _book_in(settings, "USD")
    orders, fills = _orders(services), _fills(services)
    journal = TcaService(services.context).journal("pf_default").items
    assert orders and fills and journal
    assert {o.currency for o in orders} == {"EUR"}
    assert {f.currency for f in fills} == {"EUR"}
    assert {e.currency for e in journal} == {"EUR"}


def test_pence_are_shown_as_the_pounds_production_trades_in(settings, seeded, services):
    _quote_in(settings, "UP.US", "GBX")
    assert {o.currency for o in _orders(services)} == {"GBP"}


def test_an_instrument_with_no_currency_trades_in_the_portfolios(settings, seeded, services):
    _quote_in(settings, "UP.US", None)
    _book_in(settings, "CHF")
    assert {o.currency for o in _orders(services)} == {"CHF"}


def test_a_lake_that_does_not_open_leaves_the_currency_unknown(services, seeded, monkeypatch):
    def broken():
        raise RuntimeError("busy")

    monkeypatch.setattr(services.context, "lake", broken)
    orders = _orders(services)
    assert orders and {o.currency for o in orders} == {None}


def test_a_chart_names_the_unit_of_its_bars_and_fills(settings, seeded, services):
    _quote_in(settings, "UP.US", "GBX")
    chart = ChartService(services.context).chart("UP.US", portfolio_id="pf_default")
    assert chart.currency == "GBX"  # bars as the lake keeps them
    assert chart.fills and {f.currency for f in chart.fills} == {"GBP"}


def test_a_model_book_has_a_currency_only_while_its_instruments_share_one(
    settings, seeded, services
):
    sid = seeded["shadow_id"]
    _quote_in(settings, "UP.US", "EUR")
    _quote_in(settings, "DOWN.US", "USD")
    _decide(settings, seeded, "UP.US")
    with SqliteState(settings.state.path) as state:
        assert model_book_currencies(services.context, state, [sid]) == {sid: "EUR"}
        assert model_book_currencies(services.context, state, ["none"]) == {}
    (decision,) = services.operations.shadow_decisions(ticker="UP.US", limit=5, offset=0).items[:1]
    assert decision.currency == "EUR"
    summaries = services.operations.shadow_pnl_summaries(limit=50, offset=0).items
    assert {s.currency for s in summaries if s.strategy_id == sid} == {"EUR"}
    _decide(settings, seeded, "DOWN.US")
    with SqliteState(settings.state.path) as state:
        assert model_book_currencies(services.context, state, [sid]) == {}


def _backtest(services):
    return services.lab.run_backtest(
        BacktestRequest(
            strategy=StrategyRef(class_path=BUY_AND_HOLD),
            universe=["UP.US", "DOWN.US"],
            start=date(2025, 10, 1),
            end=date(2026, 4, 1),
        )
    )


def test_a_backtest_names_the_currency_of_its_basket(settings, seeded, services):
    _quote_in(settings, "UP.US", "EUR")
    _quote_in(settings, "DOWN.US", "EUR")
    result = _backtest(services)
    assert (result.currency, result.converted_from) == ("EUR", [])


def test_a_backtest_of_two_currencies_needs_rates_and_names_the_one_it_kept(
    settings, seeded, services
):
    """REQ-LAB-DATA-15: refused while the rates are missing, then converted."""
    _quote_in(settings, "UP.US", "EUR")
    _quote_in(settings, "DOWN.US", "USD")
    with pytest.raises(ValidationError, match="no USD to EUR rate"):
        _backtest(services)
    lake = DuckDBLake(settings.lake.path)
    for day in pd.bdate_range("2025-09-24", "2026-04-01"):
        lake.con.execute(
            "INSERT INTO fx_rates (base_currency, quote_currency, observation_date, rate, source)"
            " VALUES ('EUR', 'USD', ?, 1.25, 'test')",
            [day.date()],
        )
    lake.close()
    result = _backtest(services)
    assert (result.currency, result.converted_from) == ("EUR", ["USD"])
