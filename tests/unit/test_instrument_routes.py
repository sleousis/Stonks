"""The broker route and the trading hours of an instrument, one check for a
manual order and an order the assistant suggests (CHAT-SAFE-11,
REQ-EXEC-MAN-16). No broker is opened."""

from __future__ import annotations

import pytest

from stonks.execution.brokers.ibkr.contracts import MARKETS
from stonks.execution.instrument_routes import route_refusal
from stonks.production.manual import ManualOrderRefused, place_manual_order
from tests.unit import test_manual_orders as base
from tests.unit.test_manual_orders import NOW, WorkingBroker, _book, _order

# the fixtures of the main manual order tests
lake, state, owner, portfolio_id, tick = (
    base.lake, base.state, base.owner, base.portfolio_id, base.tick,
)  # fmt: skip


@pytest.mark.parametrize(
    ("route", "ticker"),
    [
        (None, "WHATEVER.ZZ"),  # simulated money has no route
        ("ibkr", "AAPL.US"),
        ("ibkr", "BRK-B.US"),
        ("alpaca", "BTC-USD.CC"),
        ("etoro", "VOD.LSE"),
        ("some_new_provider", "AAPL.US"),  # its adapter decides
    ],
)
def test_an_instrument_the_route_can_name_passes(route, ticker):
    assert route_refusal(route, ticker) is None


@pytest.mark.parametrize(
    ("route", "ticker", "broker"),
    [
        ("ibkr", "BTC-USD.CC", "Interactive Brokers"),
        ("ibkr", "NOSUFFIX", "Interactive Brokers"),
        ("alpaca", "SAP.XETRA", "Alpaca"),
        ("etoro", "7203.TSE", "eToro"),
    ],
)
def test_an_instrument_the_route_cannot_name_says_which_broker(route, ticker, broker):
    assert route_refusal(route, ticker) == f"{ticker} cannot be traded at {broker} through Stonks"


def test_a_pinned_etoro_ticker_passes_the_route():
    assert "cannot be traded" in str(route_refusal("etoro", "NESN.SW"))
    assert route_refusal("etoro", "NESN.SW", pinned={"nesn.sw"}) is None


def test_an_exchange_with_no_known_hours_is_refused():
    why = route_refusal("some_new_provider", "ABC.ZZ")
    assert why is not None and "does not know the trading hours of ABC.ZZ" in why
    # crypto trades around the clock whatever its suffix
    assert route_refusal("some_new_provider", "ABC.ZZ", "crypto") is None


def test_an_imported_portfolio_has_no_route():
    assert "imported statements" in str(route_refusal("csv", "AAPL.US"))


def test_every_ibkr_market_has_hours():
    assert [s for s in MARKETS if route_refusal("ibkr", f"ABC.{s}") is not None] == []


def test_a_manual_order_down_a_route_that_cannot_trade_it_is_refused_on_the_ticker(
    state, lake, tick, portfolio_id, owner
):
    book = _book(portfolio_id, owner, broker=WorkingBroker(), route="alpaca")
    with pytest.raises(ManualOrderRefused, match="cannot be traded at Alpaca") as caught:
        place_manual_order(
            state, lake, _order(portfolio_id, owner, ticker="SAP.XETRA"), book, tick, now=NOW,
            preview=True,
        )  # fmt: skip
    assert caught.value.field == "ticker"
