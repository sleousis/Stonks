"""A book's FX view at one decision (REQ-PORT-CON-19, REQ-PORT-PRE-15).

A portfolio's cash is in its own currency. To size an order on an
instrument quoted in another currency, the pipeline needs that ticker's
rate into the book's currency, as known at the decision. :class:`BookFx`
holds those rates per ticker, plus the tickers that have none, so an
opening order there is dropped with the currency named.

Pure: the caller loads the :class:`~stonks.fx.rates.FxRates` (bounded by
the decision date, P12) and passes them in.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date

from stonks.fx.rates import FxRates


@dataclass(frozen=True)
class BookFx:
    """Rates from each ticker's quote currency into the book's ``currency``
    on ``day``. ``missing`` names the currency of each ticker with no rate."""

    currency: str
    day: date
    rates: Mapping[str, float] = field(default_factory=dict)
    missing: Mapping[str, str] = field(default_factory=dict)

    def rate(self, ticker: str) -> float | None:
        """Units of the book's currency per unit of ``ticker``'s quote
        currency, or ``None`` when no rate is known."""
        return self.rates.get(ticker)

    def convert_prices(self, prices: Mapping[str, float]) -> dict[str, float]:
        """``prices`` in the book's currency. A ticker with no rate keeps
        its own price: only its closes can trade, and callers name it."""
        out: dict[str, float] = {}
        for ticker, price in prices.items():
            rate = self.rates.get(ticker)
            out[ticker] = price * rate if rate is not None else price
        return out

    def reason(self, ticker: str) -> str:
        """Why ``ticker`` cannot be valued in the book's currency."""
        source = self.missing.get(ticker, "its currency")
        return f"no FX rate from {source} to {self.currency} on or before {self.day.isoformat()}"


def book_fx(
    currencies: Mapping[str, str],
    tickers: Iterable[str],
    book_currency: str | None,
    rates: FxRates | None,
    day: date,
) -> BookFx | None:
    """The :class:`BookFx` of ``tickers`` for a book in ``book_currency``.

    ``currencies`` gives the currency each ticker's prices are in. A ticker
    without one is taken to be in the book's currency (rate 1). ``None``
    without a book currency or rates: the caller then sizes as before."""
    if not book_currency or rates is None:
        return None
    target = book_currency.upper()
    out: dict[str, float] = {}
    missing: dict[str, str] = {}
    for ticker in dict.fromkeys(tickers):
        source = currencies.get(ticker)
        if not source:
            out[ticker] = 1.0
            continue
        rate = rates.rate(source, target, day)
        if rate is None:
            missing[ticker] = source
        else:
            out[ticker] = rate
    return BookFx(currency=target, day=day, rates=out, missing=missing)
