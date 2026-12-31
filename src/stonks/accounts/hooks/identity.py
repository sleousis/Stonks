"""Identity: sign-in, second factor, tokens and the person's own row.

Every reason to end access revokes the API tokens, sessions and email links. Erase keeps the token rows,
revoked, for the security log, and deletes their use log, sessions, recovery codes, passkeys, link
tokens and queued account emails. The ``users`` row itself is scrubbed by
:class:`~stonks.accounts.erasure.AccountErasure` after every hook ran: it
is the pseudonymous id the kept rows point at.

Export holds the profile, accepted terms, token names and the security
log of the person's own actions. Sessions, recovery codes, link tokens and
queued emails hold only hashes and links, so they are never exported.
"""

from __future__ import annotations

from typing import ClassVar

from stonks.accounts.hooks.base import (
    AccessReason,
    AccountDataHook,
    EraseContext,
    ExportContext,
    Rows,
)

#: Deleted on erase, never exported (hashes, links, one-time codes).
_SECRET_ONLY: tuple[tuple[str, str], ...] = (
    ("recovery_codes", "user_id"),
    ("account_tokens", "user_id"),
    ("account_emails", "user_id"),
    ("mfa_recovery_requests", "user_id"),
    ("idempotency_keys", "user_id"),
    ("sessions", "user_id"),
)


class IdentityHook(AccountDataHook):
    area = "identity"
    order = 30
    personal: ClassVar[tuple[tuple[str, str], ...]] = (
        *_SECRET_ONLY,
        ("passkeys", "user_id"),
        ("api_token_uses", "user_id"),
        ("usage_counters", "user_id"),
        ("onboarding_steps", "user_id"),
        ("onboarding_status", "user_id"),
        ("whats_new_seen", "user_id"),
        ("access_requests", "user_id"),
        ("demo_portfolios", "user_id"),
    )
    kept: ClassVar[tuple[tuple[str, str], ...]] = (
        ("api_tokens", "user_id"),
        ("consents", "user_id"),
    )
    handles: ClassVar[tuple[str, ...]] = ("users", "audit_log")

    def end_access(self, ctx: EraseContext, reason: AccessReason) -> None:
        open_rows = "user_id = ? AND revoked_at IS NULL"
        for table in ("api_tokens", "sessions"):
            ctx.update(table, "revoked_at = ?", open_rows, [ctx.now, ctx.user_id])
        links = f"{open_rows} AND used_at IS NULL"
        if reason == "mfa_recovered":
            # it may be the reset link being used right now that applied it
            links += " AND purpose <> 'reset_password'"
        ctx.update("account_tokens", "revoked_at = ?", links, [ctx.now, ctx.user_id])

    def export(self, ctx: ExportContext) -> dict[str, Rows]:
        out = super().export(ctx)
        for table, _ in _SECRET_ONLY:
            out.pop(table, None)
        out["users"] = ctx.rows("users", "id = ?", [ctx.user_id])
        out["audit_log"] = ctx.rows(
            "audit_log",
            "actor = ? OR (target_kind = 'user' AND target_id = ?) ORDER BY id",
            [f"user:{ctx.user_id}", ctx.user_id],
        )
        return out
