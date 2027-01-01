"""The ``Broker`` contract for a holding Stonks does not cover: every
adapter still reads the account, keeps the covered holdings and never
passes the other one off as one of our tickers."""

from __future__ import annotations

from collections.abc import Callable

import pytest

from stonks.core.protocols import Broker
from stonks.execution.brokers.alpaca import AlpacaBroker
from stonks.execution.brokers.ibkr.broker import IbkrBroker
from tests.fakes.etoro_server import FakeEtoro
from tests.fakes.ib_gateway import AAPL, FakeIbGateway, stock
from tests.unit.test_alpaca_broker import FakeClient
from tests.unit.test_etoro_broker import broker as etoro_broker


def _alpaca() -> Broker:
    client = FakeClient()
    client.positions = [
        {"symbol": "AAPL", "qty": "5", "side": "long", "asset_class": "us_equity"},
        {"symbol": "AAPL270115C00100000", "qty": "1", "side": "long", "asset_class": "us_option"},
    ]
    return AlpacaBroker(client)


def _ibkr() -> Broker:
    gateway = FakeIbGateway()
    gateway.set_position(AAPL, 5)
    gateway.set_position(stock(4321, "7203", currency="JPY", primary="TSEJ"), 1)
    gateway.set_values(NetLiquidation="1000", TotalCashValue="1000")
    return IbkrBroker(gateway, mode="paper")


def _etoro() -> Broker:
    fake = FakeEtoro()
    fake.add_position(1001, 5, 150.0)
    fake.add_position(1, 1, 1.1, settlement=0)
    return etoro_broker(fake)


@pytest.mark.parametrize("make", [_alpaca, _ibkr, _etoro])
def test_an_uncovered_holding_never_costs_the_rest_of_the_account(make: Callable[[], Broker]):
    portfolio = make().fetch_portfolio()
    assert portfolio.cash > 0
    assert portfolio.positions["AAPL.US"] == 5
    others = set(portfolio.positions) - {"AAPL.US"}
    assert not any(t.endswith((".US", ".CC")) for t in others)
