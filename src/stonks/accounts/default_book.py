"""The default book follows the strategies its owner approves (roadmap 15.5
follow-up).

A strategy that the owner of ``pf_default`` approves gets a ``pf_default``
subscription when it has none, always in ``paper``, at every broker
(REQ-STRAT-GATE-18, owner decision STRAT2). Anyone else's approval changes
nothing here: approving never starts trading for another person (S10).
Switching that follow to approve or auto is a separate step by the portfolio
owner, through the auto checklist, and is audited like any other mode
change. SQLite migration 022 did the same once for the
strategies that were already active.

The row is audited as ``service:system``. A subscription the owner already
has (in any mode, enabled or not) is left alone, so a strategy the owner
turned off for the default book stays off. One the system turned off (the
tick ends a retired strategy's subscription once it is flat) is turned
back on.
"""

from __future__ import annotations

import uuid

from stonks.accounts.audit import AuditLog, iso_now
from stonks.accounts.models import DEFAULT_PORTFOLIO_ID, Mode
from stonks.store.state import SqliteState

#: Written to the audit row of every default subscription.
SYSTEM_ACTOR = "service:system"


def ensure_default_subscription(
    state: SqliteState, strategy_id: str, *, approved_by: str | None = None
) -> str | None:
    """Subscribe ``pf_default`` to ``strategy_id`` in paper unless it
    already has a subscription to it. ``approved_by`` is the user who
    approved the strategy: only the portfolio's own owner makes it follow
    (``None`` skips that check). Returns the new id, or ``None`` when
    nothing was written (a subscription exists, somebody else approved, or
    ``pf_default`` does not exist, or a fixed mix plan runs it)."""
    mode = Mode.PAPER
    with state.transaction():
        owner = state.sql(
            "SELECT owner_id FROM portfolios WHERE id = ? AND status = 'active'",
            [DEFAULT_PORTFOLIO_ID],
        )
        if not owner or approved_by not in (None, owner[0]["owner_id"]):
            return None
        from stonks.plans.guard import mix_plan_on

        if mix_plan_on(state, DEFAULT_PORTFOLIO_ID) is not None:
            return None  # a fixed mix plan runs it (REQ-LEAD-PLAN-9)
        exists = state.sql(
            "SELECT id, enabled FROM subscriptions WHERE portfolio_id = ? AND strategy_id = ?",
            [DEFAULT_PORTFOLIO_ID, strategy_id],
        )
        if exists:
            row = exists[0]
            if not row["enabled"] and _system_ended(state, row["id"]):
                # the tick ended it when the strategy retired (BE-18); a
                # promotion follows the strategy again, as before
                _reenable(state, row["id"])
                return row["id"]
            return None
        sub_id = f"sub_{uuid.uuid4().hex[:12]}"
        now = iso_now()
        state.execute(
            "INSERT INTO subscriptions (id, user_id, strategy_id, portfolio_id, mode, weight,"
            " risk_overrides_json, created_at, updated_at) VALUES (?, ?, ?, ?, ?, 1.0, '{}', ?, ?)",
            [sub_id, owner[0]["owner_id"], strategy_id, DEFAULT_PORTFOLIO_ID, mode.value, now, now],
        )
        AuditLog(state).record(
            SYSTEM_ACTOR,
            "subscription.create",
            "subscription",
            sub_id,
            portfolio_id=DEFAULT_PORTFOLIO_ID,
            details={"strategy_id": strategy_id, "mode": mode.value, "reason": "default_book"},
        )
    return sub_id


def _system_ended(state: SqliteState, sub_id: str) -> bool:
    """The subscription's last enable or disable was the system's."""
    rows = state.sql(
        "SELECT actor FROM audit_log WHERE target_kind = 'subscription' AND target_id = ?"
        " AND action IN ('subscription.enable', 'subscription.disable')"
        " ORDER BY id DESC LIMIT 1",
        [sub_id],
    )
    return bool(rows) and rows[0]["actor"] == SYSTEM_ACTOR


def _reenable(state: SqliteState, sub_id: str) -> None:
    state.execute(
        "UPDATE subscriptions SET enabled = 1, updated_at = ? WHERE id = ?", [iso_now(), sub_id]
    )
    AuditLog(state).record(
        SYSTEM_ACTOR,
        "subscription.enable",
        "subscription",
        sub_id,
        portfolio_id=DEFAULT_PORTFOLIO_ID,
        details={"reason": "default_book"},
    )
