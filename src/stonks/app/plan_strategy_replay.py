"""Replaying a plan on a followed strategy (REQ-LEAD-SIM-4).

Such a plan only adds money: the strategy decides what to buy with it. Its
replay is a backtest of the strategy that starts with the first date's
amount and gets the plan's amount on every later due date
(``BacktestRequest.deposits``). It runs as the lab's own backtest job, so
it is a test of the strategy like any other: its window stops at the
practice end, and seeing its result counts as a look
(:mod:`stonks.app.fair_tests`).
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from stonks.app.errors import ConflictError, ValidationError
from stonks.app.fair_tests import Sender
from stonks.app.lab import (
    BacktestRequest,
    BacktestResult,
    Deposit,
    backtest_result,
    counted_backtest,
)
from stonks.app.plan_previews import REPLAY_YEARS, plan_rhythm
from stonks.app.strategies import StrategyRef
from stonks.plans.schedule import due_dates
from stonks.plans.terms import PlanTerms, StrategyTarget

__all__ = ["replay_now", "strategy_replay_request"]


def strategy_replay_request(
    terms: PlanTerms,
    universe: list[str],
    *,
    today: date,
    start: date | None = None,
    end: date | None = None,
    benchmark: str | None = None,
) -> BacktestRequest:
    """The backtest that replays ``terms`` over ``universe``, what the
    strategy can choose from."""
    if not isinstance(terms.target, StrategyTarget):
        raise ValidationError("this plan buys a fixed mix: ask for its replay directly")
    last = min(end or today, today)
    first = start or last - timedelta(days=365 * REPLAY_YEARS)
    if first >= last:
        raise ValidationError("the replay needs a start before its end")
    dues = due_dates(
        plan_rhythm(terms.first_date, first, terms.cadence), terms.cadence, first, last
    )
    if len(dues) < 2:
        raise ConflictError("fewer than two due dates fall in this range")
    if not universe:
        raise ConflictError("there is no price data for what this strategy can buy")
    return BacktestRequest(
        strategy=StrategyRef(strategy_id=terms.target.strategy_id),
        universe=universe,
        start=dues[0],
        end=last,
        initial_cash=terms.amount,
        deposits=[Deposit(day=day, amount=terms.amount) for day in dues[1:]],
        benchmark=benchmark.strip().upper() if benchmark else None,
        account_currency=terms.currency,
    )


def replay_now(context: Any, request: BacktestRequest, *, owner_id: str) -> BacktestResult:
    """Run the replay in this process, for the command line. It counts for
    ``owner_id`` like the job does."""
    from stonks.app.catalog import CatalogService
    from stonks.app.services import default_strategy_sources
    from stonks.app.strategies import StrategyService

    catalog = CatalogService(sources=default_strategy_sources())
    strategy = StrategyService(context, catalog).resolve(request.strategy)
    with context.lake() as lake, context.state() as state:
        ran = counted_backtest(
            context.settings,
            strategy,
            request,
            lake,
            state,
            sender=Sender(owner_id=owner_id),
            strategy_id=request.strategy.strategy_id,
        )
    result = backtest_result(ran.report, ran.interval, ran.request)
    return result.model_copy(update={"checks": ran.check, "summary": ran.summary})
