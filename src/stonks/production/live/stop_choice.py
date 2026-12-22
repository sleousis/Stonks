"""Protective stops, or the owner's written acceptance of having none
(owner decision EXEC12, REQ-EXEC-DOWN-2).

A portfolio moves to ``live_small`` or higher only when one of the two
stands:

- **Stops on**: the portfolio's own policy, its owner's limits or the system
  turns ``protective_stops`` on for the whole book.
- **Risk accepted**: the owner typed :data:`ACCEPT_PHRASE` under
  :data:`ACCEPT_STATEMENT`. The acceptance is an append-only ``audit_log``
  row (who, when, the words they accepted). It stands until the owner turns
  stops on, which takes it back.

Stonks never turns stops on by itself: both are the owner's own step.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from stonks.accounts.audit import AuditLog
from stonks.accounts.portfolios import PortfolioRepository
from stonks.accounts.scope import Scope
from stonks.accounts.subscriptions import SubscriptionRepository
from stonks.production.live.stages import get_stage
from stonks.production.live.stops import SettingsFor, book_settings
from stonks.store.state import SqliteState

ACCEPT_ACTION = "live.stop_risk_accepted"
STOPS_ON_ACTION = "live.protective_stops_on"
#: What the owner types to accept.
ACCEPT_PHRASE = "I ACCEPT NO STOPS"
#: What they accept. Kept on the audit row as they saw it.
ACCEPT_STATEMENT = (
    "My positions in this portfolio have no stop at the broker. While Stonks is off,"
    " nothing sells them if the price falls, and I accept that risk."
)


@dataclass(frozen=True)
class StopRiskAcceptance:
    actor: str
    statement: str
    accepted_at: str


def stop_settings_for(state: SqliteState, risk: Any, portfolio_id: str) -> SettingsFor:
    """The protective stop settings the portfolio's book follows, per
    strategy: the system policy ``risk`` tightened by the owner's limits,
    the portfolio's and each follow's own, as in the daily run."""
    from stonks.accounts.book import BookSpec

    scope = Scope.service("stops")
    portfolio = PortfolioRepository(state).get(scope, portfolio_id)
    owner = state.sql("SELECT risk_policy_json FROM users WHERE id = ?", [portfolio.owner_id])
    spec = BookSpec.for_portfolio(
        portfolio,
        SubscriptionRepository(state).list_for_portfolio(scope, portfolio_id),
        global_risk=risk,
        default_initial_cash=0.0,
        owner_risk=json.loads(owner[0]["risk_policy_json"] or "{}") if owner else None,
    )
    return book_settings(spec.risk, spec.risk_overrides)


def stop_risk_acceptance(state: SqliteState, portfolio_id: str) -> StopRiskAcceptance | None:
    """The owner's acceptance in force, or ``None``: never given, or taken
    back by turning stops on."""
    rows = state.sql(
        "SELECT actor, action, details_json, created_at FROM audit_log"
        " WHERE portfolio_id = ? AND action IN (?, ?) ORDER BY id DESC LIMIT 1",
        [portfolio_id, ACCEPT_ACTION, STOPS_ON_ACTION],
    )
    if not rows or rows[0]["action"] != ACCEPT_ACTION:
        return None
    row = rows[0]
    details = json.loads(row["details_json"] or "{}")
    return StopRiskAcceptance(
        actor=row["actor"],
        statement=str(details.get("statement", "")),
        accepted_at=row["created_at"],
    )


def accept_stop_risk(state: SqliteState, scope: Scope, portfolio_id: str) -> None:
    """Record the owner's acceptance and take the portfolio's own stops off,
    in one transaction. The caller checked the typed phrase."""
    with state.transaction():
        _set_own_stops(state, scope, portfolio_id, on=False)
        AuditLog(state).record(
            scope.actor,
            ACCEPT_ACTION,
            "portfolio",
            portfolio_id,
            portfolio_id=portfolio_id,
            details={
                "statement": ACCEPT_STATEMENT,
                "typed": ACCEPT_PHRASE,
                "stage": get_stage(state, portfolio_id),
            },
        )


def turn_stops_on(state: SqliteState, scope: Scope, portfolio_id: str) -> None:
    """Turn protective stops on for this portfolio alone. Takes back an
    earlier acceptance."""
    with state.transaction():
        _set_own_stops(state, scope, portfolio_id, on=True)
        AuditLog(state).record(
            scope.actor,
            STOPS_ON_ACTION,
            "portfolio",
            portfolio_id,
            portfolio_id=portfolio_id,
            details={"stage": get_stage(state, portfolio_id)},
        )


def _set_own_stops(state: SqliteState, scope: Scope, portfolio_id: str, *, on: bool) -> None:
    """Change only ``rules.protective_stops.enabled`` in the portfolio's own
    partial policy. Every other limit stays as it is."""
    repo = PortfolioRepository(state)
    policy = json.loads(json.dumps(dict(repo.get(scope, portfolio_id).risk_policy)))
    rules = policy.setdefault("rules", {})
    stops = rules.setdefault("protective_stops", {})
    if bool(stops.get("enabled")) == on:
        return
    stops["enabled"] = on
    repo.set_risk_policy(
        scope,
        portfolio_id,
        policy,
        reason="protective stops on" if on else "no protective stops, risk accepted",
    )
