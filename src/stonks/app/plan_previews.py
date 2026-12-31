"""What a plan would do, before it does it: the next date's list, a plan
that is not saved yet, a full rebalance and a replay over the past.

Everything here runs the code the real date runs
(:func:`stonks.plans.sizing.size_lines`, the risk rules, the rebalancing
planner, :mod:`stonks.backtest.plan_replay`), reads the state and the
lake, and writes nothing.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import replace
from datetime import date, timedelta
from typing import Any

from stonks.accounts import Portfolio as AccountPortfolio
from stonks.app.context import AppContext
from stonks.app.errors import ConflictError, ValidationError
from stonks.app.plan_actions import AppPlanActions, paper_portfolio_id
from stonks.app.plan_views import (
    PlanBuyLineView,
    PlanDriftView,
    PlanLimitCutView,
    PlanNextView,
    PlanOutcomeView,
    PlanPreviewView,
    PlanRebalanceView,
    PlanReplayPoint,
    PlanReplayView,
    PlanSavingView,
    PlanWeightView,
)
from stonks.logging import get_logger
from stonks.plans import runner
from stonks.plans.books import AT_BROKER, PlanBook, plan_book
from stonks.plans.drift import Drift, mix_drift
from stonks.plans.runner import PlanRow
from stonks.plans.schedule import due_dates, next_due, open_day
from stonks.plans.sizing import (
    MAX_SAVING_DATES,
    REASONS,
    BuyRules,
    Sizing,
    dates_to_first_share,
    size_lines,
)
from stonks.plans.stops import open_stops
from stonks.plans.terms import MixTarget, PlanTerms
from stonks.production.plan_checks import COST_WARNING_SHARE
from stonks.store.state import SqliteState

__all__ = ["drift_view", "next_lines", "preview_terms", "rebalance", "replay"]

_log = get_logger("stonks.app.plan_previews")

#: Months per due date, for the saving time.
_MONTHS = {"weekly": 12 / 52, "monthly": 1.0, "quarterly": 3.0}
#: How many points a replay's curve has at most.
MAX_CURVE = 400
#: The replay's default range.
REPLAY_YEARS = 5


def _page_rules(actions: AppPlanActions, plan: PlanRow, book: PlanBook) -> BuyRules:
    """The lots and costs for a page. A page never opens a connection to a
    broker, so a plan at one shows whole shares, as its paper days do."""
    return actions.rules(plan, "paper" if book in AT_BROKER else book, plan.terms.tickers)


# ---- the next date -------------------------------------------------------------------


def next_lines(
    ctx: AppContext,
    state: SqliteState,
    actions: AppPlanActions,
    plan: PlanRow,
    terms: PlanTerms,
    view: PlanNextView,
    today: date,
) -> PlanNextView:
    """The next date with what it would buy at today's prices, on the
    ``terms`` that apply to it (REQ-LEAD-EASE-2). A lake that cannot answer
    leaves the list out."""
    if not isinstance(terms.target, MixTarget):
        return view
    book = plan_book(state, plan.portfolio_id, terms)
    try:
        quotes = actions.prices(terms.tickers, today, terms.currency)
        sizing = size_lines(
            terms.amount + view.carried,
            terms.target.weights,
            {t: q[0] for t, q in quotes.items()},
            runner.holdings(state, plan.id, book),
            amount=terms.amount,
            stopped=open_stops(state, plan.id).keys() & set(terms.tickers),
            reserved=runner.reserved(state, plan.id, book),
            rules=_page_rules(actions, replace(plan, terms=terms), book),
        )
    except Exception as exc:  # the page still shows the date and the amount
        _log.warning("plans.preview.no_prices", plan_id=plan.id, error=type(exc).__name__)
        return view
    return _with_lines(ctx, actions, terms, view, sizing, quotes)


def _with_lines(
    ctx: AppContext,
    actions: AppPlanActions,
    terms: PlanTerms,
    view: PlanNextView,
    sizing: Sizing,
    quotes: Mapping[str, tuple[float, date]],
) -> PlanNextView:
    from stonks.app.order_costs import order_costs

    estimator = order_costs(ctx, terms.tickers, view.trade_date)
    fees = 0.0
    lines: list[PlanBuyLineView] = []
    for line in sizing.lines:
        quote = quotes.get(line.ticker)
        if line.shares > 0:
            cost = estimator.estimate(
                side="buy", quantity=line.shares, price=line.price, ticker=line.ticker
            )
            fees += cost.total if cost is not None else 0.0
        lines.append(
            PlanBuyLineView(
                ticker=line.ticker,
                currency=terms.currency,
                trade_date=open_day(view.due_date, actions.calendar(line.ticker)),
                shares=line.shares,
                money=line.money,
                price=line.price,
                price_date=quote[1] if quote else None,
                reason=REASONS.get(line.reason) if line.reason else None,
                status="open" if line.shares > 0 else "skipped",
                held_back=line.held_back,
            )
        )
    share = fees / terms.amount if terms.amount else None
    return view.model_copy(
        update={
            "lines": lines,
            "estimated_fees": round(fees, 2),
            "fee_share": share,
            "fee_warning": share is not None and share > COST_WARNING_SHARE,
        }
    )


# ---- a plan before it is saved (REQ-LEAD-BUY-5) --------------------------------------------


def preview_terms(
    ctx: AppContext,
    state: SqliteState,
    actions: AppPlanActions,
    services: Any | None,
    account: AccountPortfolio,
    terms: PlanTerms,
    *,
    today: date,
    plan: PlanRow | None,
    problems: list[str],
) -> PlanPreviewView:
    view = PlanPreviewView(problems=problems)
    if services is not None:
        try:
            tickers = (
                terms.tickers
                if isinstance(terms.target, MixTarget)
                else services.buyable.choices(state, terms.target.strategy_id)
            )
            view.buyable = services.buyable.view(state, account.id, tickers)
        except Exception as exc:  # an unknown strategy is a problem already said
            _log.warning("plans.preview.no_buy_check", error=type(exc).__name__)
    draft = PlanRow(
        id=plan.id if plan else "new",
        owner_id=account.owner_id,
        portfolio_id=account.id,
        status="active",
        version=0,
        terms=terms,
        skip_date=None,
    )
    book = plan_book(state, account.id, terms)
    due = next_due(terms.first_date, terms.cadence, today)
    carried = runner.carried(state, plan.id, book) if plan else 0.0
    nxt = PlanNextView(
        due_date=due,
        trade_date=runner.ready_day(terms, due, actions),
        skipped=False,
        currency=terms.currency,
        amount=terms.amount,
        carried=carried,
    )
    view.next = nxt
    if not isinstance(terms.target, MixTarget):
        return view
    held = runner.holdings(state, plan.id, book) if plan else {}
    try:
        quotes = actions.prices(terms.tickers, today, terms.currency)
        prices = {t: q[0] for t, q in quotes.items()}
        rules = _page_rules(actions, draft, book)
        stopped = open_stops(state, plan.id).keys() & set(terms.tickers) if plan else set()
        sizing = size_lines(
            terms.amount + carried,
            terms.target.weights,
            prices,
            held,
            amount=terms.amount,
            stopped=stopped,
            reserved=runner.reserved(state, plan.id, book) if plan else {},
            rules=rules,
        )
        view.next = _with_lines(ctx, actions, terms, nxt, sizing, quotes)
        view.saving = _saving(
            terms, {t: p for t, p in prices.items() if t not in stopped}, held, carried, rules
        )
    except Exception as exc:  # the form still shows the date
        _log.warning("plans.preview.no_prices", error=type(exc).__name__)
        return view
    if services is not None and book == "paper":
        view.limits = _limits(ctx, state, services, account, terms, sizing, prices, today)
    return view


def _saving(
    terms: PlanTerms,
    prices: Mapping[str, float],
    held: Mapping[str, float],
    carried: float,
    rules: BuyRules,
) -> list[PlanSavingView]:
    """About how long until the first share of each ticker that costs more
    than the plan's amount."""
    assert isinstance(terms.target, MixTarget)
    waits = dates_to_first_share(
        terms.amount, terms.target.weights, prices, carried=carried, holdings=held, rules=rules
    )
    return [
        PlanSavingView(
            ticker=ticker,
            price=prices[ticker],
            dates=dates,
            months=max(1, math.ceil(dates * _MONTHS[terms.cadence] - 1e-9)),
            far=dates >= MAX_SAVING_DATES,
        )
        for ticker, dates in waits.items()
        # bought on the first date already (fractions, money carried)
        if dates > 1
    ]


def _limits(
    ctx: AppContext,
    state: SqliteState,
    services: Any,
    account: AccountPortfolio,
    terms: PlanTerms,
    sizing: Sizing,
    prices: Mapping[str, float],
    today: date,
) -> list[PlanLimitCutView]:
    """Each limit of the portfolio that would cut a buy of the first date
    (REQ-LEAD-BUY-3), judged on the book with the plan's money in it."""
    buys = {ln.ticker: ln.shares for ln in sizing.lines if ln.shares > 0}
    if not buys:
        return []
    book = paper_portfolio_id(state, account, create=False)
    if not state.sql("SELECT 1 FROM portfolios WHERE id = ?", [book]):
        return []  # the paper account beside a broker starts with the first date
    try:
        cuts = services.execution.plan_limits(
            book, buys, dict(prices), money=terms.amount, as_of=today
        )
    except Exception as exc:  # a preview: the order meets the rules anyway
        _log.warning("plans.preview.no_limits", error=type(exc).__name__)
        return []
    return [
        PlanLimitCutView(
            ticker=a.ticker,
            rule=a.rule,
            asked=a.original_quantity,
            allowed=a.adjusted_quantity,
            reason=a.reason,
        )
        for a in cuts
    ]


# ---- drift and the full rebalance (REQ-LEAD-BUY-6) -----------------------------------------


def _drift(
    state: SqliteState, actions: AppPlanActions, plan: PlanRow, today: date
) -> tuple[Drift, dict[str, float], dict[str, float]] | None:
    """The drift of what the plan holds, its holdings and the prices."""
    if not isinstance(plan.terms.target, MixTarget):
        return None
    book = plan_book(state, plan.portfolio_id, plan.terms)
    held = runner.holdings(state, plan.id, book)
    if not held:
        return None
    quotes = actions.prices(sorted({*plan.terms.tickers, *held}), today, plan.terms.currency)
    prices = {t: q[0] for t, q in quotes.items()}
    drift = mix_drift(
        plan.terms.target.weights, held, prices, stopped=open_stops(state, plan.id).keys()
    )
    return None if drift is None else (drift, held, prices)


def _drift_view(drift: Drift, band: float, *, suggest: bool) -> PlanDriftView:
    return PlanDriftView(
        largest=round(drift.largest, 6),
        band=band,
        suggest=suggest,
        weights=[
            PlanWeightView(ticker=t, target=round(target, 6), now=round(now, 6))
            for t, (target, now) in sorted(drift.weights.items())
        ],
    )


def drift_view(
    ctx: AppContext, state: SqliteState, actions: AppPlanActions, plan: PlanRow, today: date
) -> PlanDriftView | None:
    """How far the plan is from its mix. A rebalance is suggested only
    outside the band, and only when whole shares can bring it closer."""
    try:
        found = _drift(state, actions, plan, today)
        if found is None:
            return None
        drift, held, prices = found
        band = plan.terms.drift_band
        suggest = drift.outside(band)
        if suggest:
            trades = _by_hand(ctx, state, plan, held, prices, today)
            suggest = trades.sells > 0 and trades.max_drift_after < drift.largest - 1e-9
        return _drift_view(drift, band, suggest=suggest)
    except Exception as exc:  # the page shows the rest
        _log.warning("plans.drift_unread", plan_id=plan.id, error=type(exc).__name__)
        return None


def _by_hand(
    ctx: AppContext,
    state: SqliteState,
    plan: PlanRow,
    held: Mapping[str, float],
    prices: Mapping[str, float],
    today: date,
) -> Any:
    """The planner over what the plan holds and carries, and nothing else."""
    from stonks.app.order_costs import taxed_costs
    from stonks.portfolio.planner import plan_rebalance

    assert isinstance(plan.terms.target, MixTarget)
    stops = open_stops(state, plan.id)
    weights = {t: w for t, w in plan.terms.target.weights.items() if t not in stops}
    total = sum(weights.values())
    book = plan_book(state, plan.portfolio_id, plan.terms)
    kept = sum(runner.reserved(state, plan.id, book).values())
    mine = {t: q for t, q in held.items() if t in weights or t not in stops}
    with ctx.lake() as lake:
        classes: dict[str, Any] = dict(lake.get_asset_classes(sorted({*mine, *weights})))
    return plan_rebalance(
        as_of=today,
        cash=max(0.0, runner.carried(state, plan.id, book) - kept),
        positions=mine,
        prices=dict(prices),
        targets={t: w / total for t, w in weights.items()},
        cost_model=taxed_costs(ctx, ctx.settings.backtest.costs, sorted(weights), today).build(),
        asset_classes=classes,
    )


def rebalance(
    ctx: AppContext,
    state: SqliteState,
    actions: AppPlanActions,
    services: Any | None,
    plan: PlanRow,
    today: date,
) -> PlanRebalanceView:
    """A full rebalance of what the plan holds, with its cost and tax. On a
    portfolio Stonks trades it is the rebalancing planner's own answer, with
    the target weights to open there. For shares you bought at your own
    broker it is the same planner over what you marked."""
    from stonks.app.planner import PlanRequest, _plan_view

    if not isinstance(plan.terms.target, MixTarget):
        raise ValidationError("only a plan on a fixed mix can drift from it")
    found = _drift(state, actions, plan, today)
    if found is None:
        raise ConflictError("the plan holds nothing yet, or a ticker has no price")
    drift, held, prices = found
    view = _drift_view(drift, plan.terms.drift_band, suggest=drift.outside(plan.terms.drift_band))
    trades = _by_hand(ctx, state, plan, held, prices, today)
    book = plan_book(state, plan.portfolio_id, plan.terms)
    if book == "own" or services is None:
        request = PlanRequest(portfolio_id=plan.portfolio_id, source="targets")
        return PlanRebalanceView(
            drift=view, trades=_plan_view(trades, request, None), tax_known=False
        )
    wanted = {
        line.ticker: line.target_quantity * line.price
        for line in trades.lines
        if line.price is not None
    }
    planned, targets = services.execution.rebalance_for_plan(
        plan.portfolio_id, wanted, paper=book == "paper"
    )
    return PlanRebalanceView(drift=view, trades=planned, targets=targets, tax_known=True)


# ---- the past (REQ-LEAD-EASE-3, REQ-LEAD-SIM-1) ---------------------------------------------


def replay(
    ctx: AppContext,
    actions: AppPlanActions,
    plan: PlanRow,
    today: date,
    start: date | None,
    end: date | None,
    benchmark: str | None,
) -> PlanReplayView:
    from stonks.backtest.plan_replay import replay_plan

    terms = plan.terms
    if not isinstance(terms.target, MixTarget):
        raise ValidationError(
            "a plan on a strategy only adds money. Run a backtest of the strategy instead"
        )
    last = min(end or today, today)
    first = start or last - timedelta(days=365 * REPLAY_YEARS)
    if first >= last:
        raise ValidationError("the replay needs a start before its end")
    bench = benchmark.strip().upper() if benchmark else None
    names = set(terms.target.weights)
    if bench:
        names.add(bench)
    tickers = sorted(names)
    closes = _closes(ctx, tickers, terms.currency, first, last)
    missing = [t for t in tickers if t not in closes.columns or closes[t].dropna().empty]
    if missing:
        raise ConflictError(f"no prices to replay for {', '.join(missing[:5])}")
    begin = max(closes[t].first_valid_index().date() for t in terms.target.weights)
    # the plan's own rhythm: its day of the month, from the start of the range
    dues = [
        d
        for d in due_dates(
            _rhythm(terms.first_date, first, terms.cadence), terms.cadence, first, last
        )
        if d >= begin
    ]
    if not dues:
        raise ConflictError("no due date falls in this range")
    rules = _page_rules(actions, plan, "paper")
    try:
        out = replay_plan(
            closes,
            due_dates=dues,
            amount=terms.amount,
            targets=terms.target.weights,
            lots=rules.lots,
            asset_classes=rules.asset_classes,
            cost_model=rules.cost_model,
            benchmark=bench,
            end=last,
        )
    except ValueError as exc:
        raise ValidationError(str(exc)) from None
    notes = [
        "Past prices, with splits and dividends counted in. The past does not say what comes next."
    ]
    if begin > first:
        notes.append(
            f"The first date is {dues[0].isoformat()}, when every ticker of the mix had a price."
        )
    return PlanReplayView(
        start=dues[0],
        end=last,
        dates=len(out.dates),
        currency=terms.currency,
        invested=float(out.invested),
        fees=float(out.fees),
        carried=float(out.carried),
        plan=_outcome(out.plan, terms.currency),
        cash=_outcome(out.cash, terms.currency),
        benchmark=_outcome(out.benchmark, terms.currency) if out.benchmark is not None else None,
        curve=_curve(out, terms.currency),
        notes=notes,
    )


def _rhythm(anchor: date, before: date, cadence: str) -> date:
    """A date of the plan's own rhythm on or before ``before``: whole weeks
    back for a weekly plan, else whole years back, which keep the day of
    the month and the quarter."""
    if cadence == "weekly":
        weeks = max(0, math.ceil((anchor - before).days / 7))
        return anchor - timedelta(days=7 * weeks)
    day = anchor
    while day > before:
        leap = (day.month, day.day) == (2, 29)
        day = day.replace(year=day.year - (4 if leap else 1))
    return day


def _outcome(o: Any, currency: str) -> PlanOutcomeView:
    return PlanOutcomeView(
        name=o.name,
        currency=currency,
        deposited=o.deposited,
        value=o.value,
        money_return=o.money_return,
        return_is_yearly=o.return_is_yearly,
        worst_fall=o.worst_fall,
    )


def _curve(out: Any, currency: str) -> list[PlanReplayPoint]:
    """The value beside the money put in, thinned to :data:`MAX_CURVE` points."""
    paid = sorted((d.traded, d.deposit) for d in out.dates)
    step = max(1, math.ceil(len(out.curve) / MAX_CURVE))
    points = [p for i, p in enumerate(out.curve) if i % step == 0 or i == len(out.curve) - 1]
    rows: list[PlanReplayPoint] = []
    at, put_in = 0, 0.0
    for day, value in points:
        while at < len(paid) and paid[at][0] <= day:
            put_in += paid[at][1]
            at += 1
        rows.append(
            PlanReplayPoint(
                day=day, currency=currency, value=round(value, 2), deposited=round(put_in, 2)
            )
        )
    return rows


def _closes(ctx: AppContext, tickers: list[str], currency: str, start: date, end: date) -> Any:
    """Adjusted closes, one column per ticker, in ``currency`` at each day's rate."""
    import pandas as pd

    from stonks.fx import load_fx_rates
    from stonks.fx.units import instrument_currencies, price_scales
    from stonks.store.bars import prices_relation

    with ctx.lake() as lake:
        df = lake.sql(
            "SELECT ticker, date, COALESCE(adj_close, close) AS close"
            f" FROM {prices_relation(lake, tickers)}"
            " WHERE ticker = ANY(?) AND date BETWEEN ? AND ? AND close IS NOT NULL",
            [tickers, start, end],
        )
        units = instrument_currencies(lake, set(tickers))
        scales = price_scales(lake, tickers)
        foreign = {u for u in units.values() if u != currency}
        rates = load_fx_rates(lake, foreign | {currency}, end=end) if foreign else None
    if df.empty:
        return pd.DataFrame()
    wide = df.pivot_table(index="date", columns="ticker", values="close", aggfunc="last")
    wide.index = pd.to_datetime(wide.index)
    days = [stamp.date() for stamp in pd.DatetimeIndex(wide.index)]
    for ticker in wide.columns:
        wide[ticker] = wide[ticker] * scales.get(ticker, 1.0)
        unit = units.get(ticker)
        if unit is not None and unit != currency and rates is not None:
            wide[ticker] = [
                value * rate if (rate := rates.rate(unit, currency, day)) else math.nan
                for day, value in zip(days, wide[ticker], strict=True)
            ]
    return wide.sort_index()
