"""Our tickers and the exchange library's market names.

``BTC-EUR.CC`` is ``BTC/EUR``. The quote currency is part of the ticker, so
a USD or stablecoin price is never read as a EUR price (P8).
"""

from __future__ import annotations

import re

from stonks.execution.brokers.base import UnsupportedTickerError

_TICKER = re.compile(r"^([A-Z0-9]+)-([A-Z0-9]+)\.CC$")


def market_of(ticker: str, quote: str) -> str:
    """``BTC/EUR`` for ``BTC-EUR.CC``. Refused when ``ticker`` is not a
    coin, or is priced in another currency than ``quote``."""
    match = _TICKER.match(ticker)
    if match is None:
        raise UnsupportedTickerError(f"{ticker} is not a coin traded on a crypto exchange")
    base, priced_in = match.groups()
    if priced_in != quote:
        raise UnsupportedTickerError(
            f"{ticker} is priced in {priced_in}, and this account trades coins in {quote}"
        )
    return f"{base}/{quote}"


def ticker_of(coin: str, quote: str) -> str:
    """``BTC-EUR.CC`` for the coin ``BTC`` bought in ``EUR``."""
    return f"{coin}-{quote}.CC"
