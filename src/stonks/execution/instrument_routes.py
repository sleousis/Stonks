"""Whether an instrument can go down a portfolio's broker route at all
(CHAT-SAFE-11, REQ-EXEC-MAN-16).

One check for a manual order and for an order the assistant suggests, made
before anything is asked of a broker. It reads only what Stonks knows by
itself:

- the route: whether the broker's adapter has a name for the ticker (its
  market map, or eToro's pinned ids). The adapter would refuse the order
  anyway, only later and in its own words;
- the hours: whether a market calendar covers the ticker's exchange. With
  none, nobody can say when the order may be sent, so it is not sent.

An order made while a known market is closed is not refused: it waits for
the next open, and the ticket and the chat card say when (CHAT-MKT-1). A
simulated book has no route, so nothing here applies to it.
"""

from __future__ import annotations

from collections.abc import Collection

from stonks.core.options import is_option_id
from stonks.scheduling.calendar import UnknownCalendarError, calendar_for_ticker

#: Portfolios read from imported statements: no route to trade by.
CSV_ROUTE = "csv"
#: How a person knows each broker Stonks sends orders to.
BROKER_NAMES: dict[str, str] = {
    "ibkr": "Interactive Brokers",
    "alpaca": "Alpaca",
    "etoro": "eToro",
}


def _names(route: str, ticker: str, pinned: Collection[str]) -> bool:
    """Whether the adapter of ``route`` has a name for ``ticker``. A route
    with no fixed market map here is left to its adapter."""
    from stonks.execution.brokers.base import UnsupportedTickerError

    if route == "alpaca":
        from stonks.execution.brokers.symbols import to_alpaca_symbol

        try:
            to_alpaca_symbol(ticker)
        except UnsupportedTickerError:
            return False
        return True
    if route == "ibkr":
        from stonks.execution.brokers.ibkr.contracts import MARKETS, split_ticker

        try:
            return split_ticker(ticker)[1] in MARKETS
        except UnsupportedTickerError:
            return False
    if route == "etoro":
        # The adapter's source is frozen by its broker checks (conformance.json),
        # so its symbol map is read here and not renamed there.
        from stonks.execution.brokers.etoro.instruments import (
            _symbol_candidates,  # pyright: ignore[reportPrivateUsage]
        )

        return ticker in {p.strip().upper() for p in pinned} or bool(_symbol_candidates(ticker))
    return True


def route_refusal(
    route: str | None,
    ticker: str,
    asset_class: str | None = None,
    *,
    pinned: Collection[str] = (),
) -> str | None:
    """Why ``ticker`` cannot be ordered through ``route``, in words for a
    person, or ``None``. ``route`` is the broker kind or the connection's
    provider, ``None`` for a simulated book. ``pinned``: tickers the owner
    mapped to an instrument id by hand (eToro)."""
    if route is None:
        return None
    if route == CSV_ROUTE:
        return "this portfolio comes from imported statements, so it has no broker to trade at"
    ticker = ticker.strip().upper()
    if is_option_id(ticker):  # an option has its own tickets and checks
        return None
    if not _names(route, ticker, pinned):
        broker = BROKER_NAMES.get(route, route)
        return f"{ticker} cannot be traded at {broker} through Stonks"
    try:
        calendar_for_ticker(ticker, asset_class)
    except (UnknownCalendarError, ValueError):
        return (
            f"Stonks does not know the trading hours of {ticker}, so it cannot tell when the"
            " order may be sent"
        )
    return None
