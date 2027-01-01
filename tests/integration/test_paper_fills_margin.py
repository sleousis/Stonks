"""A paper book on margin sizes its buys on everything it holds: a holding
with no order that day, or with no bar that day, keeps its last price."""

from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from stonks.backtest.simulated_broker import SimulatedBroker
from stonks.core.corporate_actions import CorporateActions, Split
from stonks.core.types import Order, Portfolio
from stonks.execution.borrow import BorrowQuote, FlatBorrow
from stonks.execution.margin import RegTMargin
from stonks.production.paper_fills import WorkingOrder, sweep_orders
from stonks.store.lake import DuckDBLake

WED, THU, FRI = date(2026, 3, 18), date(2026, 3, 19), date(2026, 3, 20)


def _bars(ticker: str, days: list[date], price: float = 100.0) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "ticker": ticker,
            "date": days,
            "open": price,
            "high": price,
            "low": price,
            "close": price,
            "adj_close": price,
            "volume": 1_000_000.0,
        }
    )


@pytest.fixture
def lake(tmp_path):
    lake = DuckDBLake(tmp_path / "lake.duckdb")
    lake.migrate()
    lake.upsert_prices(_bars("Y.US", [WED, THU, FRI]))
    yield lake
    lake.close()


def _margin_broker(portfolio: Portfolio) -> SimulatedBroker:
    free = FlatBorrow(overrides={t: BorrowQuote("easy", 0.0) for t in ("X.US", "Y.US")})
    return SimulatedBroker(portfolio, margin=RegTMargin(), borrow=free, allow_short=True)


def _buy_y(lake, portfolio: Portfolio, quantity: float, make_broker=_margin_broker, **kw) -> float:
    """What a buy of Y decided on Wednesday fills at Thursday's open."""
    order = Order("b1", "Y.US", "buy", quantity)
    [outcome] = sweep_orders(
        lake,
        portfolio,
        [WorkingOrder(order=order, decided_on=WED)],
        as_of=FRI,
        make_broker=make_broker,
        **kw,
    )
    return outcome.fill.quantity if outcome.fill is not None else 0.0


# Reg T ties up half of a position's value, so at 100 a share each 50 of
# room buys one.
@pytest.mark.parametrize(
    ("cash", "held", "asked", "filled"),
    [
        # short 100: equity 10,000, 5,000 tied up, 5,000 free
        (20_000.0, -100.0, 400.0, 100.0),
        # long 100: equity 11,000, 5,000 tied up, 6,000 free
        (1_000.0, 100.0, 50.0, 50.0),
        # long 300 on a loan of 5,000: equity 25,000, 15,000 tied up
        (-5_000.0, 300.0, 50.0, 50.0),
    ],
)
@pytest.mark.parametrize("x_days", [[WED, THU, FRI], [WED, FRI], [WED]])
def test_a_holding_without_an_order_counts_at_its_price(lake, cash, held, asked, filled, x_days):
    lake.upsert_prices(_bars("X.US", x_days))
    portfolio = Portfolio(cash=cash, positions={"X.US": held})
    assert _buy_y(lake, portfolio, asked) == pytest.approx(filled)


def test_the_last_price_of_a_holding_counts_in_the_shares_of_the_day(lake):
    # Short 100 at 100 split 2 for 1 on Thursday, a day without a bar of X:
    # the 200 shares count at 50, not at 100.
    lake.upsert_prices(_bars("X.US", [WED]))
    portfolio = Portfolio(cash=20_000.0, positions={"X.US": -200.0})
    actions = CorporateActions.from_events([Split("X.US", THU, 2.0)])
    assert _buy_y(lake, portfolio, 400.0, actions=actions) == pytest.approx(100.0)


def test_a_cash_book_reads_no_other_prices(lake, monkeypatch):
    # only a book on margin borrows against what it holds
    def refuse(*args, **kwargs):
        raise AssertionError("a cash book needs no prices of its holdings")

    monkeypatch.setattr("stonks.production.paper_fills.load_prices", refuse)
    portfolio = Portfolio(cash=1_000.0, positions={"X.US": 100.0})
    assert _buy_y(lake, portfolio, 50.0, make_broker=SimulatedBroker) == pytest.approx(10.0)
