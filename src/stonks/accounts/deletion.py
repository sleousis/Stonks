"""``AccountDeletion``: a person deletes their own account, with seven days
in which signing in cancels it (REQ-ACCT-REG-9, REQ-QUAL-OPEN-15).

- :meth:`~AccountDeletion.request` refuses while something blocks it
  (:class:`~stonks.accounts.erasure.ErasureRefused`), then runs every
  hook's ``stop`` at once: follows off, working paper orders and waiting
  tickets cancelled, sessions, tokens, devices and Telegram revoked.
- :meth:`~AccountDeletion.cancel` is called when a full sign-in (password
  and second factor) completes. Nothing was erased, so the account is as
  it was. The follows stay off until the person turns them on again.
- :meth:`~AccountDeletion.run_due` is part of the daily
  ``account_cleanup`` job and erases each account past its day
  (:class:`~stonks.accounts.erasure.AccountErasure`).
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from stonks.accounts.audit import AuditLog
from stonks.accounts.erasure import AccountErasure, ErasureIncomplete, ErasureRefused
from stonks.accounts.hooks.base import EraseContext
from stonks.accounts.users import UserRepository
from stonks.app.errors import ConflictError, NotFoundError
from stonks.logging import get_logger
from stonks.store.state import SqliteState

if TYPE_CHECKING:
    from stonks.signup.mailer import TransactionalMailer

_log = get_logger("stonks.accounts.deletion")

#: Days in which a sign-in cancels the deletion (REQ-ACCT-REG-9).
GRACE_DAYS = 7
CLEANUP_ACTOR = "service:scheduler"


def _iso(ts: datetime) -> str:
    return ts.astimezone(UTC).isoformat(timespec="seconds")


class AccountDeletion:
    def __init__(
        self,
        state: SqliteState,
        *,
        clock: Callable[[], datetime] | None = None,
        data_dir: Path | None = None,
        mailer: TransactionalMailer | None = None,
    ) -> None:
        self._state = state
        self._clock = clock or (lambda: datetime.now(UTC))
        self._data_dir = data_dir
        self._mailer = mailer

    def request(self, user_id: str, *, actor: str, ip: str | None = None) -> str:
        """Stop everything now and erase in seven days. Returns the day
        (ISO-8601 UTC)."""
        due = _iso(self._clock() + timedelta(days=GRACE_DAYS))
        with self._state.transaction():
            user = UserRepository(self._state).get(user_id)
            if user.kind != "human" or user.deleted:
                raise NotFoundError("this account no longer exists")
            AccountErasure(self._state).check(user)
            held = self._stop(user_id, due=due, actor=actor)
            if held:  # a way in stayed open: say so instead of "stopped"
                raise ErasureIncomplete(
                    held, "not everything could be stopped, so nothing was changed; try again"
                )
            AuditLog(self._state).record(
                actor,
                "account.deletion_requested",
                "user",
                user_id,
                details={"due_at": due},
                ip=ip,
            )
            self._tell(user_id, due)
        return due

    def _tell(self, user_id: str, due: str) -> None:
        """A security email with the day and how to keep the account
        (REQ-ACCT-REG-18). The account deleted email follows on that day."""
        if self._mailer is None:
            return
        from stonks.signup.mailer import queue_security_email

        queue_security_email(
            self._mailer,
            self._state,
            user_id,
            "Your account will be deleted",
            f"Your personal data goes after {due[:16].replace('T', ' ')} UTC. Sign in before"
            " then to keep the account. Didn't ask for this? Sign in and change your password.",
            "/login",
        )

    def _stop(self, user_id: str, *, due: str, actor: str) -> list[str]:
        """Every hook's ``stop``. Returns the tables that refused a write."""
        now = _iso(self._clock())
        ctx = EraseContext(self._state, user_id, now=now, actor=actor, data_dir=self._data_dir)
        AccountErasure.stop(ctx)
        held = ctx.settle()
        self._state.execute(
            "UPDATE users SET deletion_requested_at = ?, deletion_due_at = ? WHERE id = ?",
            [now, due, user_id],
        )
        return held

    def cancel(self, user_id: str, *, actor: str, ip: str | None = None) -> bool:
        """Keep the account. False when nobody asked to delete it."""
        with self._state.transaction():
            changed = self._state.execute(
                "UPDATE users SET deletion_requested_at = NULL, deletion_due_at = NULL"
                " WHERE id = ? AND deletion_due_at IS NOT NULL",
                [user_id],
            ).rowcount
            if changed:
                AuditLog(self._state).record(
                    actor, "account.deletion_cancelled", "user", user_id, ip=ip
                )
        return bool(changed)

    def run_due(self) -> dict[str, int]:
        """Erase every account past its day. One that is blocked again (a
        live portfolio) waits for the next run and is logged. So does one
        that fails, and the others go on."""
        now = _iso(self._clock())
        ids = [
            r["id"]
            for r in self._state.sql(
                "SELECT id FROM users WHERE deletion_due_at <= ? ORDER BY deletion_due_at", [now]
            )
        ]
        erased = blocked = failed = 0
        erasure = AccountErasure(
            self._state, clock=self._clock, data_dir=self._data_dir, mailer=self._mailer
        )
        for user_id in ids:
            try:
                # Asked again inside the write lock: a sign-in may have just
                # cancelled it.
                with self._state.transaction():
                    if not self._still_due(user_id, now):
                        continue
                    erasure.erase(user_id, actor=CLEANUP_ACTOR, by="self")
                erased += 1
            except ErasureIncomplete as exc:
                blocked += 1
                erasure.keep_due(user_id, exc, actor=CLEANUP_ACTOR)
            except ErasureRefused as exc:
                blocked += 1
                _log.warning("account.deletion_blocked", user_id=user_id, code=exc.code)
            except (ConflictError, NotFoundError):
                blocked += 1
                _log.warning("account.deletion_failed", user_id=user_id)
            except Exception as exc:  # one account never stops the others
                failed += 1
                _log.error(
                    "account.deletion_failed", user_id=user_id, error_type=type(exc).__name__
                )
        return {"erased": erased, "blocked": blocked, "failed": failed}

    def _still_due(self, user_id: str, now: str) -> bool:
        return bool(
            self._state.sql(
                "SELECT 1 FROM users WHERE id = ? AND deletion_due_at <= ?", [user_id, now]
            )
        )

    # ---- after a restore ---------------------------------------------------------

    def carry_over(self, replaced: dict[str, str | None] | None) -> None:
        """Bring the waiting deletions of a restored state in line with the
        state it replaced (``replaced``: user id to due day, ``None`` when
        there is no such state). A deletion asked for after the backup is
        asked for again, one cancelled after it stays cancelled, and one
        nobody can vouch for gets its seven days anew, so a restore never
        erases a person who had signed in again."""
        actor = "service:restore"
        known = replaced or {}
        fresh = _iso(self._clock() + timedelta(days=GRACE_DAYS))
        with self._state.transaction():
            rows = self._state.sql(
                "SELECT id, deletion_due_at AS due FROM users"
                " WHERE kind = 'human' AND deleted_at IS NULL"
            )
            for row in rows:
                uid, due = row["id"], row["due"]
                if uid in known and known[uid] is None:
                    self.cancel(uid, actor=actor)
                elif uid in known:
                    self._stop(uid, due=str(known[uid]), actor=actor)
                elif due is not None:
                    self._state.execute(
                        "UPDATE users SET deletion_due_at = ? WHERE id = ?", [fresh, uid]
                    )
