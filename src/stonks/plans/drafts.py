"""Changes to a plan that wait for the person (REQ-LEAD-EASE-3).

An API token, MCP and the assistant can only propose a change to a plan
about real money: one that orders at a broker, or whose list the person buys
by hand. The proposal is a row of ``invest_plan_drafts``: it does nothing
until its owner applies it in the app, where the change passes every check
and asks for a second factor like one they typed.
"""

from __future__ import annotations

import secrets
import sqlite3
from dataclasses import dataclass
from typing import Literal

from stonks.accounts.audit import AuditLog
from stonks.core.clock import SYSTEM_CLOCK, iso_now
from stonks.plans.runner import PlanRow
from stonks.plans.terms import PlanTerms
from stonks.store.state import SqliteState

__all__ = ["Draft", "DraftAction", "close_draft", "get_draft", "open_drafts", "write_draft"]

DraftAction = Literal["change", "pause", "resume", "skip", "end"]
#: Open drafts one plan may hold, so a loop never fills the page.
MAX_OPEN = 10


@dataclass(frozen=True)
class Draft:
    id: str
    plan_id: str
    action: DraftAction
    terms: PlanTerms | None
    status: Literal["open", "applied", "discarded"]
    created_by: str
    created_at: str


def _of(row: sqlite3.Row) -> Draft:
    return Draft(
        id=row["id"],
        plan_id=row["plan_id"],
        action=row["action"],
        terms=PlanTerms.from_json(row["terms_json"]) if row["terms_json"] else None,
        status=row["status"],
        created_by=row["created_by"],
        created_at=row["created_at"],
    )


def open_drafts(state: SqliteState, plan_id: str) -> list[Draft]:
    rows = state.sql(
        "SELECT * FROM invest_plan_drafts WHERE plan_id = ? AND status = 'open'"
        " ORDER BY created_at, id",
        [plan_id],
    )
    return [_of(r) for r in rows]


def get_draft(state: SqliteState, plan_id: str, draft_id: str) -> Draft:
    rows = state.sql(
        "SELECT * FROM invest_plan_drafts WHERE id = ? AND plan_id = ?", [draft_id, plan_id]
    )
    if not rows:
        raise LookupError(f"no draft {draft_id!r}")
    return _of(rows[0])


def write_draft(
    state: SqliteState,
    plan: PlanRow,
    action: DraftAction,
    terms: PlanTerms | None,
    *,
    created_by: str,
    actor: str,
) -> Draft:
    if (action == "change") != (terms is not None):
        raise ValueError("a change needs the new terms, and only a change takes terms")
    if plan.status == "ended":
        raise ValueError("the plan has ended")
    same = [d for d in open_drafts(state, plan.id) if d.action == action and d.terms == terms]
    if same:
        return same[0]
    if len(open_drafts(state, plan.id)) >= MAX_OPEN:
        raise ValueError(
            f"{MAX_OPEN} changes of this plan already wait. Apply or discard them first"
        )
    draft_id = f"pld_{secrets.token_hex(6)}"
    with state.transaction():
        state.execute(
            "INSERT INTO invest_plan_drafts (id, plan_id, owner_id, action, terms_json,"
            " created_by, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            [
                draft_id,
                plan.id,
                plan.owner_id,
                action,
                terms.to_json() if terms else None,
                created_by,
                iso_now(SYSTEM_CLOCK),
            ],
        )
        AuditLog(state).record(
            actor,
            "plan.draft",
            "plan",
            plan.id,
            portfolio_id=plan.portfolio_id,
            details={"draft": draft_id, "action": action, "by": created_by},
        )
    return get_draft(state, plan.id, draft_id)


def close_draft(
    state: SqliteState,
    plan: PlanRow,
    draft_id: str,
    status: Literal["applied", "discarded"],
    *,
    actor: str,
) -> None:
    """Mark an open draft applied or discarded, once."""
    with state.transaction():
        cur = state.execute(
            "UPDATE invest_plan_drafts SET status = ?, decided_at = ?"
            " WHERE id = ? AND plan_id = ? AND status = 'open'",
            [status, iso_now(SYSTEM_CLOCK), draft_id, plan.id],
        )
        if cur.rowcount != 1:
            raise ValueError("this change was applied or discarded already")
        AuditLog(state).record(
            actor,
            f"plan.draft_{status}",
            "plan",
            plan.id,
            portfolio_id=plan.portfolio_id,
            details={"draft": draft_id},
        )
