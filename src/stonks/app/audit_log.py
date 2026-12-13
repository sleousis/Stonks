"""The admin audit log page (REQ-UX-AUDIT-2, P41): browse, filter and
export ``audit_log``.

Filters: the person (a user id, matched as the ``user:<id>`` actor), the
action (exact, or a prefix ending in ``.`` such as ``auth.``), the object
(``target_kind`` and an optional ``target_id``) and a date range (UTC
dates, both ends included). Rows come newest first. The table is
append-only; this service only reads it. The details of another person's
orders, tickets, journal, cash flows, tax records, imports and broker links
are hidden (:mod:`stonks.app.audit_privacy`).
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from stonks.app.audit_privacy import HIDDEN_DETAILS, is_hidden, visible_target
from stonks.app.context import AppContext
from stonks.app.errors import ValidationError
from stonks.app.exports import MAX_EXPORT_ROWS, to_csv
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal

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


class AuditLogService:
    def __init__(self, context: AppContext) -> None:
        self._ctx = context

    def search(
        self, principal: Principal, query: AuditQuery, *, limit: int, offset: int
    ) -> tuple[list[AuditRow], int]:
        """One page of matching rows, newest first, and the match count."""
        require(principal, Permission.AUDIT_READ)
        where, params = query.where()
        with self._ctx.state() as state:
            [count] = state.sql(f"SELECT COUNT(*) AS n FROM audit_log a{where}", params)
            rows = state.sql(
                f"{_SELECT}{where} ORDER BY a.id DESC LIMIT ? OFFSET ?",
                [*params, limit, offset],
            )
        return [_row(r, principal.user_id) for r in rows], int(count["n"])

    def facets(self, principal: Principal) -> AuditFacets:
        require(principal, Permission.AUDIT_READ)
        with self._ctx.state() as state:
            actions = state.sql("SELECT DISTINCT action FROM audit_log ORDER BY action")
            kinds = state.sql("SELECT DISTINCT target_kind FROM audit_log ORDER BY target_kind")
        return AuditFacets(
            actions=[r["action"] for r in actions],
            target_kinds=[r["target_kind"] for r in kinds],
        )

    def export_csv(self, principal: Principal, query: AuditQuery) -> str:
        """Every matching row as CSV (newest first, at most
        ``MAX_EXPORT_ROWS``). Cells that a spreadsheet would run as a
        formula are quoted."""
        require(principal, Permission.AUDIT_READ)
        return to_csv(CSV_HEADER, self._export_rows(query, principal.user_id))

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
                        row.details,
                    )
                offset += len(rows)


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
        details=HIDDEN_DETAILS if hidden else r["details_json"] or "{}",
    )
