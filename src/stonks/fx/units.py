"""Price units: pence and pounds (review leftovers 19.18).

Some markets quote in a minor unit. EODHD sends London prices in pence,
and the lake keeps them as sent, marked by the instrument's currency
(``GBX``). Brokers and cash work in the major unit (pounds). Production
reads prices through :func:`price_scales` so every order's decision price,
limit, stop and sizing is in the major unit. Research keeps the lake's
units: a backtest prices, fills and values in one unit, so returns are the
same.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

import pandas as pd

from stonks.core.options import is_option_id, parse_contract_id
from stonks.fx.rates import normalize_currency

#: The bar columns that hold a price (the rest, such as volume, never scale).
PRICE_COLUMNS = ("open", "high", "low", "close", "adj_close", "vwap")


def quote_scale(currency: object) -> float:
    """What a price quoted in ``currency`` is multiplied by to be in the
    major unit: 0.01 for ``GBX`` (pence), 1.0 for a major currency or none."""
    if not isinstance(currency, str) or not currency.strip():
        return 1.0
    return normalize_currency(currency)[1]


def price_scales(lake: Any, tickers: Iterable[str]) -> dict[str, float]:
    """``{ticker: scale}`` for the tickers the lake quotes in a minor unit
    (``instruments.currency``). Tickers in a major unit are left out."""
    wanted = sorted(set(tickers))
    if not wanted or lake is None:
        return {}
    df = lake.sql(
        "SELECT id, currency FROM instruments WHERE id = ANY(?) AND currency IS NOT NULL",
        [wanted],
    )
    out: dict[str, float] = {}
    for record in df.to_dict("records"):
        scale = quote_scale(record["currency"])
        if scale != 1.0:
            out[str(record["id"])] = scale
    return out


def quote_units(lake: Any, tickers: Iterable[str]) -> dict[str, str]:
    """``{ticker: currency}`` as the lake quotes the prices: a minor unit
    keeps its own code (``GBX`` for pence, also when a vendor writes
    ``GBp``). Tickers with no stored currency are left out."""
    wanted = sorted(set(tickers))
    if not wanted or lake is None:
        return {}
    df = lake.sql(
        "SELECT id, currency FROM instruments WHERE id = ANY(?) AND currency IS NOT NULL",
        [wanted],
    )
    codes = {str(r["id"]): str(r["currency"]).strip() for r in df.to_dict("records")}
    return {t: "GBX" if c == "GBp" else c.upper() for t, c in codes.items() if c}


def instrument_currencies(lake: Any, tickers: Iterable[str]) -> dict[str, str]:
    """``{ticker: currency}`` in the major unit (``GBP`` for a London stock
    the lake quotes in pence), the unit production prices are read in
    (:func:`price_scales`). Tickers with no stored currency are left out."""
    wanted = sorted(set(tickers))
    if not wanted or lake is None:
        return {}
    df = lake.sql(
        "SELECT id, currency FROM instruments WHERE id = ANY(?) AND currency IS NOT NULL",
        [wanted],
    )
    return {
        str(r["id"]): normalize_currency(str(r["currency"]))[0]
        for r in df.to_dict("records")
        if isinstance(r["currency"], str) and r["currency"].strip()
    }


@dataclass(frozen=True)
class MoneyUnits:
    """Each instrument's money currency in the major unit, and the factor
    that turns a lake quote into it (0.01 for pence). Stonks' fills, orders,
    costs and cash are already in the major unit, so a reader that marks
    them against lake closes scales the closes and labels the money with
    :meth:`currency`. Build it with :func:`money_units`."""

    currencies: Mapping[str, str] = field(default_factory=dict)
    scales: Mapping[str, float] = field(default_factory=dict)

    def currency(self, ticker: str, default: str | None = None) -> str | None:
        """The ISO code of ``ticker``'s money (``GBP`` for a pence quote),
        else ``default``."""
        return self.currencies.get(ticker, default)

    def scale(self, ticker: str) -> float:
        return self.scales.get(ticker, 1.0)

    def price(self, ticker: str, quoted: float) -> float:
        """A lake price of ``ticker`` in the major unit."""
        return quoted * self.scale(ticker)

    def bars_in_major(
        self, bars: pd.DataFrame, *, ticker: str | None = None, column: str = "ticker"
    ) -> pd.DataFrame:
        """A copy of ``bars`` with every price column in the major unit: one
        ticker's bars when ``ticker`` is given, else a frame with a
        ``column`` of tickers."""
        prices = [c for c in PRICE_COLUMNS if c in bars.columns]
        if not prices or bars.empty or not self.scales:
            return bars
        if ticker is not None:
            factor = self.scale(ticker)
            if factor == 1.0:
                return bars
            out = bars.copy()
            out[prices] = out[prices].astype(float) * factor
            return out
        factors = bars[column].map(lambda t: self.scales.get(str(t), 1.0)).astype(float)
        out = bars.copy()
        out[prices] = out[prices].astype(float).mul(factors, axis=0)
        return out


def money_units(lake: Any, tickers: Iterable[str]) -> MoneyUnits:
    """:class:`MoneyUnits` for ``tickers`` from one read of
    ``instruments.currency``. An option's money is in its underlying's
    currency, else its contract's own, and its quotes are never rescaled.
    Tickers with no stored currency are left out."""
    wanted = {t for t in tickers if t}
    options = {t: parse_contract_id(t) for t in wanted if is_option_id(t)}
    stocks = sorted({*(wanted - set(options)), *(c.underlying for c in options.values())})
    codes: dict[str, str] = {}
    if stocks and lake is not None:
        df = lake.sql(
            "SELECT id, currency FROM instruments WHERE id = ANY(?) AND currency IS NOT NULL",
            [stocks],
        )
        codes = {
            str(r["id"]): str(r["currency"])
            for r in df.to_dict("records")
            if isinstance(r["currency"], str) and r["currency"].strip()
        }
    currencies = {t: normalize_currency(c)[0] for t, c in codes.items()}
    scales = {t: s for t, c in codes.items() if (s := quote_scale(c)) != 1.0}
    for cid, contract in options.items():
        currencies[cid] = currencies.get(contract.underlying, contract.currency.upper())
    return MoneyUnits(
        currencies={t: c for t, c in currencies.items() if t in wanted},
        scales={t: s for t, s in scales.items() if t in wanted},
    )
