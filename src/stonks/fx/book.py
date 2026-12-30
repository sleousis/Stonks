"""A book's FX view at one decision (REQ-PORT-CON-19, REQ-PORT-PRE-15).

A portfolio's cash is in its own currency. To size an order on an
instrument quoted in another currency, the pipeline needs that ticker's
rate into the book's currency, as known at the decision. :class:`BookFx`
holds those rates per ticker, plus the tickers that have none or only an
old one (REQ-EXEC-SAFE-14), so an opening order there is dropped with the
pair named. A holding is still valued at an old rate.

:func:`book_fx` is pure: the caller loads the
:class:`~stonks.fx.rates.FxRates` (bounded by the decision date, P12) and
passes them in. :func:`load_book_fx` reads them from the lake.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from stonks.fx.freshness import pair_problem
from stonks.fx.rates import FxRates, load_fx_rates
from stonks.fx.units import instrument_currencies
from stonks.logging import get_logger

_log = get_logger("stonks.fx.book")


@dataclass(frozen=True)
class BookFx:
    """Rates from each ticker's quote currency into the book's ``currency``
    on ``day``. ``missing`` names the currency of each ticker with no rate,
    ``stale`` says why a ticker's rate is too old to open on."""

    currency: str
    day: date
    rates: Mapping[str, float] = field(default_factory=dict)
    missing: Mapping[str, str] = field(default_factory=dict)
    stale: Mapping[str, str] = field(default_factory=dict)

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

    def problem(self, ticker: str) -> str | None:
        """Why nothing may open on ``ticker`` (no rate, or one too old),
        naming the pair; ``None`` when it may."""
        if self.rate(ticker) is None:
            return self.reason(ticker)
        return self.stale.get(ticker)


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
    stale: dict[str, str] = {}
    known: dict[str, tuple[float | None, str | None]] = {}  # one look per currency
    for ticker in dict.fromkeys(tickers):
        source = currencies.get(ticker)
        if not source:
            out[ticker] = 1.0
            continue
        if source not in known:
            known[source] = (
                rates.rate(source, target, day),
                pair_problem(rates, source, target, day),
            )
        rate, old = known[source]
        if rate is None:
            missing[ticker] = source
        else:
            out[ticker] = rate
            if old is not None:
                stale[ticker] = old
    return BookFx(currency=target, day=day, rates=out, missing=missing, stale=stale)


def load_book_fx(lake: Any, tickers: Iterable[str], currency: str, day: date) -> BookFx | None:
    """:func:`book_fx` read from ``lake``, with rates dated up to ``day``
    (P12). ``None`` when every ticker is in ``currency`` (nothing to
    convert). A lake that cannot be read leaves every ticker without a
    rate, so nothing opens (fail closed)."""
    wanted = list(dict.fromkeys(tickers))
    target = currency.upper()
    try:
        currencies = instrument_currencies(lake, wanted)
        foreign = {c for c in currencies.values() if c != target}
        if not foreign:
            return None
        rates = load_fx_rates(lake, {*foreign, target}, end=day)
    except Exception as exc:
        _log.warning("fx.book_unreadable", currency=target, error=str(exc))
        currencies, rates = dict.fromkeys(wanted, "unknown"), FxRates([])
    return book_fx(currencies, wanted, target, rates, day)
