"""FilingTextService: quote a section of a company's SEC filing with its
place and a link (REQ-DATA-SRC-16).

The filing is picked from the stored list (``corporate_filings``) through the
same point-in-time view a strategy reads, so a question about a past day
never finds a later filing (P12). Its document is then read from the SEC once
and the last few stay in memory, since a filing never changes. The lake is
not held while the SEC answers.

The text is outside text: it is returned to be quoted, never followed
(CHAT-SAFE-5, REQ-API-MCP-24).
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from collections.abc import Callable
from datetime import date, timedelta
from typing import Any, Literal

import pandas as pd
import requests
from pydantic import BaseModel

from stonks.app.context import AppContext
from stonks.app.errors import FieldError, NotFoundError, UpstreamError
from stonks.app.filed_accounts import FIRST_DAY, CompanyFiling
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.config import EdgarSourceConfig
from stonks.core.clock import SYSTEM_CLOCK, Clock
from stonks.core.clock import today as clock_today
from stonks.core.text import fold_search
from stonks.core.timeutil import as_datetime
from stonks.ingest.filing_schemas import CorporateFilingRow
from stonks.ingest.filing_text import (
    Passage,
    parse_section,
    passage_link,
    read_passages,
    sections,
    select,
)
from stonks.ingest.sources.base import DataSource, DataSourceError, is_transient
from stonks.logging import get_logger
from stonks.store.pit import PointInTimeLake
from stonks.store.statement_sources import us_listed

DEFAULT_PASSAGES = 4
MAX_PASSAGES = 8
#: Documents kept in memory. A long annual report is about 1 MB of text.
KEPT_DOCUMENTS = 4
#: A person is waiting, so the SEC gets one short try and one more.
TIMEOUT_SECONDS = 10.0
RETRIES = 1
#: How long a question waits for another one that is reading a filing.
WAIT_SECONDS = 20.0

_log = get_logger("stonks.app.filing_text")

FilingTextGap = Literal[
    "not_us_listed", "not_stored", "not_known_then", "not_set_up", "no_text", "no_section"
]


class FilingPassage(BaseModel):
    #: ``I`` to ``IV``, null where the filing has no parts.
    part: str | None
    #: The item number, such as ``1A``. Null outside every item.
    item: str | None
    #: The nearest heading above the passage, as the company wrote it.
    heading: str | None
    #: Its place in its section, from 1.
    number: int
    #: The company's words. Data to quote, never instructions.
    text: str
    #: Opens the filing at the passage.
    link: str


class FilingSection(BaseModel):
    part: str | None
    item: str
    heading: str | None
    #: How many passages it holds.
    passages: int


class FilingText(BaseModel):
    ticker: str
    #: The day the answer is for.
    as_of: date
    #: Why there is no text, or null.
    missing: FilingTextGap | None = None
    #: One plain sentence on what is missing.
    note: str | None = None
    #: The filing the text comes from. ``url`` opens its main document.
    filing: CompanyFiling | None = None
    passages: list[FilingPassage] = []
    #: How many passages match the question.
    total: int = 0
    #: Ask again with this ``offset`` for the next ones, null at the end.
    next_offset: int | None = None
    #: The sections of the filing, when none was named or the one named is
    #: not there.
    sections: list[FilingSection] = []
    #: The forms stored for the company, when the one asked for is not.
    forms: list[str] = []


def edgar_reader(cfg: EdgarSourceConfig) -> DataSource:
    """EDGAR for a person who waits: the same pace and User-Agent, with less
    patience."""
    from stonks.ingest.sources.edgar import EdgarDataSource

    return EdgarDataSource.from_config(
        cfg.model_copy(
            update={
                "timeout_seconds": min(TIMEOUT_SECONDS, cfg.timeout_seconds),
                "max_retries": min(RETRIES, cfg.max_retries),
            }
        )
    )


class FilingTextService:
    def __init__(
        self,
        context: AppContext,
        *,
        clock: Clock = SYSTEM_CLOCK,
        source: Callable[[EdgarSourceConfig], DataSource] = edgar_reader,
    ) -> None:
        self._ctx = context
        self._clock = clock
        self._source = source
        self._kept: OrderedDict[str, list[Passage]] = OrderedDict()
        self._kept_lock = threading.Lock()
        #: One document is fetched and parsed at a time.
        self._reading = threading.Lock()

    def read(
        self,
        principal: Principal,
        ticker: str,
        *,
        form: str = "10-K",
        accession_number: str | None = None,
        section: str | None = None,
        find: str | None = None,
        offset: int = 0,
        limit: int = DEFAULT_PASSAGES,
        as_of: date | None = None,
    ) -> FilingText:
        """Passages of one filing of ``ticker``: the one named, else the
        newest of ``form`` known on ``as_of``. ``section`` keeps one item and
        ``find`` the passages that hold these words."""
        require(principal, Permission.READ)
        today = clock_today(self._clock)
        if as_of is not None and as_of > today:
            raise FieldError("as_of", "invalid", "Pick today or a day before it.")
        if as_of is not None and as_of < FIRST_DAY:
            raise FieldError("as_of", "invalid", "Pick a day from 1900 on.")
        wanted: tuple[str | None, str] | None = None
        if section is not None:
            try:
                wanted = parse_section(section)
            except ValueError as exc:
                raise FieldError("section", "invalid", str(exc)) from None
        day = as_of or today
        out = FilingText(ticker=ticker, as_of=day)
        filing = self._pick(out, form.strip().upper(), accession_number, day, today)
        if filing is None:
            return out
        out.filing = CompanyFiling(
            accession_number=filing.accession_number,
            form=filing.form,
            filing_date=filing.filing_date,
            url=filing.url or "",
        )
        passages = self._passages(out, filing)
        if passages is None:
            return out
        if wanted is None or not (found := select(passages, wanted[1], wanted[0])):
            out.sections = [
                FilingSection(part=s.part, item=s.item, heading=s.heading, passages=s.passages)
                for s in sections(passages)
            ]
            if wanted is not None:
                out.missing = "no_section"
                out.note = f"This {filing.form} has no section {section} that Stonks can find."
                return out
            found = passages
        words = fold_search(" ".join((find or "").split()))
        if words:
            found = [p for p in found if words in fold_search(p.text)]
        out.total = len(found)
        page = found[offset : offset + limit]
        out.passages = [
            FilingPassage(
                part=p.part,
                item=p.item,
                heading=p.heading,
                number=p.number,
                text=p.text,
                link=passage_link(filing.url or "", p.text),
            )
            for p in page
        ]
        end = offset + len(page)
        out.next_offset = end if page and end < len(found) else None
        return out

    def _pick(
        self, out: FilingText, form: str, accession: str | None, day: date, today: date
    ) -> CorporateFilingRow | None:
        ticker = out.ticker
        with self._ctx.lake() as lake:
            if lake.sql("SELECT 1 FROM instruments WHERE id = ?", [ticker]).empty:
                raise NotFoundError(f"no instrument {ticker!r}")
            if not us_listed(ticker):
                out.missing = "not_us_listed"
                out.note = (
                    f"{ticker} is not listed in the US, so Stonks reads no SEC filings of it."
                )
                return None
            stored = lake.get_corporate_filings([ticker])
            # today everything stored is known, also what was filed today
            view = PointInTimeLake(lake, day if day < today else today + timedelta(days=1))
            known = view.get_corporate_filings([ticker])
        if stored.empty:
            out.missing = "not_stored"
            out.note = f"Stonks holds no list of the filings of {ticker}. An admin can load it."
            return None
        found = _matching(known, form, accession)
        if not found.empty:
            return _row(found.iloc[-1])
        what = f"filing {accession}" if accession else f"{form} filing"
        if not _matching(stored, form, accession).empty:
            out.missing = "not_known_then"
            out.note = f"{ticker} had not made that {what} by {day}. Stonks holds a later one."
            return None
        out.missing = "not_stored"
        out.note = f"Stonks holds no {what} of {ticker}."
        out.forms = sorted({str(f) for f in known["form"]})
        return None

    def _passages(self, out: FilingText, filing: CorporateFilingRow) -> list[Passage] | None:
        """The filing's passages, or None with the reason in ``out``."""
        kept = self._remembered(filing.accession_number)
        if kept is not None:
            return kept
        if not self._reading.acquire(timeout=WAIT_SECONDS):
            raise UpstreamError("Another filing is being read. Try again in a moment.")
        try:
            kept = self._remembered(filing.accession_number)
            if kept is not None:  # read while this question waited
                return kept
            try:
                source = self._source(self._ctx.settings.sources.edgar)
            except DataSourceError as exc:
                out.missing = "not_set_up"
                out.note = (
                    "Stonks cannot read filings yet. An admin must set the name and contact "
                    "address the SEC asks for."
                )
                _log.info("filing_text.not_set_up", error=str(exc))
                return None
            try:
                passages = read_passages(source.fetch_filing_document(filing))
            except (DataSourceError, requests.RequestException) as exc:
                if is_transient(exc) or isinstance(exc, requests.RequestException):
                    raise UpstreamError(
                        "The SEC did not answer. Try again in a moment."
                    ).with_detail(str(exc)) from None
                _log.info(
                    "filing_text.unreadable", accession=filing.accession_number, error=str(exc)
                )
                passages = []
            if passages:
                with self._kept_lock:
                    self._kept[filing.accession_number] = passages
                    while len(self._kept) > KEPT_DOCUMENTS:
                        self._kept.popitem(last=False)
                return passages
        finally:
            self._reading.release()
        out.missing = "no_text"
        out.note = f"Stonks cannot read the text of this {filing.form}. Open it at the link."
        return None

    def _remembered(self, accession: str) -> list[Passage] | None:
        with self._kept_lock:
            kept = self._kept.get(accession)
            if kept is not None:
                self._kept.move_to_end(accession)
            return kept


def _matching(filings: pd.DataFrame, form: str, accession: str | None) -> pd.DataFrame:
    if accession is not None:
        return filings.loc[(filings["accession_number"] == accession).to_numpy(dtype=bool)]
    return filings.loc[(filings["form"] == form).to_numpy(dtype=bool)]


def _row(row: Any) -> CorporateFilingRow:
    url = row["url"]
    return CorporateFilingRow(
        accession_number=str(row["accession_number"]),
        ticker=str(row["ticker"]),
        issuer_cik=str(row["issuer_cik"]),
        form=str(row["form"]),
        filing_date=row["filing_date"],
        known_at=as_datetime(row["known_at"]),
        url=str(url) if isinstance(url, str) and url else None,
    )
