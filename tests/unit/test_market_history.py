"""History per market on the Data page (REQ-LEAD-HIST-7, -6)."""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

import pandas as pd
import pytest

from stonks.app.market_history import MarketHistoryRow, history_coverage
from stonks.store.lake import DuckDBLake


@pytest.fixture
def lake():
    db = DuckDBLake(Path(":memory:"))
    db.migrate()
    yield db
    db.close()


def _prices(lake, ticker, day):
    lake.upsert_prices(
        pd.DataFrame(
            [
                {
                    "ticker": ticker,
                    "date": day,
                    "open": 1.0,
                    "high": 1.0,
                    "low": 1.0,
                    "close": 1.0,
                    "adj_close": 1.0,
                    "volume": 1.0,
                }
            ]
        )
    )


def _statement(lake, ticker, filed, seen, **kw):
    lake.upsert_income_statement(
        pd.DataFrame(
            [
                {
                    "ticker": ticker,
                    "period_end": date(filed.year - 1, 12, 31),
                    "frequency": "A",
                    "filing_date": filed,
                    "revenue": 1.0,
                }
            ]
        ),
        known_at=seen,
        **kw,
    )


def test_one_row_per_market_counted_from_the_lake(lake):
    _prices(lake, "A.US", date(2001, 3, 1))
    _prices(lake, "B.US", date(1999, 3, 1))
    _prices(lake, "SAP.XETRA", date(2005, 3, 1))
    lake.upsert_instrument_profile(
        pd.DataFrame([{"id": "B.US", "is_delisted": True, "delisted_date": date(2009, 5, 1)}])
    )
    _statement(lake, "A.US", date(2010, 2, 1), datetime(2026, 12, 1))
    _statement(lake, "A.US", date(2026, 2, 1), datetime(2026, 2, 2))
    _statement(lake, "B.US", date(2012, 2, 1), datetime(2026, 12, 1), as_filed=True)
    lake.upsert_analyst_forecasts(
        pd.DataFrame(
            [
                {
                    "ticker": "A.US",
                    "period_end": date(2027, 12, 31),
                    "period_relative": "current_year",
                }
            ]
        ),
        known_at=datetime(2026, 12, 14, 21),
    )
    out = history_coverage(lake)
    assert out.markets == [
        MarketHistoryRow(
            market="US",
            names=2,
            first_price_year=1999,
            delisted_names=1,
            first_delisted_year=2009,
            first_statement_year=2010,
            first_live_statement_year=2026,
            first_as_filed_year=2012,
        ),
        MarketHistoryRow(market="XETRA", names=1, first_price_year=2005),
    ]
    assert out.first_estimate_day == date(2026, 12, 14)


def test_an_empty_lake_has_no_rows(lake):
    out = history_coverage(lake)
    assert out.markets == [] and out.first_estimate_day is None


def _filed_fact(lake, ticker, filed):
    lake.con.execute(
        "INSERT INTO filed_fact_versions (ticker, issuer_cik, line_item, concept, unit,"
        " period_end, form, accession_number, filing_date, known_at, known_at_basis, value,"
        " source, natural_key) VALUES (?, '0000000001', 'revenue', 'us-gaap:Revenues', 'USD',"
        " ?, '10-K', ?, ?, ?, 'acceptance', 1.0, 'edgar', ?)",
        [ticker, date(filed.year - 1, 12, 31), f"a-{ticker}", filed, filed, f"k-{ticker}"],
    )


def test_figures_read_from_sec_filings_count_as_filed(lake):
    """REQ-LEAD-HIST-7: the SEC's figures as filed (REQ-LEAD-HIST-8) give
    the first as-filed year of their market."""
    _prices(lake, "A.US", date(2001, 1, 2))
    _filed_fact(lake, "A.US", date(2010, 2, 1))
    [us] = history_coverage(lake).markets
    assert us.first_as_filed_year == 2010


def test_delisted_us_names_matched_per_year(lake):
    """REQ-LEAD-HIST-11: per delisting year, the share matched to an SEC
    number and the share loaded."""
    lake.upsert_instrument_profile(
        pd.DataFrame(
            [
                {
                    "id": "OLD.US",
                    "is_delisted": True,
                    "delisted_date": date(2012, 5, 1),
                    "cik": "320193",
                },
                {"id": "GONE.US", "is_delisted": True, "delisted_date": date(2012, 9, 1)},
            ]
        )
    )
    _filed_fact(lake, "OLD.US", date(2011, 2, 1))
    view = history_coverage(lake)
    assert [r.model_dump() for r in view.delisted_us] == [
        {"year": 2012, "delisted": 2, "matched": 1, "loaded": 1}
    ]
