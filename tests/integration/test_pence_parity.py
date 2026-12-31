"""A strategy buys the same shares whether the lake keeps a price in pence or
in pounds (REQ-LAB-DATA-15). Each one here compares a price it read from the
bars, such as a stop or a daily range, with the book's cash in pounds."""

from __future__ import annotations

from datetime import date

import pytest

from stonks.backtest.engine import BacktestConfig, Backtester
from stonks.backtest.simulated_broker import SimulatedBroker
from stonks.core.types import Portfolio
from stonks.strategies.examples.investments_swing import InvestmentsSwing
from stonks.strategies.examples.stocks_on_the_move import StocksOnTheMove
from tests.unit.test_investments_swing_golden import PARAMS, TICKERS, build_lake

STRATEGIES = {
    "stocks_on_the_move": lambda: StocksOnTheMove({"index_ticker": "", "top_fraction": 1.0}),
    "swing_classic": lambda: InvestmentsSwing(dict(PARAMS)),
    "swing_playbook": lambda: InvestmentsSwing({**PARAMS, "rule_preset": "playbook"}),
}


@pytest.fixture(scope="module")
def lakes(tmp_path_factory):
    found = {}
    for currency in ("GBP", "GBX"):
        lake = build_lake(tmp_path_factory.mktemp(currency) / "lake.duckdb")
        lake.con.execute(
            "UPDATE instruments SET currency = ? WHERE id = ANY(?)", [currency, list(TICKERS)]
        )
        if currency == "GBX":
            lake.con.execute(
                "UPDATE bars SET open = open * 100, high = high * 100, low = low * 100,"
                " close = close * 100, adj_close = adj_close * 100 WHERE ticker = ANY(?)",
                [list(TICKERS)],
            )
        found[currency] = lake
    yield found
    for lake in found.values():
        lake.close()


@pytest.mark.parametrize("name", STRATEGIES)
def test_pence_and_pounds_buy_the_same_shares(lakes, name):
    def fills(lake):
        broker = SimulatedBroker(Portfolio(cash=10_000.0, positions={}))
        config = BacktestConfig(
            start=date(2025, 3, 3), end=date(2025, 10, 31), universe=list(TICKERS)
        )
        report = Backtester([STRATEGIES[name]()], broker, lake, config).run()
        assert report.currency == "GBP"
        return broker.fills

    pounds, pence = fills(lakes["GBP"]), fills(lakes["GBX"])
    assert pounds, "the strategy never traded, so this proves nothing"

    def what(found):
        return [(f.filled_at, f.ticker, f.side) for f in found]

    assert what(pence) == what(pounds)
    assert [f.quantity for f in pence] == pytest.approx([f.quantity for f in pounds], rel=1e-6)
    assert [f.price for f in pence] == pytest.approx([f.price for f in pounds], rel=1e-6)
