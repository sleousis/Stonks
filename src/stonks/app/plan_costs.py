"""What a plan date costs, before and after it (REQ-LEAD-COST-1,
REQ-LEAD-COST-3, REQ-LEAD-COST-4).

Before a date: the trading cost of its buys and the cost of changing money
into the currencies they need, once per currency, in the plan's currency.
After it: what the broker really charged. A conversion's own charge comes
from the broker's commission report, kept with the conversion's audit row
(``broker.fx_conversion``). It is never replaced by the estimate.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from datetime import date
from typing import Any

from stonks.app.context import AppContext
from stonks.app.plan_views import PlanCostDateView, PlanCostView, PlanTotalsView
from stonks.plans import runner
from stonks.plans.books import PlanBook
from stonks.plans.runner import PlanRow
from stonks.portfolio.contributions import ContributionLine, ContributionPlan
from stonks.production.plan_checks import PlanCostEstimate, estimate_plan_cost
from stonks.store.state import SqliteState

__all__ = ["conversion_paid", "cost_view", "date_group", "estimate", "totals_view"]


def date_group(plan_id: str, due: date) -> str:
    """The name of a plan date's buys at a broker: every client id of the
    date starts with it."""
    return f"plan-{plan_id}-{due.isoformat()}"


def estimate(
    ctx: AppContext,
    lake: Any,
    currency: str,
    buys: Mapping[str, tuple[float, float]],
    day: date,
    *,
    amount: float,
) -> PlanCostEstimate:
    """What ``buys`` (ticker to shares and price in ``currency``) should
    cost. ``commission`` is the fees only: the spread is part of the price
    the shares were sized at."""
    from stonks.execution.cost_estimate import OrderCostEstimator
    from stonks.fx import load_fx_rates
    from stonks.fx.units import instrument_currencies

    units = {t: u for t, u in instrument_currencies(lake, set(buys)).items() if u}
    foreign = {u for u in units.values() if u != currency}
    rates = load_fx_rates(lake, foreign | {currency}, end=day) if foreign else None

    def rate(code: str) -> float | None:
        if code == currency:
            return 1.0
        return rates.rate(code, currency, day) if rates is not None else None

    model = OrderCostEstimator.from_settings(ctx.settings)
    lines = []
    for ticker, (shares, price) in buys.items():
        cost = model.estimate(side="buy", quantity=shares, price=price, ticker=ticker)
        per = rate(units.get(ticker, currency)) or 1.0
        fee = cost.fees if cost is not None else 0.0
        lines.append(
            ContributionLine(
                ticker=ticker,
                quantity=shares,
                price=price / per,
                fill_price=price / per,
                fee=fee / per,
            )
        )
    return estimate_plan_cost(
        ContributionPlan(budget=amount, lines=tuple(lines)),
        plan_currency=currency,
        currencies=units,
        rate=rate,
        fx=ctx.settings.brokers.ibkr.orders.fx_conversion,
    )


def conversion_paid(state: SqliteState, plan: PlanRow, due: date) -> float | None:
    """The broker's charge for the date's conversions in the plan's
    currency, or ``None`` while one of them is not reported or is in
    another currency."""
    from stonks.execution.brokers.ibkr.factory import FX_CONVERSION_ACTION

    group = date_group(plan.id, due)
    rows = state.sql(
        "SELECT details_json FROM audit_log WHERE action = ? AND portfolio_id = ?"
        " AND substr(target_id, 1, ?) = ?",
        [FX_CONVERSION_ACTION, plan.portfolio_id, len(group), group],
    )
    done = [
        d for r in rows if (d := json.loads(r["details_json"] or "{}")).get("status") == "filled"
    ]
    if not done:
        return None
    unit = plan.terms.currency
    if any(d.get("commission") is None or d.get("commission_currency") != unit for d in done):
        return None
    return float(sum(float(d["commission"]) for d in done))


def totals_view(state: SqliteState, plan: PlanRow, book: PlanBook) -> PlanTotalsView:
    """The plan's money on its book, to the cent (REQ-LEAD-BUY-4)."""
    t = runner.totals(state, plan.id, book)
    return PlanTotalsView(
        currency=plan.terms.currency,
        deposited=t.deposited / 100,
        invested=t.invested / 100,
        fees=t.fees / 100,
        waiting=t.waiting / 100,
        carried=t.carried / 100,
    )


def cost_view(
    plan: PlanRow, book: PlanBook, dates: Sequence[Mapping[str, Any]], lines: Sequence[Any]
) -> PlanCostView | None:
    """Each finished date's planned cost beside its real one, and the whole
    cost so far as a share of the money put in (REQ-LEAD-COST-4). ``None``
    before the first date that bought something on ``book``."""
    fees: dict[str, float] = {}
    for ln in lines:
        if ln["status"] == "ordered":
            fee = ln["fill_fee"]
        elif ln["status"] in ("done", "changed"):
            fee = ln["entered_fee"]
        else:
            continue
        fees[ln["due_date"]] = fees.get(ln["due_date"], 0.0) + float(fee or 0.0)
    out: list[PlanCostDateView] = []
    put_in = 0.0
    for d in sorted(dates, key=lambda r: str(r["due_date"])):
        if d["book"] != book or d["state"] == "working" or d["due_date"] not in fees:
            continue
        planned = None
        if d["planned_fee"] is not None:
            planned = round(float(d["planned_fee"]) + float(d["planned_conversion"] or 0.0), 2)
        missing = bool(d["planned_conversion"]) and d["conversion_fee"] is None
        real = round(fees[d["due_date"]] + float(d["conversion_fee"] or 0.0), 2)
        put_in += float(d["amount"] or 0.0)
        out.append(
            PlanCostDateView(
                due_date=date.fromisoformat(d["due_date"]),
                planned=planned,
                real=real,
                conversion_unknown=missing,
            )
        )
    if not out:
        return None
    cost = round(sum(d.real for d in out), 2)
    return PlanCostView(
        currency=plan.terms.currency,
        dates=out,
        cost=cost,
        put_in=round(put_in, 2),
        share=cost / put_in if put_in > 0 else None,
        conversion_unknown=any(d.conversion_unknown for d in out),
    )
