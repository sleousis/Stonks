"""``portfolios`` repository. Every call takes a :class:`Scope`; reads and
writes of a portfolio go through :func:`owned_portfolio`, so another user's
portfolio is "not found". Risk and construction overrides are stored as
partial mappings and merged tighten-only by :mod:`stonks.accounts.book`."""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping, Sequence
from datetime import date
from typing import Any

from stonks.accounts.audit import AuditLog, iso_now
from stonks.accounts.book import partial_risk_policy
from stonks.accounts.models import (
    AccountsError,
    NotFound,
    Portfolio,
    PortfolioKind,
    PortfolioStatus,
)
from stonks.accounts.scope import Scope, owned_portfolio
from stonks.core.clock import SYSTEM_CLOCK
from stonks.store.state import SqliteState


class ArchiveRefused(AccountsError):
    """A portfolio with business still open at the broker cannot be archived."""


class PortfolioArchived(AccountsError):
    """An archived portfolio is read-only until it is made active again
    (REQ-ACCT-PF-5)."""


def refuse_archived(portfolio: Portfolio) -> None:
    """Raise :class:`PortfolioArchived` for an archived portfolio."""
    if portfolio.status == "archived":
        raise PortfolioArchived(
            f"portfolio {portfolio.name!r} is archived, so it cannot change. "
            "Make it active again first"
        )


class PortfolioRepository:
    def __init__(self, state: SqliteState) -> None:
        self._state = state
        self._audit = AuditLog(state)

    def get(self, scope: Scope, portfolio_id: str) -> Portfolio:
        return owned_portfolio(self._state, scope, portfolio_id)

    def list(self, scope: Scope) -> list[Portfolio]:
        """The principal's own portfolios, without the paper accounts of their
        broker portfolios (:mod:`stonks.accounts.paper`). A service scope:
        all of them."""
        if scope.is_service:
            rows = self._state.sql("SELECT * FROM portfolios ORDER BY created_at, id")
        else:
            rows = self._state.sql(
                "SELECT p.* FROM portfolios p JOIN users u ON u.id = p.owner_id"
                " WHERE p.owner_id = ? AND u.status = 'active' AND p.paper_of IS NULL"
                " ORDER BY p.created_at, p.id",
                [scope.user_id],
            )
        return [Portfolio.from_row(r) for r in rows]

    def create(
        self,
        scope: Scope,
        *,
        name: str,
        kind: PortfolioKind = "simulated",
        base_currency: str = "USD",
        initial_cash: float | None = None,
        allow_short: bool = False,
        universe: Sequence[str] | None = None,
        risk_policy: Mapping[str, Any] | None = None,
        construction: Mapping[str, Any] | None = None,
    ) -> Portfolio:
        if scope.is_service:
            raise AccountsError("portfolios are owned by people, not services")
        portfolio_id = f"pf_{uuid.uuid4().hex[:12]}"
        with self._state.transaction():
            self._state.execute(
                "INSERT INTO portfolios (id, owner_id, name, kind, base_currency, initial_cash,"
                " allow_short, universe, risk_policy_json, construction_json, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    portfolio_id,
                    scope.user_id,
                    name,
                    kind,
                    base_currency,
                    initial_cash,
                    int(bool(allow_short)),
                    json.dumps(list(universe)) if universe is not None else None,
                    json.dumps(partial_risk_policy(risk_policy), sort_keys=True),
                    json.dumps(dict(construction or {}), sort_keys=True),
                    iso_now(),
                ],
            )
            self._audit.record(
                scope.actor,
                "portfolio.create",
                "portfolio",
                portfolio_id,
                portfolio_id=portfolio_id,
                details={"name": name, "kind": kind},
            )
        return self.get(scope, portfolio_id)

    def set_risk_policy(
        self,
        scope: Scope,
        portfolio_id: str,
        overrides: Mapping[str, Any],
        *,
        reason: str | None = None,
    ) -> Portfolio:
        """Replace the portfolio's own limits. The audit row keeps the old
        and new limits, the actor and the reason (REQ-PORT-RULE-21). An
        archived portfolio is read-only (REQ-ACCT-PF-5)."""
        before = self.get(scope, portfolio_id)
        if not scope.is_service:
            refuse_archived(before)
        stored = partial_risk_policy(overrides)
        with self._state.transaction():
            self._state.execute(
                "UPDATE portfolios SET risk_policy_json = ? WHERE id = ?",
                [json.dumps(stored, sort_keys=True), portfolio_id],
            )
            self._audit.record(
                scope.actor,
                "portfolio.risk_policy",
                "portfolio",
                portfolio_id,
                portfolio_id=portfolio_id,
                details={"from": before.risk_policy, "to": stored, "reason": reason},
            )
        return self.get(scope, portfolio_id)

    def _editable(self, scope: Scope, portfolio_id: str) -> Portfolio:
        """A portfolio its owner may change: a broker portfolio's paper
        account belongs to the tick and reads as missing (BE-53)."""
        before = self.get(scope, portfolio_id)
        row = self._state.sql("SELECT paper_of FROM portfolios WHERE id = ?", [portfolio_id])
        if row and row[0]["paper_of"] is not None and not scope.is_service:
            raise NotFound(f"portfolio {portfolio_id!r} not found")
        return before

    def rename(self, scope: Scope, portfolio_id: str, name: str) -> Portfolio:
        before = self._editable(scope, portfolio_id)
        refuse_archived(before)
        with self._state.transaction():
            self._state.execute("UPDATE portfolios SET name = ? WHERE id = ?", [name, portfolio_id])
            self._audit.record(
                scope.actor,
                "portfolio.rename",
                "portfolio",
                portfolio_id,
                portfolio_id=portfolio_id,
                details={"from": before.name, "to": name},
            )
        return self.get(scope, portfolio_id)

    def set_status(
        self,
        scope: Scope,
        portfolio_id: str,
        status: PortfolioStatus,
        *,
        reason: str | None = None,
    ) -> Portfolio:
        """Pause, resume or archive a portfolio (REQ-ACCT-PF-5). The tick
        builds books for active portfolios only, so a paused or archived one
        trades nothing. Its broker syncs go on and its holdings are still
        valued. An archived one is read-only until it is active again.

        Archiving needs a quiet book first (REQ-EXEC-X-11, P28): no
        working orders, no waiting tickets and no live stage, so nothing is
        left at the broker with no page to see or cancel it.

        Leaving active also pauses the book's running approve and auto
        follows, so a resume never restarts real orders by itself: each
        follow comes back through its own checklist (P28). The audit row
        keeps the old and new status and the reason."""
        if status not in ("active", "paused", "archived"):
            raise AccountsError(f"status must be active, paused or archived, got {status!r}")
        before = self._editable(scope, portfolio_id)
        if status == before.status:
            return before
        if status == "archived":
            from stonks.connections.unlink_guard import unlink_blockers

            blockers = unlink_blockers(self._state, [portfolio_id])
            if blockers:
                raise ArchiveRefused(f"cannot archive yet: {blockers[0]}")
        with self._state.transaction():
            self._state.execute(
                "UPDATE portfolios SET status = ? WHERE id = ?", [status, portfolio_id]
            )
            details: dict[str, Any] = {"from": before.status, "to": status}
            if reason is not None:
                details["reason"] = reason
            if status != "active":
                from stonks.production.auto_pause import pause_portfolio_auto, portfolio_reason

                paused = pause_portfolio_auto(
                    self._state,
                    portfolio_id,
                    portfolio_reason(status, reason),
                    as_of=_today(),
                    notify=False,
                )
                if paused:
                    details["follows_paused"] = paused
            self._audit.record(
                scope.actor,
                "portfolio.status",
                "portfolio",
                portfolio_id,
                portfolio_id=portfolio_id,
                details=details,
            )
        return self.get(scope, portfolio_id)


def _today() -> date:
    return SYSTEM_CLOCK.now().date()
