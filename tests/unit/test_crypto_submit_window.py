"""Live crypto orders get their own submit window after the 00:00 UTC
close on all seven days (REQ-LEAD-COIN-2), and a book of stocks and coins
gives each order the window of its own calendar (REQ-LEAD-COIN-3)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from stonks.core.types import Order
from stonks.production.live.settings import CryptoSubmitSettings, SubmitSettings
from stonks.production.tickets import (
    crypto_submit_window,
    is_crypto_ticker,
    order_windows,
    submit_window,
)

SETTINGS = SubmitSettings()


def _order(ticker: str) -> Order:
    return Order(client_id=f"c:{ticker}", ticker=ticker, side="buy", quantity=1.0)


def test_a_ticket_decided_on_friday_night_goes_out_on_saturday():
    friday_night = datetime(2026, 12, 18, 21, 45, tzinfo=UTC)  # a Friday
    window = crypto_submit_window(friday_night, SETTINGS.crypto)
    saturday = datetime(2026, 12, 19, tzinfo=UTC)
    assert window.submit_after == saturday + timedelta(minutes=5)
    assert window.expires_at == saturday + timedelta(minutes=125)


def test_a_decision_inside_todays_window_is_sent_in_it():
    after_crypto_tick = datetime(2026, 12, 19, 0, 30, tzinfo=UTC)  # Saturday
    window = crypto_submit_window(after_crypto_tick, SETTINGS.crypto)
    assert window.submit_after == datetime(2026, 12, 19, 0, 5, tzinfo=UTC)
    assert window.expires_at > after_crypto_tick


def test_the_window_opens_every_day_holidays_included():
    christmas = datetime(2026, 12, 24, 22, 0, tzinfo=UTC)
    window = crypto_submit_window(christmas, SETTINGS.crypto)
    assert window.submit_after.date() == date(2026, 12, 25)


def test_a_decision_after_the_window_waits_for_the_next_close():
    late = datetime(2026, 12, 19, 3, 0, tzinfo=UTC)
    window = crypto_submit_window(late, CryptoSubmitSettings(window_minutes=60))
    assert window.submit_after == datetime(2026, 12, 20, 0, 5, tzinfo=UTC)


def test_the_window_must_open_before_it_closes():
    with pytest.raises(ValueError):
        CryptoSubmitSettings(after_close_minutes=0, window_minutes=0)


@pytest.mark.parametrize(
    ("ticker", "asset_class", "crypto"),
    [
        ("BTC-USD.CC", None, True),
        ("BTC-EUR", "crypto", True),
        ("AAPL.US", None, False),
        ("AAPL.US", "equity", False),
        ("GLD.US", "commodity", False),
    ],
)
def test_crypto_is_known_by_asset_class_or_by_the_cc_suffix(ticker, asset_class, crypto):
    assert is_crypto_ticker(ticker, asset_class) is crypto


def test_a_book_of_stocks_and_coins_gives_each_order_its_own_window():
    as_of = date(2026, 12, 18)  # Friday
    decided = datetime(2026, 12, 18, 21, 45, tzinfo=UTC)
    window_of = order_windows(as_of, decided, SETTINGS, {"ETH-USD.CC": "crypto"})
    stock = window_of(_order("AAPL.US"))
    coin = window_of(_order("ETH-USD.CC"))
    assert stock == submit_window(as_of, SETTINGS)  # Monday before the New York open
    assert stock.submit_after.date() == date(2026, 12, 21)
    assert coin == crypto_submit_window(decided, SETTINGS.crypto)
    assert coin.submit_after.date() == date(2026, 12, 19)
    # neither window holds the other's ticket back
    assert coin.expires_at < stock.submit_after
