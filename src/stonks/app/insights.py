"""InsightsService (roadmap 15.4): allocation, exposure, P&L over periods,
risk and strategy agreement for one portfolio the caller owns.

It reads the portfolio's latest snapshot whatever wrote it: a tick's own
ledger or a broker sync (``source = 'sync'``). For a synced account the
holdings come from ``broker_positions``, so positions no ticker maps to
still show (as "not covered") with the broker's own value. Callers resolve
``portfolio_id`` through ``PortfolioService.resolve`` first; admins get
:meth:`InsightsService.totals`, sums across every book with no tickers.

The analysis itself is :mod:`stonks.insights`.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal

import pandas as pd
from pydantic import BaseModel, Field, computed_field

from stonks.accounts.audit import AuditLog
from stonks.app.context import AppContext
from stonks.app.portfolio import (
    DEFAULT_CURRENCY,
    TOTALS_PORTFOLIOS_SQL,
    BookMoney,
    DayChangeView,
    HeldMarks,
    PortfolioService,
    SplitTotals,
    TotalsSplitView,
    totals_suppressed,
)
from stonks.app.price_currency import book_currency, shared_currency
from stonks.app.serialize import UtcDatetime, finite
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.core.clock import SYSTEM_CLOCK
from stonks.core.interval import Interval
from stonks.core.options import is_option_id
from stonks.fx import FxRates, RatesUsed, load_fx_rates
from stonks.fx.units import major_unit
from stonks.fx.used import day_range
from stonks.insights import (
    AllocationSlice,
    Book,
    Concentration,
    Exposure,
    Holding,
    HoldingAgreement,
    LookThrough,
    PeriodPnl,
    RiskStats,
    allocation,
    beta,
    concentration,
    exposure,
    look_through,
    period_pnl,
    realized_risk,
    returns_risk,
    strategy_agreement,
    weighted_returns,
)
from stonks.insights.behaviour import BehaviourFill, behaviour_report
from stonks.insights.benchmark import MAX_AGE_DAYS, with_benchmark
from stonks.insights.flows import flows_or_missing, lake_fx_loader
from stonks.insights.labels import monthly_returns, return_figures, return_label
from stonks.insights.models import MonthlyReturn, ReturnFigure, UnconfirmedInflow
from stonks.insights.returns import (
    Flow,
    mwr,
    mwr_is_annualized,
    net_flows,
    twr,
    unconfirmed,
)
from stonks.insights.series import Segment, SeriesKind, StageEvent, stage_segments
from stonks.logging import get_logger
from stonks.portfolio.returns import adjusted_closes, daily_returns
from stonks.production.pnl import (
    DEFAULT_MAX_GAP_DAYS,
    load_pnl,
    old_price_day,
    stale_as_of,
)
from stonks.store.bars import prices_relation
from stonks.store.fills import AS_TRADED
from stonks.store.pit import WHOLE_LAKE, PitSession
from stonks.strategies._common import decision_interval

_log = get_logger("stonks.app.insights")

#: Beta is measured against this unless the caller names another.
DEFAULT_BENCHMARK = "SPY.US"
#: Calendar days of price history behind beta and holdings risk (about a year).
LOOKBACK_DAYS = 365

Source = Literal["tick", "sync"]


class AllocationView(BaseModel):
    asset_class: list[AllocationSlice]
    sector: list[AllocationSlice]
    currency: list[AllocationSlice]
    ticker: list[AllocationSlice]


class RiskView(BaseModel):
    history: RiskStats | None = Field(
        description="From the portfolio's own daily values, deposits and withdrawals taken "
        "out; null with under three days, or while one of those has no FX rate."
    )
    flow_fx_missing: str | None = Field(
        default=None,
        description="The currency of a deposit or withdrawal with no FX rate, which leaves "
        "history null.",
    )
    holdings: RiskStats | None = Field(
        description="Today's weights applied to the last year of price returns; null "
        "without enough prices."
    )
    concentration: Concentration
    returns_as_of: date | None = Field(description="Last price day behind holdings risk and beta.")


class PastSeriesView(BaseModel):
    """An earlier return series of the portfolio, kept readable after a move
    between paper and real money (REQ-BOOKS-INT-1)."""

    kind: SeriesKind = Field(description="paper or live (real money).")
    start: date | None = Field(description="First day; null from the start of the history.")
    end: date = Field(description="The change day that ended it.")
    start_value: float | None = Field(description="In the `history_currency` of the answer.")
    end_value: float | None = Field(description="In the `history_currency` of the answer.")
    twr: float | None = Field(description="Time-weighted return over the series.")
    twr_label: str | None = Field(
        default=None,
        description="What twr is and the dates it covers: 'TWR 2026-01-02 to 2026-07-02'.",
    )
    monthly_returns: list[MonthlyReturn] = Field(default_factory=list)


class InsightsView(BaseModel):
    portfolio_id: str
    taken_at: UtcDatetime | None = Field(description="When the snapshot read was taken.")
    source: Source | None = Field(description="tick (the Stonks ledger) or sync (a broker).")
    currency: str = Field(
        description="The portfolio's base currency. Every amount and weight of today's holdings is in it: a "
        "holding in another currency counts at the latest FX rate."
    )
    history_currency: str | None = Field(
        default=None,
        description="The currency of the portfolio's past daily values behind pnl, past_series "
        "and net_flows: the base currency. Null for a paper portfolio that traded an instrument "
        "in another currency, whose past values were not converted.",
    )
    cash: float
    total_value: float = Field(
        description="Cash plus every holding with a price and an FX rate. What it leaves out is "
        "named in unpriced and unconverted."
    )
    allocation: AllocationView
    exposure: Exposure
    pnl: list[PeriodPnl]
    day_change: DayChangeView | None = Field(
        default=None,
        description="The headline value and day change, the same one /api/pnl carries.",
    )
    risk: RiskView
    uncovered: list[str] = Field(description="Broker symbols no ticker maps to.")
    unpriced: list[str] = Field(description="Holdings without a price, left out of the numbers.")
    unconverted: list[str] = Field(
        default_factory=list,
        description="Holdings with a price but no FX rate to the base currency, left out of the "
        "numbers (REQ-BOOKS-ST-2).",
    )
    notes: list[str]
    total_value_base: float | None = Field(
        default=None,
        description="total_value, or null when a held currency has no FX rate, so a total that "
        "leaves holdings out is never read as the whole.",
    )
    fx_missing: list[str] = Field(
        default_factory=list, description="Held currencies with no FX rate to the base currency."
    )
    fx_as_of: date | None = Field(
        default=None,
        description="The oldest exchange rate day behind the amounts; null when no rate was "
        "needed (REQ-BOOKS-X-12).",
    )
    fx_stale_day: date | None = Field(
        default=None,
        description="fx_as_of when that rate is more than 5 business days old; null when it is fresh "
        "(REQ-BOOKS-ST-3).",
    )
    stale_day: date | None = Field(
        default=None,
        description="The day the figures are as of when the last trading run, broker sync or "
        "price behind them is older than one trading day; null when they are fresh "
        "(REQ-BOOKS-ST-3).",
    )
    mwr: float | None = Field(
        default=None,
        description="Money-weighted return since inception (XIRR of the start value, deposits, "
        "withdrawals and the latest value). Per year over a year or more, else the plain rate "
        "over the range (REQ-BOOKS-PNL-8).",
    )
    mwr_annualized: bool | None = Field(
        default=None,
        description="True when mwr is a rate per year (a range of 365 days or more), false when "
        "it is the plain rate over a shorter range, null without a return.",
    )
    enough_history: bool = Field(
        default=True,
        description="False with fewer than two snapshots: every return and drawdown is then "
        "empty, never 0 (REQ-BOOKS-PNL-14).",
    )
    returns: list[ReturnFigure] = Field(
        default_factory=list,
        description="The returns since the start, each with its method (TWR or MWR), the first and "
        "last date it covers and whether it is per year (REQ-BOOKS-PNL-10).",
    )
    benchmark: str | None = Field(
        default=None,
        description="The ticker behind each period's benchmark_return, null when it has no prices.",
    )
    benchmark_currency: str | None = Field(
        default=None, description="The currency of the benchmark's return. It is not converted."
    )
    net_flows: float = Field(default=0.0, description="Deposits less withdrawals since inception.")
    unconfirmed_inflows: list[UnconfirmedInflow] = Field(
        default_factory=list,
        description="Cash that went up at the broker and is not confirmed as a deposit. It is left "
        "out of every return, and the returns over its dates are not final (REQ-LEAD-CASH-5).",
    )
    monthly_returns: list[MonthlyReturn] = Field(
        default_factory=list,
        description="Time-weighted return of each month from the daily values, oldest first: "
        "deposits and withdrawals are left out. Empty when a flow has no FX rate.",
    )
    series: SeriesKind = Field(
        default="paper",
        description="The return series the P&L, TWR, MWR and monthly returns read: paper, or "
        "live from the day the portfolio moved to real money.",
    )
    series_start: date | None = Field(
        default=None, description="First day of the current series; null from the start."
    )
    past_series: list[PastSeriesView] = Field(
        default_factory=list,
        description="Earlier series, oldest first: the paper history before real money.",
    )

    @computed_field(
        description="The last price day behind the risk figures; null with no prices "
        "(REQ-API-CORE-18)."
    )
    @property
    def data_as_of(self) -> date | None:
        return self.risk.returns_as_of


class NotLookedThroughView(BaseModel):
    """A holding no ticker maps to (a synced account's fund Stonks does not
    know), counted whole at its value (REQ-BOOKS-LT-9)."""

    symbol: str = Field(description="The broker's symbol.")
    value: float = Field(description="Market value, in the `currency` of the answer.")


class LookThroughView(BaseModel):
    """A portfolio's exposure with each held fund split into what it holds
    (roadmap 23.14)."""

    portfolio_id: str
    as_of: date = Field(description="Fund holdings are the lists known on this day.")
    currency: str = Field(
        description="The portfolio's base currency. Every amount and weight here is in it: a "
        "holding in another currency counts at the latest FX rate."
    )
    total_value: float
    look_through: LookThrough
    funds_without_list: list[str] = Field(
        default_factory=list,
        description="Held funds (ETFs) with no holdings list, counted as one name each.",
    )
    not_looked_through: list[NotLookedThroughView] = Field(
        default_factory=list,
        description="Holdings with no matching ticker, so no list can split them. Each "
        "counts whole at its value.",
    )
    unpriced: list[str] = Field(
        default_factory=list,
        description="Holdings without a price, left out of the numbers (REQ-BOOKS-ST-2).",
    )
    unconverted: list[str] = Field(
        default_factory=list,
        description="Holdings with a price but no FX rate to the base currency, left out of the "
        "numbers (REQ-BOOKS-ST-2).",
    )
    fx_stale_day: date | None = Field(
        default=None,
        description="The oldest exchange rate day behind the amounts when it is more than 5 "
        "business days old; null when every rate is fresh (REQ-BOOKS-ST-3).",
    )
    notes: list[str]


class AgreementView(BaseModel):
    portfolio_id: str
    as_of: date | None = Field(description="The price day the strategies scored.")
    strategies: list[str] = Field(description="Active strategies asked, in registry order.")
    skipped: list[str] = Field(description="Active strategies that could not be loaded.")
    holdings: list[HoldingAgreement]


class InsightsTotalsView(BaseModel):
    """Sums over every active portfolio's latest snapshot, for admins. No
    tickers, sectors or per-person numbers (decision 2026-09-26). Money is
    converted to ``currency`` (EUR), with paper and real-money books apart
    and never added together (REQ-ACCT-TEN-6, REQ-BOOKS-X-11, REQ-PORT-PNL-14)."""

    portfolios: int
    owners: int
    currency: str = "EUR"
    paper: TotalsSplitView = Field(
        default_factory=lambda: TotalsSplitView(portfolios=0, cash=0.0, total_value=0.0)
    )
    live: TotalsSplitView = Field(
        default_factory=lambda: TotalsSplitView(portfolios=0, cash=0.0, total_value=0.0)
    )
    #: Currencies of books and holdings left out for want of an FX rate.
    fx_missing: list[str] = Field(default_factory=list)
    #: The day the FX rates were read for (REQ-PORT-PNL-18).
    fx_date: date | None = None
    #: The oldest rate day behind the sums when it is more than 5 business
    #: days old; ``None`` when every rate is fresh (REQ-BOOKS-FX-9).
    fx_stale_day: date | None = None
    asset_class: list[AllocationSlice]
    exposure: Exposure
    #: True when too few other people own books for the sums to hide
    #: anyone's numbers: the money figures are then empty (BE-43).
    suppressed: bool = False


@dataclass(frozen=True)
class _Loaded:
    #: Every value in its base currency.
    book: Book
    taken_at: datetime | None
    source: Source | None
    #: Held currencies with no FX rate to the base currency.
    fx_missing: list[str] = field(default_factory=list)
    #: The oldest FX rate day behind the values, ``None`` when none was needed.
    fx_as_of: date | None = None
    #: The same day when it is past its limit (REQ-BOOKS-FX-9).
    fx_stale_day: date | None = None


class BehaviourBucketView(BaseModel):
    label: str
    trades: int
    pnl: float = Field(description="In the `currency` of the report.")
    win_rate: float | None


class DispositionView(BaseModel):
    avg_days_winners: float | None
    avg_days_losers: float | None
    ratio: float | None = Field(description="Losers held this many times longer than winners.")
    present: bool = Field(description="Losers are held clearly longer than winners.")


class OvertradingView(BaseModel):
    active_days: int
    entries_per_active_day: float | None
    max_entries_in_a_day: int
    busy_days: int = Field(description="Days with many entries (5 or more).")
    busy_day_pnl: float = Field(description="In the `currency` of the report.")
    other_day_pnl: float = Field(description="In the `currency` of the report.")


class BehaviourView(BaseModel):
    """How you trade by hand: your manual orders and the trades a broker
    sync brought in, paired into round trips (FIFO, fees in)."""

    portfolio_id: str
    since: date | None
    trades: int = Field(description="Closed round trips: what the report is based on.")
    open_positions: int
    unmatched_trades: int = Field(
        default=0,
        description="Broker trades left out: Stonks knows no ticker for them, so they pair "
        "with nothing.",
    )
    unmatched_symbols: list[str] = Field(
        default_factory=list, description="The broker's symbols of the trades left out."
    )
    win_rate: float | None = Field(
        description="Null for fewer than min_rate_trades closed trades, as in every group."
    )
    min_rate_trades: int = Field(
        default=5,
        description="The fewest closed trades a group needs to show a win rate (REQ-BOOKS-INS-13).",
    )
    currency: str | None = Field(
        default=None,
        description="The currency of every amount in the report: the one the traded instruments "
        "share. Null when they differ, since the trades are added up unconverted, or when it is "
        "unknown.",
    )
    total_pnl: float
    avg_win: float | None
    avg_loss: float | None
    by_holding: list[BehaviourBucketView]
    by_weekday: list[BehaviourBucketView] = Field(description="By the weekday of the entry.")
    disposition: DispositionView
    overtrading: OvertradingView
    revenge: BehaviourBucketView = Field(
        description="Entries within a day of a losing exit, and how they did."
    )
    versus_strategies: list[BehaviourBucketView] = Field(
        description="Trades with, against or without a view of the signals of the "
        "strategies that were active on the entry day."
    )
    against_strategies_cost: float | None = Field(
        description="P&L of the trades against the strategies (negative: what it cost)."
    )
    sources: dict[str, int] = Field(description="Fills by source: manual or broker.")


class InsightsService:
    def __init__(self, context: AppContext, portfolio: PortfolioService) -> None:
        self._ctx = context
        self._portfolio = portfolio

    # ---- per portfolio ---------------------------------------------------------

    def insights(self, portfolio_id: str, *, benchmark: str | None = None) -> InsightsView:
        """Allocation, exposure, P&L and risk of one portfolio."""
        bench = (benchmark or DEFAULT_BENCHMARK).strip().upper()
        loaded = self._load(portfolio_id)
        book = loaded.book
        notes: list[str] = []
        tickers = sorted({h.ticker for h in book.priced if h.ticker})
        returns = self._returns([*tickers, bench])
        returns_as_of = _day(returns.index.max()) if not returns.empty else None
        betas = self._betas(book, returns, bench, notes)
        with self._ctx.state() as state:
            daily = load_pnl(state, portfolio_id=portfolio_id)
            history = [(r.day, r.total_value) for r in daily]
            found, flow_missing = flows_or_missing(
                state, portfolio_id, fx_loader=lake_fx_loader(self._ctx.lake)
            )
            segments = return_segments(state, portfolio_id)
            old_prices = old_price_day(state, portfolio_id, SYSTEM_CLOCK.now())
            history_currency = book_currency(self._ctx, state, portfolio_id)
        all_flows = found or []
        current = segments[-1]
        # the current series only: paper results never read as real money
        points = current.points(history)
        flows = _flows_in(current, all_flows)
        past = [_past_series(s, history, all_flows, bool(flow_missing)) for s in segments[:-1]]
        today = datetime.now(UTC).date()
        fx_missing = loaded.fx_missing
        if fx_missing:
            notes.append(_left_out_note(loaded))
        if flow_missing:
            fx_missing = sorted({*fx_missing, flow_missing})
            notes.append(
                f"Returns and drawdown are left out until an exchange rate for a {flow_missing} "
                "deposit or withdrawal is loaded."
            )
        pnl_rows = period_pnl(points, flows, max_gap_days=DEFAULT_MAX_GAP_DAYS)
        headline = DayChangeView.of(
            daily,
            None if flow_missing else all_flows,
            tickers=tickers,
            old_prices=old_prices,
            currency=history_currency,
        )
        if headline is not None:
            # the 1d row is the headline, to the last digit
            pnl_rows = [_as_headline(r, headline) if r.period == "1d" else r for r in pnl_rows]
        if flow_missing:
            pnl_rows = [
                r.model_copy(update={"gain": None, "twr": None, "twr_label": None})
                for r in pnl_rows
            ]
        bench_closes, bench_currency = self._benchmark(bench, points)
        pnl_rows = with_benchmark(pnl_rows, bench_closes)
        money_weighted = None if flow_missing else finite(mwr(points, flows))
        if book.uncovered:
            notes.append(
                f"{_count(len(book.uncovered), 'holding has', 'holdings have')} no matching "
                "ticker. Their value counts, but they get no risk figures or signals."
            )
        return InsightsView(
            portfolio_id=portfolio_id,
            taken_at=loaded.taken_at,
            source=loaded.source,
            currency=book.base_currency,
            history_currency=history_currency,
            cash=book.cash,
            total_value=book.total_value,
            allocation=AllocationView(
                asset_class=allocation(book, "asset_class"),
                sector=allocation(book, "sector"),
                currency=allocation(book, "currency"),
                ticker=allocation(book, "ticker"),
            ),
            exposure=exposure(book, betas=betas, benchmark=bench),
            pnl=pnl_rows,
            day_change=headline,
            risk=RiskView(
                history=None if flow_missing else realized_risk(points, flows),
                flow_fx_missing=flow_missing or None,
                holdings=self._holdings_risk(book, returns),
                concentration=concentration(book),
                returns_as_of=returns_as_of,
            ),
            uncovered=[h.symbol for h in book.uncovered],
            unpriced=[h.symbol for h in book.unpriced],
            unconverted=[h.symbol for h in book.unconverted],
            notes=notes,
            total_value_base=None if loaded.fx_missing else book.total_value,
            fx_missing=fx_missing,
            fx_as_of=loaded.fx_as_of,
            fx_stale_day=loaded.fx_stale_day,
            stale_day=_stale_day(
                today,
                tickers,
                _day(loaded.taken_at),
                headline.day if headline is not None else None,
                returns_as_of if tickers else None,
                old_prices,
            ),
            returns=[] if flow_missing else return_figures(points, flows),
            benchmark=bench if bench_closes else None,
            benchmark_currency=bench_currency,
            mwr=money_weighted,
            mwr_annualized=None if money_weighted is None else mwr_is_annualized(points),
            enough_history=len(points) >= 2,
            net_flows=net_flows(points, flows),
            unconfirmed_inflows=[
                UnconfirmedInflow(day=f.day, amount=f.amount, currency=book.base_currency)
                for f in unconfirmed(points, flows)
            ],
            monthly_returns=[] if flow_missing else monthly_returns(points, flows),
            series=current.kind,
            series_start=current.start,
            past_series=past,
        )

    def _benchmark(
        self, ticker: str, points: Sequence[tuple[date, float]]
    ) -> tuple[list[tuple[date, float]], str | None]:
        """The benchmark's closes over the portfolio's own dates, and its
        currency (none without closes)."""
        if len(points) < 2:
            return [], None
        with self._ctx.lake() as lake:
            closes = benchmark_closes(lake, ticker, points[0][0], points[-1][0])
            if not closes:
                return [], None
            df = lake.sql("SELECT currency FROM instruments WHERE id = ?", [ticker])
        return closes, _text(df["currency"].iloc[0]) if not df.empty else None

    def look_through(
        self, portfolio_id: str, *, top: int = 20, as_of: date | None = None
    ) -> LookThroughView:
        """Sector, country and single-name exposure of one portfolio with
        its funds split by their latest holdings known on ``as_of``
        (default today)."""
        from stonks.funds import STALE_LIST_DAYS, load_fund_snapshots

        day = as_of or datetime.now(UTC).date()
        loaded = self._load(portfolio_id)
        book = loaded.book
        tickers = sorted({h.ticker for h in book.priced if h.ticker})
        with self._ctx.lake() as lake:
            funds = load_fund_snapshots(lake, tickers, day)
            direct = [t for t in tickers if t not in funds]
            df = (
                lake.sql(
                    "SELECT id, name, country_iso, security_type FROM instruments"
                    " WHERE id = ANY(?)",
                    [direct],
                )
                if direct
                else pd.DataFrame(columns=["id", "name", "country_iso", "security_type"])
            )
        rows = df.to_dict("records")
        plain_funds = {
            str(r["id"]) for r in rows if (_text(r["security_type"]) or "") in ("etf", "fund")
        }
        without_list = sorted({h.symbol for h in book.priced if h.ticker in plain_funds})
        countries = {str(r["id"]): (_text(r["country_iso"]) or "").upper() or None for r in rows}
        names = {str(r["id"]): _text(r["name"]) for r in rows}
        result = look_through(book, funds, countries=countries, names=names, top=top, as_of=day)
        notes: list[str] = []
        if loaded.fx_missing:
            notes.append(_left_out_note(loaded))
        stale = [f.fund for f in result.funds if f.stale]
        if stale:
            notes.append(
                f"The holdings list of {', '.join(stale)} is more than {STALE_LIST_DAYS} days old, "
                "so it may hold other names now."
            )
        if not funds:
            notes.append(
                "No fund in this portfolio has a holdings list yet, so this matches the "
                "plain allocation."
            )
        if result.fund_value and result.listed_fund_value < result.fund_value:
            share = 1.0 - result.listed_fund_value / result.fund_value
            notes.append(
                f"{share:.0%} of your fund value is in holdings the lists leave out, "
                "shown as Not in the fund list."
            )
        unmatched = [
            NotLookedThroughView(symbol=h.symbol, value=float(h.market_value or 0.0))
            for h in book.priced
            if h.ticker is None
        ]
        if unmatched:
            n = len(unmatched)
            notes.append(
                "1 holding has no matching ticker, so it is not looked through. "
                "Its value counts as one name."
                if n == 1
                else f"{n} holdings have no matching ticker, so they are not looked through. "
                "Their value counts, one name each."
            )
        return LookThroughView(
            portfolio_id=portfolio_id,
            as_of=day,
            currency=book.base_currency,
            total_value=book.total_value,
            look_through=result,
            funds_without_list=without_list,
            not_looked_through=sorted(unmatched, key=lambda u: (-abs(u.value), u.symbol)),
            unpriced=[h.symbol for h in book.unpriced],
            unconverted=[h.symbol for h in book.unconverted],
            fx_stale_day=loaded.fx_stale_day,
            notes=notes,
        )

    def agreement(self, portfolio_id: str) -> AgreementView:
        """For each holding, what every active strategy's latest signal says."""
        book = self._load(portfolio_id).book
        tickers = sorted({h.ticker for h in book.holdings if h.ticker})
        strategies: dict[str, Any] = {}
        skipped: list[str] = []
        with self._ctx.registry() as registry:
            for handle in registry.list_all(status="active"):
                try:
                    strategies[handle.id] = registry.load(handle.id)
                except Exception as exc:  # a broken strategy must not break the page
                    _log.warning("insights.strategy_load_failed", strategy_id=handle.id,
                                 error=str(exc))  # fmt: skip
                    skipped.append(handle.id)
        with self._ctx.lake() as lake:
            as_of = self._last_price_day(lake, tickers)
            # one view for every strategy, so each series is read once and
            # nothing after the day shown is seen. It lists every name, as a
            # holding need not be in the daily run's universe.
            view = lake
            if as_of is not None:
                session = PitSession(lake, listed=WHOLE_LAKE)
                view = session.at(as_of, decision_interval=Interval.DAY_1)
            with decision_interval(Interval.DAY_1):
                rows = strategy_agreement(book, strategies, as_of, view)
        return AgreementView(
            portfolio_id=portfolio_id,
            as_of=as_of,
            strategies=list(strategies),
            skipped=skipped,
            holdings=rows,
        )

    def behaviour(self, portfolio_id: str, *, since: date | None = None) -> BehaviourView:
        """The behaviour report of the portfolio's manual and synced trades."""
        # every fill, so a lot opened before ``since`` still pairs with its exit
        fills, unmatched = self._behaviour_fills(portfolio_id)
        stance = self._stance_at_entry(sorted({f.ticker for f in fills}))
        report = behaviour_report(
            fills, stance=stance, since=since, splits=self._splits({f.ticker for f in fills})
        )

        def bucket(b: Any) -> BehaviourBucketView:
            return BehaviourBucketView(
                label=b.label, trades=b.trades, pnl=b.pnl, win_rate=b.win_rate
            )

        return BehaviourView(
            portfolio_id=portfolio_id,
            since=since,
            trades=report.trades,
            open_positions=report.open_positions,
            unmatched_trades=len(unmatched),
            unmatched_symbols=sorted(set(unmatched)),
            win_rate=report.win_rate,
            min_rate_trades=report.min_rate_trades,
            currency=shared_currency(
                self._ctx,
                {f.ticker for f in fills},
                default=self._portfolio.base_currency(portfolio_id),
            ),
            total_pnl=report.total_pnl,
            avg_win=report.avg_win,
            avg_loss=report.avg_loss,
            by_holding=[bucket(b) for b in report.by_holding],
            by_weekday=[bucket(b) for b in report.by_weekday],
            disposition=DispositionView(**vars(report.disposition)),
            overtrading=OvertradingView(**vars(report.overtrading)),
            revenge=bucket(report.revenge),
            versus_strategies=[bucket(b) for b in report.versus_strategies],
            against_strategies_cost=report.against_strategies_cost,
            sources=report.sources,
        )

    def _splits(self, tickers: set[str]) -> list[Any]:
        """The lake's stock splits of ``tickers``, for pairing trades."""
        from stonks.core.corporate_actions import Split
        from stonks.store.corporate_actions import LakeCorporateActions

        if not tickers:
            return []
        with self._ctx.lake() as lake:
            actions = LakeCorporateActions(lake).load(sorted(tickers))
        return [e for t in sorted(tickers) for e in actions.for_ticker(t) if isinstance(e, Split)]

    def _behaviour_fills(self, portfolio_id: str) -> tuple[list[BehaviourFill], list[str]]:
        """Manual fills, plus synced broker trades that no Stonks fill of the
        book explains (a strategy's or a manual order sent to that broker).
        Then the symbol of each broker trade with no ticker: left out, and said."""
        with self._ctx.state() as state:
            manual = state.sql(
                f"SELECT f.id, f.ticker, {AS_TRADED}, f.fee, f.filled_at, o.side"
                " FROM fills f JOIN orders o ON o.client_id = f.order_client_id"
                " WHERE f.portfolio_id = ? AND o.origin = 'manual'",
                [portfolio_id],
            )
            from stonks.connections.outside_trades import outside_trades

            outside = outside_trades(state, portfolio_id)
        synced = [t for t in outside if t.ticker]
        unmatched = [t.symbol for t in outside if not t.ticker]
        from stonks.core.instruments import InstrumentBook

        # an option fill's price is per share: a trip counts it per contract
        per_unit = InstrumentBook().multiplier
        out = [
            BehaviourFill(
                id=f"fill:{r['id']}",
                ticker=r["ticker"],
                side=r["side"],
                quantity=float(r["quantity"]),
                price=float(r["price"]) * per_unit(r["ticker"]),
                fee=float(r["fee"] or 0.0),
                filled_at=_utc_time(r["filled_at"]),
                source="manual",
            )
            for r in manual
        ]
        for t in synced:
            ticker = str(t.ticker)
            out.append(
                BehaviourFill(
                    id=f"activity:{t.activity_id}",
                    ticker=ticker,
                    side=t.side,
                    quantity=t.quantity,
                    price=t.price * per_unit(ticker),
                    fee=t.fee,
                    filled_at=t.traded_at,
                    source="broker",
                )
            )
        return out, unmatched

    def _stance_at_entry(self, tickers: list[str]) -> Any:
        """``(ticker, day, direction) -> stance`` from the stored signals of
        the strategies active on the entry day, read from their logged
        status changes (REQ-BOOKS-INS-7, P12): the mean score of each such
        strategy's latest signal in the week up to the entry. A positive
        mean agrees with a long entry, a negative one with a short entry."""
        by_ticker: dict[str, list[tuple[date, str, float]]] = {}
        current: dict[str, str] = {}
        history: dict[str, list[tuple[date, str | None, str]]] = {}
        if tickers:
            marks = ",".join("?" for _ in tickers)
            with self._ctx.state() as state:
                rows = state.sql(
                    "SELECT s.ticker, s.as_of, s.strategy_id, s.score, st.status FROM signals s"
                    " JOIN strategies st ON st.id = s.strategy_id"
                    f" WHERE s.score IS NOT NULL AND s.ticker IN ({marks})"
                    " ORDER BY s.as_of",
                    tickers,
                )
                current = {str(r["strategy_id"]): str(r["status"]) for r in rows}
                ids = sorted(current)
                changes = (
                    state.sql(
                        "SELECT strategy_id, from_status, to_status, created_at"
                        " FROM status_changes WHERE kind = 'status'"
                        f" AND strategy_id IN ({','.join('?' for _ in ids)})"
                        " ORDER BY created_at, id",
                        ids,
                    )
                    if ids
                    else []
                )
            for r in rows:
                by_ticker.setdefault(r["ticker"], []).append(
                    (date.fromisoformat(str(r["as_of"])[:10]), r["strategy_id"], float(r["score"]))
                )
            for c in changes:
                history.setdefault(str(c["strategy_id"]), []).append(
                    (
                        date.fromisoformat(str(c["created_at"])[:10]),
                        c["from_status"],
                        str(c["to_status"]),
                    )
                )

        def active_on(sid: str, day: date) -> bool:
            """Whether the strategy was active at any time on ``day``: the
            status it began the day with (before its first change, the one
            that change left) or one it changed to that day. With no log
            at all, its status now."""
            log = history.get(sid)
            if not log:
                return current.get(sid) == "active"
            status = log[0][1]
            for changed, _, to_status in log:
                if changed > day:
                    break
                if changed == day and "active" in (status, to_status):
                    return True
                status = to_status
            return status == "active"

        def stance(ticker: str, day: date, direction: int) -> Literal["with", "against", "no_view"]:
            start = day - timedelta(days=7)
            latest = {
                sid: score
                for as_of, sid, score in by_ticker.get(ticker, [])
                if start <= as_of <= day and active_on(sid, day)
            }
            if not latest:
                return "no_view"
            mean = sum(latest.values()) / len(latest)
            if abs(mean) <= 1e-12:
                return "no_view"
            return "with" if (mean > 0) == (direction > 0) else "against"

        return stance

    # ---- admins ----------------------------------------------------------------

    def totals(self, principal: Principal, *, ip: str | None = None) -> InsightsTotalsView:
        """Asset-class allocation and exposure summed over every active book.
        Every read is audited (REQ-ACCT-TEN-7)."""
        require(principal, Permission.PORTFOLIO_TOTALS)
        with self._ctx.state() as state:
            rows = state.sql(TOTALS_PORTFOLIOS_SQL)
            trading = self._portfolio.book_trading(state, [r["id"] for r in rows])
            AuditLog(state).record_admin_read(
                principal.actor, "insights_totals", target_kind="portfolio", ip=ip
            )
        owners = {str(r["owner_id"]) for r in rows}
        hidden = totals_suppressed(owners, principal.user_id)
        loaded = {} if hidden else self._load_many([r["id"] for r in rows])
        split = self._portfolio.split_totals(
            [
                BookMoney(
                    trading=trading.get(pid, "paper"),
                    currency=one.book.base_currency,
                    cash=one.book.cash,
                    total_value=one.book.total_value,
                )
                for pid, one in loaded.items()
            ]
        )
        combined = _combined([one.book for one in loaded.values()], split)
        return InsightsTotalsView(
            portfolios=len(rows),
            owners=len(owners),
            currency=split.currency,
            paper=split.paper,
            live=split.live,
            fx_missing=sorted(
                {*split.fx_missing, *(c for one in loaded.values() for c in one.fx_missing)}
            ),
            fx_date=split.fx_date,
            fx_stale_day=day_range(
                [split.fx_stale_day, *(one.fx_stale_day for one in loaded.values())]
            )[0],
            asset_class=[] if hidden else allocation(combined, "asset_class"),
            exposure=exposure(combined, betas={}, benchmark=None),
            suppressed=hidden,
        )

    # ---- loading ---------------------------------------------------------------

    def book(self, portfolio_id: str) -> Book:
        """The portfolio's latest cash and holdings, valued in its currency."""
        return self._load(portfolio_id).book

    def _load(self, portfolio_id: str) -> _Loaded:
        return self._load_many([portfolio_id])[portfolio_id]

    def _load_many(self, portfolio_ids: Sequence[str]) -> dict[str, _Loaded]:
        """The latest book of each portfolio. The snapshots come from one
        read of the state, and the prices, the instruments and the rates from
        one read of the lake for all their holdings together."""
        ids = json.dumps(list(portfolio_ids))
        with self._ctx.state() as state:
            bases = dict.fromkeys(portfolio_ids, DEFAULT_CURRENCY) | {
                r["id"]: str(r["base_currency"] or DEFAULT_CURRENCY).upper()
                for r in state.sql(
                    "SELECT id, base_currency FROM portfolios"
                    " WHERE id IN (SELECT value FROM json_each(?))",
                    [ids],
                )
            }
            snaps = {
                r["portfolio_id"]: r
                for r in state.sql(
                    "SELECT id, portfolio_id, taken_at, cash, source, positions_json"
                    " FROM portfolio_snapshots WHERE id IN (SELECT MAX(id) FROM"
                    " portfolio_snapshots WHERE portfolio_id IN (SELECT value FROM json_each(?))"
                    " GROUP BY portfolio_id)",
                    [ids],
                )
            }
            broker_rows: dict[str, list[Any]] = {}
            for r in state.sql(
                "SELECT s.portfolio_id, b.raw_symbol, b.ticker, b.quantity, b.price,"
                " b.market_value, b.currency"
                " FROM broker_positions b JOIN portfolio_snapshots s ON s.id = b.snapshot_id"
                " WHERE s.source = 'sync' AND s.id IN (SELECT value FROM json_each(?))"
                " ORDER BY b.raw_symbol",
                [json.dumps([r["id"] for r in snaps.values()])],
            ):
                broker_rows.setdefault(r["portfolio_id"], []).append(r)
        held: dict[str, dict[str, float]] = {
            pid: json.loads(snap["positions_json"])
            for pid, snap in snaps.items()
            if pid not in broker_rows
        }
        to_mark = {t for positions in held.values() for t in positions}
        to_mark |= {r["ticker"] for rows in broker_rows.values() for r in rows if _bare(r)}
        books: dict[str, list[Holding]] = {}
        fx = FxRates([])
        if broker_rows or any(held.values()):  # cash alone needs no lake
            with self._ctx.lake() as lake:
                marks = self._portfolio.held_marks(lake, sorted(to_mark))
                books = {pid: _marked(positions, marks) for pid, positions in held.items()}
                for pid, rows in broker_rows.items():
                    books[pid] = self._broker_holdings(rows, marks)
                books = self._enrich(lake, books)
                fx = self._rates(lake, books, bases)
        out: dict[str, _Loaded] = {}
        for pid in portfolio_ids:
            snap = snaps.get(pid)
            if snap is None:
                cash = self._portfolio.current(pid).cash
                empty = Book(cash=cash, holdings=(), base_currency=bases[pid])
                out[pid] = _Loaded(empty, None, None)
                continue
            source: Source = "sync" if snap["source"] == "sync" else "tick"
            book = Book(float(snap["cash"]), tuple(books.get(pid, ())), bases[pid])
            taken_at = datetime.fromisoformat(snap["taken_at"])
            out[pid] = self._in_base(_Loaded(book, taken_at, source), fx)
        return out

    @staticmethod
    def _rates(
        lake: Any, books: Mapping[str, Sequence[Holding]], bases: Mapping[str, str]
    ) -> FxRates:
        """The rates that turn every priced holding into its book's base
        currency."""
        needed: set[str] = set()
        for pid, holdings in books.items():
            codes = {major_unit(h.currency)[0] for h in holdings if h.priced}
            foreign = {c for c in codes if c and c != bases[pid]}
            if foreign:
                needed |= {*foreign, bases[pid]}
        return load_fx_rates(lake, needed) if needed else FxRates([])

    @staticmethod
    def _in_base(loaded: _Loaded, rates: FxRates) -> _Loaded:
        """``loaded`` with every holding's value in the book's base currency
        at the latest stored FX rate (roadmap 20.5), and in its own beside
        it. Cash is in the base currency already. A holding whose currency
        has no rate keeps only its own value, so no sum counts it."""
        base = loaded.book.base_currency
        today = SYSTEM_CLOCK.now().date()
        fx = RatesUsed(rates)
        missing: set[str] = set()
        holdings: list[Holding] = []
        for h in loaded.book.holdings:
            code, scale = major_unit(h.currency)
            local = None if h.market_value is None else h.market_value * scale
            value = local
            if local is not None and code and code != base:
                value = fx.convert(local, code, base, today)
                if value is None:
                    missing.add(code)
            holdings.append(
                replace(
                    h,
                    price=None if h.price is None else h.price * scale,
                    market_value=value,
                    local_value=local,
                    currency=code,
                )
            )
        return replace(
            loaded,
            book=replace(loaded.book, holdings=tuple(holdings)),
            fx_missing=sorted(missing),
            fx_as_of=fx.first,
            fx_stale_day=fx.stale,
        )

    @staticmethod
    def _broker_holdings(rows: Sequence[Any], marks: HeldMarks) -> list[Holding]:
        out: list[Holding] = []
        for r in rows:
            qty = float(r["quantity"])
            price, value = r["price"], r["market_value"]
            currency = r["currency"] or None
            if _bare(r) and r["ticker"] in marks.closes:
                price = marks.closes[r["ticker"]][0]
                currency = marks.currencies.get(r["ticker"]) or currency
            if value is None and price is not None:
                value = qty * float(price)
            out.append(
                Holding(
                    symbol=r["ticker"] or r["raw_symbol"],
                    ticker=r["ticker"],
                    quantity=qty,
                    price=None if price is None else float(price),
                    market_value=None if value is None else float(value),
                    currency=currency,
                )
            )
        return out

    @staticmethod
    def _enrich(lake: Any, books: Mapping[str, list[Holding]]) -> dict[str, list[Holding]]:
        tickers = {h.ticker for holdings in books.values() for h in holdings if h.ticker}
        if not tickers:
            return dict(books)
        df = lake.sql(
            "SELECT id, asset_class, sector, currency FROM instruments WHERE id = ANY(?)",
            [sorted(tickers)],
        )
        info: dict[str, dict[str, Any]] = {r["id"]: r for r in df.to_dict("records")}

        def known(h: Holding) -> Holding:
            meta = info.get(h.ticker) if h.ticker else None
            if meta is None:
                return h
            return replace(
                h,
                asset_class=_text(meta["asset_class"]),
                sector=_text(meta["sector"]),
                currency=h.currency or _text(meta["currency"]),
            )

        return {pid: [known(h) for h in holdings] for pid, holdings in books.items()}

    @staticmethod
    def _last_price_day(lake: Any, tickers: list[str]) -> date | None:
        if not tickers:
            return None
        df = lake.sql(
            f"SELECT max(date) AS d FROM {prices_relation(lake, tickers)} WHERE ticker = ANY(?)",
            [tickers],
        )
        value = df["d"].iloc[0] if not df.empty else None
        return _day(value)

    def _returns(self, tickers: list[str]) -> pd.DataFrame:
        """Daily returns (adjusted closes) of ``tickers`` over the lookback
        window ending at their latest price: one column per ticker."""
        with self._ctx.lake() as lake:
            end = self._last_price_day(lake, tickers)
            if end is None:
                return pd.DataFrame()
            closes = adjusted_closes(lake, tickers, end - timedelta(days=LOOKBACK_DAYS - 1), end)
        return daily_returns(closes)

    @staticmethod
    def _betas(
        book: Book, returns: pd.DataFrame, bench: str, notes: list[str]
    ) -> dict[str, float | None]:
        if bench not in returns.columns:
            notes.append(f"No prices for the benchmark {bench} yet, so there is no beta.")
            return {}
        out: dict[str, float | None] = {}
        for h in book.priced:
            if h.ticker is None or h.ticker not in returns.columns:
                continue
            if h.ticker == bench:
                out[h.symbol] = 1.0
                continue
            pair = returns[[h.ticker, bench]].dropna()
            out[h.symbol] = beta(pair[h.ticker].tolist(), pair[bench].tolist())
        return out

    @staticmethod
    def _holdings_risk(book: Book, returns: pd.DataFrame) -> RiskStats | None:
        total = book.total_value
        if returns.empty or total <= 0:
            return None
        weights = {
            h.ticker: (h.market_value or 0.0) / total
            for h in book.priced
            if h.ticker and h.ticker in returns.columns
        }
        if not weights:
            return None
        frame = returns[list(weights)].dropna()
        series = {t: frame[t].tolist() for t in weights}
        return returns_risk(weighted_returns(weights, series))


def _bare(row: Any) -> bool:
    """A broker row with no price at all. It takes Stonks' latest close, in
    the currency of that close. An option has none."""
    ticker = row["ticker"]
    return bool(
        ticker and row["price"] is None and row["market_value"] is None and not is_option_id(ticker)
    )


def _marked(positions: Mapping[str, float], marks: HeldMarks) -> list[Holding]:
    """A snapshot's positions at their latest marks."""
    out: list[Holding] = []
    for ticker in sorted(positions):
        quantity = float(positions[ticker])
        price, _ = marks.closes.get(ticker, (None, None))
        units = quantity * marks.multipliers.get(ticker, 1.0)
        value = None if price is None else units * price
        currency = marks.currencies.get(ticker)
        out.append(Holding(ticker, ticker, quantity, price, value, currency=currency))
    return out


def _combined(books: Sequence[Book], split: SplitTotals) -> Book:
    """One book of all ``books`` in the totals currency, at the rates the
    sums used. A book with no rate is in neither."""
    cash = 0.0
    holdings: list[Holding] = []
    for book in books:
        rate = split.rates.get(book.base_currency)
        if rate is None:
            continue
        cash += book.cash * rate
        holdings.extend(
            replace(h, market_value=(h.market_value or 0.0) * rate) for h in book.priced
        )
    return Book(cash=cash, holdings=tuple(holdings), base_currency=split.currency)


def return_segments(state: Any, portfolio_id: str) -> list[Segment]:
    """The portfolio's return series from its live stage changes."""
    from stonks.production.live.stages import stage_history

    events = [
        StageEvent(_utc_time(c.created_at).date(), c.from_stage, c.to_stage)
        for c in stage_history(state, portfolio_id, limit=10_000)
    ]
    return stage_segments(events)


def benchmark_closes(lake: Any, ticker: str, start: date, end: date) -> list[tuple[date, float]]:
    """``ticker``'s adjusted closes that can stand for any day of
    ``[start, end]``, oldest first. Empty for a ticker with no prices."""
    df = lake.sql(
        f"SELECT date, COALESCE(adj_close, close) AS px FROM {prices_relation(lake, [ticker])}"
        " WHERE ticker = ? AND date >= ? AND date <= ? AND COALESCE(adj_close, close) IS NOT NULL"
        " ORDER BY date",
        [ticker, start - timedelta(days=MAX_AGE_DAYS), end],
    )
    out: list[tuple[date, float]] = []
    for when, px in zip(df["date"], df["px"], strict=True):
        day = _day(when)
        if day is not None:
            out.append((day, float(px)))
    return out


def _as_headline(row: PeriodPnl, headline: DayChangeView) -> PeriodPnl:
    made, moved = headline.change, headline.net_flows + row.unconfirmed_flows
    return row.model_copy(
        update={
            "gain": made,
            "change": row.change if made is None else made + moved,
            "change_pct": row.change_pct if made is None or moved else headline.change_pct,
        }
    )


def _flows_in(segment: Segment, flows: Sequence[Flow]) -> list[Flow]:
    return [
        f
        for f in flows
        if (segment.start is None or f.day >= segment.start)
        and (segment.end is None or f.day <= segment.end)
    ]


def _past_series(
    segment: Segment,
    history: Sequence[tuple[date, float]],
    flows: Sequence[Flow],
    flow_missing: bool,
) -> PastSeriesView:
    points = segment.points(history)
    seg_flows = _flows_in(segment, flows)
    assert segment.end is not None
    value = None if flow_missing else finite(twr(points, seg_flows))
    return PastSeriesView(
        kind=segment.kind,
        start=segment.start,
        end=segment.end,
        start_value=points[0][1] if points else None,
        end_value=points[-1][1] if points else None,
        twr=value,
        twr_label=None if value is None else return_label("TWR", points[0][0], points[-1][0]),
        monthly_returns=[] if flow_missing else monthly_returns(points, seg_flows),
    )


def _left_out_note(loaded: _Loaded) -> str:
    return (
        f"{', '.join(loaded.fx_missing)} holdings are left out of the "
        f"{loaded.book.base_currency} total until an exchange rate is loaded."
    )


def _count(n: int, one: str, many: str) -> str:
    """``"1 holding has"`` or ``"3 holdings have"``."""
    return f"{n} {one if n == 1 else many}"


def _utc_time(value: str) -> datetime:
    """A fill time or a trade day (at 16:00 UTC, after the US close) in UTC."""
    raw = str(value)
    if len(raw) <= 10:
        return datetime.fromisoformat(raw[:10]).replace(hour=16, tzinfo=UTC)
    parsed = datetime.fromisoformat(raw)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _stale_day(today: date, tickers: Sequence[str], *days: date | None) -> date | None:
    """The oldest of ``days`` older than one trading day of ``tickers`` on
    ``today``."""
    old = (d for d in days if d is not None and stale_as_of(d, today, tickers))
    return min(old, default=None)


def _day(value: Any) -> date | None:
    """A price day from a DuckDB or pandas value; ``None`` for a missing one."""
    if value is None or pd.isna(value):
        return None
    if not isinstance(value, date):
        value = pd.Timestamp(value).to_pydatetime()
    if isinstance(value, datetime):  # pandas Timestamps are datetimes too
        return value.date()
    return value if isinstance(value, date) else None


def _text(value: Any) -> str | None:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    text = str(value)
    return text or None
