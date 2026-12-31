"""What an order asked for, apart from the price band's limit (REQ-EXEC-ORD-16)."""

from __future__ import annotations

import json

import pytest

from stonks.production.asked_price import AskedPrice, asked_price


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


def test_an_option_order_of_a_run_keeps_its_limit():
    got = _asked(ticker="AAPL.US:2027-01-15:C:200", tick="tick_1")
    assert got == AskedPrice("limit", 98.01, None)


@pytest.mark.parametrize("context", [None, "not json", "[]", {"asked": 3}])
def test_an_older_order_by_hand_reads_as_stored(context):
    assert _asked(context=context) == AskedPrice("limit", 98.01, None)


def test_a_protective_stop_reads_as_stored():
    assert _asked("stop", None, tick="tick_1") == AskedPrice("stop", None, None)
