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
from stonks.app import plan_costs
from stonks.app.context import AppContext
from stonks.app.errors import ConflictError, ValidationError
from stonks.app.plan_actions import AppPlanActions, paper_portfolio_id
from stonks.app.plan_views import (
    PlanBuyLineView,
    PlanDriftView,
    PlanLimitCutView,
    PlanNextView,
    PlanOutcomeView,
    PlanOwnPlanLine,
    PlanOwnPlanView,
    PlanPreviewView,
    PlanRebalanceView,
    PlanReplayPoint,
    PlanReplayView,
    PlanSavingView,
    PlanStartMonthsView,
    PlanStartMonthView,
    PlanWeightView,
    PlanWholeFundView,
    aware,
)
from stonks.connections.base import OwnPlan
from stonks.logging import get_logger
from stonks.plans import runner
from stonks.plans.books import AT_BROKER, PlanBook, plan_book
from stonks.plans.drift import Drift, mix_drift
from stonks.plans.runner import PlanRow
from stonks.plans.schedule import due_date, due_dates, next_due, open_day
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
from stonks.plans.whole_fund import confirmed, only_ticker
from stonks.portfolio.contributions import standing_order_day
from stonks.production.plan_checks import COST_WARNING_SHARE
from stonks.store.state import SqliteState

__all__ = [
    "broker_own_plan",
    "drift_view",
    "next_lines",
    "own_plan_view",
    "plan_rhythm",
    "preview_terms",
    "rebalance",
    "replay",
    "standing_order_by",
    "whole_fund_view",
]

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
    return _with_lines(ctx, actions, terms, book, view, sizing, quotes, today)


def standing_order_by(book: PlanBook, terms: PlanTerms, due: date, actions: Any) -> date | None:
    """The latest day the money of a date should leave the person's bank
    (REQ-LEAD-CASH-1), for a date that spends their own money."""
    if book not in ("own", "real"):
        return None
    return standing_order_day(runner.ready_day(terms, due, actions))


def _with_lines(
    ctx: AppContext,
    actions: AppPlanActions,
    terms: PlanTerms,
    book: PlanBook,
    view: PlanNextView,
    sizing: Sizing,
    quotes: Mapping[str, tuple[float, date]],
    today: date,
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
    buys = {
        ln.ticker: (ln.shares, ln.price)
        for ln in sizing.lines
        if ln.shares > 0 and ln.price is not None
    }
    with ctx.lake() as lake:
        cost = plan_costs.estimate(ctx, lake, terms.currency, buys, today, amount=terms.amount)
    share = (fees + cost.conversion) / terms.amount if terms.amount else None
    return view.model_copy(
        update={
            "lines": lines,
            "estimated_fees": round(fees, 2),
            "conversion_fee": round(cost.conversion, 2),
            "conversions": cost.conversions,
            "minimum_conversion_fee": round(cost.minimum_conversion_fee, 2),
            "conversion_charged": book != "paper",
            "unknown_currencies": list(cost.unknown_currencies),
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
        standing_order_by=standing_order_by(book, terms, due, actions),
    )
    view.next = nxt
    if not isinstance(terms.target, MixTarget):
        return view
    view.whole_fund = whole_fund_view(state, actions, draft, today)
    view.own_plan = own_plan_view(state, actions, draft, today)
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
        view.next = _with_lines(ctx, actions, terms, book, nxt, sizing, quotes, today)
        view.saving = _saving(
            terms, {t: p for t, p in prices.items() if t not in stopped}, held, carried, rules
        )
    except Exception as exc:  # the form still shows the date
        _log.warning("plans.preview.no_prices", error=type(exc).__name__)
        return view
    if services is not None and book == "paper":
        whole = actions.whole_fund(draft, today)
        view.limits = _limits(
            ctx, state, services, account, terms, sizing, prices, today, whole_fund=whole
        )
    return view


# ---- one broad fund, and the broker's own plan -------------------------------------------


def whole_fund_view(
    state: SqliteState, actions: AppPlanActions, plan: PlanRow, today: date
) -> PlanWholeFundView | None:
    """Whether the plan's one fund may be the whole of the portfolio
    (REQ-PORT-RULE-5). ``None`` for any other mix, for a list the person
    buys by hand, and where no cap would cut it."""
    ticker = only_ticker(plan.terms)
    if ticker is None or plan_book(state, plan.portfolio_id, plan.terms) == "own":
        return None
    seen, cap = actions.look_through(plan, ticker, today)
    if cap >= 1.0:
        return None
    said = confirmed(state, plan.id, ticker)
    return PlanWholeFundView(
        ticker=ticker,
        names=seen.names,
        largest=round(seen.largest, 6),
        list_as_of=seen.as_of,
        cap=cap,
        problem=seen.problem,
        confirmed_at=aware(said) if said else None,
    )


#: The broker's own plan is called the better choice for at most this many
#: tickers (REQ-LEAD-BUY-9: one or a few funds) ...
OWN_PLAN_TICKERS = 3
#: ... when whole shares would leave at least this part of the money waiting.
OWN_PLAN_IDLE = 0.2


def own_plan_view(
    state: SqliteState, actions: AppPlanActions, plan: PlanRow, today: date
) -> PlanOwnPlanView | None:
    """What to set up in the broker's own recurring plan, by hand
    (REQ-LEAD-BUY-9). ``None`` where the broker has none."""
    terms = plan.terms
    offer = broker_own_plan(state, plan.portfolio_id)
    if offer is None or not isinstance(terms.target, MixTarget):
        return None
    broker, own = offer
    weights = terms.target.weights
    try:
        rate = actions.rate_into(plan, own.currency, today) or 0.0
    except Exception as exc:  # the steps stand, but nothing is called better
        _log.warning("plans.own_plan.no_rate", error=type(exc).__name__)
        rate = 0.0
    least = own.min_amount * rate
    lines = [
        PlanOwnPlanLine(
            ticker=t,
            amount=round(terms.amount * w, 2),
            currency=terms.currency,
            below_minimum=terms.amount * w < least,
        )
        for t, w in sorted(weights.items(), key=lambda kv: (-kv[1], kv[0]))
    ]
    idle: float | None = None
    try:
        quotes = actions.prices(terms.tickers, today, terms.currency)
        if quotes.keys() >= weights.keys():
            spent = sum(
                math.floor(terms.amount * w / quotes[t][0] + 1e-9) * quotes[t][0]
                for t, w in weights.items()
            )
            idle = max(0.0, 1.0 - spent / terms.amount)
    except Exception as exc:  # the steps stand without it
        _log.warning("plans.own_plan.no_prices", error=type(exc).__name__)
    better = (
        idle is not None
        and idle >= OWN_PLAN_IDLE
        and len(lines) <= OWN_PLAN_TICKERS
        and rate > 0
        and not any(ln.below_minimum for ln in lines)
    )
    return PlanOwnPlanView(
        broker=broker,
        better=better,
        idle_share=round(idle, 4) if idle is not None else None,
        min_amount=own.min_amount,
        min_currency=own.currency,
        clients_of=own.clients_of,
        currency=terms.currency,
        cadence=terms.cadence,
        first_date=next_due(terms.first_date, terms.cadence, today),
        lines=lines,
        running=terms.broker_plan,
    )


def broker_own_plan(state: SqliteState, portfolio_id: str) -> tuple[str, OwnPlan] | None:
    """The name and own plan of the broker the portfolio is linked to."""
    from stonks.connections.registry import provider_classes

    rows = state.sql(
        "SELECT c.provider FROM portfolios p JOIN broker_connections c"
        " ON c.id = p.broker_connection_id WHERE p.id = ?",
        [portfolio_id],
    )
    cls = provider_classes().get(rows[0]["provider"]) if rows else None
    return (cls.display_name, cls.own_plan) if cls is not None and cls.own_plan else None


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
    *,
    whole_fund: str | None,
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
            book,
            buys,
            dict(prices),
            money=terms.amount,
            as_of=today,
            whole_fund=whole_fund,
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
    import pandas as pd

    from stonks.backtest.plan_replay import replay_plan

    terms = plan.terms
    if not isinstance(terms.target, MixTarget):
        raise ValidationError(
            "a plan on a strategy is replayed as a backtest of the strategy, which runs as a job"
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
            plan_rhythm(terms.first_date, first, terms.cadence), terms.cadence, first, last
        )
        if d >= begin
    ]
    if not dues:
        raise ConflictError("no due date falls in this range")
    rules = _page_rules(actions, plan, "paper")
    how = {
        "amount": terms.amount,
        "targets": terms.target.weights,
        "lots": rules.lots,
        "asset_classes": rules.asset_classes,
        "cost_model": rules.cost_model,
    }
    try:
        out = replay_plan(closes, due_dates=dues, benchmark=bench, end=last, **how)
        since = closes.loc[closes.index >= pd.Timestamp(begin)]
        months = _start_months(since, terms, how)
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
        start_months=months,
        notes=notes,
    )


#: Due dates a year.
_PER_YEAR = {"weekly": 52, "monthly": 12, "quarterly": 4}
#: The longest run of each start month, in years.
MAX_START_YEARS = 10


def _start_months(closes: Any, terms: PlanTerms, how: Mapping[str, Any]) -> Any:
    """The worst and best month to have started in (REQ-LEAD-SIM-3): each
    start runs for half the range, in whole years, so every start has the
    same number of dates and at least half the range to start in."""
    from stonks.backtest.plan_replay import start_months

    days = (closes.index[-1] - closes.index[0]).days
    years = min(max(int(days / 365.25 / 2), 1), MAX_START_YEARS)
    n = years * _PER_YEAR[terms.cadence]
    found = start_months(
        closes, schedule=lambda first: [due_date(first, terms.cadence, i) for i in range(n)], **how
    )
    if found.worst is None or found.best is None or len(found.tried) < 2:
        return None

    def view(month: Any) -> PlanStartMonthView:
        return PlanStartMonthView(
            month=month.month,
            money_return=month.money_return,
            lump_sum_better=month.lump_sum_better,
        )

    return PlanStartMonthsView(
        tried=len(found.tried),
        dates=found.dates,
        # one year of dates spans under a year, two years of them over one
        return_is_yearly=years > 1,
        worst=view(found.worst),
        best=view(found.best),
        lump_sum_better=found.lump_sum_better,
        note=found.note,
    )


def plan_rhythm(anchor: date, before: date, cadence: str) -> date:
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
