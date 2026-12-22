"""SEC company facts as filed (REQ-LEAD-HIST-8): every figure of the
mapped line items as first filed, each later correction as its own version
with the accession number of the filing that made it, point in time.

Hermetic. ``companyfacts_CIK0000320193.json`` is hand-built in the shape of
``data.sec.gov/api/xbrl/companyfacts``, and its figures are illustrative. Only
``0000320193-26-000020`` is in the recorded submissions file, so it is the
one filing with an acceptance time."""

from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pytest

from stonks.ingest.sources.base import DataSource, DataSourceError, UnsupportedCapabilityError
from stonks.ingest.sources.edgar import EdgarDataSource
from stonks.ingest.sources.sec_facts import LINE_ITEMS, concept_line_items, parse_company_facts

FIX = Path(__file__).parent.parent / "fixtures" / "edgar"
AGENT = "Stonks tests admin@example.com"
FACTS = json.loads((FIX / "companyfacts_CIK0000320193.json").read_text())
ACCEPTED = {"0000320193-26-000020": datetime(2026, 7, 31, 10, 1, 2)}


def _rows() -> list[Any]:
    return parse_company_facts(FACTS, "AAPL.US", accepted=ACCEPTED)


def _of(concept: str) -> list[Any]:
    return [r for r in _rows() if r.concept == concept]


def test_only_mapped_concepts_are_kept_with_their_line_item() -> None:
    concepts = {r.concept for r in _rows()}
    assert concepts == {
        "us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax",
        "us-gaap:NetIncomeLoss",
        "us-gaap:Assets",
        "us-gaap:EarningsPerShareDiluted",
    }
    items = {r.concept: r.line_item for r in _rows()}
    assert items["us-gaap:Assets"] == "total_assets"
    assert items["us-gaap:NetIncomeLoss"] == "net_income"
    assert items["us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax"] == "revenue"
    assert all(r.issuer_cik == "0000320193" and r.ticker == "AAPL.US" for r in _rows())


def test_a_figure_repeated_in_later_filings_is_one_version_as_first_filed() -> None:
    assets = _of("us-gaap:Assets")
    assert len(assets) == 1
    first = assets[0]
    assert first.accession_number == "0000320193-25-000079"
    assert first.form == "10-K"
    assert first.value == 359241000000
    assert first.period_start is None  # an instant
    assert first.period_end == date(2025, 9, 27)


def test_a_correction_is_its_own_version_with_its_filing() -> None:
    income = _of("us-gaap:NetIncomeLoss")
    assert [(r.accession_number, r.value, r.form) for r in income] == [
        ("0000320193-26-000013", 24780000000, "10-Q"),
        ("0000320193-26-000017", 24680000000, "10-Q/A"),
    ]
    assert income[0].period_start == date(2025, 12, 28)
    assert income[1].filing_date == date(2026, 6, 15)


def test_known_at_is_the_acceptance_time_else_the_day_after_the_filing_date() -> None:
    revenue = {r.accession_number: r for r in _of(LINE_ITEMS["revenue"][1])}
    accepted = revenue["0000320193-26-000020"]
    assert accepted.known_at == datetime(2026, 7, 31, 10, 1, 2)
    assert accepted.known_at_basis == "acceptance"
    dated = revenue["0000320193-25-000079"]
    assert dated.known_at == datetime(2025, 11, 1)
    assert dated.known_at_basis == "filing_date"


def test_the_same_fact_twice_in_one_filing_is_stored_once() -> None:
    quarter = [r for r in _of(LINE_ITEMS["revenue"][1]) if r.period_end == date(2026, 6, 27)]
    assert len(quarter) == 1
    assert quarter[0].fiscal_period == "Q3"
    assert quarter[0].fiscal_year == 2026


def test_units_are_kept_as_filed() -> None:
    (eps,) = _of("us-gaap:EarningsPerShareDiluted")
    assert eps.unit == "USD/shares"
    assert eps.line_item == "eps_diluted"
    assert eps.value == pytest.approx(1.57)


def test_rows_come_oldest_known_first() -> None:
    known = [r.known_at for r in _rows()]
    assert known == sorted(known)


def test_a_payload_without_facts_is_refused() -> None:
    with pytest.raises(DataSourceError, match="company facts"):
        parse_company_facts({"cik": 1}, "X.US", accepted={})


def test_every_line_item_maps_to_qualified_concepts_only_once() -> None:
    seen: dict[str, str] = {}
    for item, concepts in LINE_ITEMS.items():
        assert concepts, item
        for concept in concepts:
            assert ":" in concept, concept
            assert concept not in seen, f"{concept} is under {seen.get(concept)} and {item}"
            seen[concept] = item
    assert concept_line_items() == seen
    # the five line items of the load check (REQ-LEAD-HIST-10)
    for item in ("revenue", "net_income", "total_assets", "operating_cash_flow"):
        assert item in LINE_ITEMS
    assert "total_stockholder_equity" in LINE_ITEMS


# ---- the source -------------------------------------------------------------------


class _Response:
    def __init__(self, status: int, body: bytes) -> None:
        self.status_code = status
        self.content = body

    def json(self) -> Any:
        return json.loads(self.content)


ROUTES = {
    "https://www.sec.gov/files/company_tickers.json": "company_tickers.json",
    "https://data.sec.gov/submissions/CIK0000320193.json": "submissions_CIK0000320193.json",
    "https://data.sec.gov/api/xbrl/companyfacts/CIK0000320193.json": (
        "companyfacts_CIK0000320193.json"
    ),
}


class _Session:
    def __init__(self) -> None:
        self.urls: list[str] = []

    def get(self, url: str, headers: dict[str, str], timeout: float) -> _Response:
        self.urls.append(url)
        name = ROUTES.get(url)
        if name is None:
            return _Response(404, b"")
        return _Response(200, (FIX / name).read_bytes())


def test_the_source_reads_company_facts_and_acceptance_times() -> None:
    session = _Session()
    source = EdgarDataSource(user_agent=AGENT, session=session, sleep=lambda s: None)
    rows = source.fetch_filed_facts("AAPL.US")
    assert "https://data.sec.gov/api/xbrl/companyfacts/CIK0000320193.json" in session.urls
    by_accession = {r.accession_number: r for r in rows if r.line_item == "revenue"}
    assert by_accession["0000320193-26-000020"].known_at == datetime(2026, 7, 31, 10, 1, 2)
    assert by_accession["0000320193-25-000079"].known_at_basis == "filing_date"


def test_other_sources_do_not_serve_filed_facts() -> None:
    class _Bare(DataSource):
        source_id = "bare"

        def list_tickers(self, exchange: str) -> list[str]:
            return []

        def fetch_prices(self, ticker: str, since: Any = None, until: Any = None) -> list[Any]:
            return []

        def fetch_fundamentals(self, ticker: str) -> Any:
            raise NotImplementedError

    with pytest.raises(UnsupportedCapabilityError):
        _Bare().fetch_filed_facts("AAPL.US")
