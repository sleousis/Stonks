"""SEC EDGAR source (roadmap 23.13): recorded responses, parsing into the
vendor-neutral rows, acceptance times as known_at, and fair access (a named
User-Agent, request spacing, backoff). Hermetic: a stub session serves the
fixtures in tests/fixtures/edgar, recorded from EDGAR on 2026-09-28."""

from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pytest
import requests

from stonks.config import EdgarSourceConfig, load_settings
from stonks.ingest.sources.base import UnsupportedCapabilityError
from stonks.ingest.sources.edgar import (
    EdgarDataSource,
    EdgarError,
    acceptance_time,
    parse_submissions,
    symbol_of,
)

FIX = Path(__file__).parent.parent / "fixtures" / "edgar"
AGENT = "Stonks tests admin@example.com"

ROUTES = {
    "https://www.sec.gov/files/company_tickers.json": "company_tickers.json",
    "https://data.sec.gov/submissions/CIK0000320193.json": "submissions_CIK0000320193.json",
    "https://data.sec.gov/submissions/CIK0001067983.json": "submissions_CIK0001067983.json",
    "https://data.sec.gov/submissions/CIK0000789019.json": "submissions_CIK0000789019.json",
    "https://data.sec.gov/submissions/CIK0000789019-submissions-002.json": (
        "CIK0000789019-submissions-002.json"
    ),
    "https://data.sec.gov/api/xbrl/companyfacts/CIK0000320193.json": (
        "companyfacts_CIK0000320193.json"
    ),
    "https://www.sec.gov/Archives/edgar/data/789019/000078901926000292/form4.xml": (
        "form4_0000789019-26-000292.xml"
    ),
    "https://www.sec.gov/Archives/edgar/data/789019/000119311203000005/edgar.xml": (
        "form4_0001193112-03-000005.xml"
    ),
    "https://www.sec.gov/Archives/edgar/data/789019/000119311403000002/edgar.xml": (
        "form4_0001193114-03-000002.xml"
    ),
    "https://www.sec.gov/Archives/edgar/data/320193/000114036126037584/form4.xml": (
        "form4_0001140361-26-037584.xml"
    ),
    "https://www.sec.gov/Archives/edgar/data/1067983/000119312526352200/index.json": (
        "index_0001193125-26-352200.json"
    ),
    "https://www.sec.gov/Archives/edgar/data/1067983/000119312526352200/56757.xml": (
        "infotable_0001193125-26-352200.xml"
    ),
}


class _Response:
    def __init__(self, status: int, body: bytes) -> None:
        self.status_code = status
        self.content = body

    def json(self) -> Any:
        return json.loads(self.content)


class _Session:
    """Serves recorded files; ``fail`` queues statuses to answer first."""

    def __init__(self, fail: list[int] | None = None) -> None:
        self.calls: list[tuple[str, dict[str, str]]] = []
        self.fail = list(fail or [])

    def get(self, url: str, headers: dict[str, str], timeout: float) -> _Response:
        self.calls.append((url, headers))
        if self.fail:
            return _Response(self.fail.pop(0), b"")
        name = ROUTES.get(url)
        if name is None:
            return _Response(404, b"")
        return _Response(200, (FIX / name).read_bytes())


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0
        self.slept: list[float] = []

    def time(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


def _source(session: _Session | None = None, clock: _Clock | None = None) -> EdgarDataSource:
    clock = clock or _Clock()
    return EdgarDataSource(
        user_agent=AGENT,
        session=session or _Session(),
        sleep=clock.sleep,
        clock=clock.time,
        retry_backoff_seconds=0.5,
    )


def test_a_user_agent_with_a_contact_is_required():
    with pytest.raises(EdgarError, match="User-Agent"):
        EdgarDataSource(user_agent="")
    with pytest.raises(EdgarError, match="contact"):
        EdgarDataSource(user_agent="stonks")
    EdgarDataSource(user_agent=AGENT)


def test_config_and_env(monkeypatch, tmp_path):
    cfg = EdgarSourceConfig()
    assert cfg.user_agent == "" and cfg.min_request_interval_seconds >= 0.1
    root = Path(__file__).resolve().parents[2]
    assert load_settings(root / "config" / "default.toml").sources.edgar == cfg
    monkeypatch.setenv("STONKS_EDGAR_USER_AGENT", AGENT)
    settings = load_settings(root / "config" / "default.toml")
    assert settings.sources.edgar.user_agent == AGENT
    assert EdgarDataSource.from_config(settings.sources.edgar)._agent == AGENT


def test_symbols_and_times():
    assert symbol_of("AAPL.US") == "AAPL"
    assert symbol_of("brk-b.us") == "BRK-B"
    assert symbol_of("MSFT") == "MSFT"
    with pytest.raises(EdgarError, match="US listings"):
        symbol_of("VOD.LSE")
    assert acceptance_time("2026-07-30T20:30:28.000Z") == datetime(2026, 7, 30, 20, 30, 28)


def test_filings_carry_acceptance_times_and_items():
    session = _Session()
    rows = _source(session).fetch_filings("AAPL.US")
    assert [r.form for r in rows] == ["8-K", "8-K", "8-K", "10-Q", "4", "4"]
    earnings = next(r for r in rows if "2.02" in r.items)
    assert earnings.items == ("2.02", "9.01")
    assert earnings.issuer_cik == "0000320193"
    # 20:30 UTC is 16:30 in New York: the release after the close
    assert earnings.known_at == datetime(2026, 7, 30, 20, 30, 28)
    assert earnings.filing_date == date(2026, 7, 30)
    assert earnings.url is not None and earnings.url.endswith("/aapl-20260730.htm")
    # every request named the client
    assert all(h["User-Agent"] == AGENT for _, h in session.calls)


def test_filings_filter_by_day_and_form():
    rows = _source().fetch_filings(
        "AAPL.US", since=date(2026, 4, 1), until=date(2026, 8, 31), forms=["8-K"]
    )
    assert [r.items for r in rows] == [("5.02",), ("2.02", "9.01")]


def test_insider_trades_from_form4_xml():
    rows = _source().fetch_insider_filings("AAPL.US", since=date(2026, 9, 20))
    (trade,) = rows
    assert trade.ticker == "AAPL.US"
    assert trade.transaction_date == date(2026, 9, 22)
    assert trade.filing_date == date(2026, 9, 24)
    assert trade.known_at == datetime(2026, 9, 24, 22, 30, 7)
    assert trade.owner_name == "Newstead Jennifer"
    assert trade.owner_relation == "officer"
    assert trade.owner_title == "SVP, GC and Government Affairs"
    assert trade.transaction_code == "S" and trade.acquired_disposed == "D"
    assert trade.shares == 2399 and trade.price == pytest.approx(340.06)
    assert trade.value == pytest.approx(2399 * 340.06)
    assert trade.post_transaction_amount == 44391
    assert trade.sec_link is not None and trade.sec_link.endswith("/form4.xml")
    assert "xsl" not in trade.sec_link
    assert (trade.accession_number, trade.line, trade.form) == ("0001140361-26-037584", 0, "4")


def test_institutional_holdings_from_13f():
    rows = _source().fetch_institutional_holdings(
        "1067983", since=date(2026, 8, 1), tickers={"037833100": "AAPL.US"}
    )
    assert len(rows) == 3
    ally, apple, apple2 = rows
    assert ally.cusip == "02005N100" and ally.ticker is None
    assert apple.ticker == "AAPL.US" and apple.issuer_name == "APPLE INC"
    assert apple.amount == 692000 and apple.amount_type == "shares"
    assert apple.value_usd == 200237120  # dollars since 2023
    assert apple.investment_discretion == "defined"
    assert apple.report_period == date(2026, 6, 30)
    assert apple.known_at == datetime(2026, 8, 14, 20, 5, 4)
    assert apple.filer_cik == "0001067983"
    assert apple.filer_name == "BERKSHIRE HATHAWAY INC"
    assert [r.line for r in rows] == [0, 1, 2]
    assert apple2.amount == 3840000


def test_old_13f_values_were_thousands():
    from stonks.ingest.filing_schemas import CorporateFilingRow
    from stonks.ingest.sources.edgar import parse_information_table

    filing = CorporateFilingRow(
        accession_number="x",
        ticker="x",
        issuer_cik="0000000001",
        form="13F-HR",
        filing_date=date(2022, 11, 14),
        known_at=datetime(2022, 11, 14, 21),
        period_of_report=date(2022, 9, 30),
    )
    xml = (FIX / "infotable_0001193125-26-352200.xml").read_bytes()
    rows = parse_information_table(xml, filing=filing)
    assert rows[1].value_usd == 200237120 * 1000


def test_requests_are_spaced_under_the_sec_limit():
    clock = _Clock()
    source = _source(clock=clock)
    source.fetch_filings("AAPL.US")
    source.fetch_filings("BRK-B.US")
    assert clock.slept and all(s <= 0.125 + 1e-9 for s in clock.slept)
    assert len(clock.slept) >= 2  # the ticker map is read once, each request waits its turn


def test_backoff_on_429_then_success():
    clock = _Clock()
    session = _Session(fail=[429, 503])
    rows = _source(session, clock).fetch_filings("AAPL.US")
    assert rows
    assert 0.5 in clock.slept and 1.0 in clock.slept


def test_errors_are_soft_fail_types():
    with pytest.raises(EdgarError, match="no company"):
        _source().fetch_filings("NOPE.US")
    session = _Session(fail=[403])
    with pytest.raises(EdgarError, match="403"):
        _source(session).fetch_filings("AAPL.US")
    with pytest.raises(UnsupportedCapabilityError):
        list(_source().fetch_prices("AAPL.US"))
    with pytest.raises(EdgarError, match="filing table"):
        parse_submissions({"filings": {"recent": {}}}, "X")


def test_network_errors_retry_then_raise():
    class Broken(_Session):
        def get(self, url, headers, timeout):
            raise requests.ConnectionError("down")

    with pytest.raises(requests.ConnectionError):
        _source(Broken()).fetch_filings("AAPL.US")


def test_request_spacing_holds_across_threads():
    """The backfill fetches on two threads through one source, so the
    spacing must hold for every request, not per thread (SEC fair access)."""
    import threading
    import time

    stamps: list[float] = []

    class _Timed:
        def get(self, url: str, headers: dict[str, str], timeout: float) -> _Response:
            stamps.append(time.monotonic())
            return _Response(200, b"{}")

    source = EdgarDataSource(user_agent=AGENT, session=_Timed(), min_request_interval_seconds=0.1)
    threads = [
        threading.Thread(target=lambda: [source._json(f"https://x.test/{i}") for i in range(2)])
        for _ in range(4)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    gaps = [b - a for a, b in zip(sorted(stamps), sorted(stamps)[1:], strict=False)]
    assert len(stamps) == 8
    assert min(gaps) >= 0.09


@pytest.mark.parametrize("status", [429, 403])
def test_a_rate_refusal_is_a_rate_limit_not_a_failure(status):
    """SEC answers 403 (or 429) when a client goes too fast. The runner
    must pause on it instead of failing unit after unit."""
    from stonks.ingest.sources.base import RateLimitedError

    clock = _Clock()
    source = _source(_Session(fail=[status] * 10), clock)
    with pytest.raises(RateLimitedError):
        source.fetch_filings("AAPL.US")


def test_a_403_for_one_page_is_told_from_a_client_edgar_refuses():
    """The SEC answers 403 for a client that goes too fast, one it does not
    accept and a page it does not give out. Only the last is about the page."""
    from stonks.ingest.sources.base import RateLimitedError, is_transient
    from stonks.ingest.sources.edgar import EdgarPageRefusedError

    class _Refuses(_Session):
        def __init__(self, needle: str) -> None:
            super().__init__()
            self.needle = needle

        def get(self, url: str, headers: dict[str, str], timeout: float) -> _Response:
            if self.needle in url:
                self.calls.append((url, headers))
                return _Response(403, b"")
            return super().get(url, headers, timeout)

    page = _Refuses("CIK0000789019")
    with pytest.raises(EdgarPageRefusedError, match=r"CIK0000789019\.json only") as refused:
        _source(page).fetch_filings("MSFT.US")
    assert not is_transient(refused.value)

    with pytest.raises(RateLimitedError, match="user_agent"):
        _source(_Refuses("https://")).fetch_filings("MSFT.US")


# ---- REQ-DATA-SRC-10: name, contact, pace, and the skip message -------------------


def test_every_request_carries_the_name_and_contact_and_waits_its_turn():
    """Each request names the client with a contact, and no two requests
    leave less than 0.125 s apart (8 a second, under the SEC's 10)."""
    stamps: list[float] = []
    clock = _Clock()

    class _Stamped(_Session):
        def get(self, url, headers, timeout):
            stamps.append(clock.now)
            return super().get(url, headers, timeout)

    session = _Stamped()
    source = _source(session, clock)
    source.fetch_filings("AAPL.US")
    source.fetch_filings("BRK-B.US")
    assert len(stamps) >= 3
    assert all(b - a >= 0.125 - 1e-9 for a, b in zip(stamps, stamps[1:], strict=False))
    assert all(h["User-Agent"] == AGENT for _, h in session.calls)
    assert "@" in AGENT and " " in AGENT


def test_the_spacing_never_goes_under_the_floor():
    clock = _Clock()
    source = EdgarDataSource(
        user_agent=AGENT,
        session=_Session(),
        sleep=clock.sleep,
        clock=clock.time,
        min_request_interval_seconds=0.01,
    )
    source.fetch_filings("AAPL.US")
    source.fetch_filings("AAPL.US")
    assert clock.slept and min(clock.slept) >= 0.125 - 1e-9
    with pytest.raises(ValueError):
        EdgarSourceConfig(min_request_interval_seconds=0.1)
    assert EdgarSourceConfig().min_request_interval_seconds == 0.125


def test_the_backfill_phase_skips_with_a_message_until_the_agent_is_set():
    from stonks.ingest.backfill.phases.edgar import EdgarPhase

    class _Ctx:
        def __init__(self, agent: str) -> None:
            self.agent = agent

        def source_for(self, source_id: str):
            assert source_id == "edgar"
            return EdgarDataSource(user_agent=self.agent, session=_Session())

    phase = EdgarPhase()
    message = phase.ready(_Ctx(""))  # type: ignore[arg-type]
    assert message is not None
    assert message.startswith("SEC EDGAR is not set up")
    assert "user_agent" in message and "STONKS_EDGAR_USER_AGENT" in message
    assert phase.ready(_Ctx(AGENT)) is None  # type: ignore[arg-type]


# ---- performance plan row 8: fewer SEC requests per ticker ---------------------------


def _submission_calls(session: _Session) -> list[str]:
    return [url for url, _ in session.calls if "/submissions/" in url]


def test_one_backfill_unit_reads_the_submissions_once():
    """The backfill asks for filings, insider trades and filed facts of one
    ticker in a row. The submissions list (and its older pages) is fetched
    once for all three, not once per kind."""
    session = _Session()
    source = _source(session)
    assert len(source.fetch_filings("AAPL.US")) == 6
    assert len(source.fetch_insider_filings("AAPL.US")) == 1
    assert source.fetch_filed_facts("AAPL.US")
    assert _submission_calls(session) == ["https://data.sec.gov/submissions/CIK0000320193.json"]

    session = _Session()
    source = _source(session)
    filings = source.fetch_filings("MSFT.US")
    source.fetch_insider_filings("MSFT.US")
    assert len(filings) == 9  # the recent list and the older page
    assert _submission_calls(session) == [
        "https://data.sec.gov/submissions/CIK0000789019.json",
        "https://data.sec.gov/submissions/CIK0000789019-submissions-002.json",
    ]


def test_the_submissions_are_read_again_after_a_while():
    """The reuse is short lived: a later run sees new filings."""
    session = _Session()
    clock = _Clock()
    source = _source(session, clock)
    source.fetch_filings("AAPL.US")
    clock.now += 3600
    source.fetch_filings("AAPL.US")
    assert len(_submission_calls(session)) == 2


def test_a_filter_on_a_reused_list_matches_a_fresh_read():
    reused = _source()
    reused.fetch_filings("AAPL.US")
    window = {"since": date(2026, 4, 1), "until": date(2026, 8, 31), "forms": ["8-K"]}
    assert reused.fetch_filings("AAPL.US", **window) == _source().fetch_filings("AAPL.US", **window)


def test_the_reuse_holds_a_few_companies_at_most():
    """Memory stays bounded however many tickers one source serves."""
    from stonks.ingest.sources import edgar

    session = _Session()
    source = _source(session)
    for ticker in ("AAPL.US", "MSFT.US", "BRK-B.US") * 2:
        source.fetch_filings(ticker)
    assert len(source._pages) <= edgar._PAGE_CACHE_SIZE


def test_form4_reports_from_before_xml_are_not_requested():
    """Form 4 was filed on paper or as HTML or text until XML became
    mandatory on 2003-06-30. Those documents hold no XML to parse, so the
    source no longer asks the SEC for them. An XML report filed before the
    date is still read."""
    session = _Session()
    rows = _source(session).fetch_insider_filings("MSFT.US")
    documents = [url for url, _ in session.calls if "/Archives/" in url]
    assert documents == [
        "https://www.sec.gov/Archives/edgar/data/789019/000119311403000002/edgar.xml",
        "https://www.sec.gov/Archives/edgar/data/789019/000119311203000005/edgar.xml",
        "https://www.sec.gov/Archives/edgar/data/789019/000078901926000292/form4.xml",
    ]
    assert [r.filing_date for r in rows] == [date(2026, 12, 15)]


def test_a_report_after_the_xml_date_is_read_whatever_its_name():
    """The 2003-06-30 date is the backstop: a later Form 4 is requested
    even when its primary document is not named .xml."""
    from stonks.ingest.filing_schemas import CorporateFilingRow
    from stonks.ingest.sources.edgar import form4_has_xml

    def filing(day: date, document: str | None) -> CorporateFilingRow:
        url = f"https://www.sec.gov/Archives/edgar/data/1/1/{document}" if document else None
        return CorporateFilingRow(
            accession_number="x",
            ticker="X.US",
            issuer_cik="0000000001",
            form="4",
            filing_date=day,
            known_at=datetime(day.year, day.month, day.day, 21),
            url=url,
        )

    assert form4_has_xml(filing(date(2003, 5, 2), "xslF345X01/edgar.xml"))
    assert not form4_has_xml(filing(date(2003, 5, 2), "edgar.htm"))
    assert not form4_has_xml(filing(date(2001, 12, 26), "a2066728z4.txt"))
    assert form4_has_xml(filing(date(2003, 6, 30), "edgar.htm"))
    assert form4_has_xml(filing(date(2026, 1, 5), "form4"))
    assert not form4_has_xml(filing(date(2026, 1, 5), None))


# ---- a server that starts to refuse in the middle of a company ---------------------


class _ManyReports(_Session):
    """AAPL with eight Form 4 reports and a manager with eight 13F reports,
    all in the recorded layout. After ``good`` documents the server answers
    ``then`` to every document."""

    def __init__(self, good: int = 99, then: int = 503) -> None:
        super().__init__()
        self.good = good
        self.then = then
        self.documents = 0

    def get(self, url: str, headers: dict[str, str], timeout: float) -> _Response:
        self.calls.append((url, headers))
        if "/submissions/" in url:
            holdings = "0001067983" in url
            recent = {
                "accessionNumber": [f"0000000001-26-{i:06d}" for i in range(8)],
                "form": ["13F-HR" if holdings else "4"] * 8,
                "filingDate": [f"2026-0{i + 1}-15" for i in range(8)],
                "acceptanceDateTime": [f"2026-0{i + 1}-15T21:00:00.000Z" for i in range(8)],
                "reportDate": ["2025-12-31"] * 8,
                "items": [""] * 8,
                "primaryDocument": ["form4.xml"] * 8,
            }
            body = {"cik": "1", "name": "A Co", "filings": {"recent": recent, "files": []}}
            return _Response(200, json.dumps(body).encode())
        if "/Archives/" not in url:
            return _Response(200, (FIX / ROUTES[url]).read_bytes())
        self.documents += 1
        if self.documents > self.good:
            return _Response(self.then, b"")
        if url.endswith("index.json"):
            items = {"directory": {"item": [{"name": "56757.xml", "type": "text.gif"}]}}
            return _Response(200, json.dumps(items).encode())
        name = "infotable_0001193125-26-352200.xml"
        if url.endswith("form4.xml"):
            name = "form4_0001140361-26-037584.xml"
        return _Response(200, (FIX / name).read_bytes())


def _insiders(source: EdgarDataSource) -> list[Any]:
    return list(source.fetch_insider_filings("AAPL.US"))


def _holdings(source: EdgarDataSource) -> list[Any]:
    return list(source.fetch_institutional_holdings("1067983"))


@pytest.mark.parametrize("fetch", [_insiders, _holdings])
@pytest.mark.parametrize("status", [403, 429, 500, 503])
def test_a_server_that_refuses_half_way_never_returns_half_the_reports(fetch, status):
    from stonks.ingest.sources.base import RateLimitedError, SourceUnavailableError
    from stonks.ingest.sources.edgar import EdgarPageRefusedError

    assert len({r.filing_date for r in fetch(_source(_ManyReports()))}) == 8
    session = _ManyReports(good=4, then=status)
    # after a 403 the pages every client may read still answer here
    expected = {403: EdgarPageRefusedError, 429: RateLimitedError}.get(
        status, SourceUnavailableError
    )
    with pytest.raises(expected):
        fetch(_source(session))
    # one refused document with its retries, not one for every report left
    assert session.documents <= 4 + 4


@pytest.mark.parametrize("fetch", [_insiders, _holdings])
def test_a_report_edgar_does_not_have_costs_only_itself(fetch):
    session = _ManyReports(good=4, then=404)
    rows = fetch(_source(session))
    assert 0 < len({r.filing_date for r in rows}) < 8


def _cover(kind: str | None, number: int | None = None, flag: str = "true") -> bytes:
    """A 13F cover page in EDGAR's layout, with made-up values."""
    info = f"<amendmentInfo><amendmentType>{kind}</amendmentType></amendmentInfo>" if kind else ""
    no = f"<amendmentNo>{number}</amendmentNo>" if number is not None else ""
    return (
        '<?xml version="1.0"?><edgarSubmission xmlns="http://www.sec.gov/edgar/thirteenffiler">'
        f"<formData><coverPage><isAmendment>{flag}</isAmendment>{no}{info}"
        "</coverPage></formData></edgarSubmission>"
    ).encode()


@pytest.mark.parametrize(
    ("form", "cover", "expected"),
    [
        ("13F-HR", _cover(None, flag="false"), ("original", None)),
        ("13F-HR/A", _cover("RESTATEMENT", 1), ("restatement", 1)),
        ("13F-HR/A", _cover("NEW HOLDINGS", 2), ("new_holdings", 2)),
        # the form type and the cover page disagree in some filings, both ways
        ("13F-HR", _cover("NEW HOLDINGS", 1), ("new_holdings", 1)),
        ("13F-HR/A", _cover(None, flag="false"), ("unspecified", None)),
        ("13F-HR/A", _cover("SOMETHING ELSE", 3), ("unspecified", 3)),
        ("13F-HR/A", None, ("unspecified", None)),
        ("13F-HR", None, ("original", None)),
    ],
)
def test_the_cover_page_says_what_a_13f_report_does(form, cover, expected):
    from stonks.ingest.sources.edgar import report_role

    assert report_role(form, cover) == expected


def test_a_13f_report_carries_the_role_of_its_cover_page(monkeypatch):
    class _WithCover(_Session):
        def get(self, url: str, headers: dict[str, str], timeout: float) -> _Response:
            if url.endswith("/000119312526352200/primary_doc.xml"):
                return _Response(200, _cover("RESTATEMENT", 1))
            return super().get(url, headers, timeout)

    rows = _source(_WithCover()).fetch_institutional_holdings("1067983", since=date(2026, 8, 1))
    assert {(r.report_role, r.amendment_number) for r in rows} == {("restatement", 1)}
    # a cover page EDGAR does not have costs nothing: the form type decides
    rows = _source().fetch_institutional_holdings("1067983", since=date(2026, 8, 1))
    assert len(rows) == 3 and {r.report_role for r in rows} == {"original"}


ARCHIVE = "https://www.sec.gov/Archives/edgar/data/320193/000032019326000001"


def _filing(url: str | None) -> Any:
    from stonks.ingest.filing_schemas import CorporateFilingRow

    return CorporateFilingRow(
        accession_number="0000320193-26-000001",
        ticker="AAPL.US",
        issuer_cik="0000320193",
        form="10-K",
        filing_date=date(2026, 1, 30),
        known_at=datetime(2026, 1, 30, 21),
        url=url,
    )


class _Document(_Session):
    def __init__(self, body: bytes) -> None:
        super().__init__()
        self.body = body

    def get(self, url: str, headers: dict[str, str], timeout: float) -> _Response:
        self.calls.append((url, headers))
        return _Response(200, self.body)


def test_the_main_document_of_a_filing_is_read_as_text():
    session = _Document("<p>Securities. Caf\u00e9 \u201csales\u201d</p>".encode())
    source = _source(session)
    assert "Caf\u00e9" in source.fetch_filing_document(_filing(f"{ARCHIVE}/a10-k.htm"))
    assert session.calls[0][1]["User-Agent"] == AGENT
    old = _source(_Document("<p>Securities. \u201csales\u201d</p>".encode("cp1252")))
    assert "\u201csales\u201d" in old.fetch_filing_document(_filing(f"{ARCHIVE}/a10-k.htm"))


@pytest.mark.parametrize(
    "url",
    [
        None,
        "https://example.org/Archives/edgar/data/320193/000032019326000001/a.htm",
        "https://www.sec.gov/files/320193/000032019326000001/a.htm",
        f"{ARCHIVE}/../../../../a.htm",
        f"{ARCHIVE}/%2e%2e/a.htm",
        f"{ARCHIVE}/a.htm?x=1",
        f"{ARCHIVE}/a.pdf",
        f"{ARCHIVE}/a.txt",
    ],
)
def test_only_a_page_of_the_archive_is_asked_for(url):
    from stonks.ingest.sources.edgar import EdgarNoTextError

    session = _Document(b"")
    with pytest.raises(EdgarNoTextError):
        _source(session).fetch_filing_document(_filing(url))
    assert session.calls == []


def test_every_source_of_the_process_shares_one_pace():
    """The SEC counts requests per address, and the backfill, an ingest job
    and a person reading a filing each hold their own source."""
    one, two = EdgarDataSource(user_agent=AGENT), EdgarDataSource(user_agent=AGENT)
    assert one._pace is two._pace
    assert _source()._pace is not one._pace  # a test clock keeps its own
