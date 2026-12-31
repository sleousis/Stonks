"""On-demand data: make sure the lake holds bars for some tickers over a
window, fetching only what is missing.

:class:`DataEnsurer` works in three steps.

1. **Plan.** For each ticker it takes the window, clips it to today and to
   the source's known history limit (EODHD's free tier keeps one year),
   and subtracts what the lake already covers (first to last bar in the
   window) and the ranges the source was already asked for
   (``bar_fetch_ranges``, so a dead name with no data is not fetched on
   every run). Gaps that hold no closed session are dropped: weekends,
   holidays and today before the close, from the market calendar
   (:mod:`stonks.ingest.sessions`).
2. **Fetch.** Gaps are fetched concurrently on a bounded thread pool, each
   request waiting on a per-source :class:`RateLimiter`. When the plan
   allows bulk calls, an exchange whose tickers all miss the same few
   days is refreshed with one ``fetch_bulk_eod`` call a day, with a
   per-ticker fallback when the bulk call fails. Daily bars whose
   session has not closed yet are dropped, so they are asked for again
   after the close.
3. **Write.** The fetched rows go through
   :class:`~stonks.ingest.pipeline.IngestPipeline` on the calling thread,
   so there is one DuckDB writer, one ``ingest_runs`` row, the usual bar
   quality checks and per-ticker soft failure. A ticker whose fetch fails
   is retried on the pipeline's fallback source for its own gaps only.
   The ranges asked for are then recorded in ``bar_fetch_ranges``.

Adjustment drift. Vendors send ``adj_close`` adjusted as of the day of
the fetch, so bars fetched on different days can sit on different
bases. To keep one basis per ticker, a daily fetch starts
``overlap_bars`` stored bars before the trailing gap (in bulk mode: the
last stored day). When the vendor's ``adj_close / close`` on an
overlapping bar differs from the stored one by more than
``adjustment_tolerance``, a split or dividend happened since the last
fetch: the ticker's whole stored history is fetched again in the same
run. Bars older than the vendor's history limit cannot be fetched again,
so their ``adj_close`` is multiplied by the observed factor instead. The
overlap also overwrites a last bar that was stored before its session
closed.

Memory. A long intraday window is millions of bars, so a ticker's rows
are let go once they are stored: only the number of bars per day is kept
for the fetch log (:data:`DayCounts`), and no more than ``prefetch_bars``
bars are fetched ahead of the writer.

Holes. The leading and trailing gaps of each ticker are found from its
first and last bar. Of the holes between them only the intraday ones of
more than :data:`HOLE_DAYS` days are: an update that failed part way can
leave one before newer bars. All of them are asked for as one range, once
(:meth:`DataEnsurer._hole`). An intraday gap longer than the source's
window (:meth:`DataSource.intraday_span_days`, 120 days of 1m bars at
EODHD) is fetched one window per request.
"""

from __future__ import annotations

import threading
import time
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from datetime import time as dtime
from typing import Any, cast

import pandas as pd
from pydantic import BaseModel, Field

from stonks.core.interval import Interval
from stonks.core.progress import step
from stonks.ingest.adjustment import adj_ratio, adjustment_drift
from stonks.ingest.ensure_settings import EnsureSettings
from stonks.ingest.pipeline import _SOFT_FAIL_EXCEPTIONS, IngestPipeline
from stonks.ingest.quality import previous_closes, stale_bulk_day
from stonks.ingest.quality_config import AnswerGuardConfig, DataQualityConfig
from stonks.ingest.redact import format_exception
from stonks.ingest.schemas import FinancialStatementsBundle, RawPriceBar
from stonks.ingest.sessions import (
    SessionCloses,
    closed_sessions,
    default_sessions,
    is_final,
    open_sessions,
    session_close,
)
from stonks.ingest.sources.base import DataSource, DataSourceError
from stonks.ingest.spans import DateRange, intraday_ranges
from stonks.ingest.vendor_budget import VendorBudget, estimate_calls
from stonks.logging import get_logger
from stonks.store.bars import canonical_tickers, read_without_damaged
from stonks.store.lake import DuckDBLake

_log = get_logger("stonks.ingest.ensure")

PipelineFactory = Callable[[DataSource, DuckDBLake], IngestPipeline]

#: What the fetch log needs of a ticker's rows: how many fell on each day.
DayCounts = Mapping[date, int]

#: Days without any intraday bar between two stored ones that make a hole.
#: A long weekend is shorter. A longer market holiday is asked for once.
HOLE_DAYS = 7


# ---- settings and vendor limits ------------------------------------------------------


@dataclass(frozen=True)
class VendorLimits:
    #: Oldest bar the plan serves, in days before today (``None``: no limit).
    max_history_days: int | None = None
    #: Whether the plan serves bulk (whole exchange) daily bars.
    bulk: bool = True
    #: Whether the plan serves intraday bars.
    intraday: bool = True
    #: Whether the plan serves fundamentals (statements, insiders, macro).
    fundamentals: bool = True


#: Known plan limits by (source id, plan). EODHD's free tier serves daily
#: prices for the last year only (CLAUDE.md, known external limits). The
#: shipped default stays ``free``; a paid install sets ``[ensure.plans]`` in
#: its own config or ``STONKS_EODHD_PLAN``.
_KNOWN_LIMITS: dict[tuple[str, str], VendorLimits] = {
    ("eodhd", "free"): VendorLimits(
        max_history_days=365, bulk=False, intraday=False, fundamentals=False
    ),
    # All-in-one: full daily history, bulk and intraday (docs/backfill.md).
    ("eodhd", "all_in_one"): VendorLimits(max_history_days=None, bulk=True, intraday=True),
}


def vendor_limits(
    source_id: str,
    plan: str | None,
    history_days: Mapping[str, Mapping[str, int]] | None = None,
) -> VendorLimits:
    """The plan's limits. ``history_days`` (``[ensure] history_days``) sets
    the history window per source and plan, ``0`` for no limit."""
    limits = _KNOWN_LIMITS.get((source_id, plan or ""), VendorLimits())
    days = (history_days or {}).get(source_id, {}).get(plan or "")
    if days is None:
        return limits
    return replace(limits, max_history_days=days or None)


# ---- rate limiting -----------------------------------------------------------------------


class RateLimiter:
    """Thread-safe spacing of requests at ``rate`` per second (a burst of
    one). Shared by every thread fetching from one source."""

    def __init__(
        self,
        rate: float,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if rate <= 0:
            raise ValueError(f"rate must be > 0, got {rate}")
        self._interval = 1.0 / rate
        self._clock = clock
        self._sleep = sleep
        self._next = 0.0
        self._lock = threading.Lock()

    def acquire(self) -> None:
        with self._lock:
            now = self._clock()
            start = max(now, self._next)
            self._next = start + self._interval
        wait = start - now
        if wait > 0:
            self._sleep(wait)


_LIMITERS: dict[tuple[str, float], RateLimiter] = {}
_LIMITERS_LOCK = threading.Lock()


def rate_limiter(source_id: str, rate: float) -> RateLimiter:
    """The process-wide limiter of ``source_id``, so concurrent ensures
    share one budget."""
    with _LIMITERS_LOCK:
        key = (source_id, rate)
        if key not in _LIMITERS:
            _LIMITERS[key] = RateLimiter(rate)
        return _LIMITERS[key]


# ---- gap arithmetic -------------------------------------------------------------------------


def missing_ranges(want: DateRange, have: Iterable[DateRange]) -> list[DateRange]:
    """Parts of the inclusive range ``want`` not covered by ``have``."""
    lo, hi = want
    out: list[DateRange] = []
    cursor = lo
    for s, e in sorted(have):
        if e < cursor or s > hi:
            continue
        if s > cursor:
            out.append((cursor, min(hi, s - timedelta(days=1))))
        cursor = max(cursor, e + timedelta(days=1))
        if cursor > hi:
            break
    if cursor <= hi:
        out.append((cursor, hi))
    return out


def _business_days(r: DateRange) -> list[date]:
    return [d.date() for d in pd.bdate_range(r[0], r[1])]


# ---- report ---------------------------------------------------------------------------------


class EnsureReport(BaseModel):
    """What an ensure did. ``run_id`` is the ``ingest_runs`` row (``None``
    when nothing was missing)."""

    run_id: int | None = None
    status: str = "ok"
    interval: str
    start: date
    end: date
    source: str
    tickers_requested: int = 0
    tickers_up_to_date: int = 0
    tickers_fetched: int = 0
    tickers_failed: int = 0
    gaps: int = 0
    #: Vendor units the missing ranges cost, named before fetching
    #: (REQ-DATA-ENS-9; an upper bound when bulk days answer some).
    estimated_calls: int = 0
    bulk_days: int = 0
    #: The window start after the vendor's history limit, when it moved.
    clipped_start: date | None = None
    failed: list[str] = Field(default_factory=list)
    #: Tickers whose whole history was fetched again because the vendor's
    #: adjustment changed since the last fetch.
    readjusted: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)

    @property
    def all_failed(self) -> bool:
        """Every ticker asked for failed: none was fetched or up to date."""
        return bool(self.tickers_failed) and not (self.tickers_fetched or self.tickers_up_to_date)

    def plus(self, rest: EnsureReport) -> EnsureReport:
        """This report with the part a restart put off (``rest``) added:
        the tickers asked for and the gaps are the first part's."""
        ok = self.tickers_fetched + rest.tickers_fetched
        failed = self.tickers_failed + rest.tickers_failed
        return self.model_copy(
            update={
                "run_id": rest.run_id if rest.run_id is not None else self.run_id,
                "status": "ok" if not failed else ("partial" if ok else "error"),
                "tickers_up_to_date": self.tickers_up_to_date + rest.tickers_up_to_date,
                "tickers_fetched": ok,
                "tickers_failed": failed,
                "bulk_days": self.bulk_days + rest.bulk_days,
                "failed": [*self.failed, *rest.failed],
                "readjusted": sorted({*self.readjusted, *rest.readjusted}),
                "warnings": list(dict.fromkeys([*self.warnings, *rest.warnings])),
            }
        )


def ensure_sentence(report: EnsureReport) -> str:
    """The report in plain words for the trader, shown before the lab run
    uses the data (REQ-DATA-ENS-8): fetched, skipped as up to date, failed,
    and the start the data plan clipped."""

    def n(count: int, word: str) -> str:
        return f"{count} {word}{'' if count == 1 else 's'}"

    asked = report.tickers_requested
    if report.tickers_fetched == 0 and report.tickers_failed == 0 and asked:
        parts = [f"All {n(asked, 'ticker')} {'was' if asked == 1 else 'were'} already up to date."]
    else:
        parts = [f"Fetched {report.tickers_fetched} of {n(asked, 'ticker')}."]
        if report.tickers_up_to_date:
            up = report.tickers_up_to_date
            parts.append(f"{up} {'was' if up == 1 else 'were'} already up to date.")
    if report.tickers_failed:
        parts.append(f"{report.tickers_failed} failed.")
    if report.clipped_start is not None:
        parts.append(
            f"The data plan starts history on {report.clipped_start.isoformat()}, "
            "so earlier dates were left out."
        )
    return " ".join(parts)


@dataclass
class _Plan:
    gaps: dict[str, list[DateRange]] = field(default_factory=dict)
    up_to_date: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    clipped_start: date | None = None
    start: date | None = None
    end: date | None = None
    #: Oldest date the vendor serves (``None``: no limit).
    oldest: date | None = None
    asset_classes: dict[str, str] = field(default_factory=dict)
    #: Stored ``adj_close / close`` of the last daily bars before each
    #: ticker's trailing gap, by date (the overlap re-fetched for drift).
    tails: dict[str, dict[date, float]] = field(default_factory=dict)
    #: First stored daily bar of each ticker with a tail.
    first_bar: dict[str, date] = field(default_factory=dict)
    #: Adjustment factor already seen (in the bulk overlap day) per ticker.
    drift: dict[str, float] = field(default_factory=dict)


# ---- the ensurer ----------------------------------------------------------------------------


class DataEnsurer:
    """See the module doc. ``pipeline_factory`` builds the write pipeline
    for a source and the lake; entrypoints pass
    :func:`stonks.ingest.wiring.build_ingest_pipeline` so quality checks,
    the fallback source and the notifier come from settings (default: a
    plain :class:`IngestPipeline`). ``today`` pins the date for tests
    (the clock then reads the end of that day), ``clock`` pins the instant
    (a timezone-aware UTC ``datetime``), and ``sessions`` gives the
    session closes (default: the market calendars)."""

    def __init__(
        self,
        lake: DuckDBLake,
        source: DataSource,
        settings: EnsureSettings | None = None,
        *,
        pipeline_factory: PipelineFactory | None = None,
        today: date | None = None,
        clock: Callable[[], datetime] | None = None,
        sessions: SessionCloses | None = None,
        budget: VendorBudget | None = None,
        quality: DataQualityConfig | None = None,
    ) -> None:
        self._lake = lake
        #: ``[ingest.quality]``: the stale bulk day rule (REQ-DATA-QUAL-14).
        self._quality = quality or DataQualityConfig()
        #: The global vendor budget on-demand fetches draw from (``None``:
        #: not checked, e.g. the scheduler's own jobs).
        self._budget = budget
        self._source = source
        self._settings = settings or EnsureSettings()
        self._pipeline_factory = pipeline_factory or (
            lambda src, lk: IngestPipeline(
                src, lk, adjustment_tolerance=self._settings.adjustment_tolerance
            )
        )
        self._today = today
        self._clock = clock
        self._sessions = sessions if sessions is not None else default_sessions()
        sid = source.source_id
        self._limits = vendor_limits(
            sid, self._settings.plans.get(sid), self._settings.history_days
        )
        rate = self._settings.requests_per_second.get(
            sid, self._settings.default_requests_per_second
        )
        self._limiter = rate_limiter(sid, rate)
        #: The tickers the last :meth:`ensure` did not reach because its
        #: pipeline was asked to stop (a restart): ask for them again later.
        self.left: tuple[str, ...] = ()
        #: Every ticker the last :meth:`ensure` was asked for, by its
        #: stored key.
        self.asked: tuple[str, ...] = ()

    @property
    def today(self) -> date:
        return self._today or self.now().date()

    def now(self) -> datetime:
        if self._clock is not None:
            return self._clock()
        if self._today is not None:
            return datetime.combine(self._today + timedelta(days=1), dtime(), UTC)
        return datetime.now(UTC)

    # ---- public ---------------------------------------------------------------

    def plan(
        self, tickers: Sequence[str], start: date, end: date, interval: Interval = Interval.DAY_1
    ) -> _Plan:
        """What :meth:`ensure` would fetch, each ticker under its stored key."""
        return self._plan(self.stored_keys(tickers, interval), start, end, interval)

    def _plan(self, tickers: list[str], start: date, end: date, interval: Interval) -> _Plan:
        """:meth:`plan` for tickers already spelled as stored."""
        plan = _Plan()
        if not interval.is_intraday and interval != Interval.DAY_1:
            # sources serve daily and native intraday bars; coarser ones are
            # aggregated from them (``stonks ingest aggregate``)
            plan.warnings.append(
                f"{interval.code} bars are not fetched: ensure 1d bars and aggregate them"
            )
            return plan
        if interval.is_intraday and not self._limits.intraday:
            plan.warnings.append(
                f"the {self._source.source_id} plan serves no intraday bars: nothing fetched"
            )
            return plan
        end = min(end, self.today)
        if self._limits.max_history_days is not None:
            oldest = self.today - timedelta(days=self._limits.max_history_days)
            plan.oldest = oldest
            if start < oldest:
                plan.warnings.append(
                    f"the {self._source.source_id} plan keeps {self._limits.max_history_days} "
                    f"days of history: the window starts on {oldest} instead of {start}"
                )
                start = oldest
                plan.clipped_start = oldest
        plan.start, plan.end = start, end
        if start > end or not tickers:
            plan.up_to_date = tickers
            return plan
        covered, damaged = read_without_damaged(
            self._lake,
            tickers,
            interval,
            lambda names: self._covered(names, start, end, interval),
        )
        plan.asset_classes = self._lake.get_asset_classes(tickers)
        now = self.now()
        for t in tickers:
            if t in damaged:
                # only its whole years put a damaged file back, and the range
                # of all its bars keeps one adjustment basis
                gaps = [(self._damaged_since(t, interval, start, plan.oldest), self.today)]
            else:
                gaps = missing_ranges((start, end), covered.get(t, []))
            if not interval.is_intraday:
                cls = plan.asset_classes.get(t)
                gaps = [g for g in gaps if closed_sessions(self._sessions, t, *g, now, cls)]
            else:
                # one request per vendor window, so none is refused or cut
                # short and each window is recorded only once answered
                gaps = intraday_ranges(self._source, interval, gaps)
            if gaps:
                plan.gaps[t] = gaps
            else:
                plan.up_to_date.append(t)
        if interval == Interval.DAY_1 and self._settings.overlap_bars and plan.gaps:
            self._load_tails(plan, [t for t in plan.gaps if t not in damaged])
        return plan

    def _damaged_since(
        self, ticker: str, interval: Interval, start: date, oldest: date | None
    ) -> date:
        """From which day to fetch a series with a damaged bar file again: its
        first bar on record, no earlier than the plan serves."""
        if self._lake.bar_series_ready():
            span = self._lake.bar_spans([ticker], interval).get(ticker)
            if span is not None:
                start = min(start, span[0].date())
        return start if oldest is None else max(start, oldest)

    def ensure(
        self,
        tickers: Sequence[str],
        start: date,
        end: date,
        interval: Interval = Interval.DAY_1,
    ) -> EnsureReport:
        """Fetch the missing ranges of ``tickers`` over ``[start, end]``.
        Each ticker is read and written under its stored key
        (:meth:`stored_keys`).

        Progress: "Checking coverage" (tickers), then the write pipeline's
        "Fetching" (one ticker at a time, see ``IngestPipeline``)."""
        self.left = ()
        tickers = self.stored_keys(tickers, interval)
        self.asked = tuple(tickers)
        with step(
            "coverage", "Checking coverage", total=len(tickers), unit="ticker", weight=1
        ) as coverage:
            plan = self._plan(tickers, start, end, interval)
            coverage.update(done=len(tickers), detail=f"{len(plan.gaps)} with gaps")
        report = EnsureReport(
            interval=str(interval),
            start=plan.start or start,
            end=plan.end or end,
            source=self._source.source_id,
            tickers_requested=len(tickers),
            tickers_up_to_date=len(plan.up_to_date),
            gaps=sum(len(g) for g in plan.gaps.values()),
            estimated_calls=estimate_calls(plan.gaps, interval),
            clipped_start=plan.clipped_start,
            warnings=list(plan.warnings),
        )
        for warning in plan.warnings:
            _log.warning("ensure.limit", source=self._source.source_id, warning=warning)
        if not plan.gaps:
            return report
        if self._budget is not None:
            self._budget.check(report.estimated_calls)
        prefetched: dict[str, list[Any]] = {}
        if interval == Interval.DAY_1 and self._settings.bulk and self._limits.bulk:
            with step("bulk", "Fetching whole market days", weight=2):
                prefetched, report.bulk_days = self._bulk(plan)
        todo = [t for t in plan.gaps if t not in prefetched]
        return self._write(plan, prefetched, todo, interval, report)

    def stored_keys(self, tickers: Sequence[str], interval: Interval) -> list[str]:
        """``tickers`` (deduplicated, in order) each under the key the lake
        stores its series as. A vendor that changes only the case of a key
        (EODHD index histories upper-case delisted names, ``CSRA_OLD.US``
        for the stored ``CSRA_old.US``) then fetches and writes the stored
        series, so the Parquet store's case guard never trips."""
        wanted = list(dict.fromkeys(tickers))
        keys = canonical_tickers(self._lake, wanted, interval)
        out: list[str] = []
        for ticker in wanted:
            key = keys.get(ticker, ticker)
            if key != ticker:
                _log.info("ensure.ticker.stored_key", ticker=ticker, stored=key)
            out.append(key)
        return list(dict.fromkeys(out))

    # ---- internals -----------------------------------------------------------

    def _covered(
        self, tickers: list[str], start: date, end: date, interval: Interval
    ) -> dict[str, list[DateRange]]:
        out: dict[str, list[DateRange]] = {}
        for t, s, e in self._lake.con.execute(
            """
            SELECT ticker, range_start, range_end FROM bar_fetch_ranges
             WHERE ticker = ANY(?) AND interval = ? AND range_end >= ? AND range_start <= ?
            """,
            [tickers, str(interval), start, end],
        ).fetchall():
            out.setdefault(t, []).append((pd.Timestamp(s).date(), pd.Timestamp(e).date()))
        cov = self._lake.bar_coverage(tickers, interval, start, end)
        classes: dict[str, str] = {}
        holes: dict[str, list[DateRange]] = {}
        if interval.is_intraday:
            classes = self._lake.get_asset_classes(tickers)
            holes = self._lake.bar_holes(tickers, interval, start, end, HOLE_DAYS)
        for r in cov.to_dict("records"):
            if int(r["n_window"]) > 0:
                first = _day_of(r["first_bar"])
                last = _day_of(r["last_bar"])
                if interval.is_intraday:
                    last = self._last_full_day(r["ticker"], r["last_bar"], interval, classes)
                if last >= first:
                    asked = out.setdefault(r["ticker"], [])
                    hole = self._hole(holes.get(r["ticker"], []), asked)
                    asked += missing_ranges((first, last), [hole] if hole else [])
        return out

    @staticmethod
    def _hole(holes: list[DateRange], asked: list[DateRange]) -> DateRange | None:
        """One range over every hole of a series that was never asked for
        in full. A thinly traded name can have hundreds, and one range costs
        a few long requests where they would cost hundreds."""
        new = [h for h in holes if missing_ranges(h, asked)]
        return (new[0][0], new[-1][1]) if new else None

    def _last_full_day(
        self, ticker: str, last_bar: Any, interval: Interval, classes: dict[str, str]
    ) -> date:
        """The last day an intraday series holds in full: the last stored
        bar's day when that bar reaches its session's close, else the day
        before (a mid-session fetch stored only part of it, BE-23)."""
        stamp = _utc(last_bar)
        day = stamp.date()
        close = session_close(self._sessions, ticker, day, classes.get(ticker))
        if stamp + interval.to_timedelta() >= close:
            return day
        return day - timedelta(days=1)

    def _load_tails(self, plan: _Plan, names: list[str]) -> None:
        """Read the stored ``adj_close / close`` of the last
        ``overlap_bars`` daily bars before each ticker's trailing gap, and
        each such ticker's first stored daily bar, for ``names``."""
        befores = [datetime.combine(plan.gaps[t][-1][0], dtime()) for t in names]
        rows = self._lake.con.execute(
            f"""
            WITH want AS (SELECT unnest(?) AS ticker, unnest(?) AS before)
            SELECT ticker, ts, close, adj_close FROM (
                SELECT b.ticker, b.timestamp AS ts, b.close, b.adj_close,
                       row_number() OVER (PARTITION BY b.ticker ORDER BY b.timestamp DESC) AS rn
                  FROM {self._lake.bars_for(names, Interval.DAY_1)} b
                  JOIN want w ON b.ticker = w.ticker
                 WHERE b.interval = '1d' AND b.timestamp < w.before
            ) WHERE rn <= ?
            """,
            [names, befores, self._settings.overlap_bars],
        ).fetchall()
        for ticker, ts, close, adj in rows:
            ratio = adj_ratio(close, adj)
            if ratio is not None:
                plan.tails.setdefault(ticker, {})[pd.Timestamp(ts).date()] = ratio
        if not plan.tails:
            return
        tailed = list(plan.tails)
        firsts = self._lake.con.execute(
            f"SELECT ticker, MIN(timestamp) FROM {self._lake.bars_for(tailed, Interval.DAY_1)} "
            "WHERE ticker = ANY(?) AND interval = '1d' GROUP BY ticker",
            [tailed],
        ).fetchall()
        plan.first_bar = {t: pd.Timestamp(ts).date() for t, ts in firsts}

    def _drift(self, tail: dict[date, float], rows: Iterable[Any]) -> float | None:
        """The factor by which the vendor's ``adj_close / close`` moved on
        the oldest overlapping bar that moved, or ``None`` when none did."""
        fresh: dict[date, float] = {}
        for r in rows:
            ratio = adj_ratio(getattr(r, "close", None), getattr(r, "adj_close", None))
            if ratio is not None:
                fresh.setdefault(_row_day(r), ratio)
        return adjustment_drift(tail, fresh, self._settings.adjustment_tolerance)

    def _bulk(self, plan: _Plan) -> tuple[dict[str, list[Any]], int]:
        """Prefetched rows for tickers whose gaps a few bulk days cover.
        The last stored day is fetched too, so a changed adjustment shows;
        a ticker whose adjustment moved is left to the per-ticker path,
        which fetches its whole history."""
        gaps = plan.gaps
        by_exchange: dict[str, list[str]] = {}
        for t in gaps:
            if "." in t:
                by_exchange.setdefault(t.rsplit(".", 1)[1], []).append(t)
        out: dict[str, list[Any]] = {}
        calls = 0
        limit = self._settings.bulk_max_days
        for exchange, listed in by_exchange.items():
            # a name missing more days than a bulk run covers (a dead name
            # in a point-in-time universe) goes per ticker, so it never
            # turns bulk off for the rest of its exchange (BE-61)
            own = {t: {d for g in gaps[t] for d in _business_days(g)} for t in listed}
            names = [t for t in listed if len(own[t]) <= limit]
            if len(names) < self._settings.bulk_min_tickers:
                continue
            days = sorted(set().union(*(own[t] for t in names)))
            if not days or len(days) > limit:
                continue
            tails = [max(plan.tails[t]) for t in names if plan.tails.get(t)]
            overlap = max(tails) if tails else None
            if overlap is not None and overlap not in days:
                days = sorted([*days, overlap])
            fetched = self._bulk_days(exchange, days, names)
            if fetched is None:
                continue
            calls += len(days)
            for t in names:
                rows = fetched.get(t, [])
                factor = self._drift(plan.tails.get(t, {}), rows)
                if factor is not None:
                    plan.drift[t] = factor
                    continue
                out[t] = rows
        return out, calls

    def _bulk_days(
        self, exchange: str, days: list[date], names: Sequence[str]
    ) -> dict[str, list[Any]] | None:
        """Rows by ticker of the bulk ``days``, or ``None`` when a bulk call
        failed or a day repeats the day before's closes (a stale vendor
        file, REQ-DATA-QUAL-14): the tickers then go per ticker."""

        def one(day: date) -> list[RawPriceBar]:
            self._limiter.acquire()
            return self._source.fetch_bulk_eod(exchange, day)

        by_day: dict[date, list[RawPriceBar]] = {}
        with ThreadPoolExecutor(
            max_workers=min(self._settings.max_workers, len(days)),
            thread_name_prefix="stonks-ensure-bulk",
        ) as pool:
            futures = {d: pool.submit(one, d) for d in days}
            try:
                for d, f in futures.items():
                    by_day[d] = list(f.result())
            except _SOFT_FAIL_EXCEPTIONS as exc:
                _log.warning(
                    "ensure.bulk_failed",
                    exchange=exchange,
                    error=format_exception(exc),
                    fallback="per ticker",
                )
                return None
        if self._stale_day(exchange, by_day, names) is not None:
            return None
        rows: dict[str, list[Any]] = {}
        for d in days:
            for bar in by_day[d]:
                rows.setdefault(bar.ticker, []).append(bar)
        return rows

    def _stale_day(
        self, exchange: str, by_day: dict[date, list[RawPriceBar]], names: Sequence[str]
    ) -> date | None:
        """The first bulk day on which the wanted ``names`` mostly repeat
        their previous close, judged against the lake and then each
        earlier fetched day."""
        wanted = set(names)
        ordered = sorted(by_day)
        if not ordered or self._quality.stale_bulk_share is None:
            return None
        previous = previous_closes(self._lake, sorted(wanted), ordered[0])
        for d in ordered:
            same_day = [b for b in by_day[d] if b.ticker in wanted and b.date == d]
            frame = pd.DataFrame(
                {"ticker": [b.ticker for b in same_day], "close": [b.close for b in same_day]}
            )
            flag = stale_bulk_day(exchange, d, frame, previous, self._quality)
            if flag is not None:
                _log.warning(
                    "ensure.stale_bulk_day",
                    exchange=exchange,
                    day=d.isoformat(),
                    detail=flag.detail,
                    fallback="per ticker",
                )
                return d
            previous.update({b.ticker: float(b.close) for b in same_day if b.close is not None})
        return None

    def _fetch_ticker(
        self,
        ticker: str,
        plan: _Plan,
        interval: Interval,
        readjusted: dict[str, tuple[date, float]],
    ) -> list[Any]:
        """Fetch one ticker's gaps (plus the overlap for daily bars), or
        its whole history when its adjustment moved; drop daily bars whose
        session is still open."""
        gaps = plan.gaps[ticker]
        tail = plan.tails.get(ticker) if interval == Interval.DAY_1 else None
        factor = plan.drift.get(ticker)
        if factor is None:
            rows = self._fetch_ranges(ticker, _with_overlap(gaps, tail), interval)
            factor = self._drift(tail, rows) if tail else None
            if factor is None:
                return self._final(ticker, rows, interval, plan)
        start = plan.first_bar.get(ticker, gaps[0][0])
        if plan.oldest is not None:
            start = max(start, plan.oldest)
        start = min(start, gaps[0][0])
        rows = self._fetch_ranges(ticker, [(start, gaps[-1][1])], interval)
        readjusted[ticker] = (start, factor)
        _log.info("ensure.readjusted", ticker=ticker, since=str(start), factor=factor)
        return self._final(ticker, rows, interval, plan)

    def _final(self, ticker: str, rows: list[Any], interval: Interval, plan: _Plan) -> list[Any]:
        """``rows`` without the daily bars whose session has not closed, or
        the intraday bars that are not complete yet (BE-23)."""
        if not rows:
            return rows
        if interval.is_intraday:
            # compared as they are: a pandas stamp per bar takes a second
            # of pure Python on a long series
            latest = self.now().astimezone(UTC) - interval.to_timedelta()
            naive = latest.replace(tzinfo=None)
            return [r for r in rows if r.timestamp <= (latest if r.timestamp.tzinfo else naive)]
        if interval != Interval.DAY_1:
            return rows
        keep = is_final(
            self._sessions,
            ticker,
            [_row_day(r) for r in rows],
            self.now(),
            plan.asset_classes.get(ticker),
        )
        return [r for r, ok in zip(rows, keep, strict=True) if ok]

    def _fetch_ranges(self, ticker: str, gaps: list[DateRange], interval: Interval) -> list[Any]:
        rows: list[Any] = []
        for since, until in gaps:
            self._limiter.acquire()
            if interval == Interval.DAY_1:
                rows.extend(self._source.fetch_prices(ticker, since=since, until=until))
            else:
                rows.extend(
                    self._source.fetch_intraday_bars(ticker, interval, since=since, until=until)
                )
        return rows

    def _write(
        self,
        plan: _Plan,
        prefetched: dict[str, list[Any]],
        todo: list[str],
        interval: Interval,
        report: EnsureReport,
    ) -> EnsureReport:
        gaps = plan.gaps
        tickers = list(gaps)
        fetched: dict[str, DayCounts] = {}
        readjusted: dict[str, tuple[date, float]] = {}
        ready = {t: self._final(t, rows, interval, plan) for t, rows in prefetched.items()}
        with ThreadPoolExecutor(
            max_workers=self._settings.max_workers, thread_name_prefix="stonks-ensure"
        ) as pool:
            prefetcher = _Prefetcher(
                pool,
                order=tickers,
                ready=ready,
                work=lambda t: self._fetch_ticker(t, plan, interval, readjusted),
                todo=set(todo),
                window=self._settings.prefetch_window,
                bars={
                    t: _expected_bars(gaps[t], interval, plan.asset_classes.get(t)) for t in todo
                },
                max_bars=self._settings.prefetch_bars,
                fetched=fetched,
            )
            source = _PrefetchedSource(self._source.source_id, prefetcher)
            pipeline = self._pipeline_factory(source, self._lake)
            # the prefetched source ignores the window; a fallback source
            # (retrying a failed ticker) is asked for that ticker's gaps only
            since = min(g[0] for gs in gaps.values() for g in gs)
            until = max(g[1] for gs in gaps.values() for g in gs)
            try:
                if interval == Interval.DAY_1:
                    # a fallback is asked for the overlap too, so the
                    # pipeline's drift check sees its basis (BE-36)
                    spans = {t: _with_overlap(g, plan.tails.get(t)) for t, g in gaps.items()}
                    result = pipeline.run_prices(tickers, since=since, until=until, ranges=spans)
                else:
                    result = pipeline.run_intraday_bars(
                        tickers, interval, since=since, until=until, ranges=gaps
                    )
            finally:
                prefetcher.cancel()
        # Stored bars older than a refetch (past the vendor's history
        # limit) were scaled onto the new basis by the pipeline (BE-09).
        # The pipeline's own per-ticker outcomes (BE-35): a ticker a
        # fallback rescued is not failed, and a failed write is.
        failed = [t for t in tickers if t in set(result.failed)]
        written = {t: days for t, days in fetched.items() if t not in set(failed)}
        self._record_ranges(gaps, written, interval)
        report.readjusted = sorted(t for t in readjusted if t in written)
        self.left = result.left
        report.run_id = result.run_id
        report.status = result.status
        report.tickers_fetched = result.tickers_ok
        report.tickers_failed = result.tickers_failed
        report.failed = failed
        _log.info(
            "ensure.finished",
            run_id=result.run_id,
            source=self._source.source_id,
            interval=str(interval),
            fetched=result.tickers_ok,
            failed=result.tickers_failed,
            bulk_days=report.bulk_days,
        )
        return report

    def _record_ranges(
        self,
        gaps: dict[str, list[DateRange]],
        fetched: Mapping[str, DayCounts],
        interval: Interval,
    ) -> None:
        """Log the ranges asked for (``bar_fetch_ranges``), each with the
        number of bars it brought. ``fetched`` holds the bars per day."""
        cutoff = self.today - timedelta(days=self._settings.settle_days)
        now = datetime.now(UTC).replace(tzinfo=None)
        classes = self._lake.get_asset_classes(list(fetched))
        records = []
        for ticker, days in fetched.items():
            for since, until in gaps.get(ticker, []):
                end = until
                # a session still open is asked for again (BE-23), also
                # when settle_days does not hold the day back
                still_open = open_sessions(
                    self._sessions, ticker, since, until, self.now(), classes.get(ticker)
                )
                if still_open:
                    until = end = min(end, still_open[0] - timedelta(days=1))
                if until > cutoff:
                    last = max((d for d in days if since <= d <= until), default=None)
                    end = max(cutoff, last) if last is not None else cutoff
                    end = min(end, until)
                if end < since:
                    continue
                n = sum(count for d, count in days.items() if since <= d <= until)
                records.append((ticker, str(interval), since, end, self._source.source_id, n, now))
        if records:
            self._lake.con.executemany(
                """
                INSERT INTO bar_fetch_ranges VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT DO UPDATE SET rows = EXCLUDED.rows, fetched_at = EXCLUDED.fetched_at,
                                          source = EXCLUDED.source
                """,
                records,
            )


def _with_overlap(gaps: list[DateRange], tail: dict[date, float] | None) -> list[DateRange]:
    """``gaps`` with the last one stretched back over the stored ``tail``."""
    if not tail:
        return gaps
    return [*gaps[:-1], (min(tail), gaps[-1][1])]


def _utc(value: Any) -> datetime:
    """``value`` as an aware UTC ``datetime`` (naive stamps are UTC)."""
    stamp = pd.Timestamp(value)
    stamp = stamp.tz_localize(UTC) if stamp.tzinfo is None else stamp.tz_convert(UTC)
    return cast(datetime, stamp.to_pydatetime())


def _day_of(value: Any) -> date:
    """The calendar day of a stored stamp (never NaT here)."""
    return cast(date, pd.Timestamp(value).date())


def _row_day(row: Any) -> date:
    value = getattr(row, "date", None)
    if value is None:
        value = row.timestamp
    if isinstance(value, datetime):  # pandas stamps too
        return value.date()
    return value if type(value) is date else pd.Timestamp(value).date()


def _expected_bars(gaps: Iterable[DateRange], interval: Interval, asset_class: str | None) -> int:
    """About how many bars ``gaps`` bring: 8 hours of every weekday, or all
    day every day for crypto."""
    days = sum((until - since).days + 1 for since, until in gaps)
    if asset_class != "crypto":
        days = days * 5 // 7 + 1
    if not interval.is_intraday:
        return days
    hours = timedelta(hours=24 if asset_class == "crypto" else 8)
    return days * max(1, hours // interval.to_timedelta())


class _Prefetcher:
    """Fetch ``todo`` tickers on ``pool`` ahead of the writer, which asks for
    them in ``order``: at most ``window`` tickers, and as many as bring about
    ``max_bars`` bars together (``bars`` is the estimate per ticker, and one
    ticker is always fetched ahead). The rows belong to the writer once it
    has them. ``fetched`` keeps their :data:`DayCounts` for the fetch log."""

    def __init__(
        self,
        pool: ThreadPoolExecutor,
        *,
        order: list[str],
        ready: dict[str, list[Any]],
        work: Callable[[str], list[Any]],
        todo: set[str],
        window: int,
        bars: Mapping[str, int],
        max_bars: int,
        fetched: dict[str, DayCounts],
    ) -> None:
        self._pool = pool
        self._order = order
        self._ready = ready
        self._work = work
        self._todo = todo
        self._window = window
        self._bars = bars
        self._max_bars = max_bars
        self._fetched = fetched
        self._futures: dict[str, Future] = {}
        self._position = {t: i for i, t in enumerate(order)}
        self._next = 0
        #: The last ticker asked for ahead of its turn, once it answered.
        self._jumped: int | None = None
        self._ahead: set[str] = set()
        self._submit_until(window)

    def _submit_until(self, index: int) -> None:
        while self._next < min(index, len(self._order)):
            t = self._order[self._next]
            if t in self._todo and t not in self._ahead:
                ahead = sum(self._bars.get(f, 0) for f in self._futures)
                if self._futures and ahead + self._bars.get(t, 0) > self._max_bars:
                    return  # goes on when the writer took one
                self._futures[t] = self._pool.submit(self._work, t)
            self._next += 1

    def get(self, ticker: str) -> list[Any]:
        rows = self._ready.pop(ticker) if ticker in self._ready else self._result(ticker)
        self._fetched[ticker] = Counter(map(_row_day, rows))
        return rows

    def _result(self, ticker: str) -> list[Any]:
        if ticker not in self._todo:
            raise DataSourceError(f"{ticker} was not scheduled for fetching")
        at = self._position[ticker]
        if self._jumped is not None and at == self._jumped + 1:
            # the writer goes on from the ticker it jumped to
            self._next = max(self._next, at)
        self._jumped = None
        if at > self._next:
            # a check whether the source answers: one ticker, not the
            # whole list before it
            self._ahead.add(ticker)
            rows = self._pool.submit(self._work, ticker).result()
            self._jumped = at
            return rows
        self._next = max(self._next, at + 1)
        future = self._futures.pop(ticker, None) or self._pool.submit(self._work, ticker)
        try:
            return future.result()
        finally:
            self._submit_until(at + 1 + self._window)

    def cancel(self) -> None:
        for future in self._futures.values():
            future.cancel()
        self._futures.clear()


class _PrefetchedSource(DataSource):
    """Serves the pipeline rows the ensurer already fetched, so the write
    path (validation, quarantine, soft failure, ``ingest_runs``) is the
    pipeline's own."""

    #: The rows came through the vendor source's own answer guard when
    #: they were fetched; a replay holds them to no range of its own.
    _answer_guard = AnswerGuardConfig(enabled=False)

    def __init__(self, source_id: str, prefetcher: _Prefetcher) -> None:
        self.source_id = source_id
        self._prefetcher = prefetcher

    def list_tickers(self, exchange: str) -> list[str]:
        raise DataSourceError("not available while ensuring data")

    def fetch_prices(self, ticker: str, since: date | None = None, until: date | None = None):
        return self._prefetcher.get(ticker)

    def fetch_intraday_bars(self, ticker, interval, since=None, until=None):
        return self._prefetcher.get(ticker)

    def fetch_fundamentals(self, ticker: str) -> FinancialStatementsBundle:
        raise DataSourceError("not available while ensuring data")
