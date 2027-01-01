"""The daily ``account_cleanup`` job (REQ-ACCT-SIGNUP-26).

- Deletes self-service accounts whose email was never confirmed within
  ``[accounts.signup] unverified_days`` (they own nothing).
- Erases accounts whose owner asked for it seven days ago and did not sign
  in since (REQ-ACCT-REG-9).
- Expires data exports past their 24 hours and deletes their files.
- Prunes sign-up rate-limit rows, spent or dead link tokens and sent
  account emails older than 30 days.
- Prunes notification outbox, delivery and feed rows past their retention
  (180 days, REQ-NOTIF-DELIV-9; ``stonks.notify.retention``).

Each step stands alone: one that fails, or a record it cannot handle, is
named in the result and the rest go on.

State only (SQLite), so every scheduler backend runs it the same way.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from stonks.logging import get_logger
from stonks.store.state import SqliteState

_log = get_logger("stonks.signup.cleanup")

KEEP_DAYS = 30


def _iso(ts: datetime) -> str:
    return ts.astimezone(UTC).isoformat(timespec="seconds")


def run_cleanup(settings: Any, *, clock: Callable[[], datetime] | None = None) -> dict[str, Any]:
    """One pass over the state file ``settings`` names. Returns the counts of
    each step that ran, and under ``failed`` the steps that raised or left
    a record behind (:func:`~stonks.scheduling.jobs.cleanup_outcome`)."""
    from stonks.accounts.data_export import DataExportService
    from stonks.accounts.deletion import AccountDeletion
    from stonks.auth.service import AuthService
    from stonks.notify.retention import prune_notifications
    from stonks.notify.settings import OutboxSettings
    from stonks.signup.mailer import mailer_from_env
    from stonks.signup.service import SignupService

    now = (clock or (lambda: datetime.now(UTC)))()
    path = Path(settings.state.path)

    @contextmanager
    def factory() -> Iterator[SqliteState]:
        with SqliteState(path) as state:
            yield state

    mailer = mailer_from_env()
    auth = AuthService(factory, settings=settings.auth)
    signup = SignupService(
        factory,
        auth=auth,
        settings=lambda: settings.accounts.signup,
        mailer=mailer,
        clock=lambda: now,
    )
    exports = DataExportService(factory, data_dir=lambda: path.parent, clock=lambda: now)
    cutoff = _iso(now - timedelta(days=KEEP_DAYS))

    def deletions() -> dict[str, int]:
        with SqliteState(path) as state:
            return AccountDeletion(
                state, clock=lambda: now, data_dir=path.parent, mailer=mailer
            ).run_due()

    def delete(sql: str, params: list[object]) -> dict[str, int]:
        with SqliteState(path) as state, state.transaction():
            return {"pruned": int(state.execute(sql, params).rowcount or 0)}

    def notifications() -> dict[str, int]:
        with SqliteState(path) as state:
            return prune_notifications(state, OutboxSettings(), now=now)

    #: Step name, what it runs, and the count of the result behind each key.
    steps: list[tuple[str, Callable[[], dict[str, int]], dict[str, str]]] = [
        ("unverified_accounts", signup.purge_unverified, {"purged_unverified": "purged"}),
        ("data_exports", exports.expire, {"exports_expired": "expired"}),
        (
            "account_deletions",
            deletions,
            {"accounts_erased": "erased", "deletions_blocked": "blocked"},
        ),
        (
            "signup_attempts",
            lambda: delete("DELETE FROM signup_attempts WHERE created_at < ?", [cutoff]),
            {"attempts_pruned": "pruned"},
        ),
        (
            "account_tokens",
            lambda: delete(
                "DELETE FROM account_tokens WHERE created_at < ?"
                " AND (used_at IS NOT NULL OR revoked_at IS NOT NULL OR expires_at < ?)",
                [cutoff, _iso(now)],
            ),
            {"tokens_pruned": "pruned"},
        ),
        (
            "account_emails",
            lambda: delete(
                # A warning email that was given up stays for the retention job,
                # which then warns again instead of deleting the account.
                "DELETE FROM account_emails WHERE created_at < ? AND (status = 'sent'"
                " OR (status = 'dead' AND NOT EXISTS (SELECT 1 FROM users u"
                " WHERE u.id = account_emails.user_id"
                " AND u.dormant_warned_at <= account_emails.created_at)))",
                [cutoff],
            ),
            {"emails_pruned": "pruned"},
        ),
        ("notifications", notifications, {"notifications_pruned": "outbox"}),
    ]
    out: dict[str, Any] = {}
    failed: list[str] = []
    for name, run, keys in steps:
        try:
            counts = run()
        except Exception as exc:  # one step never stops the others
            _log.error("signup.cleanup_step_failed", step=name, error_type=type(exc).__name__)
            failed.append(name)
            continue
        out |= {key: counts[count] for key, count in keys.items()}
        if counts.get("failed"):
            failed.append(name)
    out["failed"] = failed
    _log.info("signup.cleanup", **out)
    return out
