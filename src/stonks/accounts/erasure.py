"""``AccountErasure``: delete a person's account (REQ-ACCT-SIGNUP-25,
REQ-ACCT-ID-12, Owner ACCT5).

One transaction. Refused while the person is the last active admin, or owns
a broker portfolio above ``broker_paper`` or one with open orders (close it
first: real money has records a broker and a tax office may ask for).

Each area that holds a person's data has a hook in
:mod:`stonks.accounts.hooks`, found by :mod:`stonks.core.discovery`
(REQ-QUAL-XA-2). The hooks run in order inside the transaction: follows go
off first, working orders on simulated portfolios and waiting tickets are
cancelled next (REQ-ACCT-REG-9), then tokens are revoked and sessions,
devices, Telegram and calendar links, alerts, screens, watchlists,
assistant history, unregistered Studio drafts, statement imports, journal
playbooks, the free text written on portfolios and broker credentials go.

What stays, anonymised (Owner ACCT5): the ``users`` row (scrubbed: no
email, no password, no second factor, ``display_name = 'Deleted user'``,
disabled, ``deleted_at`` set) is the pseudonymous id the kept rows point
at. Every portfolio's orders and fills (simulated ones are archived and
renamed ``Deleted portfolio <id>``) for the tax and journal history; the
feed (``alerts``); ``audit_log`` and ``consents`` (append only); registered
strategies and universes in the shared catalog.
"""

from __future__ import annotations

import shutil
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from stonks.accounts.audit import AuditLog
from stonks.accounts.hooks.base import EraseContext, account_hooks
from stonks.accounts.models import NotFound, User
from stonks.accounts.users import UserRepository
from stonks.app.errors import ConflictError, NotFoundError
from stonks.logging import get_logger
from stonks.store.state import SqliteState

_log = get_logger("stonks.accounts.erasure")

Clock = Callable[[], datetime]

DELETED_NAME = "Deleted user"

#: Kept without a name, as the docstring says (shown in the dialog and the
#: audit row).
KEPT = ("orders and fills", "alert feed", "security log", "accepted terms")

_LIVE_STAGES = ("live_small", "live_scale")


def _iso(ts: datetime) -> str:
    return ts.astimezone(UTC).isoformat(timespec="seconds")


class ErasureRefused(ConflictError):
    """Deletion is not possible yet. ``code`` says why; ``portfolios``
    names each live portfolio that blocks it."""

    def __init__(self, code: str, message: str, portfolios: list[dict[str, str]] | None = None):
        super().__init__(message)
        self.code = code  # type: ignore[misc]  # per reason
        self.portfolios = portfolios or []

    def problem_extensions(self) -> dict[str, object]:
        return {"blockers": [f"{p['name']} ({p['stage']})" for p in self.portfolios]}


class AccountErasure:
    def __init__(
        self,
        state: SqliteState,
        *,
        clock: Clock | None = None,
        data_dir: Path | None = None,
    ) -> None:
        self._state = state
        self._clock = clock or (lambda: datetime.now(UTC))
        self._data_dir = data_dir

    # ---- checks ----------------------------------------------------------------

    def blockers(self, user_id: str) -> list[dict[str, str]]:
        """Broker portfolios that must be closed first: above
        ``broker_paper``, or with open orders."""
        cols = self._columns("portfolios")
        stage = "live_stage" if "live_stage" in cols else "'sim_paper'"
        rows = self._state.sql(
            f"SELECT id, name, kind, {stage} AS stage FROM portfolios"
            " WHERE owner_id = ? AND kind = 'broker' AND status <> 'archived'",
            [user_id],
        )
        out = []
        for row in rows:
            open_orders = self._state.sql(
                "SELECT COUNT(*) AS n FROM orders WHERE portfolio_id = ?"
                " AND status IN ('pending', 'partially_filled')",
                [row["id"]],
            )[0]["n"]
            if row["stage"] in _LIVE_STAGES or open_orders:
                out.append({"id": row["id"], "name": row["name"], "stage": row["stage"]})
        return out

    def _check(self, user: User) -> None:
        if user.role.is_admin and user.status == "active" and not user.deleted:
            admins = self._state.sql(
                "SELECT COUNT(*) AS n FROM users WHERE role = 'admin' AND status = 'active'"
                " AND kind = 'human' AND deleted_at IS NULL"
            )[0]["n"]
            if admins <= 1:
                raise ErasureRefused(
                    "last_admin", "you are the only admin; make someone else an admin first"
                )
        blocking = self.blockers(user.id)
        if blocking:
            first = blocking[0]
            raise ErasureRefused(
                "live_portfolio",
                f"close your live portfolio first: {first['name']} is at the {first['stage']}"
                " stage; move it back to broker paper or cancel its open orders",
                blocking,
            )

    # ---- erase -------------------------------------------------------------------

    def erase(
        self,
        user_id: str,
        *,
        actor: str,
        by: str,
        ip: str | None = None,
        replay: bool = False,
        reason: str | None = None,
    ) -> None:
        """Erase one account. ``replay``: the deletion already happened once
        and a restore brought the account back (REQ-QUAL-PRIV-4), so the
        last-admin and live-portfolio checks that guard a first deletion
        are skipped. ``reason``: why an admin deleted it (kept in the
        audit row, REQ-BOOKS-SEC-4)."""
        with self._state.transaction():
            try:
                user = UserRepository(self._state).get(user_id)
            except NotFound:
                raise NotFoundError("this account no longer exists") from None
            if user.kind != "human":
                raise NotFoundError("this account no longer exists")
            if user.deleted:
                raise ConflictError("this account was already deleted")
            if not replay:
                self._check(user)
            now = _iso(self._clock())
            ctx = EraseContext(self._state, user_id, now=now, actor=actor, data_dir=self._data_dir)
            areas = []
            for hook in account_hooks():
                hook.erase(ctx)
                areas.append(hook.area)
            self._state.execute(
                "UPDATE users SET email = NULL, display_name = ?, password_hash = NULL,"
                " totp_secret_enc = NULL, mfa_enrolled_at = NULL, totp_last_step = NULL,"
                " status = 'disabled', deleted_at = ?, quota_overrides_json = '{}',"
                " risk_policy_json = '{}' WHERE id = ?",
                [DELETED_NAME, now, user_id],
            )
            AuditLog(self._state).record(
                actor,
                "account.deleted",
                "user",
                user_id,
                details={"by": by, "kept": list(KEPT), "areas": areas}
                | ({"reason": reason} if reason else {}),
                ip=ip,
            )
        for path in ctx.files:
            if path.is_dir():
                shutil.rmtree(path, ignore_errors=True)
            else:
                path.unlink(missing_ok=True)

    # ---- helpers -------------------------------------------------------------------

    def _columns(self, table: str) -> set[str]:
        return {r["name"] for r in self._state.sql(f"PRAGMA table_info('{table}')")}
