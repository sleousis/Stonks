"""US companies delisted since 2009, matched to their SEC number and loaded
(REQ-LEAD-HIST-11, P14).

EDGAR's ticker list names current tickers only, and a delisted symbol is
often reused by a later company. A delisted name is matched by the SEC
number stored on its profile, never by its symbol, and its statement
figures as filed are loaded with that number."""

from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pandas as pd
import pytest

from stonks.ingest.sec_match import delisted_match_by_year, delisted_us_ciks
from stonks.ingest.sources.edgar import EdgarDataSource
from stonks.store.lake import DuckDBLake

FIX = Path(__file__).parent.parent / "fixtures" / "edgar"
AGENT = "Stonks tests admin@example.com"


@pytest.fixture
def lake():
    db = DuckDBLake(Path(":memory:"))
    db.migrate()
    db.upsert_instrument_profile(
        pd.DataFrame(
            [
                # delisted with a stored SEC number
                {
                    "id": "OLD.US",
                    "is_delisted": True,
                    "delisted_date": date(2012, 5, 1),
                    "cik": "320193",
                    "security_type": "common_stock",
                },
                # delisted, no SEC number stored
                {
                    "id": "GONE.US",
                    "is_delisted": True,
                    "delisted_date": date(2012, 9, 1),
                    "security_type": "common_stock",
                },
                # delisted before 2009: out of scope
                {
                    "id": "EARLY.US",
                    "is_delisted": True,
                    "delisted_date": date(2005, 1, 1),
                    "cik": "1",
                    "security_type": "common_stock",
                },
                # not a US name
                {
                    "id": "X.LSE",
                    "is_delisted": True,
                    "delisted_date": date(2015, 1, 1),
                    "cik": "2",
                    "security_type": "common_stock",
                },
                # an active name
                {"id": "LIVE.US", "cik": "3", "security_type": "common_stock"},
                # a delisted fund
                {
                    "id": "FUND.US",
                    "is_delisted": True,
                    "delisted_date": date(2015, 1, 1),
                    "cik": "4",
                    "security_type": "etf",
                },
            ]
        )
    )
    yield db
    db.close()


def test_delisted_us_stocks_since_2009_with_their_stored_sec_number(lake):
    assert delisted_us_ciks(lake) == {"OLD.US": "0000320193"}


def test_the_matched_share_per_delisting_year(lake):
    lake.con.execute(
        "INSERT INTO filed_fact_versions (ticker, issuer_cik, line_item, concept, unit,"
        " period_end, form, accession_number, filing_date, known_at, known_at_basis, value,"
        " source, natural_key) VALUES ('OLD.US', '0000320193', 'revenue', 'us-gaap:Revenues',"
        " 'USD', '2011-12-31', '10-K', 'a-1', '2012-02-01', '2012-02-01 10:00', 'acceptance',"
        " 1.0, 'edgar', 'k1')"
    )
    rows = delisted_match_by_year(lake)
    assert [(r.year, r.delisted, r.matched, r.loaded) for r in rows] == [(2012, 2, 1, 1)]
    assert rows[0].matched_share == 0.5


class _Response:
    def __init__(self, status: int, body: bytes) -> None:
        self.status_code = status
        self.content = body

    def json(self) -> Any:
        return json.loads(self.content)


class _Session:
    """The SEC's ticker list names AAPL only: OLD is not in it."""

    def __init__(self) -> None:
        self.urls: list[str] = []

    def get(self, url: str, headers: dict[str, str], timeout: float) -> _Response:
        self.urls.append(url)
        routes = {
            "https://www.sec.gov/files/company_tickers.json": "company_tickers.json",
            "https://data.sec.gov/submissions/CIK0000320193.json": (
                "submissions_CIK0000320193.json"
            ),
            "https://data.sec.gov/api/xbrl/companyfacts/CIK0000320193.json": (
                "companyfacts_CIK0000320193.json"
            ),
        }
        name = routes.get(url)
        if name is None:
            return _Response(404, b"")
        return _Response(200, (FIX / name).read_bytes())


def test_a_stored_sec_number_reads_a_delisted_company():
    session = _Session()
    source = EdgarDataSource(user_agent=AGENT, session=session, sleep=lambda s: None)
    source.use_ciks({"OLD.US": "0000320193"})
    rows = source.fetch_filed_facts("OLD.US")
    assert rows and {r.ticker for r in rows} == {"OLD.US"}
    assert "https://data.sec.gov/api/xbrl/companyfacts/CIK0000320193.json" in session.urls
    # the stored number wins over the SEC's current list, so a symbol a later
    # company reuses never reads that company's figures
    assert "https://www.sec.gov/files/company_tickers.json" not in session.urls


def test_the_backfill_lists_matched_delisted_names_for_facts(lake):
    from stonks.ingest.backfill.phases.edgar import DELISTED, EdgarPhase, delisted_unit

    class _Settings:
        skip_exchanges: list[str] = []
        edgar_filers: list[str] = []
        edgar_kinds = ["filings", "facts"]

    class _Ctx:
        settings = _Settings()

    ctx = _Ctx()
    ctx.lake = lake  # type: ignore[attr-defined]
    keys = [u.key for u in EdgarPhase().list_units(ctx)]  # type: ignore[arg-type]
    assert "LIVE.US" in keys
    assert f"{DELISTED}0000320193:OLD.US" in keys
    assert not any("GONE.US" in k for k in keys)
    assert delisted_unit(f"{DELISTED}0000320193:OLD.US") == ("OLD.US", "0000320193")
    assert delisted_unit("LIVE.US") is None


def test_the_backfill_fetches_a_delisted_name_by_its_number(lake):
    from stonks.ingest.backfill.phases.edgar import DELISTED, EdgarPhase
    from stonks.ingest.backfill.state import Unit

    session = _Session()
    source = EdgarDataSource(user_agent=AGENT, session=session, sleep=lambda s: None)

    class _Settings:
        edgar_kinds = ["filings", "insiders", "facts"]

    class _Ctx:
        settings = _Settings()

        def source_for(self, source_id: str) -> EdgarDataSource:
            return source

    unit = Unit("edgar", f"{DELISTED}0000320193:OLD.US", "US", 0, None, 0)
    out = EdgarPhase().fetch(_Ctx(), unit)  # type: ignore[arg-type]
    # only the figures as filed: filings and insider trades of a gone company
    # are not what the row asks for
    assert list(out) == ["facts:OLD.US"]
    assert out["facts:OLD.US"]


def test_known_at_of_loaded_delisted_history_is_the_filing(lake):
    """A delisted name's figures are visible from their filing's acceptance
    time, as for any other company (P12)."""
    source = EdgarDataSource(user_agent=AGENT, session=_Session(), sleep=lambda s: None)
    source.use_ciks({"OLD.US": "0000320193"})
    rows = source.fetch_filed_facts("OLD.US")
    assert all(r.known_at >= datetime.combine(r.filing_date, datetime.min.time()) for r in rows)
