"""How far back the lake's history goes, per market (REQ-LEAD-HIST-7).

One row per market (the exchange part of the ticker, ``US`` in
``AAPL.US``): the first year of daily prices, the delisted names and the
first year one was delisted, the first year of statements, the first year
of statements stored live, and the first year of as-filed statements. All
counted from the lake itself, never copied from a vendor page. The first
day with stored analyst estimates is given too (REQ-LEAD-HIST-6). The
SEC's figures as filed (``filed_fact_versions``, REQ-LEAD-HIST-8) count as
as-filed statements.

Per delisting year since 2009, the US stocks delisted, those matched to
their SEC number and those whose figures as filed are stored
(REQ-LEAD-HIST-11, :mod:`stonks.ingest.sec_match`).
"""

from __future__ import annotations

from datetime import date
from typing import Any

import pandas as pd
from pydantic import BaseModel, Field

from stonks.ingest.sec_match import delisted_match_by_year

__all__ = ["DelistedMatchRow", "HistoryCoverage", "MarketHistoryRow", "history_coverage"]

_STATEMENT_TABLES = ("income_statement", "balance_sheet", "cash_flow_statement")
#: The market of a ticker: the part after its last dot (``US`` when none).
_MARKET = "COALESCE(NULLIF(upper(regexp_extract({col}, '\\.([^.]+)$', 1)), ''), 'US')"


class MarketHistoryRow(BaseModel):
    """The history the lake holds for one market."""

    market: str
    #: Names with daily prices.
    names: int = 0
    first_price_year: int | None = None
    delisted_names: int = 0
    first_delisted_year: int | None = None
    #: The first year a stored statement became public (filing date, else
    #: period end).
    first_statement_year: int | None = None
    #: The first year of a statement Stonks stored within 7 days of filing.
    first_live_statement_year: int | None = None
    #: The first year of a statement read from the filing itself.
    first_as_filed_year: int | None = None


class DelistedMatchRow(BaseModel):
    """US stocks delisted in one year (REQ-LEAD-HIST-11)."""

    year: int
    delisted: int
    #: Those with their SEC number stored, so EDGAR can be read for them.
    matched: int
    #: Those with figures as filed stored.
    loaded: int


class HistoryCoverage(BaseModel):
    markets: list[MarketHistoryRow] = Field(default_factory=list)
    #: The first day Stonks stored analyst estimates (null: none yet).
    first_estimate_day: date | None = None
    #: Per delisting year since 2009, US stocks matched to the SEC.
    delisted_us: list[DelistedMatchRow] = Field(default_factory=list)


def _market(col: str) -> str:
    return _MARKET.format(col=col)


def _years(lake: Any, sql: str) -> dict[str, tuple[int, int | None]]:
    """``{market: (count, first year)}`` from a query of ``market, n, y``."""
    out: dict[str, tuple[int, int | None]] = {}
    for row in lake.sql(sql).itertuples(index=False):
        year = None if row.y is None or pd.isna(row.y) else int(row.y)
        out[str(row.market)] = (int(row.n), year)
    return out


def history_coverage(lake: Any, *, bar_index_ready: bool = False) -> HistoryCoverage:
    """The per-market history of ``lake`` (module doc). ``bar_index_ready``
    reads the ``bar_series`` index instead of every bar."""
    if bar_index_ready:
        bars = (
            f"SELECT {_market('ticker')} AS market, COUNT(DISTINCT ticker) AS n,"
            " MIN(year(first_bar)) AS y FROM bar_series WHERE interval = '1d' GROUP BY 1"
        )
    else:
        bars = (
            f"SELECT {_market('ticker')} AS market, COUNT(DISTINCT ticker) AS n,"
            " MIN(year(date)) AS y FROM prices GROUP BY 1"
        )
    prices = _years(lake, bars)
    delisted = _years(
        lake,
        f"SELECT {_market('id')} AS market, COUNT(*) AS n, MIN(year(delisted_date)) AS y"
        " FROM instruments WHERE COALESCE(is_delisted, FALSE) OR delisted_date IS NOT NULL"
        " GROUP BY 1",
    )
    current = " UNION ALL ".join(
        f"SELECT ticker, COALESCE(filing_date, period_end) AS public FROM {t}"
        for t in _STATEMENT_TABLES
    )
    statements = _years(
        lake,
        f"SELECT {_market('ticker')} AS market, COUNT(DISTINCT ticker) AS n,"
        f" MIN(year(public)) AS y FROM ({current}) GROUP BY 1",
    )
    versions = " UNION ALL ".join(
        f"SELECT ticker, COALESCE(filing_date, period_end) AS public, evidence_grade"
        f" FROM {t}_versions"
        for t in _STATEMENT_TABLES
    )

    def graded(grade: str) -> dict[str, tuple[int, int | None]]:
        return _years(
            lake,
            f"SELECT {_market('ticker')} AS market, COUNT(DISTINCT ticker) AS n,"
            f" MIN(year(public)) AS y FROM ({versions})"
            f" WHERE evidence_grade = '{grade}' GROUP BY 1",
        )

    live, filed = graded("seen_live"), graded("as_filed")
    sec = _years(
        lake,
        f"SELECT {_market('ticker')} AS market, COUNT(DISTINCT ticker) AS n,"
        " MIN(year(filing_date)) AS y FROM filed_fact_versions GROUP BY 1",
    )
    for market, (n, year) in sec.items():
        known = filed.get(market, (0, None))[1]
        first = year if known is None or (year is not None and year < known) else known
        filed[market] = (n, first)
    markets = sorted({*prices, *delisted, *statements, *filed})
    rows = [
        MarketHistoryRow(
            market=m,
            names=prices.get(m, (0, None))[0],
            first_price_year=prices.get(m, (0, None))[1],
            delisted_names=delisted.get(m, (0, None))[0],
            first_delisted_year=delisted.get(m, (0, None))[1],
            first_statement_year=statements.get(m, (0, None))[1],
            first_live_statement_year=live.get(m, (0, None))[1],
            first_as_filed_year=filed.get(m, (0, None))[1],
        )
        for m in markets
    ]
    first = lake.first_estimate_seen() if hasattr(lake, "first_estimate_seen") else None
    matches = [
        DelistedMatchRow(year=m.year, delisted=m.delisted, matched=m.matched, loaded=m.loaded)
        for m in delisted_match_by_year(lake)
    ]
    return HistoryCoverage(
        markets=rows, first_estimate_day=first.date() if first else None, delisted_us=matches
    )
