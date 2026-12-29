"""Read from the lake what decides the market tax of each ticker.

:func:`with_tax_facts` puts it into the cost settings once, before a backtest,
a trading run or an order ticket prices anything. From there it goes wherever
the settings go: worker processes, stored lab runs and the paper books.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import date, datetime
from typing import TYPE_CHECKING, Any

import pandas as pd

from stonks.backtest.market_taxes import TaxFacts, market_taxes
from stonks.backtest.market_taxes.base import SizeExemption
from stonks.core.countries import country_code, isin_country
from stonks.core.instruments import market_of
from stonks.logging import get_logger

if TYPE_CHECKING:
    from stonks.backtest.costs import CostModelSettings

__all__ = ["with_tax_facts"]

_log = get_logger("stonks.backtest.tax_facts")

#: The home markets of the taxed companies, by ticker suffix. A name there
#: with no known country is listed as a gap, not passed over in silence.
_HOME_MARKETS = frozenset({"LSE", "IR", "PA", "MI"})


def with_tax_facts(
    costs: CostModelSettings,
    lake: Any,
    tickers: Iterable[str],
    *,
    start: date | None = None,
    end: date | None = None,
) -> CostModelSettings:
    """``costs`` with the tax facts of ``tickers`` for trades between
    ``start`` and ``end``.

    A trade that names no day pays the rate of ``end``. A ticker already in
    ``costs`` keeps its facts, so a stored run is scored as it was. Unchanged
    when the taxes are off. A lake that cannot answer never stops a run: the
    names on a taxed market are then listed as unknown."""
    taxes = costs.market_taxes
    sql = getattr(lake, "sql", None)
    if not taxes.enabled or not callable(sql):
        return costs
    last = _day(end)
    names = sorted({t for t in tickers if t not in taxes.facts})
    try:
        found = _facts(lake, names, _day(start) or last, last) if names else {}
    except Exception as exc:
        _log.warning("market_taxes.facts_unread", error=str(exc), error_type=type(exc).__name__)
        found = {t: TaxFacts() for t in names if market_of(t) in _HOME_MARKETS}
    if not found and last == taxes.on:
        return costs
    update = {"facts": {**taxes.facts, **found}, "on": last or taxes.on}
    return costs.model_copy(update={"market_taxes": taxes.model_copy(update=update)})


def _facts(
    lake: Any, tickers: list[str], start: date | None, end: date | None
) -> dict[str, TaxFacts]:
    rows = lake.sql(
        "SELECT id, asset_class, isin, security_type, address_country, ipo_date, currency"
        " FROM instruments WHERE id = ANY(?)",
        [tickers],
    ).to_dict("records")
    by_id = {str(r["id"]): r for r in rows}
    out: dict[str, TaxFacts] = {}
    sized: dict[str, SizeExemption] = {}
    for ticker in tickers:
        row: Mapping[str, Any] = by_id.get(ticker, {})
        if (_text(row.get("asset_class")) or "equity") != "equity":
            continue
        kind = _text(row.get("security_type"))
        country = _company_country(row, kind)
        if country is None:
            if market_of(ticker) in _HOME_MARKETS:
                out[ticker] = TaxFacts(kind=kind)
            continue
        tax = market_taxes().get(country)
        if tax is None:
            continue
        out[ticker] = TaxFacts(
            company_country=country, kind=kind, listed_on=_day(row.get("ipo_date"))
        )
        # A price in another currency would need a rate for a rough figure.
        if tax.size is not None and _text(row.get("currency")) == "EUR" and kind != "adr":
            sized[ticker] = tax.size
    if sized and end is not None:
        for ticker, values in _values(lake, sized, start or end, end).items():
            out[ticker] = out[ticker].model_copy(update={"values_eur": values})
    return out


def _company_country(row: Mapping[str, Any], kind: str | None) -> str | None:
    """Where the company is based: its ISIN, or its address when the ISIN is
    a receipt's bank's or missing. Never the exchange's country."""
    address = country_code(row.get("address_country"))
    return address if kind == "adr" else isin_country(row.get("isin")) or address


def _values(
    lake: Any, sized: Mapping[str, SizeExemption], start: date, end: date
) -> dict[str, dict[int, float]]:
    """Each company's value in euros by the year whose trades it decides:
    the shares outstanding then, times the price of the measuring days."""
    from stonks.store.bars import prices_relation

    names = sorted(sized)
    shares = lake.sql(
        "SELECT ticker, date, shares FROM shares_outstanding WHERE ticker = ANY(?) ORDER BY date",
        [names],
    )
    if shares.empty:
        return {}
    prices = lake.sql(
        "SELECT ticker, CAST(year(date) AS INTEGER) + 1 AS tax_year,"
        " avg(close) FILTER (month(date) = 11) AS mean,"
        f" arg_max(close, date) AS last FROM {prices_relation(lake, names)}"
        " WHERE ticker = ANY(?) AND date BETWEEN ? AND ? AND close > 0"
        " AND (month(date) = 11 OR (month(date) = 12 AND day(date) = 1))"
        " GROUP BY ticker, year(date)",
        [names, date(start.year - 1, 11, 1), date(end.year - 1, 12, 1)],
    )
    held: dict[str, list[tuple[date, float]]] = {}
    for r in shares.itertuples(index=False):
        day = _day(r.date)
        if day is not None:
            held.setdefault(str(r.ticker), []).append((day, float(r.shares)))
    out: dict[str, dict[int, float]] = {}
    for r in prices.itertuples(index=False):
        ticker, year = str(r.ticker), int(r.tax_year)
        known = [n for day, n in held.get(ticker, ()) if day <= date(year - 1, 12, 1)]
        averaged = sized[ticker].measured == "november_average"
        price = r.mean if averaged else r.last
        if known and not pd.isna(price):
            out.setdefault(ticker, {})[year] = known[-1] * float(price)
    return out


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _day(value: Any) -> date | None:
    if value is None or pd.isna(value):
        return None
    return value.date() if isinstance(value, datetime) else value
