"""``subscriptions`` repository: which strategies a user follows, in which
mode, for which portfolio.

Mode rules (design section 4, decision 2026-09-26):

- ``notify`` needs no portfolio; ``paper`` and ``auto`` need one the user owns.
- Retired strategies take no new subscriptions; shadow ones allow notify and
  paper only.
- A subscription is never created in ``auto``. Switching to auto passes
  :meth:`SubscriptionRepository.auto_blockers`: the strategy is active, the
  portfolio is a broker portfolio and active, and the subscription completed
  ``MIN_PAPER_DAYS_FOR_AUTO`` trading days in paper without a risk breach.
  The fresh second factor is checked by the service (``subscription.auto_enable``).
- The paper-day count comes from ``portfolio_runs``
  (:func:`stonks.accounts.paper.paper_days_completed`): it grows with each
  trading day the tick trades the subscription in paper. A breach or a
  switch to notify (which sets ``paper_since``) restarts it. Auto back to
  paper keeps it.
- The auto gate also needs the broker portfolio's connection to be healthy
  and able to trade, and no halt (kill switch, breaker) in force for the
  portfolio or its owner.
- ``approve`` (roadmap 19.8) is optional and sits between paper and auto.
  Switching to it passes the same checklist as auto. From approve, auto
  passes the same checklist again, which approve already met.
- Every mode change writes an ``audit_log`` row in the same transaction.
  The read of the current mode, the auto checklist and the write all run
  under one write lock, so two changes at once apply one after the other:
  the second starts from the mode the first left (REQ-ACCT-SUB-15). A
  switch to approve or auto records the checklist result that allowed it.
"""

from __future__ import annotations

import json
import math
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from typing import Any

from stonks.accounts.audit import AuditLog, iso_now
from stonks.accounts.book import partial_risk_policy
from stonks.accounts.models import (
    MAX_WEIGHT,
    MIN_PAPER_DAYS_FOR_AUTO,
    AccountsError,
    AlreadyFollowing,
    AutoGateRefused,
    Mode,
    NotFound,
    Portfolio,
    Subscription,
)
from stonks.accounts.paper import paper_days_of
from stonks.accounts.portfolios import refuse_archived
from stonks.accounts.scope import Scope, owned_portfolio
from stonks.core.clock import SYSTEM_CLOCK, Clock, today
from stonks.store.state import SqliteState

#: Modes a strategy's status allows for a subscription (auto additionally
#: needs the auto gate).
_ALLOWED_MODES: dict[str, frozenset[Mode]] = {
    "shadow": frozenset({Mode.NOTIFY, Mode.PAPER}),
    "active": frozenset({Mode.NOTIFY, Mode.PAPER, Mode.APPROVE, Mode.AUTO}),
    "retired": frozenset(),
}


class SubscriptionRepository:
    def __init__(self, state: SqliteState, *, clock: Clock | None = None) -> None:
        self._state = state
        self._audit = AuditLog(state)
        #: "Today" for the auto checklist's halt check (REQ-ACCT-SUB-13): a
        #: test or a replay with a fixed clock sees the halts of its own day.
        self._clock: Clock = clock or SYSTEM_CLOCK

    # ---- reads -------------------------------------------------------------

    def get(self, scope: Scope, subscription_id: str) -> Subscription:
        if scope.is_service:
            rows = self._state.sql("SELECT * FROM subscriptions WHERE id = ?", [subscription_id])
        else:
            rows = self._state.sql(
                "SELECT s.* FROM subscriptions s JOIN users u ON u.id = s.user_id"
                " WHERE s.id = ? AND s.user_id = ? AND u.status = 'active'",
                [subscription_id, scope.user_id],
            )
        if not rows:
            raise NotFound(f"subscription {subscription_id!r} not found")
        return self._load(rows[0])

    def list_for_user(self, scope: Scope) -> list[Subscription]:
        rows = self._state.sql(
            "SELECT s.* FROM subscriptions s JOIN users u ON u.id = s.user_id"
            " WHERE s.user_id = ? AND u.status = 'active' ORDER BY s.created_at, s.id",
            [scope.user_id],
        )
        return self._load_all(rows)

    def list_for_portfolio(self, scope: Scope, portfolio_id: str) -> list[Subscription]:
        owned_portfolio(self._state, scope, portfolio_id)
        rows = self._state.sql(
            "SELECT * FROM subscriptions WHERE portfolio_id = ? ORDER BY created_at, id",
            [portfolio_id],
        )
        return self._load_all(rows)

    # ---- writes ------------------------------------------------------------

    def subscribe(
        self,
        scope: Scope,
        *,
        strategy_id: str,
        mode: Mode = Mode.NOTIFY,
        portfolio_id: str | None = None,
        weight: float = 1.0,
        risk_overrides: Mapping[str, Any] | None = None,
    ) -> Subscription:
        mode = Mode(mode)
        if scope.is_service:
            raise AccountsError("subscriptions belong to people, not services")
        if mode.trades_live:
            raise AutoGateRefused(
                [f"start in paper; {mode.value} needs a paper track record first"]
            )
        status = self._strategy_status(strategy_id)
        self._check_mode_allowed(status, mode, strategy_id)
        if portfolio_id is not None:
            # an archived book is read-only (REQ-ACCT-PF-5)
            refuse_archived(owned_portfolio(self._state, scope, portfolio_id))
        elif mode.needs_portfolio:
            raise AccountsError(f"{mode.value} mode needs a portfolio")
        if not (math.isfinite(weight) and 0 <= weight <= MAX_WEIGHT):
            raise AccountsError(f"weight must be finite and in [0, {MAX_WEIGHT:g}], got {weight}")
        self._refuse_second_follow(scope, strategy_id, portfolio_id)
        self._refuse_mix_plan(portfolio_id, mode)
        if weight == 0 and mode.needs_portfolio and portfolio_id is not None:
            others = self._state.sql(
                "SELECT 1 FROM subscriptions WHERE portfolio_id = ? AND enabled = 1"
                " AND mode IN ('paper', 'auto') AND weight > 0 LIMIT 1",
                [portfolio_id],
            )
            if not others:
                # BE-41: a book whose weights sum to 0 cannot be built
                raise AccountsError("weight 0 would leave the portfolio's weights summing to 0")
        sub_id = f"sub_{uuid.uuid4().hex[:12]}"
        now = iso_now()
        with self._state.transaction():
            self._state.execute(
                "INSERT INTO subscriptions (id, user_id, strategy_id, portfolio_id, mode, weight,"
                " risk_overrides_json, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    sub_id,
                    scope.user_id,
                    strategy_id,
                    portfolio_id,
                    mode.value,
                    float(weight),
                    json.dumps(partial_risk_policy(risk_overrides), sort_keys=True),
                    now,
                    now,
                ],
            )
            self._audit.record(
                scope.actor,
                "subscription.create",
                "subscription",
                sub_id,
                portfolio_id=portfolio_id,
                details={"strategy_id": strategy_id, "mode": mode.value},
            )
        return self.get(scope, sub_id)

    def _refuse_mix_plan(self, portfolio_id: str | None, mode: Mode) -> None:
        """A portfolio a fixed mix plan runs takes no strategy that trades
        (REQ-LEAD-PLAN-9). Alerts only never trade, so they stay allowed."""
        from stonks.plans.guard import MIX_OWNS_IT, mix_plan_on

        if portfolio_id is None or not mode.needs_portfolio:
            return
        plan = mix_plan_on(self._state, portfolio_id)
        if plan is not None:
            raise AccountsError(MIX_OWNS_IT.format(plan=plan))

    def _refuse_second_follow(
        self, scope: Scope, strategy_id: str, portfolio_id: str | None
    ) -> None:
        """One follow per portfolio and strategy, and one without a
        portfolio per person and strategy (the table's unique indexes). A
        promotion makes the default portfolio follow on its own, so a second
        follow there names the one to change instead of failing."""
        if portfolio_id is not None:
            rows = self._state.sql(
                "SELECT id, mode FROM subscriptions WHERE portfolio_id = ? AND strategy_id = ?",
                [portfolio_id, strategy_id],
            )
            where = "this portfolio"
        else:
            rows = self._state.sql(
                "SELECT id, mode FROM subscriptions WHERE user_id = ? AND strategy_id = ?"
                " AND portfolio_id IS NULL",
                [scope.user_id, strategy_id],
            )
            where = "you"
        if rows:
            sub_id, mode = rows[0]["id"], rows[0]["mode"]
            raise AlreadyFollowing(
                f"{where} already follows {strategy_id} ({mode}, {sub_id}):"
                " change that follow's mode instead",
                sub_id,
            )

    def auto_blockers(self, scope: Scope, subscription_id: str) -> list[str]:
        """Every data-model check of the auto checklist that fails (empty =
        pass). Shown in the UI checklist; enforced by :meth:`set_mode`."""
        sub = self.get(scope, subscription_id)
        return self._auto_blockers(scope, sub)

    def list_auto_blockers(
        self, scope: Scope, subs: Sequence[Subscription]
    ) -> dict[str, list[str]]:
        """:meth:`auto_blockers` of each of ``subs`` (just read by this
        repository), to show in a list: what several share, a person, a
        portfolio or a strategy, is read once. A switch never uses it."""
        facts = _ChecklistFacts(self._state, scope, self._clock)
        return {s.id: self._auto_blockers(scope, s, facts=facts) for s in subs}

    def set_mode(
        self,
        scope: Scope,
        subscription_id: str,
        mode: Mode,
        *,
        reason: str | None = None,
        typed_portfolio_name: str | None = None,
    ) -> Subscription:
        mode = Mode(mode)
        # One write lock from the read to the audit row (REQ-ACCT-SUB-15).
        with self._state.transaction():
            sub = self.get(scope, subscription_id)
            if mode is sub.mode and not sub.auto_paused:
                return sub
            details = self._mode_change_checks(scope, sub, mode)
            if reason:
                details["reason"] = reason
            if typed_portfolio_name:
                details["typed_portfolio_name"] = typed_portfolio_name
            self._write_mode(scope, sub, mode, details)
        return self.get(scope, sub.id)

    def _mode_change_checks(self, scope: Scope, sub: Subscription, mode: Mode) -> dict[str, Any]:
        """Refuse a change the rules forbid; return the audit details."""
        details: dict[str, Any] = {"from": sub.mode.value, "to": mode.value}
        if mode.trades_live:
            # The gate reports every failure at once (strategy status included).
            blockers = self._auto_blockers(scope, sub, mode)
            if blockers:
                raise AutoGateRefused(blockers)
            details["checklist"] = {
                "blockers": blockers,
                "paper_days_completed": sub.paper_days_completed,
                "paper_days_required": MIN_PAPER_DAYS_FOR_AUTO,
            }
        else:
            self._check_mode_allowed(self._strategy_status(sub.strategy_id), mode, sub.strategy_id)
            if mode.needs_portfolio and sub.portfolio_id is None:
                raise AccountsError(f"{mode.value} mode needs a portfolio")
        self._refuse_mix_plan(sub.portfolio_id, mode)
        return details

    def _write_mode(
        self, scope: Scope, sub: Subscription, mode: Mode, details: Mapping[str, Any]
    ) -> None:
        sets: dict[str, Any] = {"mode": mode.value, "updated_at": iso_now()}
        if mode.trades_live:
            sets |= {
                "auto_enabled_at": sets["updated_at"],
                "auto_enabled_by": scope.actor,
                "paused_reason": None,
            }
        else:
            sets |= {"auto_enabled_at": None, "auto_enabled_by": None, "paused_reason": None}
        if mode is Mode.NOTIFY:
            sets |= {"paper_since": sets["updated_at"]}
        assignments = ", ".join(f"{col} = ?" for col in sets)
        self._state.execute(
            f"UPDATE subscriptions SET {assignments} WHERE id = ?",
            [*sets.values(), sub.id],
        )
        self._audit.record(
            scope.actor,
            "subscription.mode",
            "subscription",
            sub.id,
            portfolio_id=sub.portfolio_id,
            details=details,
        )

    def enable(
        self, scope: Scope, subscription_id: str, *, reason: str | None = None
    ) -> Subscription:
        """Turn a subscription back on. Idempotent."""
        return self._set_enabled(scope, subscription_id, True, reason)

    def disable(
        self, scope: Scope, subscription_id: str, *, reason: str | None = None
    ) -> Subscription:
        """Turn a subscription off: its strategy places no orders and sends
        no signals for it until enabled again. The mode and the paper-day
        count are kept. Idempotent."""
        return self._set_enabled(scope, subscription_id, False, reason)

    def _set_enabled(
        self, scope: Scope, subscription_id: str, enabled: bool, reason: str | None
    ) -> Subscription:
        sub = self.get(scope, subscription_id)
        if sub.enabled is enabled:
            return sub
        if enabled:
            self._refuse_mix_plan(sub.portfolio_id, sub.mode)
        with self._state.transaction():
            self._state.execute(
                "UPDATE subscriptions SET enabled = ?, updated_at = ? WHERE id = ?",
                [int(enabled), iso_now(), sub.id],
            )
            self._audit.record(
                scope.actor,
                "subscription.enable" if enabled else "subscription.disable",
                "subscription",
                sub.id,
                portfolio_id=sub.portfolio_id,
                details={"reason": reason} if reason else {},
            )
        return self.get(scope, sub.id)

    # ---- helpers -----------------------------------------------------------

    def _load(self, row: Any) -> Subscription:
        """A row with its paper-day count from ``portfolio_runs``."""
        return self._load_all([row])[0]

    def _load_all(self, rows: Sequence[Any]) -> list[Subscription]:
        days = paper_days_of(self._state, {r["id"]: r["paper_since"] for r in rows})
        return [replace(Subscription.from_row(r), paper_days_completed=days[r["id"]]) for r in rows]

    def _strategy_status(self, strategy_id: str) -> str:
        return _strategy_status(self._state, strategy_id)

    @staticmethod
    def _check_mode_allowed(status: str, mode: Mode, strategy_id: str) -> None:
        if mode not in _ALLOWED_MODES.get(status, frozenset()):
            raise AccountsError(
                f"strategy {strategy_id!r} is {status}; {mode.value} mode is not allowed"
            )

    def _auto_blockers(
        self,
        scope: Scope,
        sub: Subscription,
        mode: Mode = Mode.AUTO,
        facts: _ChecklistFacts | None = None,
    ) -> list[str]:
        # without facts of its own a check reads everything now
        facts = facts or _ChecklistFacts(self._state, scope, self._clock)
        reasons: list[str] = []
        if facts.strategy_status(sub.strategy_id) != "active":
            reasons.append("the strategy is not active")
        if sub.portfolio_id is None:
            reasons.append(f"{mode.value} mode needs a portfolio")
        else:
            portfolio = facts.portfolio(sub.portfolio_id)
            if portfolio.kind != "broker":
                reasons.append(f"{mode.value} mode needs a broker portfolio")
            if portfolio.status != "active":
                reasons.append(f"the portfolio is {portfolio.status}")
            if portfolio.kind == "broker":
                reasons += facts.connection(portfolio)
            reasons += facts.halts(portfolio)
        if sub.paper_days_completed < MIN_PAPER_DAYS_FOR_AUTO:
            reasons.append(
                f"{sub.paper_days_completed} of {MIN_PAPER_DAYS_FOR_AUTO} paper trading days"
                " completed without a risk breach"
            )
        # REQ-ACCT-REG-5, REQ-ACCT-REG-20: the follower's account checks,
        # listed with everything else (SUB-4).
        reasons += facts.real_money(sub.user_id)
        return reasons


class _ChecklistFacts:
    """What the auto checklist reads, each fact once. One per check, or one
    for a whole list that is only shown."""

    def __init__(self, state: SqliteState, scope: Scope, clock: Clock) -> None:
        self._state = state
        self._scope = scope
        self._clock = clock
        self._known: dict[tuple[str, str], Any] = {}

    def _once(self, what: str, key: str, read: Callable[[], Any]) -> Any:
        if (what, key) not in self._known:
            self._known[what, key] = read()
        return self._known[what, key]

    def strategy_status(self, strategy_id: str) -> str:
        return self._once(
            "strategy", strategy_id, lambda: _strategy_status(self._state, strategy_id)
        )

    def portfolio(self, portfolio_id: str) -> Portfolio:
        return self._once(
            "portfolio",
            portfolio_id,
            lambda: owned_portfolio(self._state, self._scope, portfolio_id),
        )

    def connection(self, portfolio: Portfolio) -> list[str]:
        return self._once(
            "connection", portfolio.id, lambda: connection_blockers(self._state, portfolio)
        )

    def halts(self, portfolio: Portfolio) -> list[str]:
        return self._once(
            "halts", portfolio.id, lambda: halt_blockers(self._state, portfolio, self._clock)
        )

    def real_money(self, user_id: str) -> list[str]:
        from stonks.accounts.real_money import real_money_blockers

        return self._once("real_money", user_id, lambda: real_money_blockers(self._state, user_id))


def _strategy_status(state: SqliteState, strategy_id: str) -> str:
    rows = state.sql("SELECT status FROM strategies WHERE id = ?", [strategy_id])
    if not rows:
        raise NotFound(f"strategy {strategy_id!r} not found")
    return str(rows[0]["status"])


def connection_blockers(state: SqliteState, portfolio: Portfolio) -> list[str]:
    """Why the portfolio's broker connection cannot place orders now: it
    must be linked, healthy and able to trade. A plan at the broker asks
    the same (REQ-LEAD-PLAN-3)."""
    from stonks.connections.base import Capability
    from stonks.connections.registry import provider_classes
    from stonks.connections.route_policy import refused_trading

    if portfolio.broker_connection_id is None:
        return ["the portfolio is not linked to a broker connection"]
    rows = state.sql(
        "SELECT provider, status FROM broker_connections WHERE id = ?",
        [portfolio.broker_connection_id],
    )
    if not rows:
        return ["the portfolio's broker connection is gone"]
    provider, status = rows[0]["provider"], rows[0]["status"]
    reasons: list[str] = []
    if status != "active":
        reasons.append(f"the broker connection is {status}")
    # REQ-LEAD-BRK-7: a broker whose terms forbid automatic trading
    # (Trading 212), however the account is linked
    account = state.sql(
        "SELECT institution FROM broker_accounts WHERE connection_id = ?"
        " AND external_account_id = ?",
        [portfolio.broker_connection_id, portfolio.external_account_id],
    )
    refused = refused_trading(provider, account[0]["institution"] if account else None)
    if refused is not None:
        reasons.append(refused.reason)
    cls = provider_classes().get(provider)
    if cls is None or Capability.TRADE not in _offered(cls):
        reasons.append(f"the {provider} connection cannot place orders")
    return reasons


def halt_blockers(
    state: SqliteState, portfolio: Portfolio, clock: Clock = SYSTEM_CLOCK
) -> list[str]:
    """Every halt (kill switch, breaker, operational) in force for the
    portfolio, its owner or everyone."""
    from stonks.production.halts import active_halts, halts_enabled

    if not halts_enabled(state):
        return []
    halts = active_halts(
        state,
        today(clock),
        portfolio_id=portfolio.id,
        user_id=portfolio.owner_id,
    )
    return [f"trading is halted: {h.kind} ({h.target})" for h in halts]


def _offered(cls: Any) -> frozenset[Any]:
    """The provider's capabilities under the server's connections settings
    (eToro trades only with ``[connections.etoro] trading`` on). Settings
    that cannot be read leave the provider's own list."""
    from stonks.connections.base import Capability
    from stonks.connections.route_gate import offered as route_offered
    from stonks.connections.settings import ConnectionsConfig
    from stonks.execution.brokers.conformance import provider_gate

    try:
        # transaction-io: the settings and the broker check record, small local files
        return route_offered(cls, ConnectionsConfig.load())
    except Exception:
        # a route that has not passed the broker checks never trades
        # (REQ-LEAD-BRK-5), whatever the settings say
        # transaction-io: the broker check record, small local files read once
        if provider_gate(cls.provider).may_trade:
            return cls.capabilities
        return cls.capabilities - {Capability.TRADE}
