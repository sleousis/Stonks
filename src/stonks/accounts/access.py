"""End a person's ways in. The flows that do it (an account is disabled, a
deletion is asked for, a password or second factor is reset) all call
:func:`end_access` and give the reason. Each area's hook
(:meth:`~stonks.accounts.hooks.base.AccountDataHook.end_access`) knows what
it holds and what the reason ends, so a new kind of link or token is one
change in its own hook."""

from __future__ import annotations

from datetime import UTC, datetime

from stonks.accounts.hooks.base import AccessReason, EraseContext, account_hooks
from stonks.accounts.hooks.notify import unlink_telegram
from stonks.app.errors import ConflictError
from stonks.store.state import SqliteState


def _context(state: SqliteState, user_id: str, actor: str, now: datetime) -> EraseContext:
    at = now.astimezone(UTC).isoformat(timespec="seconds")
    return EraseContext(state, user_id, now=at, actor=actor)


def _all_ended(ctx: EraseContext) -> None:
    if ctx.settle():
        raise ConflictError("not everything could be stopped, so nothing was changed; try again")


def end_access(
    state: SqliteState, user_id: str, reason: AccessReason, *, actor: str, now: datetime
) -> None:
    """End everything ``reason`` ends, in the caller's transaction. Raises
    when a table refuses, so the caller's change never stands with a way in
    left open."""
    ctx = _context(state, user_id, actor, now)
    for hook in account_hooks():
        hook.end_access(ctx, reason)
    _all_ended(ctx)


def end_telegram(
    state: SqliteState, user_id: str, *, actor: str, reason: str, now: datetime
) -> bool:
    """Only the Telegram link, in the caller's transaction. True when a
    chat was linked."""
    ctx = _context(state, user_id, actor, now)
    linked = unlink_telegram(ctx, reason)
    _all_ended(ctx)
    return linked


def clear_second_factor(state: SqliteState, user_id: str) -> None:
    """Forget the authenticator, the recovery codes and the passkeys, in
    the caller's transaction. The next sign-in sets up new ones."""
    state.execute(
        "UPDATE users SET totp_secret_enc = NULL, mfa_enrolled_at = NULL,"
        " totp_last_step = NULL, mfa_failures = 0, mfa_locked_at = NULL WHERE id = ?",
        [user_id],
    )
    for table in ("recovery_codes", "passkeys"):
        state.execute(f"DELETE FROM {table} WHERE user_id = ?", [user_id])
