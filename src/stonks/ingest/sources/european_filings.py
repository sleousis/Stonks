"""Yearly figures of EU and UK companies from the free European filings
index, filings.xbrl.org (REQ-LEAD-HIST-14).

The index collects the yearly reports listed companies file in the European
and the UK electronic format. It is run by XBRL International, needs no key
and puts no limit on how the data is used ("At present, there are no
restrictions on the ways that the data can be used", read 2026-12-29). It
is **not complete**: a report with technical errors has no figures, and
Germany and Ireland are not covered at all.

- One index file per year (``/indexes/filings-<year>.json``) lists every
  report whose year ended in it, with the company's LEI and the time the
  index added it. The site asks for these files instead of paging the API.
- Each report's figures are one xBRL-JSON file.

**When a figure is known.** A report is filed first and added to the index
later, sometimes much later. Only the day it was added is certain, so
``known_at`` is midnight UTC after that day (the index names no time zone).

**Versions.** The first value of a figure is kept, and a later year's report
that gives another value for the same year is a correction and a new
version. A report of an older year that the index adds late never replaces
what a newer report said. The same report in two languages, or filed in two
countries, adds nothing twice.

**The line item map.** :data:`IFRS_LINE_ITEMS` maps the domain line items to
the IFRS elements that carry them. When a company uses another element its
figure is missing, never wrong: profit including minority interests, for
one, is not ``net_income`` and is left out.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

import requests

from stonks.ingest.sources.base import DataSourceError
from stonks.logging import get_logger
from stonks.store.european_facts import EuropeanFactRow

__all__ = [
    "IFRS_LINE_ITEMS",
    "EuropeanFiling",
    "EuropeanFilingsSource",
    "parse_index",
    "parse_report",
    "report_versions",
]

SOURCE_ID = "european_filings"
#: The filing systems read: the EU's and the UK's. The index also holds
#: Ukraine's, which are other reports.
_SYSTEMS = ("-ESEF-", "-UKSEF-")
#: A yearly figure covers this many days.
_YEAR_DAYS = (350, 380)
_RETRY_STATUS = frozenset({429, 500, 502, 503, 504})

_log = get_logger("stonks.ingest.european_filings")

IFRS_LINE_ITEMS: dict[str, tuple[str, ...]] = {
    "revenue": ("ifrs-full:Revenue", "ifrs-full:RevenueFromContractsWithCustomers"),
    "cost_of_revenue": ("ifrs-full:CostOfSales",),
    "gross_profit": ("ifrs-full:GrossProfit",),
    "research_development": ("ifrs-full:ResearchAndDevelopmentExpense",),
    "selling_general_administrative": ("ifrs-full:SellingGeneralAndAdministrativeExpense",),
    "operating_income": ("ifrs-full:ProfitLossFromOperatingActivities",),
    "interest_expense": ("ifrs-full:InterestExpense",),
    "income_before_tax": ("ifrs-full:ProfitLossBeforeTax",),
    "income_tax_expense": ("ifrs-full:IncomeTaxExpenseContinuingOperations",),
    "net_income": ("ifrs-full:ProfitLossAttributableToOwnersOfParent",),
    "eps_basic": ("ifrs-full:BasicEarningsLossPerShare",),
    "eps_diluted": ("ifrs-full:DilutedEarningsLossPerShare",),
    "total_assets": ("ifrs-full:Assets",),
    "current_assets": ("ifrs-full:CurrentAssets",),
    "cash_and_equivalents": ("ifrs-full:CashAndCashEquivalents",),
    "inventory": ("ifrs-full:Inventories",),
    "goodwill": ("ifrs-full:Goodwill",),
    "total_liabilities": ("ifrs-full:Liabilities",),
    "current_liabilities": ("ifrs-full:CurrentLiabilities",),
    "accounts_payable": ("ifrs-full:TradeAndOtherCurrentPayablesToTradeSuppliers",),
    "retained_earnings": ("ifrs-full:RetainedEarnings",),
    "total_stockholder_equity": ("ifrs-full:EquityAttributableToOwnersOfParent",),
    "liabilities_and_stockholders_equity": ("ifrs-full:EquityAndLiabilities",),
    "common_stock_shares_outstanding": ("ifrs-full:NumberOfSharesOutstanding",),
    "operating_cash_flow": ("ifrs-full:CashFlowsFromUsedInOperatingActivities",),
    "investing_cash_flow": ("ifrs-full:CashFlowsFromUsedInInvestingActivities",),
    "financing_cash_flow": ("ifrs-full:CashFlowsFromUsedInFinancingActivities",),
    "capital_expenditures": (
        "ifrs-full:PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities",
    ),
    "dividends_paid": ("ifrs-full:DividendsPaidClassifiedAsFinancingActivities",),
    "depreciation_amortization": ("ifrs-full:AdjustmentsForDepreciationAndAmortisationExpense",),
    "stock_based_compensation": ("ifrs-full:AdjustmentsForSharebasedPayments",),
}
_BY_CONCEPT = {c: item for item, concepts in IFRS_LINE_ITEMS.items() for c in concepts}


@dataclass(frozen=True)
class EuropeanFiling:
    """One yearly report in the index."""

    lei: str
    report_end: date
    country: str
    added_at: datetime
    sha256: str
    #: Where its figures are, under the index's address.
    json_path: str


@dataclass(frozen=True)
class _Figure:
    concept: str
    unit: str
    start: date | None
    end: date
    value: float


def parse_index(document: Mapping[str, Any], leis: Iterable[str]) -> list[EuropeanFiling]:
    """The reports of ``leis`` in one index file, oldest added first. A
    report without figures (the index could not read it) is left out."""
    wanted = {lei.strip().upper() for lei in leis}
    entities = {
        e["id"]: str(e.get("attributes", {}).get("identifier") or "").upper()
        for e in document.get("included") or []
        if e.get("type") == "entity"
    }
    out: list[EuropeanFiling] = []
    for item in document.get("data") or []:
        seen = item.get("attributes") or {}
        link = ((item.get("relationships") or {}).get("entity") or {}).get("data") or {}
        lei = entities.get(link.get("id"), "")
        path = seen.get("json_url")
        if lei not in wanted or not path or not str(path).startswith("/"):
            continue
        if not any(system in str(seen.get("fxo_id")) for system in _SYSTEMS):
            continue
        try:
            filing = EuropeanFiling(
                lei=lei,
                report_end=date.fromisoformat(str(seen["period_end"])[:10]),
                country=str(seen.get("country") or ""),
                added_at=datetime.fromisoformat(str(seen["date_added"])).replace(tzinfo=None),
                sha256=str(seen["sha256"]),
                json_path=str(path),
            )
        except (KeyError, ValueError):
            _log.warning("european_filings.bad_index_row", id=item.get("id"))
            continue
        out.append(filing)
    return sorted(out, key=lambda f: (f.added_at, f.sha256))


def _period(text: str) -> tuple[date | None, date] | None:
    """``(start, end)`` of an xBRL-JSON period, both as the last or first
    day a person would name. The format writes the end of a day as midnight
    of the next one."""
    try:
        parts = [datetime.fromisoformat(p) for p in text.split("/")]
    except ValueError:
        return None
    if len(parts) > 2:
        return None
    end = parts[-1]
    last = end.date() - timedelta(days=1) if end == datetime(*end.timetuple()[:3]) else end.date()
    return (parts[0].date() if len(parts) == 2 else None), last


def parse_report(document: Mapping[str, Any], report_end: date) -> list[_Figure]:
    """The mapped whole-company figures of a report: a year long, or at one
    instant, up to the day its year ended. A figure split by segment or
    region has more dimensions and is left out. Of the same figure tagged
    twice the most precise one counts."""
    best: dict[tuple[str, str, date | None, date], tuple[float, float]] = {}
    for fact in (document.get("facts") or {}).values():
        about = fact.get("dimensions") or {}
        concept, unit = about.get("concept"), about.get("unit")
        if concept not in _BY_CONCEPT or not unit:
            continue
        if set(about) - {"concept", "entity", "period", "unit"}:
            continue
        period = _period(str(about.get("period") or ""))
        try:
            value = float(fact.get("value"))
        except (TypeError, ValueError):
            continue
        if period is None or not math.isfinite(value):
            continue
        start, end = period
        if end > report_end:
            continue
        if start is not None and not _YEAR_DAYS[0] <= (end - start).days + 1 <= _YEAR_DAYS[1]:
            continue
        exact = fact.get("decimals")
        precision = math.inf if exact is None else float(exact)
        key = (str(concept), _unit(str(unit)), start, end)
        if key not in best or precision > best[key][0]:
            best[key] = (precision, value)
    return [_Figure(*key, value) for key, (_, value) in sorted(best.items(), key=str)]


def _unit(text: str) -> str:
    """``iso4217:EUR/xbrli:shares`` as ``EUR/shares``."""
    return "/".join(part.rpartition(":")[2] for part in text.split("/"))


def report_versions(
    reports: Sequence[tuple[EuropeanFiling, Sequence[_Figure]]],
) -> list[EuropeanFactRow]:
    """The versions of one company's figures (module doc)."""
    current: dict[tuple[str, str, int, date], tuple[date, float]] = {}
    out: list[EuropeanFactRow] = []
    for filing, figures in sorted(reports, key=lambda r: (r[0].added_at, r[0].sha256)):
        following = filing.added_at.date() + timedelta(days=1)
        for f in figures:
            days = 0 if f.start is None else (f.end - f.start).days + 1
            key = (f.concept, f.unit, days, f.end)
            known = current.get(key)
            if known is not None and (known[0] > filing.report_end or known[1] == f.value):
                continue
            current[key] = (filing.report_end, f.value)
            out.append(
                EuropeanFactRow(
                    issuer_lei=filing.lei,
                    line_item=_BY_CONCEPT[f.concept],
                    concept=f.concept,
                    unit=f.unit,
                    period_start=f.start,
                    period_end=f.end,
                    days=days,
                    report_end=filing.report_end,
                    country=filing.country,
                    filing_sha256=filing.sha256,
                    added_at=filing.added_at,
                    known_at=datetime(following.year, following.month, following.day),
                    value=f.value,
                    source=SOURCE_ID,
                )
            )
    return out


class EuropeanFilingsSource:
    """Reads the index and the reports (module doc)."""

    source_id = SOURCE_ID

    def __init__(
        self,
        *,
        base_url: str = "https://filings.xbrl.org",
        user_agent: str = "",
        timeout_seconds: float = 120.0,
        max_retries: int = 3,
        retry_backoff_seconds: float = 2.0,
        min_request_interval_seconds: float = 1.0,
        max_answer_bytes: int = 256 * 1024 * 1024,
        session: Any = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._base = base_url.rstrip("/")
        self._agent = user_agent.strip() or "stonks"
        self._timeout = timeout_seconds
        self._retries = max_retries
        self._backoff = retry_backoff_seconds
        self._interval = min_request_interval_seconds
        self._cap = max_answer_bytes
        self._session = session if session is not None else requests.Session()
        self._sleep = sleep
        self._clock = clock
        self._last: float | None = None
        self._indexes: dict[int, Mapping[str, Any]] = {}

    @classmethod
    def from_config(cls, cfg: Any, **kwargs: Any) -> EuropeanFilingsSource:
        return cls(
            base_url=cfg.base_url,
            user_agent=cfg.user_agent,
            timeout_seconds=cfg.timeout_seconds,
            max_retries=cfg.max_retries,
            min_request_interval_seconds=cfg.min_request_interval_seconds,
            max_answer_bytes=cfg.max_answer_mb * 1024 * 1024,
            **kwargs,
        )

    def _json(self, path: str, *, missing_ok: bool = False) -> Mapping[str, Any]:
        url = f"{self._base}{path}"
        for attempt in range(self._retries + 1):
            if self._last is not None:
                gap = self._interval - (self._clock() - self._last)
                if gap > 0:
                    self._sleep(gap)
            self._last = self._clock()
            try:
                response = self._session.get(
                    url, headers={"User-Agent": self._agent}, timeout=self._timeout
                )
            except requests.RequestException as exc:
                if attempt == self._retries:
                    raise DataSourceError(
                        f"the European filings index did not answer: {type(exc).__name__}"
                    ) from None
                self._sleep(self._backoff * 2**attempt)
                continue
            status = int(response.status_code)
            if status in _RETRY_STATUS and attempt < self._retries:
                self._sleep(self._backoff * 2**attempt)
                continue
            if status == 404 and missing_ok:
                return {}
            if status >= 400:
                raise DataSourceError(f"the European filings index answered {status} for {path}")
            if len(response.content) > self._cap:
                raise DataSourceError(f"the European filings index sent too much for {path}")
            try:
                body = response.json()
            except ValueError:
                raise DataSourceError(
                    f"the European filings index sent no JSON for {path}"
                ) from None
            if not isinstance(body, dict):
                raise DataSourceError(f"the European filings index sent no document for {path}")
            return body
        raise DataSourceError("the European filings index kept failing")  # pragma: no cover

    def filings(self, leis: Iterable[str], years: Iterable[int]) -> list[EuropeanFiling]:
        """The reports of ``leis`` whose year ended in ``years``."""
        wanted = list(leis)
        out: list[EuropeanFiling] = []
        for year in years:
            if year not in self._indexes:
                path = f"/indexes/filings-{year}.json"
                self._indexes[year] = self._json(path, missing_ok=True)
            out += parse_index(self._indexes[year], wanted)
        return sorted(out, key=lambda f: (f.added_at, f.sha256))

    def fetch_european_facts(self, lei: str, years: Iterable[int]) -> list[EuropeanFactRow]:
        """The versions of one company's yearly figures. A report that cannot
        be read is skipped and logged, unless none of them can."""
        reports: list[tuple[EuropeanFiling, Sequence[_Figure]]] = []
        filings = self.filings([lei], years)
        failed: Exception | None = None
        for filing in filings:
            try:
                document = self._json(filing.json_path)
                figures = parse_report(document, filing.report_end)
            except (DataSourceError, AttributeError, TypeError, ValueError) as exc:
                _log.warning("european_filings.report_failed", lei=lei, error=str(exc))
                failed = exc
                continue
            reports.append((filing, figures))
        if failed is not None and not reports:
            if isinstance(failed, DataSourceError):
                raise failed
            raise DataSourceError("the European filings index sent a malformed report") from failed
        return report_versions(reports)
