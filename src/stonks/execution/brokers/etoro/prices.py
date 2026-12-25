"""What eToro's rates are quoted in, and one rule to turn them into prices.

eToro sends every rate (``avgPrice``, ``openRate``, ``closeRate``) in the
instrument's own currency, and London stocks in pence. Sums of money
(``amount``, ``investment``, ``netProfit``, ``fees``) are in USD. The ledger
keeps prices in the major unit (``stonks.fx.units``), so the trader and the
sync both read a rate through :func:`quote_of`.

eToro names no currency on its instrument list. The market of our ticker
gives it. London is the exception: most of its lines are in pence and some
funds are in pounds, dollars or euros. There the worth of one unit of the
rate in USD (:func:`usd_rates`) tells pence from the rest.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from stonks.fx.units import major_unit

#: Our ticker suffix -> the currency code eToro's rates are in there.
_CURRENCIES: dict[str, str] = {
    "US": "USD",
    "CC": "USD",
    "LSE": "GBX",
    "XETRA": "EUR",
    "TO": "CAD",
    "V": "CAD",
    "AU": "AUD",
}

#: USD. A penny is worth far less than this, a pound, dollar or euro far more.
_MINOR_UNIT_LIMIT = 0.1


@dataclass(frozen=True)
class Quote:
    """How an instrument's rates read. ``rate * scale`` is a price in the
    major unit of ``currency``, which is ``None`` when it is not known."""

    currency: str | None
    scale: float = 1.0


def usd_rates(
    exposure: float | None, units: float | None, rate: float | None, told: float | None = None
) -> tuple[float, ...]:
    """What one unit of a rate is worth in USD, best figure first: from the
    money that moved (``exposure`` USD for ``units`` at ``rate``), then the
    conversion rate eToro ``told``. Empty when it sent neither."""
    moved = exposure / (units * rate) if exposure and units and rate else None
    return tuple(x for x in (moved, told) if x is not None and x > 0)


def quote_of(ticker: str | None, usd: Sequence[float] = ()) -> Quote:
    """The quote of our ``ticker`` at eToro. ``usd`` is what
    :func:`usd_rates` gave. A London rate is in pence unless every figure
    says it is worth a major unit, and then the currency is not known."""
    currency, scale = major_unit(_CURRENCIES.get((ticker or "").rpartition(".")[2]))
    if scale != 1.0 and usd and min(usd) > _MINOR_UNIT_LIMIT:
        return Quote(None)
    return Quote(currency, scale)


__all__ = ["Quote", "quote_of", "usd_rates"]
