"""Abstract base class for vendor data sources.

A DataSource is a thin HTTP client: it fetches raw rows for a single ticker
and maps them into canonical row schemas (:class:`RawPriceBar`,
:class:`FinancialStatementsBundle`, or a :class:`MetadataBundle` covering
everything else).

Normalization and persistence are the pipeline's job; sources don't touch the lake.
"""

from __future__ import annotations

import functools
import json
import math
from abc import ABC, abstractmethod
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Any, Literal, Protocol

import requests

from stonks.core.interval import Interval
from stonks.ingest.calendar_schemas import (
    DividendEventRow,
    EarningsDateRow,
    EarningsEventRow,
    EconomicEventRow,
)
from stonks.ingest.filing_schemas import (
    CorporateFilingRow,
    FiledFactRow,
    InstitutionalHoldingRow,
)
from stonks.ingest.metadata_bundle import (
    METADATA_PARTS,
    CompanyData,
    CompanyPart,
    MetadataBundle,
)
from stonks.ingest.option_schemas import OptionQuoteRow
from stonks.ingest.quality_config import AnswerGuardConfig
from stonks.ingest.reference_schemas import (
    ExchangeDetailsRow,
    IdentifierPage,
    IndexComponentsRow,
    IpoEventRow,
    SplitEventRow,
    TreasuryCurve,
    TreasuryRateRow,
)
from stonks.ingest.schemas import (
    BorrowRateRow,
    DefiTvlRow,
    ExchangeInfo,
    FinancialStatementsBundle,
    FundHoldingRow,
    FxRateRow,
    InsiderTransactionRow,
    IntradayBar,
    MacroIndicatorRow,
    RawPriceBar,
    SymbolListing,
)
from stonks.logging import get_logger

if TYPE_CHECKING:
    import pandas as pd

_log = get_logger("stonks.ingest.sources")


class DataSourceError(RuntimeError):
    """Base for vendor-class errors callers can soft-fail on (free-tier
    blocks, vendor outages, malformed responses). The pipeline narrows its
    per-ticker ``except`` to this type plus ``requests.RequestException``
    / ``json.JSONDecodeError`` / ``pydantic.ValidationError`` so genuine
    programmer bugs (KeyError, AttributeError, TypeError…) surface loudly
    instead of being silently filed as "ticker had no data."""


class SchemaDriftError(DataSourceError):
    """The vendor's answer lacks a field our schema expects (for example a
    price row with no ``date`` or ``close`` key), so its rows are not
    stored. ``fields`` names what is missing; the pipeline records a
    ``schema_drift`` warning with them (REQ-DATA-SRC-12)."""

    def __init__(self, message: str, *, fields: tuple[str, ...] = ()) -> None:
        super().__init__(message)
        self.fields = tuple(fields)


class QuotaExceededError(DataSourceError):
    """The vendor refused a request because the account used its allowance
    for the day. Retrying before the vendor's reset only fails again."""


class KeyRefusedError(DataSourceError):
    """The vendor refused the API key or found none (HTTP 401, or a 403 that
    is not the free-tier answer). Every later request fails the same way, so
    it is never retried and the run ends ``error`` (REQ-DATA-SRC-13).
    ``key_fingerprint`` names the key that was refused (never the key)."""

    def __init__(self, message: str, *, source_id: str, key_fingerprint: str | None = None) -> None:
        super().__init__(message)
        self.source_id = source_id
        self.key_fingerprint = key_fingerprint


class UnknownSymbolError(DataSourceError):
    """The source does not know this ticker or filer at all. Asking again
    gives the same answer, so a backfill marks the unit done with nothing
    stored, like an HTTP 404."""


class RateLimitedError(DataSourceError):
    """The source refused requests for going too fast (after its own
    retries). Not the unit's fault: a backfill pauses and asks again later,
    with no attempt counted."""


class SourceUnavailableError(DataSourceError):
    """The source did not answer, or answered with something that is not
    data (a 5xx, a maintenance page), after its own retries. It says nothing
    about the ticker that was asked for."""


#: Transport failures. A later request may well work.
_TRANSPORT_ERRORS = (
    requests.ConnectionError,
    requests.Timeout,
    requests.exceptions.ChunkedEncodingError,
)


def is_transient(exc: BaseException) -> bool:
    """Whether ``exc`` is about the source and not about what was asked: no
    connection, a timeout, HTTP 429 or 5xx, or a body that is not JSON (a
    maintenance page comes with status 200). The one rule for what a source
    retries and for what the pipeline counts as an outage."""
    if isinstance(exc, SourceUnavailableError | RateLimitedError | json.JSONDecodeError):
        return True  # requests' own JSON error is a json.JSONDecodeError
    if isinstance(exc, _TRANSPORT_ERRORS):
        return True
    if isinstance(exc, requests.HTTPError) and exc.response is not None:
        status = exc.response.status_code
        return status == 429 or status >= 500
    return False


class UnsupportedCapabilityError(DataSourceError):
    """The source does not offer this kind of data at all (e.g. prices from
    a DeFi-TVL vendor). A :class:`DataSourceError`, so the pipeline counts
    the unit as failed and moves on instead of aborting the run."""


class UnsupportedIntervalError(UnsupportedCapabilityError, ValueError):
    """The source has no bars of this size: they are aggregated from finer
    ones. It fails that ticker, not the run, and stays a ``ValueError`` for
    callers that check the interval themselves."""


class PlanLacksDataError(DataSourceError):
    """The source has this data, but the account's plan does not include it.
    The message is a plain sentence a person can read."""


class AnswerTooLargeError(DataSourceError):
    """A vendor answer was larger than the answer guard allows: more bytes
    than ``max_answer_bytes``, or more rows than the requested range can
    hold (REQ-DATA-SRC-14). Refused for that ticker only: the pipeline
    soft-fails it like any other :class:`DataSourceError`."""


def check_answer_size(response: Any, max_bytes: int, *, what: str) -> None:
    """Refuse an HTTP ``response`` whose body is over ``max_bytes``.

    A declared ``Content-Length`` over the cap is refused before the body
    is touched. The body's own length is measured too, as a compressed
    answer declares only its wire size.
    ``what`` names the request in the error (never a key)."""
    headers = getattr(response, "headers", None) or {}
    declared = headers.get("Content-Length") if hasattr(headers, "get") else None
    try:
        size = int(declared) if declared is not None else None
    except (TypeError, ValueError):
        size = None
    if size is None or size <= max_bytes:
        # a compressed answer declares its wire size: measure the body too
        body = getattr(response, "content", None)
        if isinstance(body, bytes | bytearray):
            size = max(size or 0, len(body))
    if size is not None and size > max_bytes:
        raise AnswerTooLargeError(
            f"the answer for {what} is {size:,} bytes, over the {max_bytes:,} byte limit"
        )


def read_json_capped(response: Any, max_bytes: int, *, what: str) -> Any:
    """The JSON of an HTTP ``response`` after :func:`check_answer_size`, so
    an oversized body is refused before it is parsed (parsed JSON takes
    several times the bytes it came from)."""
    check_answer_size(response, max_bytes, what=what)
    return response.json()


def _range_days(since: date | None, until: date | None) -> int | None:
    if since is None:
        return None
    end = until or datetime.now(UTC).date()
    return max((end - since).days, 0) + 1


def _row_cap(guard: AnswerGuardConfig, days: int | None, per_day: float) -> int | None:
    if days is None:
        return None
    return math.ceil(days * per_day * guard.row_slack) + guard.extra_rows


def _refuse_over(rows: list[Any], cap: int | None, what: str) -> list[Any]:
    if cap is not None and len(rows) > cap:
        raise AnswerTooLargeError(
            f"the answer for {what} has {len(rows):,} rows, more than the {cap:,} "
            "the requested range can hold"
        )
    return rows


def _guard_prices(method: Callable[..., Any]) -> Callable[..., Any]:
    @functools.wraps(method)
    def guarded(
        self: DataSource, ticker: str, since: date | None = None, until: date | None = None
    ) -> Any:
        rows = method(self, ticker, since, until)
        guard = self.answer_guard
        if not guard.enabled:
            return rows
        days = _range_days(since, until)
        cap = _row_cap(guard, days, 1.0) if days is not None else guard.max_rows_open_range
        return _refuse_over(list(rows), cap, f"{ticker} daily bars")

    guarded.__answer_guarded__ = True  # type: ignore[attr-defined]
    return guarded


def _guard_intraday(method: Callable[..., Any]) -> Callable[..., Any]:
    @functools.wraps(method)
    def guarded(
        self: DataSource,
        ticker: str,
        interval: Interval,
        since: date | None = None,
        until: date | None = None,
    ) -> Any:
        rows = method(self, ticker, interval, since, until)
        guard = self.answer_guard
        if not guard.enabled:
            return rows
        per_day = 86_400 / max(interval.seconds, 1)
        cap = _row_cap(guard, _range_days(since, until), per_day)
        return _refuse_over(list(rows), cap, f"{ticker} {interval.code} bars")

    guarded.__answer_guarded__ = True  # type: ignore[attr-defined]
    return guarded


def _guard_bulk(method: Callable[..., Any]) -> Callable[..., Any]:
    @functools.wraps(method)
    def guarded(self: DataSource, exchange: str, day: date) -> Any:
        rows = method(self, exchange, day)
        guard = self.answer_guard
        if not guard.enabled:
            return rows
        rows = list(rows)
        counts = Counter(getattr(r, "ticker", None) for r in rows)
        flooded = {t for t, n in counts.items() if n > guard.extra_rows + 1}
        if not flooded:
            return rows
        _log.warning(
            "ingest.answer_guard.bulk_dropped",
            source=self.source_id,
            exchange=exchange,
            day=day.isoformat(),
            tickers=sorted(str(t) for t in flooded)[:20],
            dropped=len(flooded),
        )
        return [r for r in rows if getattr(r, "ticker", None) not in flooded]

    guarded.__answer_guarded__ = True  # type: ignore[attr-defined]
    return guarded


_GUARDED_METHODS: dict[str, Callable[[Callable[..., Any]], Callable[..., Any]]] = {
    "fetch_prices": _guard_prices,
    "fetch_intraday_bars": _guard_intraday,
    "fetch_bulk_eod": _guard_bulk,
}


@dataclass(frozen=True)
class ApiUsage:
    """What the vendor says the account used today, in its own units
    (EODHD counts API calls, some endpoints costing more than one)."""

    used_today: int
    daily_limit: int | None = None
    #: The day the vendor counts ``used_today`` for (``None``: not said).
    day: date | None = None


class RequestMeter(Protocol):
    """Told about every request a source is about to send, with what it
    costs in the vendor's units. It may sleep (to pace requests) or raise
    (to stop at a budget) before the request leaves."""

    def before_request(self, endpoint: str, cost: int) -> None: ...


class DataSource(ABC):
    """See the module doc. Every subclass's bar fetches (``fetch_prices``,
    ``fetch_intraday_bars``, ``fetch_bulk_eod``) pass the answer guard
    (:class:`AnswerGuardConfig`, REQ-DATA-SRC-14) on their way out, so no
    vendor can skip it. HTTP sources read JSON through
    :func:`read_json_capped` with :attr:`answer_guard`'s byte cap."""

    source_id: str  # unique id, e.g. "eodhd", "yahoo"
    #: The source works its splits and dividends out of adjusted data, so
    #: they fill gaps and never replace an event already stored.
    events_fill_gaps_only: bool = False
    #: Every answer is in memory already, so asking for all of them first
    #: costs nothing and one write can take the whole run.
    in_hand: bool = False
    #: On what terms this source gives company statements: it gives none, it
    #: is free, it is part of the owner's present plan, or it is a paid
    #: source of its own. A ``paid`` one works only with a written comparison
    #: (:mod:`stonks.production.source_comparison`, REQ-LEAD-HIST-15).
    statement_terms: Literal["none", "free", "owner_plan", "paid"] = "none"
    #: The parts of a company's data this source can give (``None``: it does
    #: not say). A run that asks for another part records that it was not
    #: served, so the gap does not read as "there are none".
    serves_parts: frozenset[CompanyPart] | None = None
    _answer_guard: AnswerGuardConfig = AnswerGuardConfig()

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        for name, wrap in _GUARDED_METHODS.items():
            method = cls.__dict__.get(name)
            if callable(method) and not getattr(method, "__answer_guarded__", False):
                setattr(cls, name, wrap(method))

    @property
    def answer_guard(self) -> AnswerGuardConfig:
        """The size limits this source applies to vendor answers."""
        return self._answer_guard

    def set_answer_guard(self, guard: AnswerGuardConfig) -> None:
        """Use ``guard`` (``[sources.guard]``) instead of the defaults."""
        self._answer_guard = guard

    def set_request_meter(self, meter: RequestMeter | None) -> None:
        """Have ``meter`` told about every request this source sends.

        Optional capability: sources that do not count requests ignore it."""
        del meter

    @property
    def key_fingerprint(self) -> str | None:
        """A short hash of the API key this source sends (``None``: it sends
        none). It tells a refused key from a new one, never the key itself."""
        return None

    def fetch_usage(self) -> ApiUsage | None:
        """How much of the daily allowance the account used today, from
        the vendor. ``None`` when the source cannot say."""
        return None

    @abstractmethod
    def list_tickers(self, exchange: str) -> list[str]: ...

    @abstractmethod
    def fetch_prices(
        self, ticker: str, since: date | None = None, until: date | None = None
    ) -> Iterable[RawPriceBar]: ...

    @abstractmethod
    def fetch_fundamentals(self, ticker: str) -> FinancialStatementsBundle:
        """Return all three financial statements for the ticker as one bundle.

        Vendors that expose the three statements in a single endpoint
        (e.g. EODHD's ``/fundamentals``) issue one call and split the
        result into the three streams. Sources that only carry one
        statement type leave the others empty.
        """

    def fetch_metadata(self, ticker: str) -> MetadataBundle:
        """Extended fundamentals in one bundle: profile, dividends, insiders,
        news, analysts, shares outstanding, employees, segmentation. A source
        that covers only some of it fills those and says which in
        :attr:`serves_parts`.

        Optional capability: the default raises
        :class:`UnsupportedCapabilityError`."""
        raise UnsupportedCapabilityError(f"{self.source_id} does not serve company data ({ticker})")

    def fetch_metadata_parts(self, ticker: str, parts: Collection[CompanyPart]) -> MetadataBundle:
        """:meth:`fetch_metadata` with only ``parts`` in it. A source that
        pays per part overrides it to ask for no more than those."""
        return _keep_parts(self.fetch_metadata(ticker), set(parts))

    def fetch_company_data(self, ticker: str, parts: Collection[CompanyPart]) -> CompanyData:
        """Only the ``parts`` of one company's data a caller asks for.

        The default calls :meth:`fetch_fundamentals`,
        :meth:`fetch_fund_holdings` and :meth:`fetch_metadata` as needed
        and keeps the metadata parts asked for. Sources that can fetch
        the parts one by one, or share one response between them,
        override it."""
        wanted = set(parts)
        statements = self.fetch_fundamentals(ticker) if "statements" in wanted else None
        holdings = tuple(self.fetch_fund_holdings(ticker)) if "fund_holdings" in wanted else ()
        metadata = MetadataBundle()
        if wanted & METADATA_PARTS:
            metadata = self.fetch_metadata_parts(ticker, wanted)
        return CompanyData(metadata=metadata, statements=statements, fund_holdings=holdings)

    def intraday_span_days(self, interval: Interval) -> int | None:
        """The most calendar days one :meth:`fetch_intraday_bars` request
        may span at ``interval``, both ends included. Callers split longer
        ranges into windows of this size. ``None``: no limit (or the source
        windows on its own)."""
        del interval
        return None

    def fetch_intraday_bars(
        self,
        ticker: str,
        interval: Interval,
        since: date | None = None,
        until: date | None = None,
    ) -> Iterable[IntradayBar]:
        """Return sub-daily bars at the given native interval.

        Optional capability: the default raises
        :class:`UnsupportedCapabilityError`, so days nobody could ask for
        never count as fetched."""
        del since, until
        raise UnsupportedCapabilityError(
            f"{self.source_id} does not serve {interval.code} bars ({ticker})"
        )

    def list_symbols(self, exchange: str) -> list[SymbolListing]:
        """Every symbol on ``exchange``, active and delisted, with what the
        source knows about it (security type, delisted flag, currency).

        Optional capability: the default wraps :meth:`list_tickers`, so
        every listing is marked active with no security type. Sources whose
        discovery endpoint says more override it."""
        return [SymbolListing(ticker=t) for t in self.list_tickers(exchange)]

    def fetch_bulk_eod(self, exchange: str, day: date) -> list[RawPriceBar]:
        """Daily bars of every symbol on ``exchange`` for one ``day`` in a
        single call. Refreshing a whole exchange this way costs one request
        a day instead of one per ticker.

        Optional capability: the default raises
        :class:`UnsupportedCapabilityError`, and callers fall back to
        :meth:`fetch_prices` per ticker (see ``stonks.ingest.ensure``)."""
        raise UnsupportedCapabilityError(
            f"{self.source_id} does not serve bulk daily bars ({exchange} {day})"
        )

    def list_exchanges(self) -> Iterable[ExchangeInfo]:
        """Return the exchanges this source can serve. Sources without a
        discovery endpoint inherit the empty default."""
        return ()

    def fetch_macro_indicator(
        self,
        country_iso: str,
        indicator: str,
    ) -> Iterable[MacroIndicatorRow]:
        """Return the time series for one macroeconomic indicator in one
        country. ``country_iso`` is ISO 3166-1 alpha-3.

        Optional capability: the default raises
        :class:`UnsupportedCapabilityError`, and so does a source asked for
        a series it does not have.
        """
        raise UnsupportedCapabilityError(
            f"{self.source_id} does not serve macro data ({country_iso} {indicator})"
        )

    def list_macro_indicators(self) -> Sequence[str]:
        """The macro indicator keys :meth:`fetch_macro_indicator` serves.

        Optional capability: the default raises
        :class:`UnsupportedCapabilityError`."""
        raise UnsupportedCapabilityError(f"{self.source_id} does not serve macro data")

    def serves_trades(self, ticker: str) -> bool:
        """Whether :meth:`fetch_trades` covers ``ticker`` at all, whatever
        the plan. Asks the vendor for nothing."""
        del ticker
        return False

    def fetch_trades(self, ticker: str, start: datetime, end: datetime) -> pd.DataFrame:
        """Every trade of ``ticker`` in ``[start, end)``, oldest first, as a
        frame of ``timestamp`` (naive UTC), ``price``, ``size`` and ``seq``
        (the source's own order of the day, unique within it). A frame, not
        rows: one session of a large stock has hundreds of thousands
        (REQ-LEAD-TICK-2). Raises :class:`PlanLacksDataError` when the plan
        does not include it.

        Optional capability: the default raises
        :class:`UnsupportedCapabilityError`."""
        del start, end
        raise UnsupportedCapabilityError(f"{self.source_id} does not serve trades ({ticker!r})")

    def fetch_option_quotes(
        self, underlying: str, since: date | None = None, until: date | None = None
    ) -> Iterable[OptionQuoteRow]:
        """End-of-day option quotes of every listed contract on
        ``underlying`` for the days in ``[since, until]`` (roadmap 17.1).
        ``since == until`` is one day's chain snapshot.

        Optional capability: the default raises
        :class:`UnsupportedCapabilityError`."""
        del since, until
        raise UnsupportedCapabilityError(
            f"{self.source_id} does not serve option quotes ({underlying!r})"
        )

    def fetch_chain_tvl(self, chain: str, since: date | None = None) -> Iterable[DefiTvlRow]:
        """Return the daily DeFi total-value-locked series for one chain
        (canonical lower-case name, e.g. ``"ethereum"``), optionally only
        observations on or after ``since``.

        Optional capability: sources without TVL data inherit this default,
        which raises :class:`UnsupportedCapabilityError` so a mis-pointed
        ``--source`` shows up as a failed unit instead of a silent empty run.
        """
        del since
        raise UnsupportedCapabilityError(f"{self.source_id} does not serve DeFi TVL ({chain!r})")

    def fetch_fx_rates(
        self,
        base: str,
        quote: str,
        since: date | None = None,
        until: date | None = None,
    ) -> Iterable[FxRateRow]:
        """Daily FX rates for one pair: units of ``quote`` per one ``base``
        (ISO 4217 codes), optionally only ``since <= day <= until``.

        Optional capability: the default raises
        :class:`UnsupportedCapabilityError`, so a source without forex
        data shows up as a failed pair instead of a silent empty run."""
        del since, until
        raise UnsupportedCapabilityError(
            f"{self.source_id} does not serve FX rates ({base}{quote})"
        )

    def fetch_borrow_rates(self, market: str) -> Iterable[BorrowRateRow]:
        """Today's stock borrow terms for every stock of one ``market`` (a
        source-defined name, e.g. ``usa``), roadmap 19.3.

        Optional capability: the default raises
        :class:`UnsupportedCapabilityError`, so a source without borrow
        data shows up as a failed market instead of a silent empty run."""
        raise UnsupportedCapabilityError(
            f"{self.source_id} does not serve borrow rates ({market!r})"
        )

    def fetch_fund_holdings(self, fund: str) -> Iterable[FundHoldingRow]:
        """The latest published holdings of one fund (an ETF), roadmap
        23.14. A stock or a fund the vendor lists no holdings for returns
        an empty list.

        Optional capability: the default raises
        :class:`UnsupportedCapabilityError`, so a source without fund data
        shows up as a failed fund instead of a silent empty run."""
        raise UnsupportedCapabilityError(
            f"{self.source_id} does not serve fund holdings ({fund!r})"
        )

    # ---- regulatory filings (roadmap 23.13) -----------------------------------
    # Optional capabilities: the defaults raise UnsupportedCapabilityError.

    def fetch_filings(
        self,
        ticker: str,
        since: date | None = None,
        until: date | None = None,
        forms: Sequence[str] | None = None,
    ) -> Iterable[CorporateFilingRow]:
        """Filings the company made with an acceptance day in ``[since,
        until]``, of ``forms`` (``None``: every form)."""
        del since, until, forms
        raise UnsupportedCapabilityError(f"{self.source_id} does not serve filings ({ticker!r})")

    def fetch_insider_filings(
        self, ticker: str, since: date | None = None, until: date | None = None
    ) -> Iterable[InsiderTransactionRow]:
        """Insider trades from ownership reports accepted in ``[since,
        until]``, each with the report's acceptance time as ``known_at``."""
        del since, until
        raise UnsupportedCapabilityError(
            f"{self.source_id} does not serve insider filings ({ticker!r})"
        )

    def fetch_filed_facts(self, ticker: str) -> Iterable[FiledFactRow]:
        """Every version of the company's statement figures as filed: the
        first value and each later correction, with the accession number
        and ``known_at`` of the filing that reported it (REQ-LEAD-HIST-8)."""
        raise UnsupportedCapabilityError(
            f"{self.source_id} does not serve statement figures as filed ({ticker!r})"
        )

    def fetch_institutional_holdings(
        self, filer_cik: str, since: date | None = None, until: date | None = None
    ) -> Iterable[InstitutionalHoldingRow]:
        """The lines of every quarterly holdings report a manager filed in
        ``[since, until]``."""
        del since, until
        raise UnsupportedCapabilityError(
            f"{self.source_id} does not serve institutional holdings ({filer_cik!r})"
        )

    def fetch_filing_document(self, filing: CorporateFilingRow) -> str:
        """The filing's main document as HTML, as the company wrote it: text
        from outside, never instructions."""
        raise UnsupportedCapabilityError(
            f"{self.source_id} does not serve the text of filings ({filing.accession_number!r})"
        )

    # ---- event calendars (roadmap 20.7) ----------------------------------------
    # Optional capabilities: the defaults raise UnsupportedCapabilityError so a
    # source without calendars shows up as a failed unit, not an empty run.

    def fetch_earnings_calendar(
        self, start: date, end: date, tickers: Sequence[str] | None = None
    ) -> Iterable[EarningsEventRow]:
        """Earnings reports dated ``start`` to ``end``, for ``tickers`` or
        the whole market (``None``)."""
        del start, end, tickers
        raise UnsupportedCapabilityError(f"{self.source_id} does not serve an earnings calendar")

    def fetch_earnings_date(self, ticker: str) -> EarningsDateRow | None:
        """The day of ``ticker``'s next report and whether the company
        confirmed it, ``None`` when the source lists none."""
        raise UnsupportedCapabilityError(
            f"{self.source_id} does not say whether a report date is confirmed ({ticker!r})"
        )

    def fetch_dividend_calendar(
        self, start: date, end: date, tickers: Sequence[str] | None = None
    ) -> Iterable[DividendEventRow]:
        """Ex-dividend dates ``start`` to ``end``, for ``tickers`` or the
        whole market (``None``)."""
        del start, end, tickers
        raise UnsupportedCapabilityError(f"{self.source_id} does not serve a dividend calendar")

    def fetch_economic_events(
        self, start: date, end: date, countries: Sequence[str] | None = None
    ) -> Iterable[EconomicEventRow]:
        """Scheduled macro releases ``start`` to ``end`` (UTC days), for
        ``countries`` (ISO alpha-2) or every country (``None``)."""
        del start, end, countries
        raise UnsupportedCapabilityError(f"{self.source_id} does not serve economic events")

    # ---- reference data (lake migration 026) -----------------------------------
    # Optional capabilities: the defaults raise UnsupportedCapabilityError.

    def fetch_index_components(self, index_code: str, as_of: date) -> IndexComponentsRow:
        """An index's members on ``as_of`` plus every dated change the
        source knows (``index_code`` is the source's own code)."""
        del as_of
        raise UnsupportedCapabilityError(
            f"{self.source_id} does not serve index members ({index_code!r})"
        )

    def fetch_exchange_details(self, exchange: str, start: date, end: date) -> ExchangeDetailsRow:
        """One exchange's trading hours, time zone, and the holidays from
        ``start`` to ``end``."""
        del start, end
        raise UnsupportedCapabilityError(
            f"{self.source_id} does not serve exchange details ({exchange!r})"
        )

    def fetch_treasury_rates(self, curve: TreasuryCurve, year: int) -> Iterable[TreasuryRateRow]:
        """Every US Treasury rate of ``curve`` in ``year``."""
        raise UnsupportedCapabilityError(
            f"{self.source_id} does not serve Treasury rates ({curve} {year})"
        )

    def fetch_ipo_calendar(self, start: date, end: date) -> Iterable[IpoEventRow]:
        """IPOs listing (or expected to list) ``start`` to ``end``."""
        del start, end
        raise UnsupportedCapabilityError(f"{self.source_id} does not serve an IPO calendar")

    def fetch_split_calendar(self, start: date, end: date) -> Iterable[SplitEventRow]:
        """Share splits dated ``start`` to ``end``, the whole market."""
        del start, end
        raise UnsupportedCapabilityError(f"{self.source_id} does not serve a split calendar")

    def fetch_identifiers(self, exchange: str, offset: int, limit: int) -> IdentifierPage:
        """One page of the domain identifiers (ISIN, CUSIP, CIK, FIGI, LEI)
        of an exchange's tickers."""
        del offset, limit
        raise UnsupportedCapabilityError(
            f"{self.source_id} does not serve identifiers ({exchange!r})"
        )

    def list_tvl_chains(self) -> Sequence[str]:
        """Every chain :meth:`fetch_chain_tvl` serves (canonical names).
        Sources without TVL data inherit the empty default."""
        return ()


#: Bundle fields each metadata part fills.
_PART_FIELDS: dict[str, tuple[str, ...]] = {
    "dividends": ("dividends",),
    "splits": ("splits",),
    "market_cap": ("market_cap_history",),
    "news": ("news",),
    "sentiment": ("news_sentiment",),
    "insiders": ("insider_transactions",),
}


def _keep_parts(bundle: MetadataBundle, wanted: set[CompanyPart]) -> MetadataBundle:
    """``bundle`` with the parts not in ``wanted`` cleared. Every field no
    other part names belongs to ``profile``."""
    cleared: dict[str, object] = {}
    failed = tuple(p for p in bundle.failed_parts if p in wanted)
    for part, fields in _PART_FIELDS.items():
        if part not in wanted:
            cleared.update(dict.fromkeys(fields, ()))
    if "profile" not in wanted:
        owned = {f for fields in _PART_FIELDS.values() for f in fields}
        for name, value in vars(bundle).items():
            if name not in owned:
                cleared[name] = () if isinstance(value, tuple) else None
    return replace(bundle, **{**cleared, "failed_parts": failed})  # type: ignore[arg-type]
