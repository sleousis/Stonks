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


def run_cleanup(settings: Any, *, clock: Callable[[], datetime] | None = None) -> dict[str, int]:
    """One pass over the state file ``settings`` names. Returns counts."""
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
    purged = signup.purge_unverified()
    expired = DataExportService(factory, data_dir=lambda: path.parent, clock=lambda: now).expire()
    with SqliteState(path) as state:
        deletion = AccountDeletion(
            state, clock=lambda: now, data_dir=path.parent, mailer=mailer
        ).run_due()
    cutoff = _iso(now - timedelta(days=KEEP_DAYS))
    with SqliteState(path) as state, state.transaction():
        attempts = state.execute(
            "DELETE FROM signup_attempts WHERE created_at < ?", [cutoff]
        ).rowcount
        tokens = state.execute(
            "DELETE FROM account_tokens WHERE created_at < ?"
            " AND (used_at IS NOT NULL OR revoked_at IS NOT NULL OR expires_at < ?)",
            [cutoff, _iso(now)],
        ).rowcount
        emails = state.execute(
            "DELETE FROM account_emails WHERE created_at < ? AND status IN ('sent', 'dead')",
            [cutoff],
        ).rowcount
    with SqliteState(path) as state:
        notes = prune_notifications(state, OutboxSettings(), now=now)
    out = {
        "notifications_pruned": notes["outbox"],
        "purged_unverified": purged,
        "accounts_erased": deletion["erased"],
        "deletions_blocked": deletion["blocked"],
        "exports_expired": expired,
        "attempts_pruned": int(attempts or 0),
        "tokens_pruned": int(tokens or 0),
        "emails_pruned": int(emails or 0),
    }
    _log.info("signup.cleanup", **out)
    return out
