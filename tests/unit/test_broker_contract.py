"""What every broker adapter owes its callers, whichever vendor is behind it.

Each case runs against every adapter over its fake, so a new adapter that
breaks the contract fails here and not in a trading day.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import pytest

from stonks.core.types import Order
from stonks.execution.brokers.alpaca import MAX_CLIENT_ORDER_ID_LEN, AlpacaBroker
from stonks.execution.brokers.base import (
    BrokerError,
    OrderRejectedError,
    UnsupportedTickerError,
)
from stonks.execution.brokers.ibkr.broker import IbkrBroker
from tests.fakes.etoro_server import FakeEtoro
from tests.fakes.ib_gateway import FakeIbGateway
from tests.unit.test_alpaca_broker import FakeClient, raw_order
from tests.unit.test_etoro_broker import broker as etoro_broker


@dataclass
class Adapter:
    broker: Any
    #: How many orders the vendor was sent.
    sent: Callable[[], int]


def alpaca() -> Adapter:
    client = FakeClient()
    broker = AlpacaBroker(client, retry_backoff_seconds=0.0, sleep=lambda s: None)
    return Adapter(broker, lambda: len(client.submitted))


def ibkr() -> Adapter:
    gateway = FakeIbGateway()
    gateway.set_values(NetLiquidation="100000", TotalCashValue="50000")
    return Adapter(IbkrBroker(gateway, mode="paper"), lambda: len(gateway.sent))


def etoro() -> Adapter:
    fake = FakeEtoro()
    return Adapter(etoro_broker(fake), lambda: len(fake.orders) + len(fake.close_orders))


ADAPTERS = {"alpaca": alpaca, "ibkr": ibkr, "etoro": etoro}


@pytest.fixture(params=sorted(ADAPTERS))
def adapter(request) -> Adapter:
    return ADAPTERS[request.param]()


def buy(**kw) -> Order:
    kw.setdefault("client_id", "c-1")
    kw.setdefault("ticker", "AAPL.US")
    kw.setdefault("quantity", 1.0)
    return Order(side="buy", decision_price=200.0, **kw)


# ---- a refusal is a refusal -------------------------------------------------------------


@pytest.mark.parametrize(
    "order",
    [
        buy(ticker="NOPE.US"),
        buy(ticker="EURUSD.FOREX"),
        buy(ticker="ABC.NOWHERE"),
        buy(order_type="stop"),
    ],
    ids=["unlisted", "currency", "unknown market", "stop without a price"],
)
def test_an_order_that_cannot_go_out_is_refused_and_not_sent(adapter, order):
    """Any other error reads as "it may be at the broker", and the book then
    waits for a reconciliation that has nothing to find."""
    with pytest.raises(OrderRejectedError):
        adapter.broker.place_order(order)
    assert adapter.sent() == 0


def test_a_ticker_the_broker_lacks_is_a_refusal_and_still_a_value_error():
    assert issubclass(UnsupportedTickerError, OrderRejectedError)
    assert issubclass(UnsupportedTickerError, BrokerError)
    assert issubclass(UnsupportedTickerError, ValueError)


def test_an_order_id_alpaca_cannot_hold_is_refused():
    made = alpaca()
    with pytest.raises(OrderRejectedError, match="client_id longer"):
        made.broker.place_order(buy(client_id="x" * (MAX_CLIENT_ORDER_ID_LEN + 1)))
    assert made.sent() == 0


def test_an_order_alpaca_holds_is_never_read_as_refused():
    """An order in an instrument we have no ticker for keeps Alpaca's symbol:
    it is there, so reading it back must not raise a refusal."""
    client = FakeClient()
    client.orders["c-1"] = raw_order("c-1", symbol="AAPL240119C00100000")
    broker = AlpacaBroker(client, retry_backoff_seconds=0.0, sleep=lambda s: None)
    state = broker.get_order_state("c-1")
    assert state is not None and state.ticker == "AAPL240119C00100000"
