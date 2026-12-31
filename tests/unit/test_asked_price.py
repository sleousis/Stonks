"""What an order asked for, apart from the price band's limit (REQ-EXEC-ORD-16)."""

from __future__ import annotations

import json
from dataclasses import replace

import pytest

from stonks.core.types import Order
from stonks.production.asked_price import AskedPrice, asked_price, with_asked


def _asked(order_type="limit", limit=98.01, *, ticker="AAA.US", tick=None, context=None):
    return asked_price(order_type, limit, ticker=ticker, tick_id=tick, context=context)


def test_a_market_order_by_hand_stays_a_market_order():
    context = json.dumps({"asked": {"order_type": "market", "limit_price": None}})
    assert _asked(context=context) == AskedPrice("market", None, 98.01)


def test_a_limit_the_band_tightened_shows_both_prices():
    context = {"asked": {"order_type": "limit", "limit_price": 120.0}}
    assert _asked(context=context) == AskedPrice("limit", 120.0, 98.01)


def test_a_limit_left_as_asked_names_no_other_price():
    context = {"asked": {"order_type": "limit", "limit_price": 98.01}}
    assert _asked(context=context) == AskedPrice("limit", 98.01, None)


def test_a_trading_run_decides_market_orders():
    assert _asked(tick="tick_1") == AskedPrice("market", None, 98.01)


def test_a_limit_a_strategy_decided_is_not_the_price_bands():
    """A swing strategy buys with a limit at its own highest price."""
    order = Order("c", "AAA.US", "buy", 1.0, order_type="limit", limit_price=98.01)
    context = with_asked(order).decision_context
    assert _asked(tick="tick_1", context=context) == AskedPrice("limit", 98.01, None)


def test_the_type_is_named_once_and_the_rest_of_the_context_stays():
    order = Order("c", "AAA.US", "buy", 1.0, decision_context={"score": 2.0})
    named = with_asked(order)
    assert named.decision_context == {"score": 2.0, "asked": {"order_type": "market"}}
    assert with_asked(replace(named, order_type="limit", limit_price=9.0)).decision_context == (
        named.decision_context
    )


def test_an_order_with_no_trading_run_reads_as_market_when_the_band_named_it():
    """An order of the intraday engine has no run id."""
    context = {"asked": {"order_type": "market"}}
    assert _asked(context=context) == AskedPrice("market", None, 98.01)


def test_an_option_order_of_a_run_keeps_its_limit():
    got = _asked(ticker="AAPL.US:2027-01-15:C:200", tick="tick_1")
    assert got == AskedPrice("limit", 98.01, None)


@pytest.mark.parametrize("context", [None, "not json", "[]", {"asked": 3}])
def test_an_older_order_by_hand_reads_as_stored(context):
    assert _asked(context=context) == AskedPrice("limit", 98.01, None)


def test_a_protective_stop_reads_as_stored():
    assert _asked("stop", None, tick="tick_1") == AskedPrice("stop", None, None)
