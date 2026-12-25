"""What an eToro rate is quoted in, and what one unit of it is worth."""

from __future__ import annotations

import pytest

from stonks.execution.brokers.etoro.prices import Quote, quote_of, usd_rates


@pytest.mark.parametrize(
    ("ticker", "quote"),
    [
        ("AAPL.US", Quote("USD")),
        ("BTC-USD.CC", Quote("USD")),
        ("SAP.XETRA", Quote("EUR")),
        ("SHOP.TO", Quote("CAD")),
        ("BHP.AU", Quote("AUD")),
        ("BARC.LSE", Quote("GBP", 0.01)),
        (None, Quote(None)),
        ("etoro:77", Quote(None)),
    ],
)
def test_the_market_gives_the_currency(ticker, quote):
    assert quote_of(ticker) == quote


def test_a_london_rate_is_pence_unless_every_figure_says_otherwise():
    pence, unknown = Quote("GBP", 0.01), Quote(None)
    assert quote_of("BARC.LSE", (0.0127,)) == pence
    # the money that moved says pence, though the named rate is per pound
    assert quote_of("BARC.LSE", (0.0127, 1.27)) == pence
    assert quote_of("CSPX.LSE", (1.0, 1.0)) == unknown  # a fund in dollars
    assert quote_of("VUSA.LSE", (1.27,)) == unknown  # a fund in pounds
    assert quote_of("SAP.XETRA", (0.0127,)) == Quote("EUR")  # only London mixes


def test_the_worth_of_a_rate_comes_from_the_money_first():
    assert usd_rates(255.27, 100, 201.0, 1.27) == (pytest.approx(0.0127), 1.27)
    assert usd_rates(None, 100, 201.0, 0.0127) == (0.0127,)
    assert usd_rates(255.27, 0.0, 201.0) == usd_rates(255.27, 100, None, 0.0) == ()
