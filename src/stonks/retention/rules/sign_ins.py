"""Sign-in records (REQ-ACCT-AUD-6): login attempts, ended sessions and
expired API tokens, deleted ``sign_in_days`` after they stopped mattering.
What happened stays in the audit log, which no rule prunes.

A revoked API token that has not expired yet is kept: after a restore from
an older backup, this row is what revokes the token again
(:mod:`stonks.ops.restored_tokens`). Spent email links (``account_tokens``)
go after 30 days with the ``account_cleanup`` job.
"""

from __future__ import annotations

from datetime import timedelta
from typing import ClassVar

from stonks.retention.base import RetentionContext, RetentionRule, register_rule
from stonks.retention.settings import RetentionSettings
from stonks.retention.state_rows import prune_state_rows


class _SignInRows(RetentionRule):
    store = "state"
    personal = True
    removed_by = "the daily retention job"
    #: Which rows are due. Every ``?`` is the cutoff.
    due: ClassVar[str]

    def keep(self, settings: RetentionSettings) -> str:
        return f"{settings.sign_in_days} days"

    def apply(self, ctx: RetentionContext) -> dict[str, int]:
        cutoff = ctx.iso_before(timedelta(days=ctx.settings.sign_in_days))
        return {"pruned": prune_state_rows(ctx, self.tables[0], self.due, cutoff)}


@register_rule
class LoginAttemptsRule(_SignInRows):
    id = "login_attempts"
    tables = ("login_attempts",)
    order = 21
    due = "created_at < ?"


@register_rule
class EndedSessionsRule(_SignInRows):
    id = "ended_sessions"
    tables = ("sessions",)
    order = 22
    due = "revoked_at < ? OR expires_at < ?"

    def keep(self, settings: RetentionSettings) -> str:
        return f"{settings.sign_in_days} days after the sign-out or the expiry"


@register_rule
class ExpiredTokensRule(_SignInRows):
    id = "expired_api_tokens"
    tables = ("api_tokens",)
    order = 23
    due = "expires_at < ?"

    def keep(self, settings: RetentionSettings) -> str:
        return f"{settings.sign_in_days} days after the expiry"
