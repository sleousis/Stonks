"""MarketDataService — instruments, bars and per-ticker data coverage."""

from __future__ import annotations

import threading
import time
from datetime import date, datetime, timedelta
from typing import Any

import pandas as pd
from pydantic import BaseModel

from stonks.app.context import AppContext
from stonks.app.errors import ValidationError
from stonks.app.market_breadth import (
    STOCK_RULE_LABEL,
    BreadthReader,
    BreadthResult,
    BreadthView,
    breadth_members,
    read_closes,
)
from stonks.app.pagination import Page
from stonks.app.serialize import finite
from stonks.core.interval import Interval
from stonks.core.timeutil import day_end, day_start
from stonks.logging import get_logger
from stonks.store.bars import bars_relation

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


class BarView(BaseModel):
    timestamp: datetime
    open: float | None
    high: float | None
    low: float | None
    close: float | None
    adj_close: float | None
    volume: float | None


class BarSeries(BaseModel):
    ticker: str
    interval: str
    bars: list[BarView]
    #: True when the window held more bars than ``limit``; the most recent
    #: ``limit`` bars are returned.
    truncated: bool


class CoverageRow(BaseModel):
    ticker: str
    interval: str
    first_bar: datetime
    last_bar: datetime
    rows: int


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
            esc = _escape_like(text)
            where.append("(id ILIKE ? ESCAPE '!' OR name ILIKE ? ESCAPE '!')")
            params += [f"%{esc}%", f"%{esc}%"]
            rank_sql = (
                "CASE WHEN lower(id) = lower(?) THEN 0"
                " WHEN lower(split_part(id, '.', 1)) = lower(?) THEN 1"
                " WHEN id ILIKE ? ESCAPE '!' THEN 2"
                " WHEN name ILIKE ? ESCAPE '!' OR name ILIKE ? ESCAPE '!' THEN 3"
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

    def bars(
        self,
        ticker: str,
        *,
        interval: str = "1d",
        start: date | datetime | None = None,
        end: date | datetime | None = None,
        limit: int = DEFAULT_BAR_LIMIT,
    ) -> BarSeries:
        iv = _parse_interval(interval)
        if not 1 <= limit <= MAX_BAR_LIMIT:
            raise ValidationError(f"limit must be between 1 and {MAX_BAR_LIMIT}")
        lo = day_start(start) if start is not None else datetime(1900, 1, 1)
        hi = day_end(end) if end is not None else datetime(2200, 1, 1)
        with self._ctx.lake() as lake:
            # newest ``limit + 1`` rows, so we can tell whether we truncated
            df = lake.sql(
                f"""
                SELECT timestamp, open, high, low, close, adj_close, volume
                  FROM {bars_relation(lake, [ticker], iv)}
                 WHERE ticker = ? AND interval = ? AND timestamp BETWEEN ? AND ?
                 ORDER BY timestamp DESC LIMIT ?
                """,
                [ticker, iv.code, lo, hi, limit + 1],
            )
        truncated = len(df) > limit
        records = df.head(limit).to_dict(orient="records")[::-1]
        bars = [
            BarView(
                timestamp=_pydatetime(r["timestamp"]),
                **{k: finite(_nan_to_none(r[k])) for k in _PRICE_COLS},
            )
            for r in records
        ]
        return BarSeries(ticker=ticker, interval=iv.code, bars=bars, truncated=truncated)

    def coverage(
        self,
        *,
        ticker: str | None = None,
        interval: str | None = None,
        limit: int,
        offset: int,
    ) -> Page[CoverageRow]:
        where: list[str] = []
        params: list[Any] = []
        if ticker:
            where.append("ticker = ?")
            params.append(ticker)
        if interval:
            where.append("interval = ?")
            params.append(_parse_interval(interval).code)
        clause = f" WHERE {' AND '.join(where)}" if where else ""
        with self._ctx.lake() as lake:
            if _bar_index_ready(lake):
                # one row per series: never lists the Parquet bar files
                total = int(lake.sql(f"SELECT COUNT(*) AS n FROM bar_series{clause}", params).n[0])
                df = lake.sql(
                    "SELECT ticker, interval, first_bar, last_bar, rows "
                    f"FROM bar_series{clause} ORDER BY ticker, interval LIMIT ? OFFSET ?",
                    [*params, limit, offset],
                )
                return Page[CoverageRow](
                    items=_coverage_rows(df), total=total, limit=limit, offset=offset
                )
            total = int(
                lake.sql(
                    f"SELECT COUNT(*) AS n FROM (SELECT DISTINCT ticker, interval FROM bars{clause})",
                    params,
                ).n[0]
            )
            df = lake.sql(
                "SELECT ticker, interval, MIN(timestamp) AS first_bar, MAX(timestamp) AS last_bar, "
                f"COUNT(*) AS rows FROM bars{clause} GROUP BY ticker, interval "
                "ORDER BY ticker, interval LIMIT ? OFFSET ?",
                [*params, limit, offset],
            )
        return Page[CoverageRow](items=_coverage_rows(df), total=total, limit=limit, offset=offset)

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
            index = read_closes(lake, [settings.index], start, end) if settings.index else None
        return BreadthResult(
            universe=universe,
            breadth=market_breadth(bars, index, settings=settings, as_of=end),
            seconds=time.perf_counter() - started,
        )


_PRICE_COLS = ("open", "high", "low", "close", "adj_close", "volume")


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


def _coverage_rows(df: pd.DataFrame) -> list[CoverageRow]:
    return [
        CoverageRow(
            ticker=r["ticker"],
            interval=r["interval"],
            first_bar=_pydatetime(r["first_bar"]),
            last_bar=_pydatetime(r["last_bar"]),
            rows=int(r["rows"]),
        )
        for r in df.to_dict(orient="records")
    ]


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
