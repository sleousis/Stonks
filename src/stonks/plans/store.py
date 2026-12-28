"""Writing plans (REQ-LEAD-PLAN-1, -7).

Every write is one transaction with its ``audit_log`` row:

- :func:`create_plan` writes the plan and its version 1, which applies from
  the first due date on or after today.
- :func:`change_plan` writes a new version that applies to every date from
  today on that has no row yet, so the next due date is one of the new
  terms and a date of the old schedule is never worked beside it. The old
  versions stay as they were (the table refuses an update), so a date
  already worked keeps the terms it was worked with.
- :func:`set_status` pauses, resumes or ends a plan. Resuming closes the
  dates that passed while it was paused as skipped, so they are never
  bought late or reported as missed.
- :func:`skip_next` skips the next due date only.
"""

from __future__ import annotations

import secrets
from datetime import date, timedelta
from typing import Literal

from stonks.accounts.audit import AuditLog
from stonks.core.clock import SYSTEM_CLOCK, iso_now
from stonks.plans.guard import mix_plan_on
from stonks.plans.runner import (
    PAUSED,
    PlanRow,
    load_plan,
    next_date,
    scheduled_dates,
    versions,
)
from stonks.plans.schedule import next_due
from stonks.plans.terms import MixTarget, PlanTerms
from stonks.store.state import SqliteState

__all__ = ["change_plan", "create_plan", "set_status", "skip_next"]

Action = Literal["pause", "resume", "end"]


def _now() -> str:
    return iso_now(SYSTEM_CLOCK)


def _refuse_second_mix(
    state: SqliteState, portfolio_id: str, terms: PlanTerms, plan_id: str | None = None
) -> None:
    """One fixed mix plan per portfolio (REQ-LEAD-PLAN-9). Checked inside the
    write's transaction, so two taps at once never make two."""
    if not isinstance(terms.target, MixTarget):
        return
    other = mix_plan_on(state, portfolio_id, other_than=plan_id)
    if other is not None:
        raise ValueError(
            f"another fixed mix plan runs this portfolio ({other}); change that plan,"
            " or use a portfolio of its own"
        )


def create_plan(
    state: SqliteState,
    *,
    owner_id: str,
    portfolio_id: str,
    terms: PlanTerms,
    actor: str,
    today: date,
) -> PlanRow:
    plan_id = f"pln_{secrets.token_hex(6)}"
    starts = next_due(terms.first_date, terms.cadence, today)
    now = _now()
    body = terms.to_json()
    with state.transaction():
        _refuse_second_mix(state, portfolio_id, terms)
        state.execute(
            "INSERT INTO invest_plans (id, owner_id, portfolio_id, status, version, terms_json,"
            " created_at, updated_at) VALUES (?, ?, ?, 'active', 1, ?, ?, ?)",
            [plan_id, owner_id, portfolio_id, body, now, now],
        )
        state.execute(
            "INSERT INTO invest_plan_versions (plan_id, version, owner_id, terms_json,"
            " effective_from, changed_by, changed_at) VALUES (?, 1, ?, ?, ?, ?, ?)",
            [plan_id, owner_id, body, starts.isoformat(), actor, now],
        )
        AuditLog(state).record(
            actor,
            "plan.create",
            "plan",
            plan_id,
            portfolio_id=portfolio_id,
            details={"terms": terms.model_dump(mode="json"), "effective_from": starts.isoformat()},
        )
    return load_plan(state, plan_id)


def change_plan(
    state: SqliteState, plan_id: str, terms: PlanTerms, *, actor: str, today: date
) -> PlanRow:
    """A new version for every date from today on that has no row yet. It
    applies from the day after the last worked date, not from its own first
    due date: a plan moved from the 1st to the 15th is not worked on the 1st
    once more, and a first date still ahead can be brought forward.
    A plan keeps its currency: the money its dates carry is in it.
    It keeps how it runs too: what a reminder plan carries and holds is at
    the person's own broker, never on a simulated portfolio."""
    plan = load_plan(state, plan_id)
    if plan.status == "ended":
        raise ValueError("an ended plan cannot change")
    if terms.currency != plan.terms.currency:
        raise ValueError(
            f"a plan keeps its currency ({plan.terms.currency}): end this one and make a new plan"
        )
    if terms.runs_as != plan.terms.runs_as:
        raise ValueError(
            "a plan keeps how it runs, on a simulated portfolio or as reminders: end this one"
            " and make a new plan"
        )
    worked = state.sql(
        "SELECT MAX(due_date) AS d FROM invest_plan_dates WHERE plan_id = ?", [plan_id]
    )[0]["d"]
    starts = today
    if worked is not None:
        starts = max(starts, date.fromisoformat(worked) + timedelta(days=1))
    first = next_due(terms.first_date, terms.cadence, starts)
    version = plan.version + 1
    now = _now()
    body = terms.to_json()
    with state.transaction():
        _refuse_second_mix(state, plan.portfolio_id, terms, plan_id)
        state.execute(
            "INSERT INTO invest_plan_versions (plan_id, version, owner_id, terms_json,"
            " effective_from, changed_by, changed_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            [plan_id, version, plan.owner_id, body, starts.isoformat(), actor, now],
        )
        state.execute(
            "UPDATE invest_plans SET version = ?, terms_json = ?, updated_at = ? WHERE id = ?",
            [version, body, now, plan_id],
        )
        AuditLog(state).record(
            actor,
            "plan.change",
            "plan",
            plan_id,
            portfolio_id=plan.portfolio_id,
            details={
                "version": version,
                "effective_from": starts.isoformat(),
                "next_date": first.isoformat(),
                "before": plan.terms.model_dump(mode="json"),
                "after": terms.model_dump(mode="json"),
            },
        )
    return load_plan(state, plan_id)


def set_status(
    state: SqliteState, plan_id: str, action: Action, *, actor: str, today: date
) -> PlanRow:
    plan = load_plan(state, plan_id)
    if plan.status == "ended":
        raise ValueError("the plan has ended")
    target = {"pause": "paused", "resume": "active", "end": "ended"}[action]
    if action == "pause" and plan.status != "active":
        raise ValueError("only an active plan can pause")
    if action == "resume" and plan.status != "paused":
        raise ValueError("only a paused plan can resume")
    now = _now()
    with state.transaction():
        if action == "resume":
            _close_paused(state, plan, today, now)
        state.execute(
            "UPDATE invest_plans SET status = ?, updated_at = ?, ended_at = ? WHERE id = ?",
            [target, now, now if action == "end" else None, plan_id],
        )
        AuditLog(state).record(
            actor,
            f"plan.{action}",
            "plan",
            plan_id,
            portfolio_id=plan.portfolio_id,
            details={"from": plan.status, "to": target},
        )
    return load_plan(state, plan_id)


def _close_paused(state: SqliteState, plan: PlanRow, today: date, now: str) -> None:
    """Dates before today with no row passed while the plan was paused."""
    yesterday = date.fromordinal(today.toordinal() - 1)
    for due, version in scheduled_dates(versions(state, plan.id), yesterday):
        state.execute(
            "INSERT INTO invest_plan_dates (plan_id, due_date, owner_id, version, state, reason,"
            " work_date, amount, carried_in, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, 'skipped', ?, ?, 0, 0, ?, ?)"
            " ON CONFLICT (plan_id, due_date) DO NOTHING",
            [
                plan.id,
                due.isoformat(),
                plan.owner_id,
                version.version,
                PAUSED,
                today.isoformat(),
                now,
                now,
            ],
        )


def skip_next(state: SqliteState, plan_id: str, *, actor: str, today: date) -> PlanRow:
    """Skip the next due date (only that one)."""
    plan = load_plan(state, plan_id)
    if plan.status == "ended":
        raise ValueError("the plan has ended")
    due = next_date(state, plan, versions(state, plan_id), today)
    if due is None:
        raise ValueError("the plan has no next date")
    now = _now()
    with state.transaction():
        state.execute(
            "UPDATE invest_plans SET skip_date = ?, updated_at = ? WHERE id = ?",
            [due.isoformat(), now, plan_id],
        )
        AuditLog(state).record(
            actor,
            "plan.skip",
            "plan",
            plan_id,
            portfolio_id=plan.portfolio_id,
            details={"due_date": due.isoformat()},
        )
    return load_plan(state, plan_id)
