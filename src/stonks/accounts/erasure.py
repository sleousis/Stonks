"""``AccountErasure``: delete a person's account (REQ-ACCT-SIGNUP-25,
REQ-ACCT-ID-12, Owner ACCT5).

One transaction. Refused while the person is the last active admin, or owns
a broker portfolio above ``broker_paper`` or one with open orders (close it
first: real money has records a broker and a tax office may ask for).

What goes:

- every session and API token (revoked), recovery codes, link tokens,
  queued account emails, data exports (rows and files);
- follows; push devices, Telegram links, notification settings and
  deliveries; price and screen alerts, screens, watchlists; assistant and
  research history; onboarding; Studio drafts that were never registered;
  journal playbooks; broker connections and their stored credentials;
- the free text a person wrote on their portfolios (journal notes, trade
  notes and labels, cash-flow notes).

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
"""

from __future__ import annotations

import shutil
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from stonks.accounts.audit import AuditLog
from stonks.accounts.models import NotFound, User
from stonks.accounts.users import UserRepository
from stonks.app.errors import ConflictError, NotFoundError
from stonks.logging import get_logger
from stonks.store.state import SqliteState

_log = get_logger("stonks.accounts.erasure")

Clock = Callable[[], datetime]

DELETED_NAME = "Deleted user"

#: Rows of the person, deleted by their user column. Order matters where a
#: table references another one here (children first).
_PERSONAL: tuple[tuple[str, str], ...] = (
    ("recovery_codes", "user_id"),
    ("account_tokens", "user_id"),
    ("account_emails", "user_id"),
    ("usage_counters", "user_id"),
    ("push_subscriptions", "user_id"),
    ("notification_settings", "user_id"),
    ("notification_prefs", "user_id"),
    ("notification_deliveries", "user_id"),
    ("notification_outbox", "user_id"),
    ("event_alert_prefs", "user_id"),
    ("economic_alert_prefs", "user_id"),
    ("briefing_prefs", "user_id"),
    ("telegram_link_codes", "user_id"),
    ("telegram_links", "user_id"),
    ("onboarding_steps", "user_id"),
    ("onboarding_status", "user_id"),
    ("price_alert_rules", "owner_id"),
    ("screen_alerts", "owner_id"),
    ("screens", "owner_id"),
    ("watchlists", "owner_id"),
    ("assistant_turns", "owner_id"),
    ("assistant_conversations", "owner_id"),
    ("assistant_freezes", "user_id"),
    ("research_sessions", "owner_id"),
    ("journal_playbooks", "owner_id"),
    ("demo_portfolios", "user_id"),
    ("order_drafts", "owner_id"),
    ("statement_imports", "user_id"),
    ("sessions", "user_id"),
)

#: Kept without a name, as the docstring says (shown in the dialog and the
#: audit row).
KEPT = ("orders and fills", "alert feed", "security log", "accepted terms")

#: Free text a person wrote on a portfolio, deleted with the account. The
#: portfolio's orders and fills stay.
_PORTFOLIO_TEXT: tuple[str, ...] = ("trade_labels", "trade_annotations", "journal_notes")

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
    ) -> None:
        """Erase one account. ``replay``: the deletion already happened once
        and a restore brought the account back (REQ-QUAL-PRIV-4), so the
        last-admin and live-portfolio checks that guard a first deletion
        are skipped."""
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
            self._state.execute(
                "UPDATE api_tokens SET revoked_at = ? WHERE user_id = ? AND revoked_at IS NULL",
                [now, user_id],
            )
            self._follows(user_id, now)
            files = self._exports(user_id)
            for table, column in _PERSONAL:
                self._delete(table, f"{column} = ?", [user_id])
            self._drafts(user_id)
            self._connections(user_id)
            self._portfolios(user_id)
            heir, universes = self._universes(user_id, actor)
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
                details={
                    "by": by,
                    "kept": list(KEPT),
                    "universes": universes,
                    "universes_to": heir,
                },
                ip=ip,
            )
        for path in files:
            if path.is_dir():
                shutil.rmtree(path, ignore_errors=True)
            else:
                path.unlink(missing_ok=True)

    # ---- helpers -------------------------------------------------------------------

    def _columns(self, table: str) -> set[str]:
        return {r["name"] for r in self._state.sql(f"PRAGMA table_info('{table}')")}

    def _has(self, table: str) -> bool:
        return bool(
            self._state.sql(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", [table]
            )
        )

    def _delete(self, table: str, where: str, params: list[object]) -> bool:
        """Delete in a savepoint; a table missing or held by a reference is
        skipped (logged) rather than failing the whole erasure."""
        if not self._has(table):
            return True
        self._state.execute("SAVEPOINT erase_row")
        try:
            self._state.execute(f"DELETE FROM {table} WHERE {where}", params)
        except Exception as exc:
            self._state.execute("ROLLBACK TO erase_row")
            self._state.execute("RELEASE erase_row")
            _log.warning("account.erase_skipped", table=table, error_type=type(exc).__name__)
            return False
        self._state.execute("RELEASE erase_row")
        return True

    def _follows(self, user_id: str, now: str) -> None:
        if not self._delete("subscriptions", "user_id = ?", [user_id]):
            self._state.execute(
                "UPDATE subscriptions SET enabled = 0, paused_reason = 'user_deleted',"
                " updated_at = ? WHERE user_id = ?",
                [now, user_id],
            )

    def _exports(self, user_id: str) -> list[Path]:
        rows = self._state.sql("SELECT path FROM account_exports WHERE user_id = ?", [user_id])
        self._state.execute("DELETE FROM account_exports WHERE user_id = ?", [user_id])
        if self._data_dir is None:
            return []
        out = [self._data_dir / r["path"] for r in rows if r["path"]]
        folder = self._data_dir / "exports" / user_id
        return [*out, folder]

    def _drafts(self, user_id: str) -> None:
        if not self._has("strategy_drafts"):
            return
        cols = self._columns("strategy_drafts")
        where = "owner_id = ?"
        if "registered_id" in cols:
            where += " AND registered_id IS NULL"
        elif "strategy_id" in cols:
            where += " AND strategy_id IS NULL"
        self._delete("strategy_drafts", where, [user_id])

    def _connections(self, user_id: str) -> None:
        if not self._has("broker_connections"):
            return
        ids = [
            r["id"]
            for r in self._state.sql(
                "SELECT id FROM broker_connections WHERE user_id = ?", [user_id]
            )
        ]
        for cid in ids:
            if not self._delete("broker_connections", "id = ?", [cid]):
                # Referenced by a kept broker portfolio: drop the secrets.
                cols = self._columns("broker_connections")
                secret_cols = [c for c in cols if "enc" in c or "secret" in c or "token" in c]
                if secret_cols:
                    sets = ", ".join(f"{c} = NULL" for c in secret_cols)
                    self._delete_secrets(cid, sets)

    def _delete_secrets(self, cid: str, sets: str) -> None:
        self._state.execute("SAVEPOINT erase_secret")
        try:
            self._state.execute(f"UPDATE broker_connections SET {sets} WHERE id = ?", [cid])
        except Exception:
            self._state.execute("ROLLBACK TO erase_secret")
        self._state.execute("RELEASE erase_secret")

    def _heir(self, user_id: str, actor: str) -> str | None:
        """The admin who takes over the person's universes: the deleting
        admin, else the longest-serving active admin."""
        admins = self._state.sql(
            "SELECT id FROM users WHERE role = 'admin' AND status = 'active'"
            " AND kind = 'human' AND deleted_at IS NULL AND id <> ?"
            " ORDER BY created_at, id",
            [user_id],
        )
        ids = [r["id"] for r in admins]
        by = actor.removeprefix("user:")
        if by in ids:
            return by
        return ids[0] if ids else None

    def _universes(self, user_id: str, actor: str) -> tuple[str | None, list[str]]:
        """Hand the person's universes to an admin. With no admin left (a
        replayed deletion) they stay under the pseudonymous id, still
        private: never ownerless, which would open them to everyone."""
        if not self._has("universe_access"):
            return None, []
        ids = [
            r["universe_id"]
            for r in self._state.sql(
                "SELECT universe_id FROM universe_access WHERE owner_id = ? ORDER BY universe_id",
                [user_id],
            )
        ]
        heir = self._heir(user_id, actor) if ids else None
        if heir is None:
            return None, ids
        self._state.execute(
            "UPDATE universe_access SET owner_id = ?, updated_at = ? WHERE owner_id = ?",
            [heir, _iso(self._clock()), user_id],
        )
        return heir, ids

    def _portfolios(self, user_id: str) -> None:
        """Keep every portfolio's orders and fills under the pseudonymous
        id, delete the free text written on them, and archive and rename
        the simulated ones (a broker portfolio keeps its name for the
        broker's statements)."""
        rows = self._state.sql("SELECT id, kind FROM portfolios WHERE owner_id = ?", [user_id])
        for row in rows:
            pid = row["id"]
            for table in _PORTFOLIO_TEXT:
                self._delete(table, "portfolio_id = ?", [pid])
            if self._has("portfolio_cash_flows"):
                self._state.execute(
                    "UPDATE portfolio_cash_flows SET note = NULL WHERE portfolio_id = ?", [pid]
                )
            if row["kind"] == "simulated":
                self._state.execute(
                    "UPDATE portfolios SET status = 'archived', name = ? WHERE id = ?",
                    [f"Deleted portfolio {pid}", pid],
                )
