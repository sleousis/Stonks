"""Whether a broker can hold a protective stop, and why not
(REQ-EXEC-DOWN-10). Every broker Stonks trades through says so itself, and
what it says matches what it does with a stop order."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from stonks.backtest.simulated_broker import SimulatedBroker
from stonks.connections.base import Capability
from stonks.connections.registry import provider_classes
from stonks.core.types import Order, Portfolio
from stonks.execution.brokers import kind_stop_support
from stonks.execution.brokers.alpaca import AlpacaBroker
from stonks.execution.brokers.base import (
    BrokerError,
    MarketOrdersOnly,
    OrderRejectedError,
    ProtectiveStopHolder,
    StopSupport,
    broker_capabilities,
    refuses_stops,
    stop_support_of,
)
from stonks.execution.brokers.etoro.broker import EtoroBroker
from stonks.execution.brokers.ibkr.broker import IbkrBroker
from stonks.production.live.stop_support import provider_stop_support
from tests.fakes.etoro_server import FakeEtoro
from tests.unit.test_etoro_broker import broker as etoro

GREEK = Path(__file__).parents[2] / "web/src/app/core/i18n/el.json"

STOP = Order(
    client_id="e1:stop",
    ticker="AAPL.US",
    side="sell",
    quantity=2.0,
    order_type="stop",
    stop_price=90.0,
    time_in_force="gtc",
)


def test_etoro_says_it_cannot_hold_a_stop_and_refuses_one():
    broker = etoro(FakeEtoro())
    support = stop_support_of(broker)
    assert support is EtoroBroker.stop_support
    assert support is not None and support.broker == "eToro" and support.holds is False
    assert "market orders" in support.why_not
    assert support.sentence.startswith("Stonks cannot place a protective stop at eToro: ")
    with pytest.raises(OrderRejectedError):
        broker.place_order(STOP)
    assert refuses_stops(broker) is support


def test_alpaca_says_it_cannot_hold_a_stop_and_refuses_one():
    broker = AlpacaBroker(object())
    support = stop_support_of(broker)
    assert support is not None and (support.broker, support.holds) == ("Alpaca", False)
    with pytest.raises(BrokerError, match="stop"):
        broker.place_order(STOP)


def test_ibkr_holds_stops_and_has_nothing_to_explain():
    support = IbkrBroker.stop_support
    assert (support.broker, support.holds, support.sentence) == ("Interactive Brokers", True, None)
    assert "stops" in broker_capabilities(_Says(support))


class _Says:
    def __init__(self, support: StopSupport) -> None:
        self.stop_support = support


def test_a_broker_that_says_nothing_is_never_taken_for_one_that_holds():
    """The simulated book keeps its stops in the ledger, so it says nothing."""
    for silent in (None, object(), SimulatedBroker(Portfolio(cash=1.0))):
        assert stop_support_of(silent) is None
        assert refuses_stops(silent) is None
        assert not isinstance(silent, ProtectiveStopHolder)
        assert "stops" not in broker_capabilities(silent)
    assert "stops" not in broker_capabilities(_Says(StopSupport("X", False, "it has none")))


def test_a_refusal_needs_its_reason():
    with pytest.raises(ValueError, match="why"):
        StopSupport("X", holds=False)


def test_every_provider_that_trades_says_whether_it_holds_stops():
    """The going-live check reads the provider's word without opening it, so
    a new trading provider must say it (and under its own name)."""
    trading = {n: c for n, c in provider_classes().items() if Capability.TRADE in c.capabilities}
    assert {"etoro", "ibkr"} <= set(trading)
    for name, cls in trading.items():
        support = cls.stop_support
        assert support is not None, f"{name} trades but does not say whether it holds stops"
        assert support.broker == cls.display_name
    assert trading["etoro"].stop_support is EtoroBroker.stop_support
    assert trading["ibkr"].stop_support is IbkrBroker.stop_support


def test_a_broker_of_market_orders_only_never_claims_to_hold_a_stop():
    assert issubclass(EtoroBroker, object) and EtoroBroker.market_orders_only
    assert isinstance(etoro(FakeEtoro()), MarketOrdersOnly)
    assert EtoroBroker.stop_support.holds is False


@pytest.mark.parametrize(
    ("kind", "holds"), [("ibkr", True), ("alpaca", False), ("simulated", None)]
)
def test_the_system_broker_answers_without_being_opened(kind, holds):
    support = kind_stop_support(kind)
    assert (None if support is None else support.holds) is holds


def test_the_console_says_every_reason_in_greek():
    """The sentence comes from here, so a new broker or a new wording needs
    its Greek: alone, and as the gate says it."""
    greek = json.loads(GREEK.read_text(encoding="utf-8"))
    said = [provider_stop_support(n) for n in (*provider_classes(), "csv") if "fake" not in n]
    said += [s for kind in ("ibkr", "alpaca") if (s := kind_stop_support(kind))]
    sentences = {s.sentence for s in said if s.sentence}
    assert len(sentences) >= 5
    way = (
        ". Accept in writing that positions have no stop while Stonks is off, or use a broker"
        " where Stonks can place one"
    )
    missing = [text for s in sorted(sentences) for text in (s, s + way) if text not in greek]
    assert missing == []
