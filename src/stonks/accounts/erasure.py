"""``AccountErasure``: delete a person's account (REQ-ACCT-SIGNUP-25,
REQ-ACCT-ID-12, Owner ACCT5).

One transaction. Refused while the person is the last active admin, or owns
a broker portfolio above ``broker_paper`` or one with open orders (close it
first: real money has records a broker and a tax office may ask for).

Each area that holds a person's data has a hook in
:mod:`stonks.accounts.hooks`, found by :mod:`stonks.core.discovery`
(REQ-QUAL-XA-2). The hooks run in order inside the transaction. First every
hook's ``stop``: follows go off, working orders on simulated portfolios and
waiting tickets are cancelled, tokens, sessions, devices and Telegram links
are revoked (REQ-ACCT-REG-9). A person's own request runs this part at once
and the rest seven days later (:mod:`stonks.accounts.deletion`). Then every
hook's ``erase``: sessions, calendar links, alerts, screens, watchlists,
assistant history, unregistered Studio drafts, statement imports, journal
playbooks, the free text written on portfolios and broker credentials go.

All or nothing: when any table refuses a write, nothing is erased. The
audit log names the tables, the account stays due and the daily cleanup
tries again, so nobody is told their data is gone while some of it stays.

What stays, anonymised (Owner ACCT5): the ``users`` row (scrubbed: no
email, no password, no second factor, ``display_name = 'Deleted user'``,
disabled, ``deleted_at`` set) is the pseudonymous id the kept rows point
at. Every portfolio's orders and fills (simulated ones are archived and
renamed ``Deleted portfolio <id>``) for the tax and journal history; the
feed (``alerts``); ``audit_log`` and ``consents`` (append only); registered
strategies in the shared catalog; jobs (they name only the pseudonymous id).

What passes on (REQ-DATA-GOV-6, REQ-UNIV-OPEN-6): the universes the person
made. Lab runs, screens and the daily tick may name them, so they are
never deleted. Each passes to an admin (the admin who deleted the account,
else the longest-serving active admin) and keeps its sharing switch. The
audit row lists them. Market data and ingest runs are global and are never
touched here.


With a mailer, the person gets one last security email at the address the
account had, saying the account was deleted (REQ-ACCT-REG-18). It is
queued without a user id, so the erasure does not take it away, and the
address leaves the queue once it is sent.
"""

from __future__ import annotations

import shutil
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from stonks.accounts.access import clear_second_factor
from stonks.accounts.audit import AuditLog
from stonks.accounts.hooks.base import EraseContext, account_hooks
from stonks.accounts.models import NotFound, User
from stonks.accounts.users import UserRepository
from stonks.app.errors import ConflictError, NotFoundError
from stonks.logging import get_logger
from stonks.store.state import SqliteState

if TYPE_CHECKING:
    from stonks.signup.mailer import TransactionalMailer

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


class ErasureIncomplete(ErasureRefused):
    """A table would not let go of the person's rows, so nothing was erased."""

    def __init__(
        self,
        tables: list[str],
        message: str = "the account could not be deleted completely, so nothing was deleted yet;"
        " Stonks tries again every day",
    ) -> None:
        super().__init__("conflict", message)
        self.tables = tables


class AccountErasure:
    def __init__(
        self,
        state: SqliteState,
        *,
        clock: Clock | None = None,
        data_dir: Path | None = None,
        mailer: TransactionalMailer | None = None,
    ) -> None:
        self._state = state
        self._clock = clock or (lambda: datetime.now(UTC))
        self._data_dir = data_dir
        self._mailer = mailer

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

    def last_admin(self, user: User) -> bool:
        """Nobody else could run the install: no other active admin who is
        staying (one who asked to be deleted does not count)."""
        if not user.role.is_admin or user.status != "active" or user.deleted:
            return False
        return not self._state.sql(
            "SELECT 1 FROM users WHERE role = 'admin' AND status = 'active' AND kind = 'human'"
            " AND deleted_at IS NULL AND deletion_due_at IS NULL AND id <> ? LIMIT 1",
            [user.id],
        )

    def staying(self, user_id: str) -> list[dict[str, object]]:
        """Positions at a broker as of the last sync, which a deletion does
        not touch ("These stay at your broker account", REQ-ACCT-REG-9)."""
        rows = self._state.sql(
            "SELECT p.name AS portfolio, COALESCE(b.ticker, b.raw_symbol) AS symbol, b.quantity"
            " FROM broker_positions b JOIN portfolios p ON p.id = b.portfolio_id"
            " WHERE p.owner_id = ? AND p.status <> 'archived' AND b.quantity <> 0"
            " AND b.snapshot_id = (SELECT id FROM portfolio_snapshots s"
            " WHERE s.portfolio_id = p.id AND s.source = 'sync'"
            " ORDER BY s.as_of DESC, s.id DESC LIMIT 1)"
            " ORDER BY p.name, symbol",
            [user_id],
        )
        return [dict(r) for r in rows]

    def check(self, user: User) -> None:
        """Raise :class:`ErasureRefused` while something blocks it."""
        if self.last_admin(user):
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

    # ---- stop ------------------------------------------------------------------------

    @staticmethod
    def stop(ctx: EraseContext) -> None:
        """Every hook's ``stop``, in order: follows off, then working orders
        cancelled. Then every way in ends."""
        hooks = account_hooks()
        for hook in hooks:
            hook.stop(ctx)
        for hook in hooks:
            hook.end_access(ctx, "deletion")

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
        still: Callable[[str], bool] | None = None,
    ) -> bool:
        """Erase one account. ``replay``: the deletion already happened once
        and a restore brought the account back (REQ-QUAL-PRIV-4), so the
        last-admin and live-portfolio checks that guard a first deletion
        are skipped. ``reason``: why an admin deleted it (kept in the
        audit row, REQ-BOOKS-SEC-4). :class:`ErasureIncomplete` when a table
        refused a write: nothing is erased and the account stays due.
        ``still`` is asked inside the write lock, and False when it says no.
        The person's files go after the commit, so an erasure that rolls
        back has lost none."""
        try:
            return self._erase(
                user_id, actor=actor, by=by, ip=ip, replay=replay, reason=reason, still=still
            )
        except ErasureIncomplete as exc:
            # a caller's transaction still has to roll back
            if not self._state.con.in_transaction:
                self.keep_due(user_id, exc, actor=actor, ip=ip, close=replay)
            raise

    def erase_each(
        self, user_ids: Iterable[str], *, still: Callable[[str], bool], actor: str, by: str
    ) -> dict[str, int]:
        """Erase several accounts for a daily job. ``still`` is asked again
        inside the write lock: a sign-in may have just kept the account. One
        that is refused (a live portfolio) or that fails is logged, waits
        for the next run and never stops the others."""
        counts = {"erased": 0, "blocked": 0, "failed": 0}
        for user_id in user_ids:
            try:
                if self.erase(user_id, actor=actor, by=by, still=still):
                    counts["erased"] += 1
            except ErasureIncomplete:  # noted by erase, which keeps it due
                counts["blocked"] += 1
            except ErasureRefused as exc:
                counts["blocked"] += 1
                _log.warning("account.deletion_blocked", user_id=user_id, code=exc.code)
            except (ConflictError, NotFoundError):
                counts["blocked"] += 1
                _log.warning("account.deletion_failed", user_id=user_id)
            except Exception as exc:
                counts["failed"] += 1
                _log.error(
                    "account.deletion_failed", user_id=user_id, error_type=type(exc).__name__
                )
        return counts

    def keep_due(
        self,
        user_id: str,
        exc: ErasureIncomplete,
        *,
        actor: str,
        ip: str | None = None,
        close: bool = False,
    ) -> None:
        """After an erasure that did not stand: name the tables in the audit
        log and leave the account due for the daily cleanup. ``close``: the
        person was erased before (a restore brought them back), so nobody
        signs in to the account meanwhile."""
        now = _iso(self._clock())
        _log.error("account.erasure_incomplete", user_id=user_id, tables=exc.tables)
        with self._state.transaction():
            self._state.execute(
                "UPDATE users SET deletion_requested_at = COALESCE(deletion_requested_at, ?),"
                " deletion_due_at = COALESCE(deletion_due_at, ?)"
                + (", status = 'disabled'" if close else "")
                + " WHERE id = ?",
                [now, now, user_id],
            )
            AuditLog(self._state).record(
                actor,
                "account.deletion_incomplete",
                "user",
                user_id,
                details={"tables": exc.tables},
                ip=ip,
            )

    def _erase(
        self,
        user_id: str,
        *,
        actor: str,
        by: str,
        ip: str | None,
        replay: bool,
        reason: str | None,
        still: Callable[[str], bool] | None,
    ) -> bool:
        with self._state.transaction():
            if still is not None and not still(user_id):
                return False
            try:
                user = UserRepository(self._state).get(user_id)
            except NotFound:
                raise NotFoundError("this account no longer exists") from None
            if user.kind != "human":
                raise NotFoundError("this account no longer exists")
            if user.deleted:
                raise ConflictError("this account was already deleted")
            if not replay:
                self.check(user)
            now = _iso(self._clock())
            ctx = EraseContext(self._state, user_id, now=now, actor=actor, data_dir=self._data_dir)
            areas = []
            self.stop(ctx)
            for hook in account_hooks():
                hook.erase(ctx)
                areas.append(hook.area)
            if held := ctx.settle():
                raise ErasureIncomplete(held)
            self._state.execute(
                "UPDATE users SET email = NULL, display_name = ?, password_hash = NULL,"
                " timezone = 'UTC', timezone_set_at = NULL,"
                " status = 'disabled', deleted_at = ?, quota_overrides_json = '{}',"
                " risk_policy_json = '{}', deletion_requested_at = NULL, deletion_due_at = NULL"
                " WHERE id = ?",
                [DELETED_NAME, now, user_id],
            )
            clear_second_factor(self._state, user_id)
            if not replay:
                self._farewell(user)
            AuditLog(self._state).record(
                actor,
                "account.deleted",
                "user",
                user_id,
                details={"by": by, "kept": list(KEPT), "areas": areas}
                | ctx.details
                | ({"reason": reason} if reason else {}),
                ip=ip,
            )
        for path in ctx.files:
            if path.is_dir():
                shutil.rmtree(path, ignore_errors=True)
            else:
                path.unlink(missing_ok=True)
        return True

    # ---- helpers -------------------------------------------------------------------

    def _farewell(self, user: User) -> None:
        """The account deleted email, to the address the account had."""
        mailer = self._mailer
        if mailer is None or not user.email:
            return
        from stonks.signup.mailer import account_deleted_email

        try:
            if mailer.available:
                mailer.queue(
                    self._state,
                    user_id=None,
                    to=user.email,
                    email=account_deleted_email(user.display_name),
                )
        except Exception as exc:  # the deletion stands without its email
            _log.error("account.farewell_failed", error_type=type(exc).__name__)

    def _columns(self, table: str) -> set[str]:
        return {r["name"] for r in self._state.sql(f"PRAGMA table_info('{table}')")}
