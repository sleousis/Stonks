"""Who else may read a portfolio's order tickets (REQ-EXEC-TKT-18).

The owner shares a portfolio with an email address. The person who signs in
with that address then reads the portfolio's tickets, and nothing else of
it. Nobody but the owner ever decides a ticket: every write still goes
through :func:`stonks.accounts.scope.owned_portfolio` or the owner's own
portfolio list.

A share names an email and not a person on purpose: adding one gives the
same answer whether or not the address has an account (REQ-ACCT-REG-3).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from stonks.accounts.audit import AuditLog, iso_now
from stonks.accounts.models import AccountsError, NotFound
from stonks.accounts.scope import Scope, owned_portfolio
from stonks.accounts.users import normalize_email
from stonks.store.state import SqliteState

#: The most people one portfolio is shared with.
MAX_SHARES = 20


@dataclass(frozen=True)
class PortfolioShare:
    id: str
    portfolio_id: str
    email: str
    created_at: str

    @classmethod
    def from_row(cls, row: Any) -> PortfolioShare:
        return cls(
            id=row["id"],
            portfolio_id=row["portfolio_id"],
            email=row["email"],
            created_at=row["created_at"],
        )


@dataclass(frozen=True)
class SharedPortfolio:
    """A portfolio somebody else lets the caller read the tickets of."""

    id: str
    name: str
    owner_name: str
    base_currency: str


def shared_with(state: SqliteState, scope: Scope) -> list[SharedPortfolio]:
    """The portfolios of other people shared with ``scope``'s person. An
    account whose email nobody confirmed yet sees none."""
    if scope.is_service:
        return []
    rows = state.sql(
        "SELECT p.id, p.name, p.base_currency, o.display_name AS owner_name FROM portfolio_shares s"
        " JOIN users u ON u.email = s.email"
        " JOIN portfolios p ON p.id = s.portfolio_id"
        " JOIN users o ON o.id = p.owner_id"
        " WHERE u.id = ? AND u.status = 'active' AND o.status = 'active' AND p.owner_id <> u.id"
        " AND (u.origin <> 'self' OR u.email_verified_at IS NOT NULL"
        "      OR COALESCE(u.approval_reason, '') = 'no_email')"
        " ORDER BY p.created_at, p.id",
        [scope.user_id],
    )
    return [SharedPortfolio(r["id"], r["name"], r["owner_name"], r["base_currency"]) for r in rows]


def move_shares(state: SqliteState, old: str, new: str) -> None:
    """The shares of ``old`` follow the person to their ``new`` address, so
    the next holder of the old one reads nothing. Call it inside the
    caller's transaction."""
    state.execute(
        "UPDATE OR IGNORE portfolio_shares SET email = ? WHERE email = ?",
        [normalize_email(new), normalize_email(old)],
    )
    state.execute("DELETE FROM portfolio_shares WHERE email = ?", [normalize_email(old)])


class PortfolioShareRepository:
    """The owner's side: list, add and remove the people."""

    def __init__(self, state: SqliteState) -> None:
        self._state = state
        self._audit = AuditLog(state)

    def list(self, scope: Scope, portfolio_id: str) -> list[PortfolioShare]:
        owned_portfolio(self._state, scope, portfolio_id)
        rows = self._state.sql(
            "SELECT * FROM portfolio_shares WHERE portfolio_id = ? ORDER BY created_at, id",
            [portfolio_id],
        )
        return [PortfolioShare.from_row(r) for r in rows]

    def add(self, scope: Scope, portfolio_id: str, email: str) -> PortfolioShare:
        """Share with ``email``. The same email again returns the share there
        is. The audit row names the share, never the address."""
        address = normalize_email(email)
        owned_portfolio(self._state, scope, portfolio_id)
        with self._state.transaction():
            if self._state.sql(
                "SELECT 1 FROM users WHERE id = ? AND email = ?", [scope.user_id, address]
            ):
                raise AccountsError("this portfolio is yours already")
            shares = self.list(scope, portfolio_id)
            for share in shares:
                if share.email == address:
                    return share
            if len(shares) >= MAX_SHARES:
                raise AccountsError(f"a portfolio is shared with at most {MAX_SHARES} people")
            share = PortfolioShare(f"shr_{uuid.uuid4().hex[:12]}", portfolio_id, address, iso_now())
            self._state.execute(
                "INSERT INTO portfolio_shares (id, portfolio_id, email, created_at)"
                " VALUES (?, ?, ?, ?)",
                [share.id, portfolio_id, address, share.created_at],
            )
            self._record(scope, "portfolio.share", share.id, portfolio_id)
        return share

    def remove(self, scope: Scope, portfolio_id: str, share_id: str) -> None:
        owned_portfolio(self._state, scope, portfolio_id)
        with self._state.transaction():
            gone = self._state.execute(
                "DELETE FROM portfolio_shares WHERE id = ? AND portfolio_id = ?",
                [share_id, portfolio_id],
            )
            if not gone.rowcount:
                raise NotFound(f"share {share_id!r} not found")
            self._record(scope, "portfolio.unshare", share_id, portfolio_id)

    def _record(self, scope: Scope, action: str, share_id: str, portfolio_id: str) -> None:
        self._audit.record(
            scope.actor, action, "portfolio_share", share_id, portfolio_id=portfolio_id
        )
