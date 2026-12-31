"""ChartService: everything a price chart of one ticker needs (roadmap 13.5).

One read returns the bars, the caller's own fills of that ticker (marked B
and S on the chart) and the strategies' signal events for it (entries,
exits, size changes, with their plain reason). Moving averages are drawn by
the client from the bars, so the server stays a plain read.

``returns`` gives the lines a person adds to a return chart (up to four
tickers or strategies, REQ-LEAD-GAP-8): each one's growth over exactly the
chart's own dates. One with no value on the first of them is named with the
reason instead of starting later.

``compare`` puts several tickers on one scale: each rebased to 100 on the
first day they all have a price, with its drawdown from the running peak
and its rolling Sharpe, for the compare chart and the performance panel.

Fills come from one of the caller's portfolios, resolved through
``PortfolioService.resolve`` by the route: another person's portfolio is a
404, and someone without a portfolio simply gets no fills. Signals are
global, like the strategy catalog.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, Field, computed_field

from stonks.app.context import AppContext
from stonks.app.errors import ValidationError
from stonks.app.market import BarView, MarketDataService
from stonks.app.portfolio import PortfolioService
from stonks.app.price_currency import Priced, price_views
from stonks.app.serialize import UtcDatetime, finite
from stonks.app.strategy_names import StrategyNamed
from stonks.core.clock import SYSTEM_CLOCK
from stonks.insights.benchmark import MAX_AGE_DAYS, Closes
from stonks.production.ledger import ledger_filter
from stonks.reporting.tearsheet import rolling_sharpe
from stonks.scheduling.calendar import (
    CalendarRangeError,
    UnknownCalendarError,
    calendar_for_ticker,
    last_closed_session,
)

if TYPE_CHECKING:
    from stonks.app.jobs import Job, JobContext, JobRunner
    from stonks.ingest.ensure import EnsureReport
from stonks.store.fills import AS_TRADED

#: Bars a chart asks for by default (about three years of days), and at most.
DEFAULT_CHART_BARS = 750
MAX_CHART_BARS = 5_000
#: Most fills and signal events returned with one chart.
MAX_MARKERS = 1_000
#: Most tickers on one compare chart (the categorical line styles, six).
MAX_COMPARE = 6
#: Bars behind each rolling Sharpe point by default (about three months).
DEFAULT_ROLLING_WINDOW = 63
MIN_ROLLING_WINDOW, MAX_ROLLING_WINDOW = 5, 252
#: Most lines a person adds to a return chart (REQ-LEAD-GAP-8).
MAX_RETURN_LINES = 4
LineKind = Literal["ticker", "strategy"]
#: Value every compared series starts at.
REBASE = 100.0
#: The job that fetches one ticker's missing daily bars from a chart
#: (REQ-UNIV-MKT-10), and how far back it reaches (about three years).
CHART_FETCH_JOB = "chart_fetch"
FETCH_DAYS = 3 * 366


class ChartFillView(Priced, StrategyNamed):
    ticker: str
    filled_at: UtcDatetime
    #: ``buy`` or ``sell``; null when the order is gone.
    side: str | None
    quantity: float
    price: float
    order_client_id: str
    strategy_id: str | None


class ChartSignalView(StrategyNamed):
    as_of: date
    strategy_id: str
    #: ``entry``, ``exit``, ``increase``, ``decrease`` or ``risk``.
    kind: str
    strength: float | None
    #: The strategy's plain reason, when it gave one.
    reason: str | None
    #: The ticker's weight in the strategy's model book after that day's
    #: run (a fraction); null when the strategy keeps no model book.
    target_weight: float | None = None


class ReturnPointView(BaseModel):
    day: date
    #: Growth of 1 since the first day of the chart.
    growth: float


class ReturnLineView(BaseModel):
    kind: LineKind
    id: str
    #: As people read it. A ticker without a name keeps its id.
    name: str
    points: list[ReturnPointView]
    total_return: float


class MissingLineView(BaseModel):
    kind: LineKind
    id: str
    name: str
    reason: Literal["unknown", "no_values", "starts_later"]
    #: The first day it has a value, for ``starts_later``.
    first_day: date | None = None


class ReturnLinesView(BaseModel):
    start: date
    end: date
    lines: list[ReturnLineView]
    missing: list[MissingLineView]


class ChartView(BaseModel):
    ticker: str
    interval: str
    bars: list[BarView]
    #: True when the window held more bars than ``limit``.
    truncated: bool
    #: The portfolio the fills come from; null when there is none.
    portfolio_id: str | None
    fills: list[ChartFillView]
    signals: list[ChartSignalView]
    #: The currency the bars are in, as the lake quotes them (``GBX`` for
    #: pence); null when unknown. Each fill names its own.
    currency: str | None = None
    name: str | None = Field(
        default=None,
        description="The instrument's name, so the ticker is never the only label "
        "(REQ-UX-COPY-9); null when the lake does not know it.",
    )
    trading: Literal["paper", "live"] | None = Field(
        default=None,
        description="Whether the fills' portfolio is paper or real money, so fill marks "
        "say so in text (REQ-UNIV-MKT-5); null without a portfolio.",
    )
    delisted_on: date | None = Field(
        default=None,
        description="The day the name stopped trading; null while listed or unknown.",
    )
    delisted: bool = Field(default=False, description="True when the name is delisted.")
    last_session: date | None = Field(
        default=None,
        description="The ticker's latest session on its own exchange that has closed; "
        "null when no calendar knows the ticker (REQ-UNIV-MKT-8).",
    )
    stale: bool = Field(
        default=False,
        description="True when the newest bar is older than last_session (a delisted name "
        "is never stale).",
    )
    day_change_since: UtcDatetime | None = Field(
        default=None,
        description="Set while the newest bar's session is still open: the previous "
        "session's close on the ticker's own exchange, which the day change runs from "
        "(REQ-UX-DATA-4). Null once the session has closed.",
    )
    adjusted: bool = Field(
        default=False,
        description="Always false: chart bars are prices as traded, so fills and "
        "signals line up with them. adj_close on each bar is adjusted.",
    )

    @computed_field(
        description="The day of the last bar shown; null with no bars (REQ-API-CORE-18)."
    )
    @property
    def data_as_of(self) -> date | None:
        return self.bars[-1].timestamp.date() if self.bars else None


class ComparePoint(BaseModel):
    time: date
    value: float


class CompareSeriesView(BaseModel):
    ticker: str
    #: Adjusted close rebased to 100 on the compare start.
    points: list[ComparePoint]
    #: Fall from the running peak since the start (0 at a peak, -0.2 is 20% down).
    drawdown: list[ComparePoint]
    #: Annualized Sharpe of the trailing ``window`` daily returns. Uses the
    #: bars before the start too, so it begins on the start when they exist.
    rolling_sharpe: list[ComparePoint]
    total_return: float | None
    max_drawdown: float | None
    #: The latest rolling Sharpe.
    sharpe: float | None
    #: Trading days per year behind the annualization (365 for crypto).
    periods_per_year: float


class CompareView(BaseModel):
    #: The first day every ticker has a price; null when none has one.
    start: date | None
    end: date | None
    window: int
    series: list[CompareSeriesView]
    #: Tickers with no daily price in the range.
    missing: list[str]

    @computed_field(
        description="The latest day any series reaches; null with no series (REQ-API-CORE-18)."
    )
    @property
    def data_as_of(self) -> date | None:
        last = [s.points[-1].time for s in self.series if s.points]
        return max(last) if last else None


class ChartService:
    def __init__(self, context: AppContext) -> None:
        self._ctx = context
        self._market = MarketDataService(context)

    def chart(
        self,
        ticker: str,
        *,
        portfolio_id: str | None,
        interval: str = "1d",
        start: date | None = None,
        end: date | None = None,
        limit: int = DEFAULT_CHART_BARS,
        strategy_id: str | None = None,
        live: bool = True,
        now: datetime | None = None,
    ) -> ChartView:
        """``portfolio_id`` must already be resolved against the caller
        (or ``None`` for no fills). ``live``: the caller may see the minutes
        the live stream wrote (``MarketDataService.bars``). ``now`` (default
        the clock) is when the freshness is judged."""
        series = self._market.bars(
            ticker, interval=interval, start=start, end=end, limit=limit, live=live
        )
        facts = self._facts(ticker)
        first = series.bars[0].timestamp if series.bars else None
        last = series.bars[-1].timestamp if series.bars else None
        fills: list[ChartFillView] = []
        signals: list[ChartSignalView] = []
        if first is not None and last is not None:
            lo, hi = first.date().isoformat(), last.date().isoformat()
            with self._ctx.state() as state:
                if portfolio_id is not None:
                    where, params = ledger_filter(state, "fills", portfolio_id, alias="f")
                    rows = state.sql(
                        f"SELECT f.filled_at, {AS_TRADED}, f.order_client_id,"
                        " o.side AS side, o.strategy_id AS strategy_id"
                        " FROM fills f LEFT JOIN orders o ON o.client_id = f.order_client_id"
                        " WHERE f.ticker = ? AND substr(f.filled_at, 1, 10) BETWEEN ? AND ?"
                        f" AND {where} ORDER BY f.filled_at, f.id LIMIT ?",
                        [ticker, lo, hi, *params, MAX_MARKERS],
                    )
                    fills = [
                        ChartFillView(
                            ticker=ticker,
                            filled_at=datetime.fromisoformat(r["filled_at"]),
                            side=r["side"],
                            quantity=float(r["quantity"]),
                            price=float(r["price"]),
                            order_client_id=r["order_client_id"],
                            strategy_id=r["strategy_id"],
                        )
                        for r in rows
                    ]
                clause = " AND e.strategy_id = ?" if strategy_id else ""
                extra = [strategy_id] if strategy_id else []
                rows = state.sql(
                    "SELECT e.as_of, e.strategy_id, e.kind, e.strength, e.reason_json,"
                    " s.model_weight FROM signal_events e LEFT JOIN signals s"
                    " ON s.as_of = e.as_of AND s.strategy_id = e.strategy_id"
                    " AND s.ticker = e.ticker"
                    f" WHERE e.ticker = ? AND e.as_of BETWEEN ? AND ?{clause}"
                    " ORDER BY e.as_of, e.id LIMIT ?",
                    [ticker, lo, hi, *extra, MAX_MARKERS],
                )
                signals = [
                    ChartSignalView(
                        as_of=date.fromisoformat(r["as_of"]),
                        strategy_id=r["strategy_id"],
                        kind=r["kind"],
                        strength=finite(r["strength"]),
                        reason=_reason_text(r["reason_json"]),
                        target_weight=finite(r["model_weight"]),
                    )
                    for r in rows
                ]
        trading = self._trading(portfolio_id)
        price_views(self._ctx, fills, portfolio_id=portfolio_id)
        delisted = bool(facts.get("is_delisted")) or facts.get("delisted_on") is not None
        fresh = chart_freshness(
            ticker,
            facts.get("asset_class"),
            last.date() if last is not None and series.interval == "1d" else None,
            now or SYSTEM_CLOCK.now(),
            delisted=delisted,
        )
        return ChartView(
            ticker=series.ticker,
            interval=series.interval,
            bars=series.bars,
            truncated=series.truncated,
            portfolio_id=portfolio_id,
            fills=fills,
            signals=signals,
            currency=series.currency,
            name=facts.get("name"),
            trading=trading,
            delisted=delisted,
            delisted_on=facts.get("delisted_on"),
            last_session=fresh.last_session,
            stale=fresh.stale,
            day_change_since=fresh.day_change_since,
        )

    def _trading(self, portfolio_id: str | None) -> Literal["paper", "live"] | None:
        if portfolio_id is None:
            return None
        with self._ctx.state() as state:
            return PortfolioService(self._ctx).book_trading(state, [portfolio_id]).get(portfolio_id)

    def _facts(self, ticker: str) -> dict[str, Any]:
        """The instrument's name, asset class and delisting, or nothing when
        the lake does not list it."""
        try:
            with self._ctx.lake() as lake:
                df = lake.sql(
                    "SELECT name, asset_class, is_delisted, delisted_date FROM instruments"
                    " WHERE id = ? LIMIT 1",
                    [ticker],
                )
        except Exception:  # a chart still draws without the instruments table
            return {}
        if df.empty:
            return {}
        row = df.iloc[0]

        def clean(value: Any) -> Any:
            return None if value is None or value != value else value  # NaN and NaT

        name = str(clean(row["name"]) or "").strip()
        day = clean(row["delisted_date"])
        return {
            "name": name or None,
            "asset_class": clean(row["asset_class"]),
            "is_delisted": bool(clean(row["is_delisted"]) or False),
            "delisted_on": date.fromisoformat(str(day)[:10]) if day is not None else None,
        }

    def compare(
        self,
        tickers: list[str],
        *,
        start: date | None = None,
        end: date | None = None,
        limit: int = DEFAULT_CHART_BARS,
        window: int = DEFAULT_ROLLING_WINDOW,
    ) -> CompareView:
        """Daily adjusted closes of ``tickers`` (from ``start``, the latest
        ``limit`` bars each) on one scale, with drawdown and rolling Sharpe.
        The ``window`` bars before those feed the first rolling Sharpe
        points: they are never shown and never part of a return."""
        names = _compare_tickers(tickers)
        if not MIN_ROLLING_WINDOW <= window <= MAX_ROLLING_WINDOW:
            raise ValidationError(
                f"window must be between {MIN_ROLLING_WINDOW} and {MAX_ROLLING_WINDOW} bars"
            )
        if not 1 <= limit <= MAX_CHART_BARS:
            raise ValidationError(f"limit must be between 1 and {MAX_CHART_BARS}")
        closes: dict[str, list[tuple[date, float]]] = {}
        missing: list[str] = []
        # ``window`` extra bars so the rolling Sharpe starts on the first shown day
        read_from = start - timedelta(days=_calendar_days(window)) if start else None
        for name in names:
            series = self._market.bars(
                name, interval="1d", start=read_from, end=end, limit=limit + window
            )
            rows = [
                (b.timestamp.date(), float(price))
                for b in series.bars
                if (price := b.adj_close if b.adj_close is not None else b.close) is not None
                and price > 0
            ]
            if rows and (start is None or rows[-1][0] >= start):
                closes[name] = rows
            else:
                missing.append(name)
        common: date | None = None
        while closes:
            common = max(_first_shown(rows, start, limit) for rows in closes.values())
            # one that stopped trading before the others start shares no day with them
            gone = [name for name, rows in closes.items() if rows[-1][0] < common]
            if not gone:
                break
            missing.extend(gone)
            closes = {name: rows for name, rows in closes.items() if name not in gone}
        if common is None or not closes:
            return CompareView(start=None, end=None, window=window, series=[], missing=missing)
        crypto = self._crypto(list(closes))
        out = [
            _compare_series(name, rows, common, window, 365.0 if name in crypto else 252.0)
            for name, rows in closes.items()
        ]
        last = max(rows[-1][0] for rows in closes.values())
        return CompareView(start=common, end=last, window=window, series=out, missing=missing)

    def returns(
        self, tickers: list[str], strategies: list[str], *, start: date, end: date
    ) -> ReturnLinesView:
        """Each ticker's adjusted price and each strategy's test book as
        growth of 1 from the close behind ``start`` to ``end``, so every
        line covers the same dates as the chart it joins."""
        if end <= start:
            raise ValidationError("the chart's last day must come after its first")
        tickers = _once(t.upper() for t in tickers)
        strategies = _once(strategies)
        if not tickers and not strategies:
            raise ValidationError("name at least one ticker or strategy")
        if len(tickers) + len(strategies) > MAX_RETURN_LINES:
            raise ValidationError(f"add at most {MAX_RETURN_LINES} lines")
        lines: list[ReturnLineView] = []
        missing: list[MissingLineView] = []
        kinds: list[tuple[LineKind, list[str]]] = [("ticker", tickers), ("strategy", strategies)]
        for kind, wanted in kinds:
            if not wanted:
                continue
            read = self._price_curves if kind == "ticker" else self._book_curves
            names, curves = read(wanted, start, end)
            for name_id in wanted:
                line = _return_line(
                    kind, name_id, names.get(name_id), curves.get(name_id, []), start, end
                )
                if isinstance(line, ReturnLineView):
                    lines.append(line)
                else:
                    missing.append(line)
        return ReturnLinesView(start=start, end=end, lines=lines, missing=missing)

    def _price_curves(
        self, tickers: list[str], start: date, end: date
    ) -> tuple[dict[str, str], dict[str, Closes]]:
        from stonks.app.insights import benchmark_closes

        with self._ctx.lake() as lake:
            known = lake.sql("SELECT id, name FROM instruments WHERE id = ANY(?)", [tickers])
            names = {
                str(i): n if isinstance(n, str) and n.strip() else str(i)
                for i, n in zip(known["id"], known["name"], strict=True)
            }
            curves: dict[str, Closes] = {t: benchmark_closes(lake, t, start, end) for t in tickers}
        return names, curves

    def _book_curves(
        self, strategies: list[str], start: date, end: date
    ) -> tuple[dict[str, str], dict[str, Closes]]:
        """The strategies' test books. The catalogue is the same for every
        person, so each of them may be seen by whoever is signed in."""
        from stonks.app.strategy_names import strategy_names
        from stonks.production.pnl import load_pnl

        with self._ctx.state() as state:
            marks = ",".join("?" * len(strategies))
            known = {
                str(r["id"])
                for r in state.sql(f"SELECT id FROM strategies WHERE id IN ({marks})", strategies)
            }
            names = {i: n for i, n in strategy_names(state, known).items() if i in known}
            curves: dict[str, Closes] = {
                s: [(r.day, r.total_value) for r in load_pnl(state, strategy_id=s) if r.day <= end]
                for s in sorted(known)
            }
        return names, curves

    def _crypto(self, tickers: list[str]) -> set[str]:
        with self._ctx.lake() as lake:
            df = lake.sql(
                "SELECT id FROM instruments WHERE id = ANY(?) AND asset_class = 'crypto'",
                [tickers],
            )
        return {str(i) for i in df["id"]}


def _once(values: Iterable[str]) -> list[str]:
    out = [v.strip() for v in values]
    return list(dict.fromkeys(v for v in out if v))


def _return_line(
    kind: LineKind,
    line_id: str,
    name: str | None,
    curve: Closes,
    start: date,
    end: date,
) -> ReturnLineView | MissingLineView:
    """The line over ``start`` to ``end``, or why there is none. It starts
    from the last value on or before ``start``, as the chart's own does."""
    if name is None:
        return MissingLineView(kind=kind, id=line_id, name=line_id, reason="unknown")
    values = [(d, v) for d, v in curve if v > 0]
    inside = [(d, v) for d, v in values if start < d <= end]
    before = [(d, v) for d, v in values if d <= start and (start - d).days <= MAX_AGE_DAYS]
    if not inside:
        return MissingLineView(kind=kind, id=line_id, name=name, reason="no_values")
    if not before:
        return MissingLineView(
            kind=kind, id=line_id, name=name, reason="starts_later", first_day=values[0][0]
        )
    base = before[-1][1]
    points = [ReturnPointView(day=start, growth=1.0)]
    points += [ReturnPointView(day=d, growth=v / base) for d, v in inside]
    return ReturnLineView(
        kind=kind,
        id=line_id,
        name=name,
        points=points,
        total_return=points[-1].growth - 1.0,
    )


class ChartFetchService:
    """ "Fetch data" on a chart with no prices (REQ-UNIV-MKT-10): a job on
    the lake-writer lane that fetches the ticker's missing daily bars over
    the last :data:`FETCH_DAYS` days, delisted names included, from the
    global vendor budget like any on-demand fetch (REQ-QUAL-OPEN-20)."""

    def __init__(self, context: AppContext, runner: JobRunner) -> None:
        self._ctx = context
        self._runner = runner
        runner.register(
            CHART_FETCH_JOB,
            self._handle,
            lock="lake_write",
            operation=False,
            restart="checkpoint",
            fair_share=True,
        )

    def submit(self, ticker: str, *, owner_id: str | None, today: date | None = None) -> Job:
        """Queue the fetch. The route checks ``lab.run``."""
        name = _compare_tickers([ticker])[0]
        symbol, _, market = name.rpartition(".")
        if not symbol or not market:
            raise ValidationError(
                f"{name} does not name its market: write it like AAPL.US or VOD.LSE"
            )
        self._ctx.build_source(None)  # fail fast when it isn't configured
        self._runner.check_submit(CHART_FETCH_JOB, owner_id)  # before the quota is charged
        if owner_id is not None:
            from stonks.quotas.service import estimate_credits, quotas_for

            quotas_for(self._ctx).charge(
                owner_id, "vendor_credits_per_day", estimate_credits("1d", 1)
            )
        end = today or SYSTEM_CLOCK.now().date()
        params = {
            "ticker": name,
            "start": (end - timedelta(days=FETCH_DAYS)).isoformat(),
            "end": end.isoformat(),
        }
        return self._runner.submit(CHART_FETCH_JOB, params, owner_id=owner_id)

    def _handle(self, params: dict[str, Any], ctx: JobContext) -> EnsureReport:
        from stonks.app.ensure_parts import ensure_in_parts
        from stonks.app.lab import build_data_ensurer, vendor_budget_errors
        from stonks.app.part_cursor import park_asked
        from stonks.core.interval import Interval

        start, end = date.fromisoformat(params["start"]), date.fromisoformat(params["end"])
        source = self._ctx.build_source(None)
        with self._ctx.lake() as lake:
            ensurer = build_data_ensurer(
                self._ctx.settings, lake, source, on_demand=True, stop=park_asked(ctx)
            )
            with vendor_budget_errors():
                return ensure_in_parts(
                    ctx,
                    ensurer,
                    lambda: ensurer.ensure([params["ticker"]], start, end, Interval.parse("1d")),
                )


@dataclass(frozen=True)
class ChartFreshness:
    """How current a daily chart is on the ticker's own exchange."""

    #: The latest session that has closed; None without a known calendar.
    last_session: date | None
    #: The newest bar is older than ``last_session``.
    stale: bool
    #: While the newest bar's session is open: the previous session's close.
    day_change_since: datetime | None


def chart_freshness(
    ticker: str,
    asset_class: str | None,
    last_bar: date | None,
    now: datetime,
    *,
    delisted: bool = False,
) -> ChartFreshness:
    """The last closed session of ``ticker``'s exchange at ``now``, whether
    a daily series ending on ``last_bar`` is older than it (REQ-UNIV-MKT-8),
    and, when the newest bar's session has not closed yet, the previous
    close its day change runs from (REQ-UX-DATA-4). A delisted name is never
    stale: no new bars will come."""
    closed = last_closed_session(ticker, asset_class, now)
    if closed is None or last_bar is None:
        return ChartFreshness(last_session=closed, stale=False, day_change_since=None)
    since: datetime | None = None
    if last_bar > closed:
        try:
            since = calendar_for_ticker(ticker, asset_class).previous_session(last_bar).close
        except (UnknownCalendarError, CalendarRangeError):
            since = None
    return ChartFreshness(
        last_session=closed,
        stale=not delisted and last_bar < closed,
        day_change_since=since,
    )


def _compare_tickers(tickers: list[str]) -> list[str]:
    names: list[str] = []
    for raw in tickers:
        name = raw.strip().upper()
        if not name:
            continue
        if len(name) > 40:
            raise ValidationError(f"ticker {name[:40]}... is too long")
        if name not in names:
            names.append(name)
    if not names:
        raise ValidationError("name at least one ticker")
    if len(names) > MAX_COMPARE:
        raise ValidationError(f"compare at most {MAX_COMPARE} tickers")
    return names


def _calendar_days(bars: int) -> int:
    """Calendar days that hold at least ``bars`` trading days: five of seven,
    and two weeks for holidays."""
    return bars * 7 // 5 + 14


def _first_shown(rows: list[tuple[date, float]], start: date | None, limit: int) -> date:
    """The first of the latest ``limit`` days of ``rows`` from ``start`` on."""
    days = [d for d, _ in rows if start is None or d >= start]
    return days[-limit:][0]


def _compare_series(
    ticker: str, rows: list[tuple[date, float]], start: date, window: int, periods: float
) -> CompareSeriesView:
    shown = [(d, v) for d, v in rows if d >= start]
    base = shown[0][1]
    points: list[ComparePoint] = []
    drawdown: list[ComparePoint] = []
    peak = 0.0
    worst = 0.0
    for d, v in shown:
        rebased = REBASE * v / base
        peak = max(peak, rebased)
        fall = rebased / peak - 1.0
        worst = min(worst, fall)
        points.append(ComparePoint(time=d, value=rebased))
        drawdown.append(ComparePoint(time=d, value=fall))
    sharpe = [
        ComparePoint(time=d, value=v)
        for d, raw in rolling_sharpe([d for d, _ in rows], [v for _, v in rows], window, periods)
        if d >= start and (v := finite(raw)) is not None
    ]
    return CompareSeriesView(
        ticker=ticker,
        points=points,
        drawdown=drawdown,
        rolling_sharpe=sharpe,
        total_return=finite(points[-1].value / REBASE - 1.0) if len(points) > 1 else None,
        max_drawdown=worst if len(points) > 1 else None,
        sharpe=sharpe[-1].value if sharpe else None,
        periods_per_year=periods,
    )


def _reason_text(raw: str | None) -> str | None:
    try:
        text = json.loads(raw or "{}").get("text")
    except (ValueError, AttributeError):
        return None
    return str(text) if text else None
