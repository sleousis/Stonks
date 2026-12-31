"""SEC EDGAR as a ``DataSource`` (roadmap 23.13): primary-source filings,
point in time.

All free and keyless:

- **Filings** (:meth:`EdgarDataSource.fetch_filings`): every filing in a
  company's submission history, with the SEC acceptance time as
  ``known_at`` and, for current reports (8-K), the item codes (``2.02``
  earnings, ``5.02`` officer changes, ...). The event study and the
  calendar read these.
- **Insider trades** (:meth:`EdgarDataSource.fetch_insider_filings`): the
  non-derivative lines of each Form 4, with the acceptance time of the
  Form 4 as ``known_at``: the moment the market could first see the trade.
- **Statement figures as filed** (:meth:`EdgarDataSource.fetch_filed_facts`):
  the company facts of each XBRL filing, the first value of each figure
  and every later correction, with the filing's accession number and
  acceptance time (:mod:`stonks.ingest.sources.sec_facts`).
- **Institutional holdings** (:meth:`EdgarDataSource.fetch_institutional_holdings`):
  every line of a manager's 13F holdings report, by CUSIP, with what the
  report does to its quarter: the first one, a restatement or added
  holdings (its cover page).
- **The text of a filing** (:meth:`EdgarDataSource.fetch_filing_document`):
  the main document as HTML, for :mod:`stonks.ingest.filing_text`.

Endpoints (plain HTTP, ``requests``): ``/files/company_tickers.json``
(ticker to CIK), ``data.sec.gov/submissions/CIK##########.json`` (the
filing list), ``data.sec.gov/api/xbrl/companyfacts/CIK##########.json``
(the tagged statement figures), and the filing documents under ``/Archives/edgar/data``.

**Fair access** (https://www.sec.gov/os/accessing-edgar-data): every
request names the client in its User-Agent (a name and a contact address
from ``[sources.edgar] user_agent``; the source refuses to start without
one), requests are spaced by ``min_request_interval_seconds`` (the SEC
allows 10 a second), and a 429 or 5xx backs off and retries.

**Times.** ``acceptanceDateTime`` in the submissions JSON is UTC: an Apple
earnings 8-K accepted at 20:30 is the 16:30 New York release after the
close. Rows keep it as naive UTC.

The XML is parsed with the standard library, whose expat refuses entity
expansion attacks and never fetches external entities.
"""

from __future__ import annotations

import re
import threading
import time
import xml.etree.ElementTree as ET
from collections import OrderedDict
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import UTC, date, datetime
from typing import Any, Literal

import requests

from stonks.ingest.filing_schemas import (
    CorporateFilingRow,
    FiledFactRow,
    HoldingsReportRole,
    InstitutionalHoldingRow,
)
from stonks.ingest.schemas import FinancialStatementsBundle, InsiderTransactionRow, RawPriceBar
from stonks.ingest.sources.base import (
    DataSource,
    DataSourceError,
    RateLimitedError,
    SourceUnavailableError,
    UnknownSymbolError,
    UnsupportedCapabilityError,
    check_answer_size,
    is_transient,
)
from stonks.ingest.sources.sec_facts import parse_company_facts
from stonks.logging import get_logger

__all__ = [
    "EdgarDataSource",
    "EdgarError",
    "EdgarNoTextError",
    "acceptance_time",
    "form4_has_xml",
    "parse_form4",
    "parse_information_table",
    "parse_submissions",
    "report_role",
    "symbol_of",
]

_log = get_logger("stonks.ingest.sources.edgar")

SOURCE_ID = "edgar"
INSIDER_FORMS = ("4", "4/A")
HOLDINGS_FORMS = ("13F-HR", "13F-HR/A")
_COVER_PAGE = "primary_doc.xml"
#: ``<CIK>/<accession>/<file>.htm`` under the archive, plain names only.
_DOCUMENT_PATH = re.compile(r"[0-9]+/[0-9]+/[A-Za-z0-9._/-]+\.html?", re.IGNORECASE)
#: 13F values were reported in thousands of dollars before this filing date.
_DOLLAR_VALUES_FROM = date(2023, 1, 3)
_RETRY_STATUS = frozenset({429, 500, 502, 503, 504})
#: The shortest gap between two requests (8 a second, under the SEC's 10).
MIN_REQUEST_INTERVAL_SECONDS = 0.125
#: Form 4 had to be filed as XML from this day. Earlier reports are paper,
#: HTML or text unless their primary document is XML.
FORM4_XML_FROM = date(2003, 6, 30)
#: Submissions pages kept for reuse, so one backfill unit (filings, insider
#: trades, filed facts) reads a company's list once. A few companies at most.
_PAGE_CACHE_SIZE = 16
#: How long a kept page is reused before EDGAR is asked again.
_PAGE_TTL_SECONDS = 300.0
#: The submissions columns the parser reads; the rest is dropped before a
#: page is kept.
_SUBMISSION_COLUMNS = (
    "accessionNumber",
    "form",
    "filingDate",
    "acceptanceDateTime",
    "items",
    "primaryDocument",
    "reportDate",
)

Relation = Literal["officer", "director", "officer_and_director", "ten_percent_owner", "other"]


class EdgarError(DataSourceError):
    """EDGAR refused a request or sent something we cannot read."""


class EdgarUnknownTickerError(EdgarError, UnknownSymbolError):
    """EDGAR's ticker list has no company with this ticker."""


class EdgarNoTextError(EdgarError):
    """The filing has no document whose text we can read."""


class EdgarRateLimitedError(EdgarError, RateLimitedError):
    """EDGAR refused requests for going too fast (403 or 429)."""


class EdgarPageRefusedError(EdgarError):
    """EDGAR refuses this one page (403) while it answers others, so asking
    slower does not help. What the page holds is not known."""


class EdgarUnavailableError(EdgarError, SourceUnavailableError):
    """EDGAR is failing (a 5xx, or a page that is not JSON), so what it did
    not send is not known."""


#: Statuses the SEC answers when a client goes past its request rate. It
#: also answers 403 for a client it does not accept and for a page it does
#: not give out (:meth:`EdgarDataSource._refusal` tells them apart).
_RATE_STATUS = frozenset({403, 429})
#: Pages every accepted client may read, one on each host.
_KNOWN_PAGE = "/files/company_tickers.json"
_KNOWN_DATA_PAGE = "/submissions/CIK0000320193.json"


def _loses_reports(exc: EdgarError) -> bool:
    """Whether skipping the report ``exc`` is about would hide one EDGAR
    has: it is failing, refusing the client or refusing the page."""
    return is_transient(exc) or isinstance(exc, EdgarPageRefusedError)


# ---- parsing ------------------------------------------------------------------------


def symbol_of(ticker: str) -> str:
    """The exchange symbol of a Stonks ticker (``AAPL.US`` -> ``AAPL``,
    ``BRK-B.US`` -> ``BRK-B``). EDGAR lists US issuers only."""
    base, _, suffix = ticker.strip().upper().rpartition(".")
    if not base:
        return suffix
    if suffix != "US":
        raise EdgarError(f"EDGAR covers US listings only, not {ticker!r}")
    return base


def acceptance_time(text: str) -> datetime:
    """``2026-07-30T20:30:28.000Z`` as a naive UTC datetime."""
    stamp = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if stamp.tzinfo is not None:
        stamp = stamp.astimezone(UTC).replace(tzinfo=None)
    return stamp


def _day(text: Any) -> date | None:
    if not text:
        return None
    try:
        return date.fromisoformat(str(text)[:10])
    except ValueError:
        return None


def _archive(base_url: str, cik: str | int, accession: str, document: str = "") -> str:
    folder = f"{base_url}/Archives/edgar/data/{int(cik)}/{accession.replace('-', '')}"
    return f"{folder}/{document}" if document else folder


def parse_submissions(
    payload: dict[str, Any],
    ticker: str,
    *,
    since: date | None = None,
    until: date | None = None,
    forms: Sequence[str] | None = None,
    base_url: str = "https://www.sec.gov",
) -> list[CorporateFilingRow]:
    """The filings of a submissions payload (or one of its older pages,
    which hold the same columns at the top level), oldest first."""
    table = payload.get("filings", {}).get("recent", payload)
    cik = str(payload.get("cik") or "").lstrip("0") or None
    columns = ("accessionNumber", "form", "filingDate", "acceptanceDateTime")
    if not all(isinstance(table.get(c), list) for c in columns):
        raise EdgarError("the submissions payload has no filing table")
    n = len(table["accessionNumber"])
    rows: list[CorporateFilingRow] = []
    for i in range(n):
        form = str(table["form"][i])
        if forms is not None and form not in forms:
            continue
        accepted = acceptance_time(str(table["acceptanceDateTime"][i]))
        day = accepted.date()
        if (since is not None and day < since) or (until is not None and day > until):
            continue
        accession = str(table["accessionNumber"][i])
        filer = cik or str(int(accession.split("-")[0]))
        items_raw = str((table.get("items") or [""] * n)[i] or "")
        document = str((table.get("primaryDocument") or [""] * n)[i] or "")
        report = (table.get("reportDate") or [None] * n)[i]
        rows.append(
            CorporateFilingRow(
                accession_number=accession,
                ticker=ticker,
                issuer_cik=filer.zfill(10),
                form=form,
                filing_date=_day(table["filingDate"][i]) or day,
                known_at=accepted,
                period_of_report=_day(report),
                items=tuple(c.strip() for c in items_raw.split(",") if c.strip()),
                url=_archive(base_url, filer, accession, document) if document else None,
            )
        )
    return sorted(rows, key=lambda r: (r.known_at, r.accession_number))


def form4_has_xml(filing: CorporateFilingRow) -> bool:
    """Whether an ownership report's primary document can hold Form 4 XML:
    its name ends in ``.xml``, or it was filed on or after 2003-06-30, when
    XML became mandatory (the backstop, so a later report is never skipped
    on its name alone)."""
    if not filing.url:
        return False
    if filing.url.lower().endswith(".xml"):
        return True
    return filing.filing_date >= FORM4_XML_FROM


def _slim(payload: Any) -> Any:
    """A submissions payload (or older page) with only what the parser and
    the callers read, so a kept page stays small."""
    if not isinstance(payload, dict):
        return payload
    filings = payload.get("filings")
    if isinstance(filings, dict):
        recent = filings.get("recent")
        out: dict[str, Any] = {k: payload[k] for k in ("cik", "name") if k in payload}
        out["filings"] = {
            "recent": _columns(recent) if isinstance(recent, dict) else recent,
            "files": filings.get("files", []),
        }
        return out
    out = _columns(payload)
    if "cik" in payload:
        out["cik"] = payload["cik"]
    return out


def _columns(table: dict[str, Any]) -> dict[str, Any]:
    return {k: table[k] for k in _SUBMISSION_COLUMNS if k in table}


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _find(el: ET.Element | None, *path: str) -> ET.Element | None:
    """The first descendant along ``path`` of local tag names (namespaces
    ignored)."""
    node = el
    for name in path:
        if node is None:
            return None
        node = next((c for c in node if _local(c.tag) == name), None)
    return node


def _text(el: ET.Element | None, *path: str) -> str | None:
    node = _find(el, *path)
    if node is None:
        return None
    value = _find(node, "value")  # Form 4 wraps most values in <value>
    text = (value if value is not None else node).text
    return text.strip() if text and text.strip() else None


def _number(el: ET.Element | None, *path: str) -> float | None:
    text = _text(el, *path)
    if text is None:
        return None
    try:
        return float(text.replace(",", ""))
    except ValueError:
        return None


def _flag(el: ET.Element | None, *path: str) -> bool:
    return (_text(el, *path) or "").lower() in ("1", "true")


def _xml(text: str | bytes) -> ET.Element:
    try:
        return ET.fromstring(text.strip() if isinstance(text, str) else text)
    except ET.ParseError as exc:
        raise EdgarError(f"unreadable XML: {exc}") from None


def _relation(owner: ET.Element | None) -> tuple[Relation, str | None]:
    rel = _find(owner, "reportingOwnerRelationship")
    officer, director = _flag(rel, "isOfficer"), _flag(rel, "isDirector")
    title = _text(rel, "officerTitle")
    if officer and director:
        return "officer_and_director", title
    if officer:
        return "officer", title
    if director:
        return "director", title
    if _flag(rel, "isTenPercentOwner"):
        return "ten_percent_owner", title
    return "other", title


def parse_form4(
    xml: str | bytes, *, ticker: str, filing: CorporateFilingRow, url: str | None = None
) -> list[InsiderTransactionRow]:
    """The non-derivative trades of one Form 4. Derivative lines (option
    grants and exercises) are left out: they are not open-market trades.
    Every row carries the Form 4's acceptance time as ``known_at``, its
    accession number and form type, and the line's number in the report."""
    root = _xml(xml)
    owner = _find(root, "reportingOwner")
    relation, title = _relation(owner)
    name = _text(owner, "reportingOwnerId", "rptOwnerName")
    owner_cik = _text(owner, "reportingOwnerId", "rptOwnerCik")
    table = _find(root, "nonDerivativeTable")
    entries = () if table is None else tuple(table)
    trades = [e for e in entries if _local(e.tag) == "nonDerivativeTransaction"]
    rows: list[InsiderTransactionRow] = []
    for number, line in enumerate(trades):
        traded = _day(_text(line, "transactionDate"))
        if traded is None:
            continue
        shares = _number(line, "transactionAmounts", "transactionShares")
        price = _number(line, "transactionAmounts", "transactionPricePerShare")
        side = _text(line, "transactionAmounts", "transactionAcquiredDisposedCode")
        rows.append(
            InsiderTransactionRow(
                ticker=ticker,
                transaction_date=traded,
                filing_date=filing.filing_date,
                owner_name=name,
                owner_cik=owner_cik,
                owner_relation=relation,
                owner_title=title,
                transaction_code=_text(line, "transactionCoding", "transactionCode"),
                acquired_disposed=side if side in ("A", "D") else None,
                shares=shares,
                price=price,
                value=shares * price if shares is not None and price is not None else None,
                post_transaction_amount=_number(
                    line, "postTransactionAmounts", "sharesOwnedFollowingTransaction"
                ),
                sec_link=url or filing.url,
                known_at=filing.known_at,
                accession_number=filing.accession_number,
                line=number,
                form=filing.form,
            )
        )
    return rows


_DISCRETION = {"SOLE": "sole", "DFND": "defined", "OTR": "other"}
_AMOUNT = {"SH": "shares", "PRN": "principal"}


_AMENDMENT_ROLE: dict[str, HoldingsReportRole] = {
    "RESTATEMENT": "restatement",
    "NEW HOLDINGS": "new_holdings",
}


def report_role(form: str, cover: str | bytes | None) -> tuple[HoldingsReportRole, int | None]:
    """What a 13F report does to its quarter, and its amendment number, from
    its form type and its cover page (``primary_doc.xml``, None when it
    cannot be read). The two disagree in some filings, so either one makes it
    an amendment. One that does not say whether it replaces or adds is
    ``unspecified``, never guessed.

    The rules are ported from Vibe-Trading,
    ``agent/src/tools/institutional_holdings_tool.py``
    (third_party/vibe-trading). Copyright (c) 2026 Vibe-Trading Contributors,
    MIT."""
    page = None if cover is None else _find(_xml(cover), "formData", "coverPage")
    if not (form.upper().endswith("/A") or _flag(page, "isAmendment")):
        return "original", None
    kind = " ".join((_text(page, "amendmentInfo", "amendmentType") or "").upper().split())
    number = _number(page, "amendmentNo")
    return _AMENDMENT_ROLE.get(kind, "unspecified"), None if number is None else int(number)


def parse_information_table(
    xml: str | bytes,
    *,
    filing: CorporateFilingRow,
    filer_name: str | None = None,
    tickers: dict[str, str] | None = None,
    cover: str | bytes | None = None,
) -> list[InstitutionalHoldingRow]:
    """Every line of a 13F information table. Values are converted to
    dollars (reports filed before 2023-01-03 gave thousands). ``cover`` is
    the report's cover page (:func:`report_role`)."""
    role, number = report_role(filing.form, cover)
    root = _xml(xml)
    scale = 1.0 if filing.filing_date >= _DOLLAR_VALUES_FROM else 1000.0
    period = filing.period_of_report or filing.filing_date
    known = tickers or {}
    rows: list[InstitutionalHoldingRow] = []
    for line, entry in enumerate(e for e in root if _local(e.tag) == "infoTable"):
        cusip = (_text(entry, "cusip") or "").upper()
        if not cusip:
            continue
        value = _number(entry, "value")
        put_call = (_text(entry, "putCall") or "").lower() or None
        amount_type = _AMOUNT.get((_text(entry, "shrsOrPrnAmt", "sshPrnamtType") or "").upper())
        rows.append(
            InstitutionalHoldingRow(
                accession_number=filing.accession_number,
                line=line,
                filer_cik=filing.issuer_cik,
                filer_name=filer_name,
                report_period=period,
                filing_date=filing.filing_date,
                known_at=filing.known_at,
                cusip=cusip,
                issuer_name=_text(entry, "nameOfIssuer"),
                security_class=_text(entry, "titleOfClass"),
                ticker=known.get(cusip),
                amount=_number(entry, "shrsOrPrnAmt", "sshPrnamt"),
                amount_type=amount_type,  # type: ignore[arg-type]
                value_usd=value * scale if value is not None else None,
                put_call=put_call if put_call in ("put", "call") else None,  # type: ignore[arg-type]
                investment_discretion=_DISCRETION.get(  # type: ignore[arg-type]
                    (_text(entry, "investmentDiscretion") or "").upper()
                ),
                report_role=role,
                amendment_number=number,
            )
        )
    return rows


# ---- the source ---------------------------------------------------------------------


class _Pace:
    """When the last request went out."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.last: float | None = None


#: The SEC counts requests per address, and the app holds several sources at
#: once (the backfill, an ingest job, a person reading a filing). Every
#: source on the system clock takes turns here, so together they stay under
#: the limit (REQ-DATA-SRC-10).
_PROCESS_PACE = _Pace()


class EdgarDataSource(DataSource):
    source_id = SOURCE_ID

    def __init__(
        self,
        *,
        user_agent: str,
        base_url: str = "https://www.sec.gov",
        data_url: str = "https://data.sec.gov",
        timeout_seconds: float = 30.0,
        max_retries: int = 3,
        retry_backoff_seconds: float = 1.0,
        min_request_interval_seconds: float = 0.125,
        session: Any = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        agent = user_agent.strip()
        if "@" not in agent or " " not in agent:
            raise EdgarError(
                "EDGAR needs a User-Agent with a name and a contact address, e.g. "
                "'Jane Trader jane@example.com': set [sources.edgar] user_agent or "
                "STONKS_EDGAR_USER_AGENT"
            )
        self._agent = agent
        self._base = base_url.rstrip("/")
        self._data = data_url.rstrip("/")
        self._timeout = timeout_seconds
        self._retries = max(0, max_retries)
        self._backoff = retry_backoff_seconds
        # never faster than 8 a second, under the SEC's 10 (REQ-DATA-SRC-10)
        self._interval = max(MIN_REQUEST_INTERVAL_SECONDS, min_request_interval_seconds)
        self._session = session if session is not None else requests.Session()
        self._sleep = sleep
        self._clock = clock
        real = sleep is time.sleep and clock is time.monotonic
        self._pace = _PROCESS_PACE if real else _Pace()
        self._ciks: dict[str, str] | None = None
        self._ciks_lock = threading.Lock()
        #: SEC numbers stored on the lake's profiles, for names EDGAR's
        #: current ticker list no longer has (REQ-LEAD-HIST-11).
        self._stored: dict[str, str] = {}
        #: Recent submissions pages by URL, with the time they were read.
        self._pages: OrderedDict[str, tuple[float, Any]] = OrderedDict()
        self._pages_lock = threading.Lock()

    @classmethod
    def from_config(cls, cfg: Any, **kwargs: Any) -> EdgarDataSource:
        return cls(
            user_agent=cfg.user_agent,
            base_url=cfg.base_url,
            data_url=cfg.data_url,
            timeout_seconds=cfg.timeout_seconds,
            max_retries=cfg.max_retries,
            retry_backoff_seconds=cfg.retry_backoff_seconds,
            min_request_interval_seconds=cfg.min_request_interval_seconds,
            **kwargs,
        )

    # ---- HTTP -----------------------------------------------------------------------

    def _wait(self) -> None:
        # held while sleeping, so threads take turns at the SEC's pace
        with self._pace.lock:
            now = self._clock()
            if self._pace.last is not None:
                gap = self._interval - (now - self._pace.last)
                if gap > 0:
                    self._sleep(gap)
            self._pace.last = self._clock()

    def _get(self, url: str) -> Any:
        headers = {"User-Agent": self._agent, "Accept-Encoding": "gzip, deflate"}
        for attempt in range(self._retries + 1):
            self._wait()
            try:
                response = self._session.get(url, headers=headers, timeout=self._timeout)
            except requests.RequestException:
                if attempt == self._retries:
                    raise
                self._sleep(self._backoff * 2**attempt)
                continue
            status = int(response.status_code)
            if status in _RETRY_STATUS and attempt < self._retries:
                _log.warning("edgar.retry", url=url, status=status, attempt=attempt)
                self._sleep(self._backoff * 2**attempt)
                continue
            if status == 404:
                raise EdgarError(f"EDGAR has no {url}")
            if status in _RATE_STATUS:
                raise self._refusal(url, status, headers)
            if status >= 500:
                raise EdgarUnavailableError(f"EDGAR answered {status} for {url}")
            if status >= 400:
                raise EdgarError(f"EDGAR answered {status} for {url}")
            check_answer_size(response, self.answer_guard.max_answer_bytes, what=url)
            return response
        raise EdgarError(f"EDGAR kept failing for {url}")  # pragma: no cover

    def _refusal(self, url: str, status: int, headers: dict[str, str]) -> EdgarError:
        """What a refused ``url`` means. A 429 is about our speed. After a
        403 a page every client may read is asked for on the same host: when
        it answers, only ``url`` is refused, else every request is."""
        if status == 429:
            return EdgarRateLimitedError(f"EDGAR answered {status} (too fast) for {url}")
        known = (
            f"{self._data}{_KNOWN_DATA_PAGE}"
            if url.startswith(f"{self._data}/")
            else f"{self._base}{_KNOWN_PAGE}"
        )
        if url != known:
            self._wait()
            try:
                answer = self._session.get(known, headers=headers, timeout=self._timeout)
            except requests.RequestException:
                return EdgarUnavailableError(f"EDGAR answered {status} for {url}, then nothing")
            if int(answer.status_code) == 200:
                return EdgarPageRefusedError(f"EDGAR answered {status} (refused) for {url} only")
            if int(answer.status_code) not in _RATE_STATUS:
                return EdgarUnavailableError(f"EDGAR answered {status} for {url} and is failing")
        return EdgarRateLimitedError(
            f"EDGAR answered {status} for {url}. It refuses every request: we asked too fast, "
            "or it does not accept the name in [sources.edgar] user_agent"
        )

    def _json(self, url: str) -> Any:
        try:
            return self._get(url).json()
        except ValueError:
            raise EdgarUnavailableError(f"EDGAR sent no JSON for {url}") from None

    def _text(self, url: str) -> bytes:
        return self._get(url).content

    # ---- lookups --------------------------------------------------------------------

    def use_ciks(self, ciks: Mapping[str, str]) -> None:
        """Read ``ciks`` (``{ticker: CIK}``, e.g. delisted names from
        :func:`stonks.ingest.sec_match.delisted_us_ciks`) before EDGAR's
        current ticker list, which names live tickers only and may give a
        reused symbol to a later company."""
        with self._ciks_lock:
            self._stored.update({str(t): str(int(c)).zfill(10) for t, c in ciks.items()})

    def cik_for(self, ticker: str) -> str:
        """The 10-digit CIK of a US ticker: a stored one (:meth:`use_ciks`)
        first, else EDGAR's current ticker list."""
        with self._ciks_lock:  # fetched once, also when threads share the source
            stored = self._stored.get(ticker)
            if stored is not None:
                return stored
            if self._ciks is None:
                payload = self._json(f"{self._base}/files/company_tickers.json")
                entries = payload.values() if isinstance(payload, dict) else payload
                self._ciks = {
                    str(e["ticker"]).upper(): str(e["cik_str"]).zfill(10)
                    for e in entries
                    if isinstance(e, dict) and "ticker" in e and "cik_str" in e
                }
        symbol = symbol_of(ticker)
        cik = self._ciks.get(symbol) or self._ciks.get(symbol.replace("-", "."))
        if cik is None:
            raise EdgarUnknownTickerError(f"EDGAR lists no company with ticker {symbol!r}")
        return cik

    def _submissions(
        self,
        cik: str,
        ticker: str,
        since: date | None,
        until: date | None,
        forms: Sequence[str] | None,
    ) -> tuple[dict[str, Any], list[CorporateFilingRow]]:
        """The submissions payload and its filings, reading the older pages
        EDGAR splits off when ``since`` reaches back to them."""
        payload = self._page(f"{self._data}/submissions/CIK{cik}.json")
        kw: dict[str, Any] = {"since": since, "until": until, "forms": forms}
        rows = parse_submissions(payload, ticker, base_url=self._base, **kw)
        for page in payload.get("filings", {}).get("files", []) or []:
            last = _day(page.get("filingTo"))
            first = _day(page.get("filingFrom"))
            if since is not None and last is not None and last < since:
                continue
            if until is not None and first is not None and first > until:
                continue
            older = dict(self._page(f"{self._data}/submissions/{page['name']}"))
            older.setdefault("cik", payload.get("cik"))
            rows.extend(parse_submissions(older, ticker, base_url=self._base, **kw))
        unique = {r.accession_number: r for r in rows}
        return payload, sorted(unique.values(), key=lambda r: (r.known_at, r.accession_number))

    def _page(self, url: str) -> Any:
        """A submissions page, reused for a few minutes: the backfill reads
        filings, insider trades and filed facts of one ticker in a row, and
        each needs the same list (performance plan row 8)."""
        now = self._clock()
        with self._pages_lock:
            kept = self._pages.get(url)
            if kept is not None and now - kept[0] < _PAGE_TTL_SECONDS:
                self._pages.move_to_end(url)
                return kept[1]
        payload = _slim(self._json(url))
        with self._pages_lock:
            self._pages[url] = (now, payload)
            self._pages.move_to_end(url)
            while len(self._pages) > _PAGE_CACHE_SIZE:
                self._pages.popitem(last=False)
        return payload

    # ---- capabilities ---------------------------------------------------------------

    def fetch_filings(
        self,
        ticker: str,
        since: date | None = None,
        until: date | None = None,
        forms: Sequence[str] | None = None,
    ) -> list[CorporateFilingRow]:
        cik = self.cik_for(ticker)
        return self._submissions(cik, ticker, since, until, forms)[1]

    def fetch_insider_filings(
        self, ticker: str, since: date | None = None, until: date | None = None
    ) -> list[InsiderTransactionRow]:
        cik = self.cik_for(ticker)
        _, filings = self._submissions(cik, ticker, since, until, INSIDER_FORMS)
        rows: list[InsiderTransactionRow] = []
        before_xml = 0
        for filing in filings:
            if not filing.url:
                continue
            if not form4_has_xml(filing):
                # a paper-era report: no XML to read, so no request for it
                before_xml += 1
                continue
            # the primary document is the XSL-rendered view; the raw XML
            # sits beside it without the stylesheet folder
            folder, _, document = filing.url.rpartition("/")
            if folder.rsplit("/", 1)[-1].startswith("xsl"):
                folder = folder.rsplit("/", 1)[0]
            raw = f"{folder}/{document}"
            try:
                rows.extend(parse_form4(self._text(raw), ticker=ticker, filing=filing, url=raw))
            except EdgarError as exc:
                if _loses_reports(exc):
                    raise  # EDGAR is failing or refusing: a gap, not an unreadable report
                # one unreadable report never costs the ticker's other trades
                _log.warning(
                    "edgar.form4_skipped", accession=filing.accession_number, error=str(exc)
                )
        if before_xml:
            _log.debug("edgar.form4_before_xml", ticker=ticker, reports=before_xml)
        return rows

    def fetch_filed_facts(self, ticker: str) -> list[FiledFactRow]:
        """The company's statement figures as filed, each correction a new
        version. The acceptance times come from the full submissions list.
        A figure whose filing is not in it counts from the day after its
        filing date."""
        cik = self.cik_for(ticker)
        payload = self._json(f"{self._data}/api/xbrl/companyfacts/CIK{cik}.json")
        _, filings = self._submissions(cik, ticker, None, None, None)
        accepted = {f.accession_number: f.known_at for f in filings}
        return parse_company_facts(payload, ticker, accepted=accepted)

    def fetch_institutional_holdings(
        self,
        filer_cik: str,
        since: date | None = None,
        until: date | None = None,
        tickers: dict[str, str] | None = None,
    ) -> list[InstitutionalHoldingRow]:
        cik = str(int(filer_cik)).zfill(10)
        payload, filings = self._submissions(cik, cik, since, until, HOLDINGS_FORMS)
        name = payload.get("name")
        rows: list[InstitutionalHoldingRow] = []
        for filing in filings:
            try:
                rows.extend(self._holdings_report(cik, filing, name, tickers))
            except EdgarError as exc:
                if _loses_reports(exc):
                    raise
                # one unreadable report never costs the filer's other quarters
                _log.warning(
                    "edgar.report_skipped", accession=filing.accession_number, error=str(exc)
                )
        return rows

    def _holdings_report(
        self,
        cik: str,
        filing: CorporateFilingRow,
        name: str | None,
        tickers: dict[str, str] | None,
    ) -> list[InstitutionalHoldingRow]:
        index = self._json(_archive(self._base, cik, filing.accession_number, "index.json"))
        document = _information_table(index)
        if document is None:
            raise EdgarError(f"no information table in {filing.accession_number}")
        xml = self._text(_archive(self._base, cik, filing.accession_number, document))
        cover = self._cover_page(cik, filing, index)
        return parse_information_table(
            xml, filing=filing, filer_name=name, tickers=tickers, cover=cover
        )

    def _cover_page(
        self, cik: str, filing: CorporateFilingRow, index: dict[str, Any]
    ) -> bytes | None:
        """The report's cover page, or None when it has none to read. Its
        form type then says whether it is an amendment."""
        if _COVER_PAGE not in _index_files(index):
            return None
        try:
            page = self._text(_archive(self._base, cik, filing.accession_number, _COVER_PAGE))
            _xml(page)
        except EdgarError as exc:
            if _loses_reports(exc):
                raise
            _log.warning(
                "edgar.cover_page_skipped", accession=filing.accession_number, error=str(exc)
            )
            return None
        return page

    def fetch_filing_document(self, filing: CorporateFilingRow) -> str:
        """The filing's main document as HTML. Its address comes from stored
        data, so only a page of EDGAR's own archive is ever asked for."""
        url = filing.url or ""
        path = url.removeprefix(f"{self._base}/Archives/edgar/data/")
        if path == url or not _DOCUMENT_PATH.fullmatch(path) or ".." in path:
            raise EdgarNoTextError(f"{filing.accession_number} has no HTML document to read")
        body = self._text(url)
        if b"securities" not in body.lower():
            # every filing names the law it is filed under, a notice does not
            raise EdgarUnavailableError(f"EDGAR sent a page that is no filing for {url}")
        try:
            return body.decode("utf-8")
        except UnicodeDecodeError:
            return body.decode("cp1252", errors="replace")

    # ---- what EDGAR does not serve --------------------------------------------------

    def list_tickers(self, exchange: str) -> list[str]:
        raise UnsupportedCapabilityError(f"edgar does not list exchanges ({exchange!r})")

    def fetch_prices(
        self, ticker: str, since: date | None = None, until: date | None = None
    ) -> Iterable[RawPriceBar]:
        raise UnsupportedCapabilityError(f"edgar does not serve prices ({ticker!r})")

    def fetch_fundamentals(self, ticker: str) -> FinancialStatementsBundle:
        raise UnsupportedCapabilityError(f"edgar does not serve statements here ({ticker!r})")


def _information_table(index: dict[str, Any]) -> str | None:
    """The information table's file name in a filing index: the XML that is
    not the cover page."""
    names = _index_files(index)
    xml = [n for n in names if n.lower().endswith(".xml") and n.lower() != _COVER_PAGE]
    return xml[0] if xml else None


def _index_files(index: dict[str, Any]) -> list[str]:
    items = index.get("directory", {}).get("item", [])
    return [str(i.get("name", "")) for i in items if isinstance(i, dict)]
