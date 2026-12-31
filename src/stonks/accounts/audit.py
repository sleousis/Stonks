"""Append-only ``audit_log``: one row per user action (mode changes,
portfolio changes, user admin, cross-user reads). Strategy lifecycle stays in
``status_changes`` (``StrategyRegistry``). Triggers make the table
append-only; callers write the row in the same transaction as the change.
Each row also names the credential the action came through
(:mod:`stonks.accounts.credential`)."""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from stonks.accounts.credential import Credential, current_credential, note_audit_row
from stonks.accounts.models import AccountsError, AuditEntry
from stonks.accounts.scope import Scope, owned_portfolio
from stonks.core.clock import SYSTEM_CLOCK
from stonks.store.state import SqliteState


class AuditLog:
    def __init__(self, state: SqliteState) -> None:
        self._state = state

    def record(
        self,
        actor: str,
        action: str,
        target_kind: str,
        target_id: str | None = None,
        *,
        portfolio_id: str | None = None,
        details: Mapping[str, Any] | None = None,
        ip: str | None = None,
        credential: Credential | None = None,
        at: datetime | None = None,
    ) -> int:
        """Write one row and return its id. ``credential`` defaults to the
        one this request, block or process acts through, ``at`` to now."""
        if not isinstance(actor, str) or not actor.strip():
            raise AccountsError("an actor is required for every audited action")
        through = credential or current_credential() or _shell(actor)
        cur = self._state.execute(
            "INSERT INTO audit_log (actor, action, target_kind, target_id, portfolio_id,"
            " details_json, ip, created_at, credential_kind, credential_id)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                actor.strip(),
                action,
                target_kind,
                target_id,
                portfolio_id,
                json.dumps(dict(details or {}), sort_keys=True, default=str),
                ip,
                iso_now() if at is None else at.astimezone(UTC).isoformat(timespec="seconds"),
                through.kind if through else None,
                through.id if through else None,
            ],
        )
        note_audit_row()
        return int(cur.lastrowid or 0)

    def record_admin_read(
        self,
        actor: str,
        what: str,
        *,
        target_kind: str = "user",
        target_id: str | None = None,
        details: Mapping[str, Any] | None = None,
        ip: str | None = None,
    ) -> int:
        """One ``admin.read.<what>`` row: an admin read identity data or
        totals of other people (REQ-ACCT-TEN-7). ``target_id``: the one
        person read, none for a list or a sum."""
        return self.record(
            actor, f"admin.read.{what}", target_kind, target_id, details=details, ip=ip
        )

    def for_portfolio(self, scope: Scope, portfolio_id: str) -> list[AuditEntry]:
        owned_portfolio(self._state, scope, portfolio_id)
        rows = self._state.sql(
            "SELECT * FROM audit_log WHERE portfolio_id = ? ORDER BY id", [portfolio_id]
        )
        return [AuditEntry.from_row(r) for r in rows]

    def by_actor(self, scope: Scope) -> list[AuditEntry]:
        """The principal's own actions."""
        rows = self._state.sql("SELECT * FROM audit_log WHERE actor = ? ORDER BY id", [scope.actor])
        return [AuditEntry.from_row(r) for r in rows]


def text_length(text: str | None) -> int:
    """What a row keeps of a person's own words (a review, a note): how
    long they are, never the words. The log outlives the account."""
    return len((text or "").strip())


def _shell(actor: str) -> Credential | None:
    """A shell actor (``cli``, ``cli:<os user>``) says how it came in."""
    return Credential("cli") if actor.strip().partition(":")[0] == "cli" else None


def iso_now() -> str:
    return SYSTEM_CLOCK.now().isoformat(timespec="seconds")
