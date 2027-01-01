"""MarketDataService — instruments, bars and per-ticker data coverage."""

from __future__ import annotations

import threading
import time
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal, get_args

import pandas as pd
from pydantic import BaseModel, Field, computed_field

from stonks.app.assistant_names import company_names
from stonks.app.chart_freshness import chart_freshness
from stonks.app.context import AppContext
from stonks.app.errors import ValidationError
from stonks.app.market_breadth import (
    STOCK_RULE_LABEL,
    BreadthReader,
    BreadthResult,
    BreadthView,
    breadth_members,
    index_closes,
    read_closes,
)
from stonks.app.market_history import HistoryCoverage, history_coverage
from stonks.app.pagination import Page
from stonks.app.serialize import UtcDatetime, finite
from stonks.core.clock import SYSTEM_CLOCK
from stonks.core.interval import Interval
from stonks.core.text import fold_search
from stonks.core.timeutil import day_end, day_start
from stonks.fx.units import quote_units
from stonks.logging import get_logger
from stonks.scheduling.calendar import exchange_zone
from stonks.scheduling.freshness import Freshness, SessionFreshness
from stonks.store.bars import bars_relation
from stonks.store.corporate_actions import volume_in_todays_shares
from stonks.store.listings import listed_on
from stonks.store.stream_bars import final_bars_only

_log = get_logger(__name__)

DEFAULT_BAR_LIMIT = 5_000
MAX_BAR_LIMIT = 50_000


class InstrumentView(BaseModel):
    id: str
    name: str | None
    asset_class: str | None
    exchange: str | None
    currency: str | None
    sector: str | None
    industry: str | None
    is_delisted: bool | None
    #: `common_stock`, `etf`, `fund`, ... (equities only), to tell funds from stocks.
    security_type: str | None = None


class InstrumentNames(BaseModel):
    """What people call a few tickers: ``{"AAPL.US": "Apple Inc"}``."""

    names: dict[str, str]


class ListingView(BaseModel):
    """An instrument that was listed on the day asked about."""

    id: str
    name: str | None
    asset_class: str | None
    exchange: str | None
    currency: str | None
    security_type: str | None
    #: The listing date, else the first stored daily bar. Null: neither is
    #: known, and the name counts as listed.
    listed_from: date | None
    #: The first day it was no longer listed. Null: still listed.
    listed_until: date | None


class ListingsPage(Page[ListingView]):
    """One page of the instruments listed on ``as_of``."""

    as_of: date = Field(description="The day the list answers for.")


class BarView(BaseModel):
    timestamp: UtcDatetime
    open: float | None
    high: float | None
    low: float | None
    close: float | None
    adj_close: float | None
    volume: float | None


def adjust_prices(prices: dict[str, float | None]) -> None:
    """Scale one bar's open, high, low and close by ``adj_close / close``, in
    place. A bar without both closes keeps its prices. It runs on the values
    before a :class:`BarView` is made: a model copy per bar slowed a 20-year
    read by a third (REQ-DATA-STORE-15)."""
    close, adj_close = prices["close"], prices["adj_close"]
    if close is None or adj_close is None or close == 0:
        return
    factor = adj_close / close
    for name in ("open", "high", "low"):
        value = prices[name]
        if value is not None:
            prices[name] = value * factor
    prices["close"] = adj_close


class BarSeries(BaseModel):
    ticker: str
    interval: str
    bars: list[BarView]
    #: True when the window held more bars than ``limit``; the most recent
    #: ``limit`` bars are returned.
    truncated: bool
    #: ISO 4217 code the prices are in, from the instrument; null when unknown.
    currency: str | None = None
    #: The exchange's own time zone (``America/New_York``), so an intraday
    #: bar's time can show there too; null when no calendar knows it.
    exchange_time_zone: str | None = None
    #: Daily bars while the newest bar's session is still open: the previous
    #: session's close, which the day change runs from (REQ-UX-DATA-4).
    day_change_since: UtcDatetime | None = None
    adjusted: bool = Field(
        default=False,
        description="True: open, high, low and close are split- and dividend-adjusted "
        "(scaled by adj_close / close, P13), and the volume of daily and longer bars is in "
        "today's shares. False: prices and volume as traded. adj_close is always adjusted.",
    )

    @computed_field(description="The day of the last bar; null with no bars (REQ-API-CORE-18).")
    @property
    def data_as_of(self) -> date | None:
        return self.bars[-1].timestamp.date() if self.bars else None


#: The coverage columns the list can be sorted on.
CoverageSort = Literal["ticker", "interval", "first_bar", "last_bar", "rows"]


class CoverageRow(BaseModel):
    ticker: str
    interval: str
    #: UTC (the lake stores naive UTC bar times).
    first_bar: UtcDatetime
    last_bar: UtcDatetime
    rows: int
    #: The source that last wrote the series (`eodhd`, `yahoo`, `stream`,
    #: `aggregate:1h`, ...) and its ingest run. Null when nobody recorded it.
    source: str | None = None
    run_id: int | None = None
    #: How current the series is, counted in the sessions of its own
    #: exchange (``scheduling/freshness.py``, REQ-DATA-FRESH-4).
    freshness: Freshness
    #: Sessions that should be stored by now and are not. Null when no
    #: calendar knows the exchange: calendar days decide there.
    missed_sessions: int | None = None


class PriceFreshness(BaseModel):
    """How current the stored daily prices are, for the Data page's first
    sentence. Names that left their exchange are not counted: they trade no
    more, so nothing is late."""

    #: Tickers with daily prices that still trade.
    tickers: int
    fresh: int
    #: The rest: a session of their exchange is missing.
    behind: int
    #: The oldest last day among the fresh ones. Null with none.
    fresh_to: date | None
    #: The oldest last day among those behind. Null with none.
    oldest: date | None
    #: Every ticker with daily prices, the delisted ones too. 0: none stored.
    stored: int


class DataCoverage(BaseModel):
    """Which kinds of data the lake holds at all. Calendars, news,
    fundamentals and option chains need a paid data plan, so an empty page
    can say "needs a data plan" instead of looking broken (audit F49)."""

    fundamentals: bool
    calendars: bool
    news: bool
    options: bool


#: The lake tables whose rows mean a kind of data is stored.
_COVERAGE_TABLES: dict[str, tuple[str, ...]] = {
    "fundamentals": ("income_statement", "balance_sheet", "cash_flow_statement"),
    "calendars": ("earnings_calendar", "dividend_calendar", "economic_events"),
    "news": ("news", "news_sentiment"),
    "options": ("option_quotes",),
}


class MarketDataService:
    def __init__(self, context: AppContext) -> None:
        self._ctx = context
        self._reader: BreadthReader | None = None
        self._reader_lock = threading.Lock()

    def data_coverage(self) -> DataCoverage:
        """True for each kind of data with at least one stored row."""
        found: dict[str, bool] = {}
        with self._ctx.lake() as lake:
            for kind, tables in _COVERAGE_TABLES.items():
                found[kind] = any(_has_rows(lake, t) for t in tables)
        return DataCoverage(**found)

    def history_coverage(self) -> HistoryCoverage:
        """How far back prices, delisted names and statements go per market,
        counted from the lake (REQ-LEAD-HIST-7)."""
        with self._ctx.lake() as lake:
            return history_coverage(lake, bar_index_ready=_bar_index_ready(lake))

    def names(self, tickers: Sequence[str]) -> InstrumentNames:
        """What people call these tickers, for the ones the lake can name."""
        asked = sorted({t.strip().upper() for t in tickers if t.strip()})
        with self._ctx.lake() as lake:
            return InstrumentNames(names=company_names(lake, asked))

    def instruments(
        self,
        *,
        q: str | None = None,
        asset_class: str | None = None,
        exchange: str | None = None,
        include_delisted: bool = False,
        limit: int,
        offset: int,
    ) -> Page[InstrumentView]:
        """Instruments matching ``q`` in the id or name, best match first:
        the exact id, then the code before the dot (``aapl`` finds
        ``AAPL.US``), an id prefix, a name word prefix, then any substring.
        Within a rank listed names come before delisted ones, then by id.
        Delisted names are left out unless ``include_delisted``."""
        where: list[str] = []
        params: list[Any] = []
        rank_sql = ""
        rank_params: list[Any] = []
        if q and q.strip():
            text = q.strip()
            # Accents never matter: "nestle" finds Nestlé (REQ-QUAL-I18N-10).
            esc = _escape_like(fold_search(text))
            where.append(f"(id ILIKE ? ESCAPE '!' OR {_FOLDED_NAME} LIKE ? ESCAPE '!')")
            params += [f"%{esc}%", f"%{esc}%"]
            rank_sql = (
                "CASE WHEN lower(id) = lower(?) THEN 0"
                " WHEN lower(split_part(id, '.', 1)) = lower(?) THEN 1"
                " WHEN id ILIKE ? ESCAPE '!' THEN 2"
                f" WHEN {_FOLDED_NAME} LIKE ? ESCAPE '!'"
                f" OR {_FOLDED_NAME} LIKE ? ESCAPE '!' THEN 3"
                " ELSE 4 END, "
            )
            rank_params = [text, text, f"{esc}%", f"{esc}%", f"% {esc}%"]
        if asset_class:
            where.append("asset_class = ?")
            params.append(asset_class)
        if exchange:
            where.append("upper(exchange) = upper(?)")
            params.append(exchange.strip())
        if not include_delisted:
            where.append("NOT coalesce(is_delisted, false)")
        clause = f" WHERE {' AND '.join(where)}" if where else ""
        with self._ctx.lake() as lake:
            total = int(lake.sql(f"SELECT COUNT(*) AS n FROM instruments{clause}", params).n[0])
            df = lake.sql(
                "SELECT id, name, asset_class, exchange, currency, sector, industry, is_delisted, "
                f"security_type FROM instruments{clause} "
                f"ORDER BY {rank_sql}coalesce(is_delisted, false), id LIMIT ? OFFSET ?",
                [*params, *rank_params, limit, offset],
            )
        items = [InstrumentView(**_clean(r)) for r in df.to_dict(orient="records")]
        return Page[InstrumentView](items=items, total=total, limit=limit, offset=offset)

    def listings(
        self, *, as_of: date, exchange: str | None = None, limit: int, offset: int
    ) -> ListingsPage:
        """The instruments listed on ``as_of``, names delisted since
        included, by id (REQ-DATA-UNI-8, ``stonks.store.listings``)."""
        with self._ctx.lake() as lake:
            df, total = listed_on(lake, as_of, exchange=exchange, limit=limit, offset=offset)
        items = [ListingView(**_clean(r)) for r in df.to_dict(orient="records")]
        return ListingsPage(items=items, total=total, limit=limit, offset=offset, as_of=as_of)

    def bars(
        self,
        ticker: str,
        *,
        interval: str = "1d",
        start: date | datetime | None = None,
        end: date | datetime | None = None,
        limit: int = DEFAULT_BAR_LIMIT,
        adjusted: bool = False,
        now: datetime | None = None,
        live: bool = True,
    ) -> BarSeries:
        """Bars of one series. ``live=False`` leaves out the minutes the live
        stream wrote until the vendor's final ones replace them after the
        close, for someone who may not see its live prices
        (REQ-LEAD-LIVE-9). ``adjusted`` scales open, high, low and
        close by ``adj_close / close``, so splits and dividends do not show as
        jumps (P13), and the volume of daily and longer bars by the later
        splits. The series says which it holds."""
        iv = _parse_interval(interval)
        if not 1 <= limit <= MAX_BAR_LIMIT:
            raise ValidationError(f"limit must be between 1 and {MAX_BAR_LIMIT}")
        lo = day_start(start) if start is not None else datetime(1900, 1, 1)
        hi = day_end(end) if end is not None else datetime(2200, 1, 1)
        with self._ctx.lake() as lake:
            final = "" if live else final_bars_only(lake, iv)
            # newest ``limit + 1`` rows, so we can tell whether we truncated
            df = lake.sql(
                f"""
                SELECT timestamp, open, high, low, close, adj_close, volume
                  FROM {bars_relation(lake, [ticker], iv)} b
                 WHERE ticker = ? AND interval = ? AND timestamp BETWEEN ? AND ?{final}
                 ORDER BY timestamp DESC LIMIT ?
                """,
                [ticker, iv.code, lo, hi, limit + 1],
            )
            currency, asset_class = _instrument_facts(lake, ticker)
            truncated = len(df) > limit
            df = df.head(limit).iloc[::-1]
            if adjusted and not iv.is_intraday:  # intraday bars carry no adjusted close
                df = volume_in_todays_shares(lake, ticker, df, df["timestamp"])
        bars = _bar_views(df, adjusted=adjusted)
        since = None
        if iv.code == "1d" and bars:
            since = chart_freshness(
                ticker, asset_class, bars[-1].timestamp.date(), now or SYSTEM_CLOCK.now()
            ).day_change_since
        return BarSeries(
            ticker=ticker,
            interval=iv.code,
            bars=bars,
            truncated=truncated,
            currency=currency,
            exchange_time_zone=exchange_zone(ticker, asset_class),
            day_change_since=since,
            adjusted=adjusted,
        )

    def coverage(
        self,
        *,
        ticker: str | None = None,
        interval: str | None = None,
        q: str | None = None,
        freshness: Freshness | None = None,
        sort: str | None = None,
        dir: Literal["asc", "desc"] = "asc",
        limit: int,
        offset: int,
        now: datetime | None = None,
    ) -> Page[CoverageRow]:
        """One row per stored (ticker, interval). ``q`` matches part of the
        ticker in any case, ``freshness`` keeps series by the sessions of
        their exchange they miss (``scheduling/freshness.py``), and ``sort``
        orders the whole list before the page is cut."""
        if sort is not None and sort not in get_args(CoverageSort):
            raise ValidationError(f"cannot sort coverage by {sort!r}")
        inner: list[str] = []
        params: list[Any] = []
        if ticker:
            inner.append("ticker = ?")
            params.append(ticker)
        if interval:
            inner.append("interval = ?")
            params.append(_parse_interval(interval).code)
        clause = f" WHERE {' AND '.join(inner)}" if inner else ""
        rule = SessionFreshness(_utc(now or SYSTEM_CLOCK.now()))
        outer: list[str] = []
        matched: list[Any] = []
        if q and q.strip():
            outer.append("contains(lower(ticker), ?)")
            matched.append(q.strip().lower())
        if freshness:
            outer.append(f"{_LABEL_SQL} = ?")
            matched.append(freshness)
        where = f" WHERE {' AND '.join(outer)}" if outer else ""
        order = "ticker, interval"
        if sort:
            order = f"{sort} {'DESC' if dir == 'desc' else 'ASC'}, ticker, interval"
        with self._ctx.lake() as lake:
            base = _series_sql(lake, clause)
            source = f"({base}) s"
            if freshness:
                days, values = _freshness_days(lake, base, params, rule)
                source += f" JOIN {days} ON d.code = {_CODE_SQL} AND d.weekly = (s.interval = '1w')"
                params += values
            params += matched
            total = int(lake.sql(f"SELECT COUNT(*) AS n FROM {source}{where}", params).n[0])
            df = lake.sql(
                f"SELECT s.* FROM {source}{where} ORDER BY {order} LIMIT ? OFFSET ?",
                [*params, limit, offset],
            )
            writers = lake.bar_last_writes([str(t) for t in df["ticker"].unique()])
        items = _coverage_rows(df, writers, rule)
        return Page[CoverageRow](items=items, total=total, limit=limit, offset=offset)

    def price_freshness(self, *, now: datetime | None = None) -> PriceFreshness:
        """How many tickers have current daily prices, counted over the whole
        store in one small answer (REQ-DATA-PERF-1)."""
        rule = SessionFreshness(_utc(now or SYSTEM_CLOCK.now()))
        with self._ctx.lake() as lake:
            base = _series_sql(lake, " WHERE interval = '1d'")
            days, values = _freshness_days(lake, base, [], rule)
            row = lake.sql(
                f"""
                WITH daily AS (
                    SELECT CAST(s.last_bar AS DATE) AS last, {_LABEL_SQL} = 'fresh' AS fresh,
                           coalesce(i.is_delisted, false) AS gone
                      FROM ({base}) s
                      JOIN {days} ON d.code = {_CODE_SQL} AND d.weekly = (s.interval = '1w')
                      LEFT JOIN instruments i ON i.id = s.ticker
                )
                SELECT COUNT(*) AS stored,
                       COUNT(*) FILTER (NOT gone) AS tickers,
                       COUNT(*) FILTER (NOT gone AND fresh) AS fresh,
                       MIN(last) FILTER (NOT gone AND fresh) AS fresh_to,
                       MIN(last) FILTER (NOT gone AND NOT fresh) AS oldest
                  FROM daily
                """,
                values,
            ).to_dict(orient="records")[0]
        tickers, fresh = int(row["tickers"]), int(row["fresh"])
        return PriceFreshness(
            tickers=tickers,
            fresh=fresh,
            behind=tickers - fresh,
            fresh_to=_date_or_none(row["fresh_to"]),
            oldest=_date_or_none(row["oldest"]),
            stored=int(row["stored"]),
        )

    # ---- breadth (roadmap 23.14) -----------------------------------------------

    @property
    def breadth_reader(self) -> BreadthReader:
        """The time-bounded breadth cache (P49), following ``[breadth]``."""
        settings = self._ctx.settings.breadth
        with self._reader_lock:
            if self._reader is None:
                self._reader = BreadthReader(
                    lambda as_of: self.compute_breadth(as_of=as_of),
                    wait_seconds=settings.wait_seconds,
                    fresh_seconds=settings.fresh_seconds,
                    first_run_seconds=settings.first_run_seconds,
                )
            else:
                self._reader.configure(
                    wait_seconds=settings.wait_seconds,
                    fresh_seconds=settings.fresh_seconds,
                    first_run=settings.first_run_seconds,
                )
            return self._reader

    def breadth(self, *, as_of: date | None = None) -> BreadthView:
        """Market breadth within ``[breadth] wait_seconds``: the last known
        value with its age while a refresh runs, ``computing`` before the
        first value, ``failed`` with the reason. Never waits longer (P49)."""
        return self.breadth_reader.get(as_of)

    def refresh_breadth(self) -> None:
        """Prices changed (an ingest finished): measure the latest day
        again in the background, so the next view is warm. Never raises."""
        try:
            self.breadth_reader.refresh()
        except Exception as exc:  # display only: an ingest must never fail on it
            _log.warning("breadth.refresh_failed", error=str(exc))

    def compute_breadth(self, *, as_of: date | None = None) -> BreadthResult:
        """Measure breadth now, on the last day with bars on or before
        ``as_of``: advances and declines, the share above the 50 and 200 day
        averages, new highs and lows and distribution days on the index.
        Display only. Can take seconds: the route serves it through
        :attr:`breadth_reader`."""
        from stonks.breadth import market_breadth

        started = time.perf_counter()
        settings = self._ctx.settings.breadth
        with self._ctx.lake() as lake:
            end = as_of or _last_price_day(lake)
            if end is None:
                empty = pd.DataFrame(columns=["ticker", "date", "close", "volume"])
                return BreadthResult(
                    universe=_empty_label(settings),
                    breadth=market_breadth(empty, None, settings=settings),
                    seconds=time.perf_counter() - started,
                )
            start = end - timedelta(days=settings.lookback_days)
            members, universe = breadth_members(lake, settings, end)
            bars = read_closes(lake, members, start, end)
            index = index_closes(lake, settings.index, start, end) if settings.index else None
        return BreadthResult(
            universe=universe,
            breadth=market_breadth(bars, index, settings=settings, as_of=end),
            seconds=time.perf_counter() - started,
        )


_PRICE_COLS = ("open", "high", "low", "close", "adj_close", "volume")


def _bar_views(df: pd.DataFrame, *, adjusted: bool) -> list[BarView]:
    """One view per row, read column by column: thousands of rows per call."""
    stamps = pd.DatetimeIndex(df["timestamp"]).to_pydatetime().tolist()
    columns = [[finite(v) for v in df[name].tolist()] for name in _PRICE_COLS]
    out: list[BarView] = []
    for stamp, *values in zip(stamps, *columns, strict=True):
        prices: dict[str, float | None] = dict(zip(_PRICE_COLS, values, strict=True))
        if adjusted:
            adjust_prices(prices)
        out.append(BarView(timestamp=stamp, **prices))
    return out


def _has_rows(lake: Any, table: str) -> bool:
    """Whether ``table`` holds a row; a table an older lake lacks holds none."""
    try:
        return bool(len(lake.sql(f"SELECT 1 AS x FROM {table} LIMIT 1")))
    except Exception:  # a missing table (lake not migrated yet)
        return False


def _parse_interval(code: str) -> Interval:
    try:
        return Interval.parse(code)
    except (ValueError, TypeError) as exc:
        raise ValidationError(f"invalid interval {code!r}: {exc}") from None


#: An instrument's name as ``fold_search`` writes it, in the lake's SQL.
_FOLDED_NAME = "replace(strip_accents(lower(name)), 'ς', 'σ')"


def _escape_like(text: str) -> str:
    """Match user text literally inside ``ILIKE ... ESCAPE '!'``."""
    return text.replace("!", "!!").replace("%", "!%").replace("_", "!_")


def _pydatetime(value: Any) -> datetime:
    """``value`` as a ``datetime``. Bar timestamps are never null."""
    ts = pd.Timestamp(value)
    if not isinstance(ts, pd.Timestamp):
        raise ValueError(f"not a timestamp: {value!r}")
    return ts.to_pydatetime()


def _nan_to_none(value: Any) -> Any:
    if value is None:
        return None
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    return value


def _clean(record: dict[str, Any]) -> dict[str, Any]:
    out = {k: _nan_to_none(v) for k, v in record.items()}
    if out.get("is_delisted") is not None:
        out["is_delisted"] = bool(out["is_delisted"])
    return out


def _empty_label(settings: Any) -> str:
    return f"universe {settings.universe_id}" if settings.universe_id else STOCK_RULE_LABEL


#: The exchange code of ``ticker`` in SQL, as ``freshness.exchange_code``.
_CODE_SQL = r"upper(regexp_extract(s.ticker, '\.([^.]+)$', 1))"


def _freshness_days(
    lake: Any, base: str, params: list[Any], rule: SessionFreshness
) -> tuple[str, list[Any]]:
    """A ``VALUES`` list ``(code, weekly, fresh_from, stale_from)`` with one
    row per exchange and interval kind in ``base``, and its parameters. The
    calendars decide the days, the database only compares."""
    codes = lake.sql(
        f"SELECT DISTINCT {_CODE_SQL} AS code, interval = '1w' AS weekly FROM ({base}) s", params
    )
    rows, values = [], []
    for code, weekly in zip(codes["code"], codes["weekly"], strict=True):
        fresh, stale = rule.cutoffs(str(code), "1w" if weekly else "1d")
        rows.append("(?, ?, CAST(? AS DATE), CAST(? AS DATE))")
        values += [str(code), bool(weekly), fresh, stale]
    if not rows:
        rows, values = ["(NULL, NULL, NULL, NULL)"], []
    return f"(VALUES {', '.join(rows)}) d(code, weekly, fresh_from, stale_from)", values


_LABEL_SQL = (
    "CASE WHEN CAST(s.last_bar AS DATE) >= d.fresh_from THEN 'fresh'"
    " WHEN CAST(s.last_bar AS DATE) >= d.stale_from THEN 'stale' ELSE 'old' END"
)


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _coverage_rows(
    df: pd.DataFrame, writers: pd.DataFrame, rule: SessionFreshness
) -> list[CoverageRow]:
    last = {
        (t, i): (s, None if pd.isna(run) else int(run))
        for t, i, s, run in zip(
            writers["ticker"],
            writers["interval"],
            writers["source"],
            writers["run_id"],
            strict=True,
        )
    }
    return [
        CoverageRow(
            ticker=r["ticker"],
            interval=r["interval"],
            first_bar=_utc(_pydatetime(r["first_bar"])),
            last_bar=_utc(_pydatetime(r["last_bar"])),
            rows=int(r["rows"]),
            source=last.get((r["ticker"], r["interval"]), (None, None))[0],
            run_id=last.get((r["ticker"], r["interval"]), (None, None))[1],
            freshness=rule.label(r["ticker"], r["interval"], _pydatetime(r["last_bar"]).date()),
            missed_sessions=rule.missed(r["ticker"], _pydatetime(r["last_bar"]).date()),
        )
        for r in df.to_dict(orient="records")
    ]


def _series_sql(lake: Any, clause: str) -> str:
    """One row per stored series that meets ``clause``: from the index on a
    Parquet lake, which never lists the bar files, else from the bars."""
    if _bar_index_ready(lake):
        return f"SELECT ticker, interval, first_bar, last_bar, rows FROM bar_series{clause}"
    return (
        "SELECT ticker, interval, MIN(timestamp) AS first_bar, "
        f"MAX(timestamp) AS last_bar, COUNT(*) AS rows FROM bars{clause} "
        "GROUP BY ticker, interval"
    )


def _date_or_none(value: Any) -> date | None:
    stamp = pd.Timestamp(value) if value is not None else pd.NaT
    return stamp.date() if isinstance(stamp, datetime) and not pd.isna(stamp) else None


def _bar_index_ready(lake: Any) -> bool:
    """Whether whole-store summaries can read the ``bar_series`` index
    (a Parquet lake whose index is complete, see ``store/bar_series.py``)."""
    ready = getattr(lake, "bar_series_ready", None)
    return bool(ready()) if callable(ready) else False


def _last_price_day(lake: Any) -> date | None:
    if _bar_index_ready(lake):
        sql = "SELECT CAST(max(last_bar) AS DATE) AS d FROM bar_series WHERE interval = '1d'"
    else:
        sql = "SELECT max(date) AS d FROM prices"
    df = lake.sql(sql)
    value = df["d"].iloc[0] if not df.empty else None
    if value is None or pd.isna(value):
        return None
    day = pd.Timestamp(value)
    return date.fromisoformat(str(day.date()))


def _instrument_facts(lake: Any, ticker: str) -> tuple[str | None, str | None]:
    """The unit the instrument's prices are in and its asset class; None for
    each the lake does not say."""
    try:
        return quote_units(lake, [ticker]).get(ticker), lake.get_asset_classes([ticker]).get(ticker)
    except Exception:  # bars still load without the instruments table
        return None, None
