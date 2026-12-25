"""US companies delisted since 2009 and their SEC numbers (REQ-LEAD-HIST-11,
P14).

EDGAR's ticker list (``company_tickers.json``) names current tickers only,
and a delisted symbol is often reused by a later company. So a delisted
name is matched only by the SEC number (CIK) stored on its profile, which
the data vendor reports for companies that are gone too, never by its
symbol. :func:`delisted_us_ciks` gives the names the EDGAR backfill and
``stonks ingest edgar --kinds facts`` load, and :func:`delisted_match_by_year`
counts, per delisting year, how many were matched and loaded, for the Data
page. Both only read the lake."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any

__all__ = ["DELISTED_SINCE", "DelistedMatch", "delisted_match_by_year", "delisted_us_ciks"]

#: Delisted companies from this day on are matched and loaded.
DELISTED_SINCE = date(2009, 1, 1)
#: Delisted US stocks since ``?`` (a fund or a note files no company
#: statements). A name with no stored type counts as a stock. ``cik`` is
#: the stored SEC number, digits only.
_DELISTED_US = """
    SELECT id AS ticker,
           year(delisted_date) AS year,
           NULLIF(regexp_replace(COALESCE(cik, ''), '[^0-9]', '', 'g'), '') AS cik
      FROM instruments
     WHERE (COALESCE(is_delisted, FALSE) OR delisted_date IS NOT NULL)
       AND delisted_date >= ?
       AND upper(COALESCE(NULLIF(regexp_extract(id, '\\.([^.]+)$', 1), ''), 'US')) = 'US'
       AND COALESCE(security_type, 'common_stock') IN ('common_stock', 'adr', 'preferred_stock')
"""


@dataclass(frozen=True)
class DelistedMatch:
    """US stocks delisted in one year: how many, how many have their SEC
    number, and how many have figures as filed stored."""

    year: int
    delisted: int
    matched: int
    loaded: int

    @property
    def matched_share(self) -> float | None:
        return self.matched / self.delisted if self.delisted else None

    @property
    def loaded_share(self) -> float | None:
        return self.loaded / self.delisted if self.delisted else None


def delisted_us_ciks(lake: Any, since: date = DELISTED_SINCE) -> dict[str, str]:
    """``{ticker: 10-digit CIK}`` of the US stocks delisted on or after
    ``since`` whose profile holds an SEC number, sorted by ticker."""
    rows = lake.con.execute(
        f"SELECT ticker, cik FROM ({_DELISTED_US}) WHERE cik IS NOT NULL ORDER BY ticker",
        [since],
    ).fetchall()
    return {str(t): str(int(c)).zfill(10) for t, c in rows}


def delisted_match_by_year(lake: Any, since: date = DELISTED_SINCE) -> list[DelistedMatch]:
    """Per delisting year from ``since``, the US stocks delisted, those with
    an SEC number and those with figures as filed stored, oldest first."""
    rows = lake.con.execute(
        f"""
        SELECT d.year,
               COUNT(*) AS delisted,
               COUNT(d.cik) AS matched,
               COUNT(*) FILTER (WHERE d.ticker IN (SELECT DISTINCT ticker
                                                     FROM filed_fact_versions)) AS loaded
          FROM ({_DELISTED_US}) d
         GROUP BY d.year
         ORDER BY d.year
        """,
        [since],
    ).fetchall()
    return [DelistedMatch(int(y), int(n), int(m), int(lo)) for y, n, m, lo in rows]
