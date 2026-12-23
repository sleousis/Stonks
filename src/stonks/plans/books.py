"""Whose money a plan date uses (REQ-LEAD-PLAN-3).

- ``own``: the person buys by hand at their own broker (Remind me).
- ``paper``: a simulated portfolio, or the paper account beside a
  portfolio at a broker (:func:`stonks.accounts.paper.ensure_paper_account`).
- ``broker_paper`` and ``real``: orders at the portfolio's broker. The live
  stage of the portfolio says which: only ``live_small`` and ``live_scale``
  trade real money.

Each worked date keeps its book, so what a plan bought on paper is never
counted as what it holds for real (:func:`stonks.plans.runner.holdings`).

A **paper day** is a session the plan held its mix on paper with no halt of
every order in force. The first gate into real money asks for the same
count from a fixed mix plan as from a follow
(:mod:`stonks.production.live.gates`). It needs no lab test: a fixed mix
claims no edge (decision LEAD4).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Literal

from stonks.plans.terms import PlanTerms
from stonks.store.state import SqliteState

__all__ = [
    "AT_BROKER",
    "MixPlan",
    "PlanBook",
    "mix_plan_running",
    "mix_tickers",
    "paper_days",
    "plan_book",
    "record_paper_day",
    "stage_sends",
]

PlanBook = Literal["own", "paper", "broker_paper", "real"]
#: The books whose buys are orders at the portfolio's broker.
AT_BROKER: frozenset[str] = frozenset({"broker_paper", "real"})


def plan_book(state: SqliteState, portfolio_id: str, terms: PlanTerms) -> PlanBook:
    """The book the plan's next date uses."""
    from stonks.production.live.stages import REAL_MONEY, get_stage

    if terms.acts == "remind":
        return "own"
    if terms.book == "paper":
        return "paper"
    return "real" if get_stage(state, portfolio_id) in REAL_MONEY else "broker_paper"


def stage_sends(state: SqliteState, portfolio_id: str) -> bool:
    """Whether the portfolio's live stage sends orders to its broker."""
    from stonks.production.live.stages import get_stage, stage_index

    return stage_index(get_stage(state, portfolio_id)) >= stage_index("broker_paper")


def paper_days(state: SqliteState, plan_id: str) -> int:
    rows = state.sql(
        "SELECT COUNT(*) AS n FROM invest_plan_paper_days WHERE plan_id = ?", [plan_id]
    )
    return int(rows[0]["n"])


def record_paper_day(state: SqliteState, plan_id: str, owner_id: str, day: date) -> bool:
    """Count ``day`` once, when the plan bought something on paper by then."""
    held = state.sql(
        "SELECT 1 FROM invest_plan_lines l JOIN invest_plan_dates d"
        " ON d.plan_id = l.plan_id AND d.due_date = l.due_date"
        " WHERE l.plan_id = ? AND l.status = 'ordered' AND d.book = 'paper'"
        " AND d.work_date <= ? LIMIT 1",
        [plan_id, day.isoformat()],
    )
    if not held:
        return False
    with state.transaction():
        cur = state.execute(
            "INSERT INTO invest_plan_paper_days (plan_id, day, owner_id) VALUES (?, ?, ?)"
            " ON CONFLICT (plan_id, day) DO NOTHING",
            [plan_id, day.isoformat(), owner_id],
        )
    return bool(cur.rowcount)


@dataclass(frozen=True)
class MixPlan:
    """The fixed mix plan that runs a portfolio, for the live gates."""

    plan_id: str
    status: str
    #: It buys by itself or after a yes (a reminder plan sends no order).
    acts: bool
    paper_days: int


def mix_plan_running(state: SqliteState, portfolio_id: str) -> MixPlan | None:
    """The mix plan on ``portfolio_id`` that has not ended, or ``None``.
    ``None`` on a state file from before the plan tables."""
    from stonks.plans.guard import mix_plan_on
    from stonks.plans.runner import load_plan

    if not state.sql("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'invest_plans'"):
        return None
    plan_id = mix_plan_on(state, portfolio_id)
    if plan_id is None:
        return None
    plan = load_plan(state, plan_id)
    return MixPlan(
        plan_id=plan.id,
        status=plan.status,
        acts=plan.terms.acts != "remind",
        paper_days=paper_days(state, plan.id),
    )


def mix_tickers(state: SqliteState, portfolio_id: str) -> list[str]:
    """What the fixed mix plan that runs the portfolio buys (empty without one)."""
    from stonks.plans.runner import load_plan

    plan = mix_plan_running(state, portfolio_id)
    return load_plan(state, plan.plan_id).terms.tickers if plan is not None else []
