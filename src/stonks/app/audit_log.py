"""The admin audit log page (REQ-UX-AUDIT-2, P41): browse, filter and
export ``audit_log``. Your own security history (REQ-ACCT-AUD-4) and a
portfolio's trail for its owner (REQ-ACCT-AUD-5) read the same table.

Filters: the person (a user id, matched as the ``user:<id>`` actor), the
action (exact, or a prefix ending in ``.`` such as ``auth.``), the object
(``target_kind`` and an optional ``target_id``) and a date range (UTC
dates, both ends included). Rows come newest first. The table is
append-only. This service reads it, and writes one row of its own for
every new admin search and export (REQ-ACCT-AUD-7): who looked, with what
filters. The details of another person's orders, tickets, journal, cash
flows, tax records, imports and broker links are hidden
(:mod:`stonks.app.audit_privacy`).
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta
from typing import Any

from stonks.accounts.audit import AuditLog
from stonks.accounts.models import NotFound
from stonks.accounts.scope import owned_portfolio
from stonks.app.audit_privacy import HIDDEN_DETAILS, is_hidden, visible_target
from stonks.app.context import AppContext
from stonks.app.errors import NotFoundError, ValidationError
from stonks.app.exports import MAX_EXPORT_ROWS, to_csv
from stonks.app.pagination import Keyset, and_where
from stonks.app.strategy_names import strategy_names
from stonks.auth.notices import describe_place
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.store.state import SqliteState

_EXPORT_PAGE = 5_000

CSV_HEADER = (
    "id",
    "created_at",
    "actor",
    "actor_name",
    "action",
    "target_kind",
    "target_id",
    "target_name",
    "portfolio_id",
    "portfolio_name",
    "ip",
    "credential_kind",
    "credential_id",
    "details",
)


@dataclass(frozen=True)
class AuditQuery:
    user_id: str | None = None
    action: str | None = None
    target_kind: str | None = None
    target_id: str | None = None
    since: date | None = None
    until: date | None = None

    def __post_init__(self) -> None:
        if self.since and self.until and self.since > self.until:
            raise ValidationError("the start date must not be after the end date")

    def recorded(self) -> dict[str, str]:
        """The filters in force, for the audit row of the search itself."""
        out = {
            "user_id": self.user_id,
            "action": self.action,
            "target_kind": self.target_kind,
            "target_id": self.target_id,
            "since": self.since.isoformat() if self.since else None,
            "until": self.until.isoformat() if self.until else None,
        }
        return {k: v for k, v in out.items() if v}

    def where(self) -> tuple[str, list[Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if self.user_id:
            clauses.append("a.actor = ?")
            params.append(f"user:{self.user_id}")
        if self.action:
            if self.action.endswith("."):
                clauses.append("substr(a.action, 1, ?) = ?")
                params += [len(self.action), self.action]
            else:
                clauses.append("a.action = ?")
                params.append(self.action)
        if self.target_kind:
            clauses.append("a.target_kind = ?")
            params.append(self.target_kind)
        if self.target_id:
            clauses.append("a.target_id = ?")
            params.append(self.target_id)
        if self.since:
            clauses.append("a.created_at >= ?")
            params.append(self.since.isoformat())
        if self.until:
            clauses.append("a.created_at < ?")
            params.append((self.until + timedelta(days=1)).isoformat())
        return (" WHERE " + " AND ".join(clauses)) if clauses else "", params


@dataclass(frozen=True)
class AuditRow:
    id: int
    created_at: str
    actor: str
    #: The person's display name when the actor is a user; None for services.
    actor_name: str | None
    action: str
    target_kind: str
    target_id: str | None
    #: The person's or portfolio's name when the object is one.
    target_name: str | None
    portfolio_id: str | None
    portfolio_name: str | None
    ip: str | None
    #: How the actor came in: session, token, legacy, assistant, telegram or
    #: cli. None for old rows, the scheduler and background work.
    credential_kind: str | None
    #: The token id, or the start of the session's hash.
    credential_id: str | None
    details: str


#: The actions a person's security history shows (REQ-ACCT-AUD-4): sign-ins,
#: sessions, second factors, passkeys, tokens and password changes
#: (``auth.``), account changes (``user.``), the sign-up and email steps
#: (``signup.``) and Telegram links (``telegram.``).
SECURITY_PREFIXES: tuple[str, ...] = ("auth.", "user.", "signup.", "telegram.")


@dataclass(frozen=True)
class SecurityEvent:
    """One row of a person's own security history."""

    id: int
    created_at: str
    action: str
    #: ``you``, ``an admin``, ``the system`` or ``someone signed out``:
    #: never another person's name or id.
    by: str
    #: Where it came from in words (``Tailscale``, ``Home network``). Empty,
    #: like ``ip`` and ``details``, when an admin did it: that is their data.
    place: str
    ip: str | None
    details: str


@dataclass(frozen=True)
class AuditFacets:
    """What the filters can pick from."""

    actions: list[str]
    target_kinds: list[str]


_SELECT = (
    "SELECT a.*, u.display_name AS actor_name, p.name AS portfolio_name,"
    " p.owner_id AS portfolio_owner_id,"
    " CASE a.target_kind WHEN 'user' THEN tu.display_name"
    " WHEN 'portfolio' THEN tp.name END AS target_name FROM audit_log a"
    " LEFT JOIN users u ON a.actor = 'user:' || u.id"
    " LEFT JOIN portfolios p ON p.id = a.portfolio_id"
    " LEFT JOIN users tu ON a.target_kind = 'user' AND tu.id = a.target_id"
    " LEFT JOIN portfolios tp ON a.target_kind = 'portfolio' AND tp.id = a.target_id"
)


#: Newest first by the unique id (REQ-API-LIST-9).
_KEYS = Keyset("a.id")


class AuditLogService:
    def __init__(self, context: AppContext) -> None:
        self._ctx = context

    def search(
        self,
        principal: Principal,
        query: AuditQuery,
        *,
        limit: int,
        offset: int,
        cursor: str | None = None,
        ip: str | None = None,
    ) -> tuple[list[AuditRow], int, str | None]:
        """One page of matching rows, newest first, the match count and
        the cursor of the next page (None on the last). The first page of a
        search writes an ``audit.search`` row with the filters
        (REQ-ACCT-AUD-7); paging through it does not."""
        require(principal, Permission.AUDIT_READ)
        where, params = query.where()
        after, after_params = _KEYS.after(cursor)
        with self._ctx.state() as state:
            [count] = state.sql(f"SELECT COUNT(*) AS n FROM audit_log a{where}", params)
            rows = state.sql(
                f"{_SELECT}{and_where(where, after)} ORDER BY {_KEYS.order_by} LIMIT ? OFFSET ?",
                [*params, *after_params, limit + 1, offset],
            )
            if offset == 0 and cursor is None:
                self._record(state, principal, "audit.search", query, ip)
        next_cursor = _KEYS.next_cursor(rows, ("id",), limit)
        page = [_row(r, principal.user_id) for r in rows[:limit]]
        return page, int(count["n"]), next_cursor

    @staticmethod
    def _record(
        state: Any, principal: Principal, action: str, query: AuditQuery, ip: str | None
    ) -> None:
        with state.transaction():
            AuditLog(state).record(
                principal.actor, action, "audit_log", None, details=query.recorded(), ip=ip
            )

    def security_history(
        self, principal: Principal, *, limit: int, offset: int
    ) -> tuple[list[SecurityEvent], int]:
        """The signed-in person's own security history (REQ-ACCT-AUD-4):
        what they did and what was done to their account, newest first.
        Other people's names, ids and addresses never show, and neither
        does what an admin did to another person's account."""
        require(principal, Permission.ACCOUNT_SELF)
        prefixes = " OR ".join("substr(action, 1, ?) = ?" for _ in SECURITY_PREFIXES)
        prefix_params: list[Any] = []
        for p in SECURITY_PREFIXES:
            prefix_params += [len(p), p]
        where = (
            " WHERE CASE WHEN target_kind = 'user' AND target_id IS NOT NULL"
            f" THEN target_id = ? ELSE actor = ? END AND ({prefixes})"
        )
        params = [principal.user_id, principal.actor, *prefix_params]
        with self._ctx.state() as state:
            [count] = state.sql(f"SELECT COUNT(*) AS n FROM audit_log{where}", params)
            rows = state.sql(
                f"SELECT * FROM audit_log{where} ORDER BY id DESC LIMIT ? OFFSET ?",
                [*params, limit, offset],
            )
        return [_security_event(r, principal.actor) for r in rows], int(count["n"])

    def portfolio_trail(
        self, principal: Principal, portfolio_id: str, *, limit: int, offset: int
    ) -> tuple[list[AuditRow], int]:
        """Every audit row of one portfolio, newest first, for its owner
        only (REQ-ACCT-AUD-5). Anyone else, an admin too, reads 404: the
        admin audit log is where admins look."""
        require(principal, Permission.READ)
        with self._ctx.state() as state:
            try:
                owned_portfolio(state, principal.scope, portfolio_id)
            except NotFound:
                raise NotFoundError(f"portfolio {portfolio_id!r} not found") from None
            if principal.scope.is_service:
                raise NotFoundError(f"portfolio {portfolio_id!r} not found")
            where = " WHERE a.portfolio_id = ?"
            [count] = state.sql(f"SELECT COUNT(*) AS n FROM audit_log a{where}", [portfolio_id])
            rows = state.sql(
                f"{_SELECT}{where} ORDER BY a.id DESC LIMIT ? OFFSET ?",
                [portfolio_id, limit, offset],
            )
            followed = _followed_names(state, rows)
        return [
            replace(row, target_name=followed.get(row.target_id or "", row.target_name))
            if row.target_kind == "subscription"
            else row
            for row in (_row(r, principal.user_id) for r in rows)
        ], int(count["n"])

    def facets(self, principal: Principal) -> AuditFacets:
        require(principal, Permission.AUDIT_READ)
        with self._ctx.state() as state:
            actions = state.sql("SELECT DISTINCT action FROM audit_log ORDER BY action")
            kinds = state.sql("SELECT DISTINCT target_kind FROM audit_log ORDER BY target_kind")
        return AuditFacets(
            actions=[r["action"] for r in actions],
            target_kinds=[r["target_kind"] for r in kinds],
        )

    def export_csv(self, principal: Principal, query: AuditQuery, *, ip: str | None = None) -> str:
        """Every matching row as CSV (newest first, at most
        ``MAX_EXPORT_ROWS``). Cells that a spreadsheet would run as a
        formula are quoted."""
        require(principal, Permission.AUDIT_READ)
        body = to_csv(CSV_HEADER, self._export_rows(query, principal.user_id))
        with self._ctx.state() as state:
            self._record(state, principal, "audit.export", query, ip)
        return body

    def _export_rows(self, query: AuditQuery, reader_id: str) -> Iterator[tuple[Any, ...]]:
        where, params = query.where()
        offset = 0
        with self._ctx.state() as state:
            while offset < MAX_EXPORT_ROWS:
                rows = state.sql(
                    f"{_SELECT}{where} ORDER BY a.id DESC LIMIT ? OFFSET ?",
                    [*params, min(_EXPORT_PAGE, MAX_EXPORT_ROWS - offset), offset],
                )
                if not rows:
                    return
                for r in rows:
                    row = _row(r, reader_id)
                    yield (
                        row.id,
                        row.created_at,
                        row.actor,
                        row.actor_name,
                        row.action,
                        row.target_kind,
                        row.target_id,
                        row.target_name,
                        row.portfolio_id,
                        row.portfolio_name,
                        row.ip,
                        row.credential_kind,
                        row.credential_id,
                        row.details,
                    )
                offset += len(rows)


def _followed_names(state: SqliteState, rows: Sequence[Any]) -> dict[str, str]:
    """The strategy's name per subscription id among ``rows``, so a change
    says which strategy it was about (REQ-UX-AUDIT-1)."""
    ids = sorted({r["target_id"] for r in rows if r["target_kind"] == "subscription"} - {None})
    if not ids:
        return {}
    found = state.sql(
        f"SELECT id, strategy_id FROM subscriptions WHERE id IN ({','.join('?' * len(ids))})", ids
    )
    names = strategy_names(state, [r["strategy_id"] for r in found])
    return {str(r["id"]): names[r["strategy_id"]] for r in found}


def _row(r: Any, reader_id: str) -> AuditRow:
    hidden = is_hidden(
        r["action"], actor=r["actor"], owner_id=r["portfolio_owner_id"], reader_id=reader_id
    )
    return AuditRow(
        id=int(r["id"]),
        created_at=r["created_at"],
        actor=r["actor"],
        actor_name=r["actor_name"],
        action=r["action"],
        target_kind=r["target_kind"],
        target_id=visible_target(r["target_kind"], r["target_id"]) if hidden else r["target_id"],
        target_name=r["target_name"],
        portfolio_id=r["portfolio_id"],
        portfolio_name=r["portfolio_name"],
        ip=r["ip"],
        credential_kind=r["credential_kind"],
        credential_id=r["credential_id"],
        details=HIDDEN_DETAILS if hidden else r["details_json"] or "{}",
    )


def _security_event(r: Any, actor: str) -> SecurityEvent:
    who = r["actor"]
    if r["action"] == "auth.login_failed":
        # Recorded under the account it tried, but anyone may have typed it.
        by = "someone signed out"
    elif who == actor:
        by = "you"
    elif who.startswith("user:"):
        by = "an admin"
    elif who == "anonymous" or who.startswith("anonymous:"):
        by = "someone signed out"
    else:
        by = "the system"
    theirs = by == "an admin"
    return SecurityEvent(
        id=int(r["id"]),
        created_at=r["created_at"],
        action=r["action"],
        by=by,
        place="" if theirs else describe_place(r["ip"]),
        ip=None if theirs else r["ip"],
        details="{}" if theirs else r["details_json"] or "{}",
    )
