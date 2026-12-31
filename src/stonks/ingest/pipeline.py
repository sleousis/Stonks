"""Orchestrates fetch → normalize → idempotent upsert for a single DataSource.

Per-ticker failures are soft: logged, counted, and reflected in the
``ingest_runs`` row; the pipeline continues through the remaining tickers.
Final ``status`` is ``"ok"`` when all succeed, ``"partial"`` when at least one
succeeded, ``"error"`` when all failed, and always ``"ok"`` for an empty batch
(so callers can safely drive idempotent cron jobs).
"""

from __future__ import annotations

import json
import time
import traceback
from collections import deque
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from contextlib import AbstractContextManager, contextmanager, nullcontext
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime
from functools import partial
from typing import Any, Literal, cast

import numpy as np
import pandas as pd
import pydantic
import requests

from stonks.core.cancel import Cancelled, checkpoint
from stonks.core.interval import Interval
from stonks.core.progress import step
from stonks.ingest.adjustment import adj_ratio, adjustment_drift
from stonks.ingest.key_refusals import forget_refusal, record_refusal
from stonks.ingest.metadata_bundle import CompanyData, CompanyPart, MetadataBundle
from stonks.ingest.minimal_profile import minimal_profile
from stonks.ingest.quality import (
    BarQualityChecker,
    RunQuality,
    SeriesWarning,
    history_before,
    quarantine_bars,
    record_run_quality,
    splits_frame,
)
from stonks.ingest.quality_config import DataQualityConfig
from stonks.ingest.redact import format_exception, redact_secrets
from stonks.ingest.reference_schemas import TreasuryCurve
from stonks.ingest.run_errors import ABORTED_MESSAGE, outage_error, plain_run_error
from stonks.ingest.schemas import (
    DefiTvlRow,
    FinancialStatementsBundle,
    IntradayBar,
    MacroIndicatorRow,
    RawPriceBar,
)
from stonks.ingest.sessions import SessionCloses, default_sessions, drop_open_sessions
from stonks.ingest.share_volume import refuse_other_basis
from stonks.ingest.sources.base import (
    DataSource,
    DataSourceError,
    KeyRefusedError,
    SchemaDriftError,
    SourceUnavailableError,
    UnsupportedCapabilityError,
    is_transient,
)
from stonks.ingest.spans import intraday_requests
from stonks.ingest.volume_repair import Correction, correct_volume
from stonks.logging import get_logger
from stonks.notify.base import Notification, Notifier
from stonks.store.bars import (
    BarPartitionDamaged,
    BarPartitionUnreadable,
    ParquetBarStore,
    TickerCaseClashError,
    read_without_damaged,
)
from stonks.store.corporate_actions import (
    actions_failed_on,
    clear_actions_failure,
    new_events,
    record_actions_failure,
)
from stonks.store.failures import storage_failure
from stonks.store.ingest_runs import recover_interrupted_ingest_runs
from stonks.store.lake import DuckDBLake

# Narrow per-ticker soft-fail surface (I1): vendor-class errors and
# parse/transport-class errors are expected and soft-fail; programmer bugs
# (KeyError, AttributeError, TypeError, NameError…) propagate so tests
# catch them instead of having them masked as "this ticker had no data."
# A stored bar file that cannot be read and a ticker that differs only by
# case from its stored series are one ticker's problem too (2026-12-06:
# either one used to abort the whole run).
_SOFT_FAIL_EXCEPTIONS = (
    DataSourceError,
    requests.RequestException,
    json.JSONDecodeError,
    pydantic.ValidationError,
    BarPartitionUnreadable,
    TickerCaseClashError,
)

#: Units in a row a source may fail to answer (:func:`is_transient`) before
#: the run takes it for an outage and stops.
OUTAGE_AFTER = 5
#: While the main source is down and a fallback serves: tickers between two
#: requests that check whether it is back.
_ASK_AGAIN_EVERY = 50

#: A running update moves its ``ingest_runs.heartbeat_at`` at most this
#: often (seconds), so the stuck check sees a hang, not a long run.
HEARTBEAT_SECONDS = 60.0

#: Past every stored bar, to read a whole series.
_FAR = datetime(9999, 1, 1)

DateRanges = Mapping[str, Sequence[tuple[date, date]]]

_PRICE_COLUMNS = ("open", "high", "low", "close")

#: The calendars :meth:`IngestPipeline.run_calendars` can pull.
CalendarKind = Literal["earnings", "dividends", "economic"]
CALENDAR_KINDS: tuple[CalendarKind, ...] = ("earnings", "dividends", "economic")
#: The market-wide listing calendars (lake migration 026).
ListingCalendarKind = Literal["ipos", "splits"]
LISTING_CALENDAR_KINDS: tuple[ListingCalendarKind, ...] = ("ipos", "splits")


@dataclass(frozen=True)
class IngestRunResult:
    run_id: int
    kind: str
    status: str  # "ok" | "partial" | "error"
    tickers_ok: int
    tickers_failed: int
    # Bar runs only: the quality summary stored on ``ingest_runs.quality_json``.
    quality: dict[str, Any] | None = None
    #: The units that failed, by ticker (or their log context), in run order.
    failed: tuple[str, ...] = ()
    #: The failed units whose error no vendor explains (REQ-DATA-ING-7).
    unexpected: tuple[str, ...] = ()
    #: The error text of each unexpected failure, by unit.
    unexpected_errors: Mapping[str, str] = field(default_factory=dict)
    #: The units not run because ``stop`` asked to (a restart), in run order.
    left: tuple[str, ...] = ()
    #: Metadata runs only: the failed tickers whose splits or dividends could
    #: not be read. The others failed on another part of their data.
    events_unread: tuple[str, ...] = ()
    #: The source did not answer: the run stopped early (:data:`OUTAGE_AFTER`),
    #: or got an answer for none of a shorter list.
    outage: bool = False
    #: The units counted in ``failed`` that were never asked for, because the
    #: run stopped on an outage or a refused key.
    not_tried: tuple[str, ...] = ()


class _MainSource:
    """Whether the main source of a run with a fallback is worth asking.
    After :data:`OUTAGE_AFTER` unanswered tickers in a row the fallback is
    asked straight away, and the main source every now and then."""

    def __init__(self) -> None:
        self._silent = 0
        self._skipped = 0

    def ask(self) -> bool:
        if self._silent < OUTAGE_AFTER:
            return True
        self._skipped += 1
        return self._skipped % _ASK_AGAIN_EVERY == 0

    def answered(self) -> None:
        self._silent = self._skipped = 0

    def silent(self) -> None:
        self._silent += 1


class IngestPipeline:
    """Every ``run_*`` method funnels through :meth:`_run_units`, which owns
    the ``ingest_runs`` row lifecycle: open, per-unit soft-fail accounting,
    and a guaranteed close — even when a non-soft-fail exception (a lake
    error, a programmer bug, Ctrl-C) escapes the loop, in which case the row
    is closed as ``error`` and the exception re-raised. Operators never have
    to triage orphaned ``running`` rows by hand. The overall run is **not**
    atomic: units that succeeded before the failure stay committed.

    Bar runs (:meth:`run_prices`, :meth:`run_intraday_bars`) also:

    - validate each ticker's batch with ``quality`` (a default
      :class:`BarQualityChecker` when omitted; disable it through its
      config) and write rejected rows to ``quarantined_bars`` instead of
      the bar store;
    - drop daily bars whose session has not closed at ``clock()`` (a
      vendor's "today" bar during the session is not final; the next
      ingest after the close stores it);
    - retry a ticker whose primary fetch soft-fails on ``fallback`` (when
      given), recording the supplier in the run's quality summary; the
      ``ingest_runs`` row keeps the primary's id as its ``source``. With
      ``ranges`` the fallback is asked only for that ticker's ranges;
    - store the run's quality summary on ``ingest_runs.quality_json`` and
      send one warning through ``notifier`` when it breaches the
      checker's alert thresholds;
    - for daily bars, compare the batch's ``adj_close / close`` with the
      stored bars it overlaps. When the vendor restated it (a split or
      dividend since the last fetch, beyond ``adjustment_tolerance``), the
      stored bars the batch does not replace are scaled onto the new basis,
      so the series never mixes two bases (BE-09). ``None`` turns it off.
      On a day the ticker's splits and dividends could not be fetched the
      rescale waits: the batch is stored on the old basis, so the next run
      still sees the move and brings the whole series over (REQ-DATA-ADJ-6);
    - ask ``moved`` which tickers left this source for good
      (:mod:`stonks.ingest.source_moves`) and fetch their daily bars from
      the source it names, with no fallback. ``None`` as the source leaves
      the ticker out of the run: another job stores it.
    """

    def __init__(
        self,
        source: DataSource,
        lake: DuckDBLake,
        *,
        quality: BarQualityChecker | None = None,
        fallback: DataSource | None = None,
        notifier: Notifier | None = None,
        clock: Callable[[], datetime] | None = None,
        sessions: SessionCloses | None = None,
        adjustment_tolerance: float | None = 5e-4,
        stop: Callable[[], bool] | None = None,
        moved: Callable[[str], Mapping[str, DataSource | Exception | None]] | None = None,
    ):
        """``stop`` is asked between units. Once true the run ends after the
        unit in hand (at least one always runs), closes its ``ingest_runs``
        row normally and names the rest in ``IngestRunResult.left``. Only a
        caller that runs the rest later passes it (REQ-OPS-CD-48)."""
        self._source = source
        self._adjustment_tolerance = adjustment_tolerance
        self._lake = lake
        self._quality = quality if quality is not None else BarQualityChecker()
        self._fallback = fallback
        self._main = _MainSource()
        self._notifier = notifier
        self._stop = stop or (lambda: False)
        self._moved = moved
        self._clock = clock or (lambda: datetime.now(UTC))
        self._sessions = sessions if sessions is not None else default_sessions()
        self._log = get_logger("stonks.ingest.pipeline").bind(source=source.source_id)

    @property
    def quality_config(self) -> DataQualityConfig:
        """The ``[ingest.quality]`` thresholds this pipeline checks bars with."""
        return self._quality.config

    def run_prices(
        self,
        tickers: Sequence[str],
        since: date | None = None,
        until: date | None = None,
        *,
        ranges: DateRanges | None = None,
    ) -> IngestRunResult:
        """Daily bars of ``tickers`` over ``[since, until]``. ``ranges``
        (ticker to date ranges) narrows what a fallback source is asked
        for when the primary fails.

        A ticker whose last stored bar is older than ``since`` (the app was
        stopped longer than a job looks back) is asked from that bar on.
        Otherwise the days between would stay a hole for good, since a
        series counts as covered from its first bar to its last, and the
        drift check would have no bar to compare. ``ranges`` come from a
        caller that planned its gaps itself, so they are left alone."""
        moved = self._moved(self._source.source_id) if self._moved is not None else {}
        tickers = [t for t in tickers if moved.get(t, self._source) is not None]
        starts = {} if since is None or ranges else self._starts_at_last_bar(tickers, since)

        def fetch(src: DataSource, t: str, s: date | None, u: date | None) -> Iterable[Any]:
            return src.fetch_prices(t, since=s, until=u)

        return self._run_bars(
            kind="prices",
            tickers=tickers,
            interval=Interval.DAY_1,
            fetches=[lambda src, t: fetch(src, t, starts.get(t, since), until)],
            fallback_fetch=_ranged(
                fetch, ranges or {t: [(s, until)] for t, s in starts.items()}, since, until
            ),
            to_df=_prices_to_df,
            upsert=lambda df: self._lake.upsert_prices(df, volume_basis="as_traded"),
            as_of=until,
            moved=moved,
            refetch=lambda src, t, s: fetch(src, t, s, None),
        )

    def _starts_at_last_bar(self, tickers: Sequence[str], since: date) -> dict[str, date]:
        """``ticker -> day of its last daily bar`` for the tickers whose
        last bar is older than ``since``."""
        if not tickers:
            return {}
        names = list(dict.fromkeys(tickers))

        def last_bars(names: list[str]) -> list[tuple[Any, ...]]:
            return self._lake.con.execute(
                f"""
                SELECT ticker, MAX(timestamp) FROM {self._lake.bars_for(names, Interval.DAY_1)}
                 WHERE ticker = ANY(?) AND interval = '1d' GROUP BY ticker
                """,
                [names],
            ).fetchall()

        # a damaged series is fetched whole when its turn comes (_run_bars)
        rows, _ = read_without_damaged(self._lake, names, Interval.DAY_1, last_bars)
        last = {str(t): cast(date, pd.Timestamp(ts).date()) for t, ts in rows}
        return {t: day for t, day in last.items() if day < since}

    @property
    def lake(self) -> DuckDBLake:
        """The lake this pipeline writes."""
        return self._lake

    def run_intraday_bars(
        self,
        tickers: Sequence[str],
        interval: Interval,
        since: date | None = None,
        until: date | None = None,
        *,
        ranges: DateRanges | None = None,
    ) -> IngestRunResult:
        """Intraday bars of ``tickers`` over ``[since, until]``. A range
        longer than one request of the source may span is fetched and stored
        one request at a time, oldest first. A request that fails ends its
        ticker: it counts as failed, and what came before stays stored.

        ``ranges`` come from a caller that cut its gaps itself: they narrow
        what a fallback source is asked for and are left alone."""
        today = self._clock().astimezone(UTC).date()

        def fetch(src: DataSource, t: str, s: date | None, u: date | None) -> Iterable[Any]:
            # a fallback may span fewer days than the source it stands in for
            for start, end in intraday_requests(src, interval, s, u, today):
                yield from src.fetch_intraday_bars(t, interval, start, end)

        asks: Sequence[tuple[date | None, date | None]] = [(since, until)]
        if not ranges:
            asks = intraday_requests(self._source, interval, since, until, today)
        return self._run_bars(
            kind=f"intraday:{interval.code}",
            tickers=tickers,
            interval=interval,
            fetches=[lambda src, t, s=s, u=u: fetch(src, t, s, u) for s, u in asks],
            fallback_fetch=_ranged(fetch, ranges, since, until) if ranges else None,
            to_df=_intraday_to_df,
            upsert=lambda df: self._lake.upsert_bars(
                df, interval=interval, volume_basis="as_traded"
            ),
            as_of=until,
        )

    def run_fundamentals(self, tickers: Sequence[str]) -> IngestRunResult:
        """Pull each ticker's :class:`FinancialStatementsBundle` and upsert
        the three statements into their dedicated tables.

        One vendor call per ticker (the bundle), three lake writes
        wrapped in a per-ticker transaction so a partial failure on one
        ticker never leaves that ticker half-populated.
        """

        def ingest(ticker: str) -> dict[str, Any]:
            bundle = self._source.fetch_fundamentals(ticker)
            self._upsert_statements([bundle])
            return {
                "income_rows": len(bundle.income),
                "balance_rows": len(bundle.balance),
                "cashflow_rows": len(bundle.cashflow),
            }

        return self._run_units(
            kind="fundamentals",
            units=[({"ticker": t}, partial(ingest, t)) for t in tickers],
        )

    def _upsert_statements(self, bundles: Sequence[FinancialStatementsBundle]) -> None:
        # Atomic: a downstream NOT NULL violation on one of the three tables
        # rolls back the other two, so a company either has all three
        # statements applied or none at all.
        with self._lake.transaction():
            self._lake.upsert_income_statement(_rows_to_df([r for b in bundles for r in b.income]))
            self._lake.upsert_balance_sheet(_rows_to_df([r for b in bundles for r in b.balance]))
            self._lake.upsert_cash_flow_statement(
                _rows_to_df([r for b in bundles for r in b.cashflow])
            )

    def run_macro_indicators(
        self,
        countries: Sequence[str],
        indicators: Sequence[str],
    ) -> IngestRunResult:
        """Pull each ``(country, indicator)`` macro time series and upsert.

        Iterates the cross product of ``countries × indicators`` (the
        natural shape of the EODHD endpoint, which serves one country +
        one indicator per call). Each pair is one unit of work for the
        purposes of soft-fail accounting: a vendor outage on
        ``(USA, gdp_growth_annual)`` doesn't poison
        ``(DEU, real_gdp_total)``.

        ``tickers_ok`` / ``tickers_failed`` count *pairs*, not countries —
        we keep the existing ``IngestRunResult`` field names to avoid
        forking the result type for a single new flow.
        """

        def ingest(country: str, indicator: str) -> dict[str, Any]:
            rows = list(self._source.fetch_macro_indicator(country, indicator))
            self._lake.upsert_macro_indicators(_macro_to_df(rows))
            return {"rows": len(rows)}

        return self._run_units(
            kind="macro",
            event="macro",
            units=[
                ({"country_iso": c, "indicator": i}, partial(ingest, c, i))
                for c in countries
                for i in indicators
            ],
        )

    def run_defi_tvl(
        self,
        chains: Sequence[str],
        since: date | None = None,
    ) -> IngestRunResult:
        """Pull each chain's daily DeFi TVL series and upsert it into
        ``defi_tvl``. One chain is one unit of soft-fail accounting
        (``tickers_ok`` / ``tickers_failed`` count chains), so an unknown
        chain or a vendor outage on one never blocks the others."""

        def ingest(chain: str) -> dict[str, Any]:
            rows = list(self._source.fetch_chain_tvl(chain, since=since))
            self._lake.upsert_defi_tvl(_defi_tvl_to_df(rows))
            return {"rows": len(rows)}

        return self._run_units(
            kind="defi_tvl",
            event="chain",
            units=[({"chain": c}, partial(ingest, c)) for c in chains],
        )

    def run_fx_rates(
        self,
        pairs: Sequence[tuple[str, str]],
        since: date | None = None,
        until: date | None = None,
        *,
        starts: Mapping[tuple[str, str], date | None] | None = None,
    ) -> IngestRunResult:
        """Pull daily FX rates per ``(base, quote)`` pair into ``fx_rates``
        (roadmap 20.5). One pair is one unit of soft-fail accounting.
        ``starts`` gives a pair its own first day instead of ``since``."""

        def ingest(base: str, quote: str) -> dict[str, Any]:
            first = (starts or {}).get((base, quote), since)
            rows = list(self._source.fetch_fx_rates(base, quote, since=first, until=until))
            self._lake.upsert_fx_rates(_rows_to_df(rows))
            return {"rows": len(rows)}

        return self._run_units(
            kind="fx",
            event="pair",
            units=[({"pair": f"{b}{q}"}, partial(ingest, b, q)) for b, q in pairs],
        )

    def run_borrow_rates(self, markets: Sequence[str]) -> IngestRunResult:
        """Pull today's stock borrow rates of each market into
        ``borrow_rates`` (roadmap 19.3). One market is one unit of
        soft-fail accounting."""

        def ingest(market: str) -> dict[str, Any]:
            rows = list(self._source.fetch_borrow_rates(market))
            self._lake.upsert_borrow_rates(_rows_to_df(rows))
            return {"rows": len(rows)}

        return self._run_units(
            kind="borrow",
            event="market",
            units=[({"ticker": m, "market": m}, partial(ingest, m)) for m in markets],
        )

    def run_fund_holdings(self, funds: Sequence[str]) -> IngestRunResult:
        """Pull each fund's latest holdings into ``fund_holdings`` (roadmap
        23.14). One fund is one unit of soft-fail accounting."""

        def ingest(fund: str) -> dict[str, Any]:
            rows = list(self._source.fetch_fund_holdings(fund))
            self._lake.upsert_fund_holdings(_rows_to_df(rows))
            return {"rows": len(rows)}

        return self._run_units(
            kind="funds",
            event="fund",
            units=[({"ticker": f}, partial(ingest, f)) for f in funds],
        )

    def run_calendars(
        self,
        start: date,
        end: date,
        *,
        tickers: Sequence[str] | None = None,
        countries: Sequence[str] | None = None,
        kinds: Sequence[CalendarKind] = CALENDAR_KINDS,
    ) -> IngestRunResult:
        """Pull the event calendars dated ``start`` to ``end`` into the lake
        (roadmap 20.7): earnings and dividends for ``tickers`` (``None``:
        the whole market) and economic events for ``countries`` (``None``:
        every country). Each calendar is one unit of soft-fail accounting,
        so a vendor outage on one never blocks the others; a source without
        a calendar counts that unit as failed. A whole-market answer also
        notes the future events it no longer lists (REQ-NOTIF-EVENT-5)."""
        from stonks.calendars.store import CalendarStore

        store = CalendarStore(self._lake)
        sid = self._source.source_id
        picked = list(tickers) if tickers is not None else None

        def earnings() -> dict[str, Any]:
            rows = list(self._source.fetch_earnings_calendar(start, end, picked))
            out = {"rows": store.upsert_earnings(rows, source=sid)}
            if picked is None:  # only a whole-market answer shows what is gone
                out["withdrawn"] = store.withdraw_unlisted("earnings", rows, start, end, source=sid)
            return out

        def dividends() -> dict[str, Any]:
            rows = list(self._source.fetch_dividend_calendar(start, end, picked))
            out = {"rows": store.upsert_dividends(rows, source=sid)}
            if picked is None:
                out["withdrawn"] = store.withdraw_unlisted(
                    "dividends", rows, start, end, source=sid
                )
            return out

        def economic() -> dict[str, Any]:
            chosen = list(countries) if countries is not None else None
            rows = list(self._source.fetch_economic_events(start, end, chosen))
            return {"rows": store.upsert_economic(rows, source=sid)}

        work = {"earnings": earnings, "dividends": dividends, "economic": economic}
        return self._run_units(
            kind="calendars",
            event="calendar",
            units=[({"ticker": k, "calendar": k}, work[k]) for k in kinds],
        )

    # ---- reference data (lake migration 026) --------------------------------------

    def run_index_components(self, codes: Sequence[str], as_of: date) -> IngestRunResult:
        """Pull each index's members on ``as_of`` and its dated changes into
        ``index_constituent_snapshots`` and ``index_constituent_changes``,
        so a stored index universe can rebuild membership on any past day.
        One index (the source's code) is one unit."""
        from stonks.universes.base import IndexChange, IndexHistory
        from stonks.universes.store import UniverseStore

        store = UniverseStore(self._lake)
        sid = self._source.source_id

        def ingest(code: str) -> dict[str, Any]:
            row = self._source.fetch_index_components(code, as_of)
            if row.members or row.changes:
                store.save_index_history(
                    IndexHistory(
                        index_id=row.index_id,
                        as_of=row.as_of if row.members else None,
                        constituents=row.members,
                        changes=tuple(
                            IndexChange(c.ticker, c.change_date, c.action) for c in row.changes
                        ),
                        source=sid,
                    )
                )
            return {"index_id": row.index_id, "rows": len(row.members) + len(row.changes)}

        return self._run_units(
            kind="index_components",
            event="index",
            units=[({"ticker": c, "index": c}, partial(ingest, c)) for c in codes],
        )

    def run_exchange_details(
        self, exchanges: Sequence[str], start: date, end: date
    ) -> IngestRunResult:
        """Pull each exchange's trading hours, time zone and the holidays
        from ``start`` to ``end`` into ``exchange_details`` and
        ``exchange_holidays``. One exchange is one unit."""
        from stonks.store.reference import ReferenceStore

        store = ReferenceStore(self._lake)
        sid = self._source.source_id

        def ingest(exchange: str) -> dict[str, Any]:
            row = self._source.fetch_exchange_details(exchange, start, end)
            store.upsert_exchange_details([row], source=sid)
            return {"rows": 1 + len(row.holidays)}

        return self._run_units(
            kind="exchange_details",
            event="exchange",
            units=[({"ticker": e, "exchange": e}, partial(ingest, e)) for e in exchanges],
        )

    def run_treasury_rates(self, units: Sequence[tuple[TreasuryCurve, int]]) -> IngestRunResult:
        """Pull US Treasury rates per ``(curve, year)`` into
        ``treasury_rates`` with their versions. One curve-year is one unit."""
        from stonks.store.reference import ReferenceStore

        store = ReferenceStore(self._lake)
        sid = self._source.source_id

        def ingest(curve: TreasuryCurve, year: int) -> dict[str, Any]:
            rows = list(self._source.fetch_treasury_rates(curve, year))
            return {"rows": store.upsert_treasury_rates(rows, source=sid)}

        return self._run_units(
            kind="treasury",
            event="curve",
            units=[
                ({"ticker": f"{c}:{y}", "curve": c, "year": y}, partial(ingest, c, y))
                for c, y in units
            ],
        )

    def run_listing_calendars(
        self,
        start: date,
        end: date,
        *,
        kinds: Sequence[ListingCalendarKind] = LISTING_CALENDAR_KINDS,
    ) -> IngestRunResult:
        """Pull the IPO and split calendars dated ``start`` to ``end`` into
        ``ipo_calendar`` and ``split_calendar``. Each calendar is one unit."""
        from stonks.store.reference import ReferenceStore

        store = ReferenceStore(self._lake)
        sid = self._source.source_id

        def ipos() -> dict[str, Any]:
            rows = list(self._source.fetch_ipo_calendar(start, end))
            return {"rows": store.upsert_ipos(rows, source=sid)}

        def splits() -> dict[str, Any]:
            rows = list(self._source.fetch_split_calendar(start, end))
            return {"rows": store.upsert_splits(rows, source=sid)}

        work = {"ipos": ipos, "splits": splits}
        return self._run_units(
            kind="listing_calendars",
            event="calendar",
            units=[({"ticker": k, "calendar": k}, work[k]) for k in kinds],
        )

    def run_identifiers(self, exchange: str, offset: int, limit: int) -> IngestRunResult:
        """Pull one page of an exchange's identifiers (ISIN, CUSIP, CIK,
        FIGI, LEI) onto the instruments the lake has. One page is one unit."""
        from stonks.store.reference import ReferenceStore

        store = ReferenceStore(self._lake)

        def ingest() -> dict[str, Any]:
            page = self._source.fetch_identifiers(exchange, offset, limit)
            return {"rows": store.update_identifiers(list(page.rows))}

        return self._run_units(
            kind="identifiers",
            event="page",
            units=[({"ticker": f"{exchange}:{offset}", "exchange": exchange}, ingest)],
        )

    # ---- regulatory filings (roadmap 23.13) ---------------------------------------

    def run_filings(
        self,
        tickers: Sequence[str],
        since: date | None = None,
        until: date | None = None,
        forms: Sequence[str] | None = None,
    ) -> IngestRunResult:
        """Pull each ticker's filings (acceptance time, form, current report
        items) into ``corporate_filings``. One ticker is one unit."""
        sid = self._source.source_id

        def ingest(ticker: str) -> dict[str, Any]:
            rows = list(self._source.fetch_filings(ticker, since=since, until=until, forms=forms))
            frame = _rows_to_df(rows)
            if not frame.empty:
                frame["source"] = sid
            return {"rows": self._lake.upsert_corporate_filings(frame)}

        return self._run_units(
            kind="filings", units=[({"ticker": t}, partial(ingest, t)) for t in tickers]
        )

    def run_insider_filings(
        self, tickers: Sequence[str], since: date | None = None, until: date | None = None
    ) -> IngestRunResult:
        """Pull each ticker's insider trades from ownership reports, with the
        report's acceptance time as ``known_at``, into
        ``insider_transactions``. One ticker is one unit."""

        def ingest(ticker: str) -> dict[str, Any]:
            rows = list(self._source.fetch_insider_filings(ticker, since=since, until=until))
            return {"rows": self._lake.upsert_insider_transactions(_rows_to_df(rows))}

        return self._run_units(
            kind="insider_filings", units=[({"ticker": t}, partial(ingest, t)) for t in tickers]
        )

    def run_european_facts(self, leis: Sequence[str], years: Sequence[int]) -> IngestRunResult:
        """Pull the yearly figures of EU and UK companies, each correction a
        new version known from the day after the index added its report, into
        ``european_fact_versions`` (REQ-LEAD-HIST-14). One company, by its
        LEI, is one unit."""
        from stonks.store.european_facts import store_european_facts

        source: Any = self._source

        def ingest(lei: str) -> dict[str, Any]:
            rows = source.fetch_european_facts(lei, years)
            return {"rows": store_european_facts(self._lake, rows)}

        return self._run_units(
            kind="european_facts", units=[({"ticker": x}, partial(ingest, x)) for x in leis]
        )

    def run_filed_facts(self, tickers: Sequence[str]) -> IngestRunResult:
        """Pull each company's statement figures as filed, every correction
        a new version with its filing's accession number and ``known_at``,
        into ``filed_fact_versions`` (REQ-LEAD-HIST-8). One ticker is one
        unit."""
        sid = self._source.source_id

        def ingest(ticker: str) -> dict[str, Any]:
            frame = _rows_to_df(list(self._source.fetch_filed_facts(ticker)))
            if not frame.empty:
                frame["source"] = sid
            return {"rows": self._lake.upsert_filed_facts(frame)}

        return self._run_units(
            kind="filed_facts", units=[({"ticker": t}, partial(ingest, t)) for t in tickers]
        )

    def run_institutional_holdings(
        self, filers: Sequence[str], since: date | None = None, until: date | None = None
    ) -> IngestRunResult:
        """Pull each manager's quarterly holdings reports into
        ``institutional_holdings``, naming each CUSIP's ticker when the
        lake knows it. One filer (a CIK) is one unit."""

        def ingest(filer: str) -> dict[str, Any]:
            rows = list(self._source.fetch_institutional_holdings(filer, since=since, until=until))
            known = self._lake.tickers_by_cusip([r.cusip for r in rows if r.ticker is None])
            rows = [
                r.model_copy(update={"ticker": known[r.cusip]})
                if r.ticker is None and r.cusip in known
                else r
                for r in rows
            ]
            frame = _rows_to_df(rows)
            if not frame.empty:
                frame["source"] = self._source.source_id
            return {"rows": self._lake.upsert_institutional_holdings(frame)}

        return self._run_units(
            kind="institutional_holdings",
            event="filer",
            units=[({"ticker": f, "filer": f}, partial(ingest, f)) for f in filers],
        )

    def run_metadata(
        self, tickers: Sequence[str], parts: Collection[CompanyPart] = ()
    ) -> IngestRunResult:
        """Pull the extended fundamentals bundle per ticker (profile, dividends,
        insiders, news + sentiment, analyst estimates + ratings, shares
        outstanding, employee count, segmentations) and upsert each non-empty
        part into its matching lake table. ``parts`` narrows it to those
        parts, plus the profile of a ticker the lake has no name for. What
        arrived is stored even when another part failed, and the ticker then
        counts as failed."""
        chosen = frozenset(parts)
        unserved = self._unserved(chosen)
        brings_actions = not chosen or bool({"dividends", "splits"} & chosen)
        named = self._lake.named_instruments(tickers) if chosen else set()
        events_read: set[str] = set()

        def ingest(ticker: str) -> dict[str, Any]:
            with self._actions_fetch(ticker) if brings_actions else nullcontext():
                if chosen:
                    asked: set[CompanyPart] = {*chosen}
                    if ticker not in named:
                        asked.add("profile")
                    self._refuse_unserved(ticker, chosen, unserved)
                    bundle = self._source.fetch_metadata_parts(ticker, asked)
                else:
                    bundle = self._source.fetch_metadata(ticker)
                self._upsert_bundle(bundle)
                _refuse_missing(ticker, bundle, "splits", "dividends")
            events_read.add(ticker)
            _refuse_missing(ticker, bundle)
            return {"kinds_found": _non_empty_parts(bundle)}

        result = self._run_units(
            kind="metadata",
            units=[({"ticker": t}, partial(ingest, t)) for t in tickers],
            on_not_tried=self._actions_not_tried if brings_actions else None,
            warnings=self._unserved_warning(unserved),
        )
        if not brings_actions:
            return result
        return replace(
            result, events_unread=tuple(t for t in result.failed if t not in events_read)
        )

    def run_company_data(
        self, tickers: Sequence[str], parts: Collection[CompanyPart]
    ) -> IngestRunResult:
        """Pull only ``parts`` of each ticker's data (one
        :meth:`DataSource.fetch_company_data` call) and upsert them in one
        transaction per ticker: statements (with their versions), the
        metadata tables and fund holdings. One ticker is one unit.

        When the source has every answer in hand, one transaction takes them
        all (:meth:`_store_together`)."""
        chosen = tuple(parts)
        unserved = self._unserved(chosen)
        stored = self._store_together(tickers, chosen)
        brings_actions = bool({"dividends", "splits"} & set(chosen))

        def ingest(ticker: str) -> dict[str, Any]:
            with self._actions_fetch(ticker) if brings_actions else nullcontext():
                self._refuse_unserved(ticker, chosen, unserved)
                data = self._source.fetch_company_data(ticker, chosen)
                if ticker not in stored:
                    with self._lake.transaction():
                        if data.statements is not None:
                            self._upsert_statements([data.statements])
                        self._upsert_company(data)
                _refuse_missing(ticker, data.metadata, "splits", "dividends")
            _refuse_missing(ticker, data.metadata)
            return {"kinds_found": _non_empty_parts(data.metadata)}

        return self._run_units(
            kind="company:" + ",".join(sorted(chosen)),
            units=[({"ticker": t}, partial(ingest, t)) for t in tickers],
            on_not_tried=self._actions_not_tried if brings_actions else None,
            warnings=self._unserved_warning(unserved),
        )

    def _unserved(self, asked: Collection[CompanyPart]) -> list[CompanyPart]:
        """The parts of ``asked`` the source says it cannot give."""
        served = self._source.serves_parts
        return [] if served is None else sorted(set(asked) - served)

    def _unserved_warning(self, unserved: Sequence[CompanyPart]) -> list[SeriesWarning]:
        if not unserved:
            return []
        what = f"{self._source.source_id} does not serve {', '.join(unserved)}"
        return [SeriesWarning("", "not_served", len(unserved), what)]

    def _refuse_unserved(
        self, ticker: str, asked: Collection[CompanyPart], unserved: Collection[CompanyPart]
    ) -> None:
        """Fail ``ticker`` when the source has none of what was asked for."""
        if unserved and set(unserved) >= set(asked):
            raise UnsupportedCapabilityError(
                f"{self._source.source_id} does not serve {', '.join(unserved)} ({ticker})"
            )

    def _store_together(
        self, tickers: Sequence[str], parts: tuple[CompanyPart, ...]
    ) -> frozenset[str]:
        """Store the companies' data in one transaction and return the tickers
        it holds. A statement upsert costs the same for one company as for
        many, so together they take a fraction of the time.

        Nothing is stored when any part of it fails: the caller then writes
        one company at a time, so a bad row costs only its own ticker."""
        if not self._source.in_hand:
            return frozenset()
        found: dict[str, CompanyData] = {}
        for ticker in tickers:
            try:
                found[ticker] = self._source.fetch_company_data(ticker, parts)
            except Exception:  # the ticker's own turn reports it
                continue
        statements = [d.statements for d in found.values() if d.statements is not None]
        if len(statements) < 2:
            return frozenset()
        try:
            with self._lake.transaction():
                self._upsert_statements(statements)
                for data in found.values():
                    self._upsert_company(data)
        except Exception as exc:
            self._log.warning(
                "company.batch_failed", tickers=len(found), error=format_exception(exc)
            )
            return frozenset()
        return frozenset(found)

    def _upsert_company(self, data: CompanyData) -> None:
        """Everything of ``data`` but the statements."""
        self._upsert_bundle(data.metadata)
        if data.fund_holdings:
            self._lake.upsert_fund_holdings(_rows_to_df(data.fund_holdings))

    @contextmanager
    def _actions_fetch(self, ticker: str) -> Iterator[None]:
        """Around one fetch of ``ticker``'s splits and dividends: a failure is
        remembered, so the price run leaves the stored bars on their basis
        that day, and a good fetch clears it (REQ-DATA-ADJ-6)."""
        try:
            yield
        except Exception as exc:
            if storage_failure(exc) is None:
                at = self._clock().astimezone(UTC).replace(tzinfo=None)
                record_actions_failure(self._lake, ticker, format_exception(exc), at)
            raise
        clear_actions_failure(self._lake, ticker)

    def _actions_not_tried(self, tickers: Sequence[str]) -> None:
        """Remember the tickers a stopped run never asked for like the ones
        that failed: their splits and dividends of the day are not known."""
        at = self._clock().astimezone(UTC).replace(tzinfo=None)
        for ticker in tickers:
            record_actions_failure(self._lake, ticker, "the update stopped before it", at)

    def _upsert_bundle(self, bundle: MetadataBundle) -> None:
        # Atomic per ticker (C2): if any single upsert raises, every prior
        # write in this bundle is rolled back. Without this wrapper a mid-
        # bundle failure would leave half the tables populated and half
        # not, then the outer per-ticker except in ``run_metadata`` would
        # mark the ticker "failed" while the lake stayed in an inconsistent
        # half-state.
        with self._lake.transaction():
            if bundle.profile is not None:
                self._lake.upsert_instrument_profile(_rows_to_df([bundle.profile]))
            if bundle.ticker_snapshot is not None:
                self._lake.upsert_ticker_snapshots(_rows_to_df([bundle.ticker_snapshot]))
            self._upsert_events(bundle)
            self._lake.upsert_insider_transactions(_rows_to_df(bundle.insider_transactions))
            self._lake.upsert_news(_rows_to_df(bundle.news))
            self._lake.upsert_news_sentiment(_rows_to_df(bundle.news_sentiment))
            self._lake.upsert_earnings_announcements(_rows_to_df(bundle.earnings_announcements))
            self._lake.upsert_analyst_forecasts(_rows_to_df(bundle.analyst_forecasts))
            self._lake.upsert_analyst_ratings(_rows_to_df(bundle.analyst_ratings))
            self._lake.upsert_institutional_holders(_rows_to_df(bundle.institutional_holders))
            if bundle.esg_snapshot is not None:
                self._lake.upsert_esg_snapshots(_rows_to_df([bundle.esg_snapshot]))
            self._lake.upsert_esg_activities(_rows_to_df(bundle.esg_activities))
            self._lake.upsert_cross_listings(_rows_to_df(bundle.cross_listings))
            self._lake.upsert_officers(_rows_to_df(bundle.officers))
            self._lake.upsert_shares_outstanding(_rows_to_df(bundle.shares_outstanding))
            self._lake.upsert_employee_count(_rows_to_df(bundle.employee_count))
            self._lake.upsert_segmentation(_rows_to_df(bundle.segmentation))
            self._lake.upsert_market_cap_history(_rows_to_df(bundle.market_cap_history))
            # Per-asset-class profile rows (only the relevant one is set
            # per ticker by the source adapter).
            if bundle.crypto_profile is not None:
                self._lake.upsert_crypto_profile(_rows_to_df([bundle.crypto_profile]))
            if bundle.bond_profile is not None:
                self._lake.upsert_bond_profile(_rows_to_df([bundle.bond_profile]))
            if bundle.commodity_contract is not None:
                self._lake.upsert_commodity_contract(_rows_to_df([bundle.commodity_contract]))
            self._lake.upsert_bond_yields(_rows_to_df(bundle.bond_yields))

    def run_volume_correction(
        self, tickers: Sequence[str]
    ) -> tuple[IngestRunResult, dict[str, Correction]]:
        """Replace the stored daily volume from before each ticker's last
        split with the source's as-traded figure (``ingest/volume_repair.py``)."""
        done: dict[str, Correction] = {}

        def correct(ticker: str) -> dict[str, Any]:
            done[ticker] = correct_volume(self._lake, ticker, self._source.fetch_prices(ticker))
            return {"rows": done[ticker].changed, "unmatched": done[ticker].unmatched}

        result = self._run_units(
            kind="daily_volume",
            units=[({"ticker": t}, partial(correct, t)) for t in tickers],
        )
        return result, done

    def _upsert_events(self, bundle: MetadataBundle) -> None:
        """Store the bundle's splits and dividends, each event once
        (:func:`~stonks.store.corporate_actions.new_events`)."""
        tickers = {r.ticker for r in (*bundle.splits, *bundle.dividends)}
        if not tickers:
            return
        stored: dict[tuple[str, str], dict[date, float]] = {}
        for r in self._lake.get_corporate_actions(sorted(tickers)).to_dict("records"):
            stored.setdefault((r["ticker"], r["kind"]), {})[r["ex_date"]] = float(r["value"])
        corrects = not self._source.events_fill_gaps_only
        for ticker in tickers:
            splits = new_events(
                [r for r in bundle.splits if r.ticker == ticker],
                stored.get((ticker, "split"), {}),
                day=lambda r: r.date,
                value=lambda r: r.ratio,
                correct_known=corrects,
            )
            dividends = new_events(
                [r for r in bundle.dividends if r.ticker == ticker],
                stored.get((ticker, "dividend"), {}),
                day=lambda r: r.ex_date,
                value=lambda r: r.amount,
                correct_known=corrects,
            )
            self._lake.upsert_stock_splits(_rows_to_df(splits))
            self._lake.upsert_dividends(_rows_to_df(dividends))

    def _run_bars(
        self,
        *,
        kind: str,
        tickers: Sequence[str],
        interval: Interval,
        fetches: Sequence[Callable[[DataSource, str], Iterable[Any]]],
        to_df: Callable[[Iterable[Any]], pd.DataFrame],
        upsert: Callable[[pd.DataFrame], Any],
        as_of: date | None,
        fallback_fetch: Callable[[DataSource, str], Iterable[Any]] | None = None,
        moved: Mapping[str, DataSource | Exception | None] | None = None,
        refetch: Callable[[DataSource, str, date], Iterable[Any]] | None = None,
    ) -> IngestRunResult:
        """Bar flavour of :meth:`_run_units`: fetch (with fallback) →
        DataFrame → validate → upsert the clean rows, quarantine the rest.
        A ticker's ``fetches`` run in order, each stored before the next.

        A ticker with a damaged bar file gets the lost years back first, from
        the rows in hand when they hold them whole, else from ``refetch`` (its
        bars since a day). Without ``refetch`` it fails."""
        quality = RunQuality()
        homes = moved or {}
        self._main = _MainSource()
        run: dict[str, int] = {}
        stored: set[str] = set()
        stale_ref = as_of or datetime.now(UTC).date()

        def store(
            ticker: str, fetch: Callable[[DataSource, str], Iterable[Any]]
        ) -> tuple[int, int, str]:
            """Fetch and store one part: its rows, the ones set aside and the
            source that gave them."""
            rows, supplier = supply(ticker, fetch, fallback_fetch)
            try:
                return keep(ticker, rows, supplier)
            except BarPartitionDamaged:
                if replace_damaged(ticker, rows, supplier):
                    return keep(ticker, rows, supplier)
                first = self._first_bar_on_record(ticker, interval)
                if refetch is None or first is None:
                    raise
                since, again = first, refetch
                rows, supplier = supply(ticker, lambda src, t: again(src, t, since))
                if not replace_damaged(ticker, rows, supplier):
                    raise
                return keep(ticker, rows, supplier)

        def supply(
            ticker: str,
            fetch: Callable[[DataSource, str], Iterable[Any]],
            fallback_fetch: Callable[[DataSource, str], Iterable[Any]] | None = None,
        ) -> tuple[list[Any], str]:
            """The rows and the source that gave them. A ticker that moved to
            another source is asked there alone, a repair included."""
            new_home = homes.get(ticker)
            if new_home is None:
                return self._fetch_with_fallback(fetch, ticker, fallback_fetch)
            if isinstance(new_home, Exception):
                raise DataSourceError(str(new_home)) from new_home
            rows = refuse_other_basis((fallback_fetch or fetch)(new_home, ticker))
            return rows, new_home.source_id

        def as_frame(ticker: str, rows: list[Any]) -> pd.DataFrame:
            frame = to_df(rows)
            if not frame.empty:
                # a source may answer with its own symbol; the series is the
                # ticker that was asked for
                frame["ticker"] = ticker
            if interval == Interval.DAY_1:
                cls = self._lake.get_asset_classes([ticker]).get(ticker)
                frame = drop_open_sessions(frame, self._sessions, ticker, self._clock(), cls)
            return frame

        def replace_damaged(ticker: str, rows: list[Any], supplier: str) -> bool:
            """Put the damaged years of ``ticker`` back from ``rows``, when
            they hold them whole. The rows go through the checks as a series
            of their own: the stored one cannot be read."""
            frame = as_frame(ticker, rows)
            if frame.empty:
                return False
            stamps = frame["timestamp"] if "timestamp" in frame.columns else frame["date"]
            years = pd.to_datetime(stamps, utc=True).dt.year
            lost = cast(pd.DataFrame, frame[years.isin(self._damaged_years(ticker, interval))])
            if lost.empty:
                return False
            try:
                with self._tag(run["id"], supplier):
                    upsert(self._sound(lost, ticker, interval, stale_ref))
            except BarPartitionDamaged:
                return False
            self._log.warning("bars.damaged_refetched", ticker=ticker, bars=len(lost))
            return True

        def keep(ticker: str, rows: list[Any], supplier: str) -> tuple[int, int, str]:
            """Check and store ``rows``."""
            if homes.get(ticker) is None and supplier != self._source.source_id:
                quality.supplied_by[ticker] = supplier
            frame = as_frame(ticker, rows)
            clean, quarantined = self._validate(
                frame, ticker, interval, stale_ref, run["id"], supplier, quality
            )
            # the series names the source that supplied it, the fallback too
            with self._tag(run["id"], supplier):
                if interval == Interval.DAY_1:
                    clean = self._readjust(ticker, clean, quality)
                upsert(clean)
            if not clean.empty:
                stored.add(ticker)
                # a price-only ticker still needs an asset class to trade
                profile = minimal_profile(ticker, source_id=supplier)
                self._lake.insert_missing_instruments(_rows_to_df([profile]))
            return len(rows), quarantined, supplier

        def ingest(ticker: str) -> dict[str, Any]:
            rows = quarantined = 0
            supplier = self._source.source_id
            for fetch in fetches:
                got, bad, supplier = store(ticker, fetch)
                rows += got
                quarantined += bad
            if not rows:
                quality.warnings.append(
                    SeriesWarning(ticker, "no_data", 0, "the source returned no bars")
                )
            supplier = quality.supplied_by.get(ticker, supplier)
            return {"rows": rows, "quarantined": quarantined, "supplied_by": supplier}

        try:
            result = self._run_units(
                kind=kind,
                units=[({"ticker": t}, partial(ingest, t)) for t in tickers],
                on_open=lambda run_id: run.__setitem__("id", run_id),
                quality=quality,
            )
        except BaseException:
            if "id" in run:
                record_run_quality(self._lake, run["id"], quality)
            raise
        # tickers a restart left for the next part were never asked for
        asked = len(set(tickers) - set(result.left))
        quality.check_volume(asked, len(stored), self._quality.config)
        record_run_quality(self._lake, result.run_id, quality)
        summary = quality.to_dict()
        self._alert(result, summary, quality.breaches(self._quality.config))
        return replace(result, quality=summary)

    def _damaged_years(self, ticker: str, interval: Interval) -> set[int]:
        store = self._lake.bar_store
        if not isinstance(store, ParquetBarStore):
            return set()
        files = store.damaged_files([ticker], interval).get(ticker, [])
        return {int(path.parent.name.removeprefix("year=")) for path in files}

    def _first_bar_on_record(self, ticker: str, interval: Interval) -> date | None:
        """The day of the series' first bar as the index has it, ``None``
        when the lake keeps no index (the files cannot be asked)."""
        if not self._lake.bar_series_ready():
            return None
        span = self._lake.bar_spans([ticker], interval).get(ticker)
        return None if span is None else span[0].date()

    def _sound(
        self, frame: pd.DataFrame, ticker: str, interval: Interval, as_of: date
    ) -> pd.DataFrame:
        """``frame`` without the rows the quality check refuses, judged with
        no stored history."""
        if not self._quality.config.enabled:
            return cast(pd.DataFrame, frame.dropna(subset=list(_PRICE_COLUMNS)))
        timed = frame
        if "timestamp" not in frame.columns:
            timed = frame.assign(timestamp=pd.to_datetime(frame["date"]))
        batch = self._quality.check(
            timed,
            interval=interval,
            history=pd.DataFrame(),
            splits=splits_frame(self._lake, [ticker]),
            as_of=as_of,
            asset_class=self._lake.get_asset_classes([ticker]).get(ticker),
        )
        return cast(pd.DataFrame, frame[~batch.rejected_mask])

    def _readjust(self, ticker: str, clean: pd.DataFrame, quality: RunQuality) -> pd.DataFrame:
        """Bring the stored daily bars that ``clean`` does not replace onto
        the vendor's new adjustment basis, when the days both hold show it
        moved. The older bars, and any newer ones too: a batch may fill a
        hole behind them. Each bar follows the last common day at or before
        it (the oldest one for the bars before them all), so a dividend the
        vendor restated inside the batch never moves the bars after it.

        Returns the batch to store: ``clean``, or ``clean`` on the old basis
        when the rescale has to wait for the splits and dividends."""
        tolerance = self._adjustment_tolerance
        if tolerance is None or clean.empty:
            return clean
        days = pd.to_datetime(clean["date"])
        first, last = days.min(), days.max()
        stored = self._lake.get_bars(
            ticker, Interval.DAY_1, first.to_pydatetime(), last.to_pydatetime()
        )
        if stored.empty:
            return clean
        old, new = _ratios(pd.to_datetime(stored["timestamp"]), stored), _ratios(days, clean)
        common = sorted(old.keys() & new.keys())
        if adjustment_drift({d: old[d] for d in common}, new, tolerance) is None:
            return clean
        factors = np.array([new[d] / old[d] for d in common])
        factors[np.abs(factors - 1.0) <= tolerance] = 1.0
        rest = self._lake.get_bars(ticker, Interval.DAY_1, datetime(1900, 1, 1), _FAR)
        rest = rest[~pd.to_datetime(rest["timestamp"]).dt.normalize().isin(days.dt.normalize())]
        scale = _scale_at(pd.to_datetime(rest["timestamp"]), common, factors)
        rest = rest.assign(adj_close=rest["adj_close"] * scale)
        rest = cast(pd.DataFrame, rest[scale != 1.0])
        factor = float(factors[factors != 1.0][0])
        if not rest.empty and actions_failed_on(
            self._lake, ticker, self._clock().astimezone(UTC).date()
        ):
            quality.adjustment_held[ticker] = factor
            self._log.warning("bars.readjust_held", ticker=ticker, factor=factor)
            return clean.assign(adj_close=clean["adj_close"] / _scale_at(days, common, factors))
        quality.readjusted[ticker] = factor
        if rest.empty:
            return clean
        # the volume goes back as it was: what is known about it stays known
        unknown = self._lake.unknown_volume([ticker], Interval.DAY_1)
        self._lake.upsert_bars(
            rest, interval=Interval.DAY_1, volume_basis=None if unknown else "as_traded"
        )
        self._log.warning(
            "bars.readjusted",
            ticker=ticker,
            batch_from=str(first.date()),
            batch_to=str(last.date()),
            bars=len(rest),
            factor=factor,
        )
        return clean

    def _fetch_with_fallback(
        self,
        fetch: Callable[[DataSource, str], Iterable[Any]],
        ticker: str,
        fallback_fetch: Callable[[DataSource, str], Iterable[Any]] | None = None,
    ) -> tuple[list[Any], str]:
        """Rows for ``ticker`` and the id of the source that supplied them,
        refused unless their volume is as traded (``ingest/share_volume.py``).
        A soft-fail on the primary is retried once on the fallback; if both
        fail, one :class:`DataSourceError` carries both errors. A primary
        that stopped answering is left out (:class:`_MainSource`)."""
        primary_down = True
        primary_error = "not asked, it did not answer for the tickers before"
        if self._fallback is None or self._main.ask():
            try:
                rows = refuse_other_basis(fetch(self._source, ticker))
                self._main.answered()
                return rows, self._source.source_id
            except KeyRefusedError:
                raise  # the run ends on a refused key (REQ-DATA-SRC-13)
            except _SOFT_FAIL_EXCEPTIONS as exc:
                if self._fallback is None:
                    raise
                primary_error = format_exception(exc)
                primary_down = is_transient(exc)
                if primary_down:
                    self._main.silent()
                else:
                    self._main.answered()
        fallback_id = self._fallback.source_id
        self._log.warning(
            "ticker.fallback", ticker=ticker, fallback=fallback_id, error=primary_error
        )
        try:
            rows = (fallback_fetch or fetch)(self._fallback, ticker)
            return refuse_other_basis(rows), fallback_id
        except _SOFT_FAIL_EXCEPTIONS as exc:
            both_down = primary_down and is_transient(exc)
            raise (SourceUnavailableError if both_down else DataSourceError)(
                f"{self._source.source_id}: {primary_error}; "
                f"fallback {fallback_id}: {format_exception(exc)}"
            ) from exc

    def _validate(
        self,
        frame: pd.DataFrame,
        ticker: str,
        interval: Interval,
        as_of: date,
        run_id: int,
        supplier: str,
        quality: RunQuality,
    ) -> tuple[pd.DataFrame, int]:
        """Split ``frame`` into the rows to store and the number sent to
        quarantine. Daily frames carry ``date``; the checker and the
        quarantine table work on ``timestamp``."""
        if frame.empty:
            return frame, 0
        if not self._quality.config.enabled:
            quality.bars_checked += len(frame)
            # a row with a missing price never overwrites a stored bar,
            # even with the checker off (BE-37)
            missing = cast(pd.Series, frame[list(_PRICE_COLUMNS)].isna().any(axis=1))
            dropped = int(missing.sum())
            if dropped:
                self._log.warning("bars.missing_price_dropped", ticker=ticker, rows=dropped)
            return cast(pd.DataFrame, frame.loc[~missing]), 0
        if "timestamp" in frame.columns:
            timed = frame
        else:
            timed = frame.assign(timestamp=pd.to_datetime(frame["date"]))
        # a column reduces to a scalar (pandas also types min() as a Series),
        # and a non-empty batch has a first bar, never NaT
        earliest = pd.Timestamp(cast(datetime, timed["timestamp"].min()))
        first = cast(datetime, earliest.to_pydatetime())
        history = history_before(
            self._lake, ticker, interval, first, self._quality.config.history_bars
        )
        batch = self._quality.check(
            timed,
            interval=interval,
            history=history,
            splits=splits_frame(self._lake, [ticker]),
            as_of=as_of,
            asset_class=self._lake.get_asset_classes([ticker]).get(ticker),
        )
        quality.add(len(frame), batch)
        rejected = batch.rejected_mask.to_numpy(dtype=bool)
        if rejected.any():
            bad = timed[rejected].assign(reasons=batch.reasons[rejected])
            quarantine_bars(self._lake, bad, run_id=run_id, interval=interval, source=supplier)
        spiked = rejected & batch.reasons.str.contains("price_spike").to_numpy(dtype=bool)
        self._drop_stored_spikes(
            ticker,
            interval,
            history,
            [ts for t, ts in batch.stored_spikes if t == ticker],
            timed[spiked],
            run_id,
            supplier,
            quality,
        )
        return frame[~rejected], int(rejected.sum())

    def _drop_stored_spikes(
        self,
        ticker: str,
        interval: Interval,
        history: pd.DataFrame,
        stored: list[pd.Timestamp],
        batch_spikes: pd.DataFrame,
        run_id: int,
        supplier: str,
        quality: RunQuality,
    ) -> None:
        """Remove spikes that already sit in the bar store: stored bars the
        batch showed to be spikes (moved to quarantine here), and stored
        copies of batch rows rejected as spikes (already quarantined) when
        the stored close is the same bad value."""
        if stored and not history.empty:
            hist = history.assign(timestamp=pd.to_datetime(history["timestamp"]))
            rows = hist[hist["timestamp"].isin(stored)].assign(reasons="price_spike")
            if not rows.empty:
                quarantine_bars(self._lake, rows, run_id=run_id, interval=interval, source=supplier)
                self._lake.delete_bars(ticker, interval, list(rows["timestamp"]))
                quality.bars_quarantined += len(rows)
                quality.reasons.update(["price_spike"] * len(rows))
                self._log.warning(
                    "bars.stored_spike_removed",
                    ticker=ticker,
                    timestamps=[str(t) for t in rows["timestamp"]],
                )
        if batch_spikes.empty:
            return
        stamps = pd.to_datetime(batch_spikes["timestamp"])
        on_disk = self._lake.get_bars(
            ticker, interval, stamps.min().to_pydatetime(), stamps.max().to_pydatetime()
        )
        if on_disk.empty:
            return
        bad_close = dict(zip(stamps, batch_spikes["close"].astype(float), strict=True))
        on_disk = on_disk.assign(timestamp=pd.to_datetime(on_disk["timestamp"]))
        same = [
            ts
            for ts, close in zip(on_disk["timestamp"], on_disk["close"], strict=True)
            if ts in bad_close and abs(float(close) - bad_close[ts]) <= 1e-9 * abs(bad_close[ts])
        ]
        if same:
            self._lake.delete_bars(ticker, interval, same)

    def _tag(self, run_id: int, source: str) -> AbstractContextManager[None]:
        """Bars written inside name ``run_id`` and ``source``."""
        tag = getattr(self._lake, "revision_tag", None)
        return tag(run_id, source) if tag is not None else nullcontext()

    def _alert(self, result: IngestRunResult, summary: dict[str, Any], breaches: list[str]) -> None:
        if not breaches or self._notifier is None:
            return
        self._notifier.notify(
            Notification(
                level="warning",
                title=f"Data quality problem: {result.kind}",
                message="; ".join(breaches),
                fields={
                    "run_id": result.run_id,
                    "source": self._source.source_id,
                    "kind": result.kind,
                    "bars_checked": summary["bars_checked"],
                    "bars_quarantined": summary["bars_quarantined"],
                    "reasons": summary["reasons"],
                    "warnings": summary["warnings"],
                    "warned_tickers": summary["warned_tickers"],
                    "supplied_by": summary["supplied_by"],
                },
            )
        )

    def _run_units(
        self,
        *,
        kind: str,
        units: Iterable[tuple[dict[str, Any], Callable[[], dict[str, Any]]]],
        event: str = "ticker",
        on_open: Callable[[int], None] | None = None,
        quality: RunQuality | None = None,
        on_not_tried: Callable[[Sequence[str]], None] | None = None,
        warnings: Sequence[SeriesWarning] = (),
    ) -> IngestRunResult:
        """Run each ``(log_context, work)`` unit under one ``ingest_runs`` row.

        Outage: :data:`OUTAGE_AFTER` units in a row that the source did not
        answer (:func:`is_transient`) end the run ``error`` with the rest
        counted as failed, so a source that hangs never holds the lake for
        hours. The last of them is taken from the end of the list, so a
        stretch of bad tickers cannot stop the ones after it.
        ``on_not_tried`` gets the units never asked for when the run ends on
        an outage, a refused key or a cancel.

        ``work()`` fetches + upserts one unit and returns extra fields for
        the success log line. Soft-fail exceptions count the unit as failed
        and move on; anything else closes the row as ``error`` and re-raises.
        Error text is credential-scrubbed before it is logged or stored.

        Progress: one "Fetching" step counted in units (``event``), its
        detail the unit at work and how many failed so far.

        Cancel (REQ-DATA-ING-8): before each unit the ambient
        :func:`~stonks.core.cancel.checkpoint` runs, so a cancelled job
        stops once the unit in flight is stored; the row closes
        ``cancelled``. A unit whose vendor answer lost an expected field
        records a ``schema_drift`` warning on ``quality`` (REQ-DATA-SRC-12).
        Bar runs pass their own ``quality``; for other runs the warnings
        are stored and alerted here. ``warnings`` are known before it starts.
        """
        own_quality = quality is None
        run_quality_ = quality if quality is not None else RunQuality()
        run_quality_.warnings.extend(warnings)
        units = list(units)
        waiting = deque(units)
        silent = 0
        not_tried: list[str] = []
        self._close_orphans()
        run_id = self._lake.open_ingest_run(source=self._source.source_id, kind=kind)
        if on_open is not None:
            on_open(run_id)
        log = self._log.bind(run_id=run_id, kind=kind)

        ok = 0
        failed = 0
        failed_units: list[str] = []
        unexpected: list[tuple[str, str]] = []
        unexpected_detail: str | None = None
        last_error: str | None = None
        last_exc: BaseException | None = None
        refused = False
        outage = False
        beat = time.monotonic()
        left: list[str] = []
        try:
            unit = _UNIT_WORDS.get(event, event)
            with (
                self._tag(run_id, self._source.source_id),
                step("fetch", "Fetching", total=len(units), unit=unit) as fetching,
            ):
                while waiting:
                    if len(waiting) < len(units) and self._stop():
                        left = [_unit_name(c) for c, _ in waiting]
                        log.info("run.stopped_early", left=len(left))
                        break
                    checkpoint()  # a cancelled or overdue job stops between units
                    if time.monotonic() - beat >= HEARTBEAT_SECONDS:
                        self._lake.touch_ingest_run(run_id)
                        beat = time.monotonic()
                    # one unanswered unit short of an outage, ask the last
                    # unit: a bad stretch of the list ends here, an outage not
                    probe = silent == OUTAGE_AFTER - 1
                    context, work = waiting.pop() if probe else waiting.popleft()
                    fetching.detail(_unit_detail(context, failed))
                    try:
                        fields = work()
                    except KeyRefusedError as exc:
                        # REQ-DATA-SRC-13: every later request fails the same
                        # way, so the run stops here and ends ``error``.
                        # this unit and every one not tried yet failed
                        not_tried = [_unit_name(c) for c, _ in waiting]
                        failed += 1 + len(not_tried)
                        failed_units += [_unit_name(context), *not_tried]
                        last_error = format_exception(exc)
                        last_exc = exc
                        refused = True
                        record_refusal(exc.source_id, exc.key_fingerprint)
                        log.error(f"{event}.key_refused", **context, error=last_error)
                        fetching.advance(1 + len(not_tried))
                        break
                    except _SOFT_FAIL_EXCEPTIONS as exc:
                        failed += 1
                        name = _unit_name(context)
                        failed_units.append(name)
                        drifted = drift_fields(exc)
                        if drifted:
                            run_quality_.warnings.append(
                                SeriesWarning(
                                    name,
                                    "schema_drift",
                                    1,
                                    f"missing field{'s' if len(drifted) > 1 else ''}: "
                                    + ", ".join(drifted),
                                )
                            )
                        last_error = format_exception(exc)
                        last_exc = exc
                        log.warning(f"{event}.failed", **context, error=last_error)
                        fetching.advance()
                        silent = silent + 1 if is_transient(exc) else 0
                        if silent < OUTAGE_AFTER:
                            continue
                        outage = True
                        not_tried = [_unit_name(c) for c, _ in waiting]
                        failed += len(not_tried)
                        failed_units += not_tried
                        log.error("run.source_down", not_tried=len(not_tried), error=last_error)
                        fetching.advance(len(not_tried))
                        break
                    except Exception as exc:
                        if storage_failure(exc) is not None:
                            # a full disk or a lost lake fails every later
                            # unit the same way: end the run (REQ-OPS-XC-13)
                            raise
                        # REQ-DATA-ING-7 (Owner DATA8): an unexpected error
                        # fails only this unit; the run ends partial and the
                        # admins get an alert naming it, so a code bug never
                        # hides as quiet partial runs. Ctrl-C still aborts.
                        failed += 1
                        silent = 0
                        name = _unit_name(context)
                        failed_units.append(name)
                        last_error = format_exception(exc)
                        last_exc = exc
                        unexpected.append((name, last_error))
                        if unexpected_detail is None:
                            unexpected_detail = _traceback_text(exc)
                        log.error(f"{event}.unexpected_error", **context, error=last_error)
                        fetching.advance()
                        continue
                    ok += 1
                    silent = 0
                    log.info(f"{event}.ingested", **context, **fields)
                    fetching.advance()
                fetching.detail(_unit_detail({}, failed))
            status = "error" if refused or outage else _status(ok, failed)
        except BaseException as exc:
            # BaseException on purpose: SystemExit / KeyboardInterrupt must
            # also close the row to a terminal status before propagating.
            if isinstance(exc, Cancelled):
                # asked to stop: the units before it stay stored
                if on_not_tried is not None:
                    on_not_tried([_unit_name(c) for c, _ in waiting])
                self._lake.close_ingest_run(
                    run_id,
                    tickers_ok=ok,
                    tickers_failed=failed,
                    status="cancelled",
                    error="cancelled",
                )
                log.info("run.cancelled", tickers_ok=ok, tickers_failed=failed)
                if own_quality and run_quality_.warnings:
                    record_run_quality(self._lake, run_id, run_quality_)
                raise
            last_error = format_exception(exc)
            try:
                self._lake.close_ingest_run(
                    run_id,
                    tickers_ok=ok,
                    tickers_failed=failed,
                    status="error",
                    error=storage_failure(exc) or ABORTED_MESSAGE,
                    error_detail=_traceback_text(exc),
                )
            except Exception as close_exc:
                # the first error is the one to report; the next update or
                # health check closes the row (_close_orphans)
                log.error("run.close_failed", error=format_exception(close_exc))
            log.error("run.aborted", status="error", error=last_error)
            raise

        if not_tried and on_not_tried is not None:
            on_not_tried(not_tried)
        # REQ-DATA-ING-10: a plain sentence for everyone, the raw
        # (credential-scrubbed) error and any traceback for admins.
        failing = status in ("error", "partial") and last_exc is not None
        said: str | None = None
        if failing and last_exc is not None:
            if outage:
                said = outage_error(last_exc, not_tried=len(not_tried))
            else:
                said = plain_run_error(last_exc, failed=failed, total=len(units))
        self._lake.close_ingest_run(
            run_id,
            tickers_ok=ok,
            tickers_failed=failed,
            status=status,
            error=said,
            error_detail=(
                "\n\n".join(t for t in (last_error, unexpected_detail) if t) if failing else None
            ),
        )
        if ok and not refused:
            forget_refusal(self._source.source_id)
        # a list too short to reach the limit is an outage too when the
        # source answered for none of it
        outage = outage or (failed > 0 and silent == failed == len(units))
        log.info("run.finished", status=status, tickers_ok=ok, tickers_failed=failed)
        if unexpected:
            self._alert_unexpected(run_id, kind, unexpected)
        result = IngestRunResult(
            run_id=run_id,
            kind=kind,
            status=status,
            tickers_ok=ok,
            tickers_failed=failed,
            failed=tuple(failed_units),
            unexpected=tuple(name for name, _ in unexpected),
            unexpected_errors=dict(unexpected),
            left=tuple(left),
            outage=outage,
            not_tried=tuple(not_tried),
        )
        if own_quality and run_quality_.warnings:
            record_run_quality(self._lake, run_id, run_quality_)
            summary = run_quality_.to_dict()
            result = replace(result, quality=summary)
            self._alert(result, summary, run_quality_.breaches(self._quality.config))
        return result

    def _close_orphans(self) -> None:
        """Close rows an earlier update could not close itself (its disk was
        full, its process died), so none stays ``running`` (REQ-OPS-XC-13).
        Never stops the update about to start."""
        try:
            recover_interrupted_ingest_runs(self._lake)
        except Exception as exc:
            self._log.warning("run.orphans_not_closed", error=format_exception(exc))

    def _alert_unexpected(self, run_id: int, kind: str, errors: list[tuple[str, str]]) -> None:
        """Tell the admins an ingest run hit errors no vendor explains
        (REQ-DATA-ING-7). The alert names the first error and how many
        units it hit."""
        if self._notifier is None:
            return
        first_unit, first_error = errors[0]
        try:
            self._notifier.notify(
                Notification(
                    level="error",
                    title=f"Data update {kind}: unexpected error on {len(errors)} of its parts",
                    message=f"{first_unit}: {first_error}",
                    fields={
                        "run_id": run_id,
                        "source": self._source.source_id,
                        "kind": kind,
                        "units": [name for name, _ in errors][:20],
                    },
                )
            )
        except Exception as exc:  # an alert never breaks the run
            self._log.error("run.alert_failed", run_id=run_id, error_type=type(exc).__name__)


def drift_fields(exc: BaseException) -> tuple[str, ...]:
    """The expected fields a vendor answer lacked, when ``exc`` says so: a
    :class:`SchemaDriftError`, or a pydantic ``missing`` error (also when
    an adapter wrapped it). Empty for every other failure."""
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, SchemaDriftError) and current.fields:
            return tuple(current.fields)
        if isinstance(current, pydantic.ValidationError):
            missing = [
                ".".join(str(p) for p in err.get("loc", ()))
                for err in current.errors()
                if err.get("type") == "missing"
            ]
            if missing:
                return tuple(dict.fromkeys(missing))
        current = current.__cause__ or current.__context__
    return ()


def _traceback_text(exc: BaseException) -> str:
    """The full traceback of an aborted run, credential-scrubbed, for
    ``ingest_runs.error_detail`` (admins only)."""
    text = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    return redact_secrets(text)


#: Progress unit names for ``_run_units`` events that are not plain nouns.
_UNIT_WORDS = {"macro": "indicator"}


def _unit_name(context: dict[str, Any]) -> str:
    """A unit's ticker. One without a ticker is named by what it is: a chain,
    a currency pair, a macro series as ``USA:gdp_growth_annual``."""
    ticker = context.get("ticker")
    return str(ticker) if ticker is not None else ":".join(str(v) for v in context.values())


def _unit_detail(context: dict[str, Any], failed: int) -> str | None:
    """The progress detail for one unit: what it is, and the soft fails
    so far ("AAPL.US, 3 failed so far")."""
    name = ", ".join(str(v) for v in context.values() if v is not None)
    note = f"{failed} failed so far" if failed else ""
    return ", ".join(p for p in (name, note) if p) or None


def _ranged(
    fetch: Callable[[DataSource, str, date | None, date | None], Iterable[Any]],
    ranges: Mapping[str, Sequence[tuple[date, date | None]]] | None,
    since: date | None,
    until: date | None,
) -> Callable[[DataSource, str], Iterable[Any]]:
    """A per-ticker fetch over that ticker's own ``ranges`` (the whole
    ``[since, until]`` when it has none)."""

    def run(src: DataSource, ticker: str) -> list[Any]:
        spans = (ranges or {}).get(ticker) or [(since, until)]
        return [row for s, u in spans for row in fetch(src, ticker, s, u)]

    return run


def _status(ok: int, failed: int) -> str:
    if failed == 0:
        return "ok"
    if ok == 0:
        return "error"
    return "partial"


def _ratios(days: pd.Series, frame: pd.DataFrame) -> dict[date, float]:
    """``day -> adj_close / close`` of the rows where both are valid."""
    out: dict[date, float] = {}
    for day, close, adj in zip(days, frame["close"], frame["adj_close"], strict=True):
        ratio = adj_ratio(close, adj)
        if ratio is not None:
            out[cast(date, pd.Timestamp(day).date())] = ratio
    return out


def _scale_at(
    days: pd.Series | pd.DatetimeIndex, common: Sequence[date], factors: np.ndarray
) -> np.ndarray:
    """The factor of each of ``days``: the one of the last ``common`` day at
    or before it, and the first one for the days before them all."""
    nearest = np.searchsorted(
        pd.DatetimeIndex(common).to_numpy(), pd.to_datetime(days).to_numpy(), side="right"
    )
    return factors[np.maximum(nearest - 1, 0)]


def _prices_to_df(rows: Iterable[RawPriceBar]) -> pd.DataFrame:
    cols = ("ticker", "date", "open", "high", "low", "close", "adj_close", "volume")
    data = [tuple(getattr(r, c) for c in cols) for r in rows]
    return pd.DataFrame(data, columns=list(cols))


def _intraday_to_df(rows: Iterable[IntradayBar]) -> pd.DataFrame:
    cols = ("ticker", "timestamp", "open", "high", "low", "close", "adj_close", "volume")
    data = [tuple(getattr(r, c) for c in cols) for r in rows]
    frame = pd.DataFrame(data, columns=list(cols))
    # naive UTC, like the stored bars the quality checks compare against
    # (a vendor's aware stamps would not compare with them)
    frame["timestamp"] = pd.to_datetime(frame["timestamp"], utc=True).dt.tz_localize(None)
    return frame


def _macro_to_df(rows: Iterable[MacroIndicatorRow]) -> pd.DataFrame:
    cols = ("country_iso", "indicator", "observation_date", "period", "country_name", "value")
    data = [tuple(getattr(r, c) for c in cols) for r in rows]
    return pd.DataFrame(data, columns=list(cols))


def _defi_tvl_to_df(rows: Iterable[DefiTvlRow]) -> pd.DataFrame:
    cols = ("chain", "observation_date", "tvl_usd", "source")
    data = [tuple(getattr(r, c) for c in cols) for r in rows]
    return pd.DataFrame(data, columns=list(cols))


def _rows_to_df(rows: Iterable) -> pd.DataFrame:
    """Pydantic-row → DataFrame via ``model_dump``. Empty iterable → empty df."""
    data = [r.model_dump() for r in rows]
    if not data:
        return pd.DataFrame()
    return pd.DataFrame(data)


def _refuse_missing(ticker: str, bundle: MetadataBundle, *only: CompanyPart) -> None:
    """Raise when the source could not read a part of ``bundle`` (one of
    ``only`` when given), so a gap never reads as "there are none"."""
    missing = [p for p in bundle.failed_parts if not only or p in only]
    if missing:
        raise DataSourceError(f"{ticker}: no answer for {' or '.join(missing)}")


def _non_empty_parts(bundle: MetadataBundle) -> list[str]:
    out: list[str] = []
    if bundle.profile is not None:
        out.append("profile")
    if bundle.ticker_snapshot is not None:
        out.append("ticker_snapshot")
    if bundle.esg_snapshot is not None:
        out.append("esg_snapshot")
    for name in (
        "dividends",
        "splits",
        "insider_transactions",
        "news",
        "news_sentiment",
        "earnings_announcements",
        "analyst_forecasts",
        "analyst_ratings",
        "institutional_holders",
        "esg_activities",
        "cross_listings",
        "officers",
        "shares_outstanding",
        "employee_count",
        "segmentation",
        "market_cap_history",
    ):
        if getattr(bundle, name):
            out.append(name)
    return out
