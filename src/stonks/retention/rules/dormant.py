"""Dormant accounts (REQ-QUAL-OPEN-23, Owner QUAL8 and ACCT11).

An account with no sign-in and no API token use for ``dormant_months`` (24)
gets a warning by email, to the account's own address and whatever the
alert settings say, and on the channels the person chose.
``dormant_grace_days`` (30) after the warning, if the account is still not
used, it is erased the way a person deletes their own
(:class:`~stonks.accounts.erasure.AccountErasure`): the personal data goes,
and the audit log and trade and tax records stay under the pseudonymous
user id. A last email says so.

The 30 days start only when the warning was queued. A person nobody can
write to (no email on this server) is counted as ``not_warned`` and keeps
the account. So does a person whose warning email never left: when the 30
days are over and the mail server never took the email, the warning goes
out again and the 30 days start anew.

Admins are never erased this way: they run the install. A disabled account
is left alone, because its owner cannot sign in to keep it. An erasure the
erasure service refuses (a live portfolio, open orders) is left for an
admin and reported. Accounts never confirmed are removed after 7 days by
the ``account_cleanup`` job, not here.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from stonks.logging import get_logger
from stonks.retention.base import (
    RETENTION_ACTOR,
    RetentionContext,
    RetentionRule,
    months_before,
    register_rule,
)
from stonks.retention.settings import RetentionSettings

if TYPE_CHECKING:
    from stonks.store.state import SqliteState

_log = get_logger("stonks.retention.dormant")

SIGN_IN_LINK = "/login"


@register_rule
class DormantAccountsRule(RetentionRule):
    id = "dormant_accounts"
    store = "state"
    tables = ("users",)
    personal = True
    removed_by = "the daily retention job: a warning email first, the erasure 30 days later"
    order = 40

    def keep(self, settings: RetentionSettings) -> str:
        return (
            f"until {settings.dormant_months} months without a sign-in or token use,"
            f" then {settings.dormant_grace_days} days after a warning"
        )

    def apply(self, ctx: RetentionContext) -> dict[str, int]:
        from stonks.accounts.erasure import AccountErasure

        assert ctx.state is not None
        state = ctx.state
        dormant = self._dormant(ctx)
        grace = timedelta(days=ctx.settings.dormant_grace_days)
        waiting = self._warning_emails(state, "status NOT IN ('sent', 'dead')")
        due = [
            uid
            for uid, warned in dormant.items()
            if warned and warned + grace <= ctx.now and uid not in waiting
        ]
        unwarned = [uid for uid, warned in dormant.items() if warned is None]
        if ctx.dry_run:
            counts = {"erased": len(due), "blocked": 0, "failed": 0}
            warned = len(unwarned)
        else:
            warned = sum(self._warn(ctx, uid) for uid in unwarned)
            counts = AccountErasure(
                state, clock=lambda: ctx.now, data_dir=ctx.data_dir, mailer=ctx.mailer
            ).erase_each(
                due,
                still=lambda uid: self._dormant(ctx).get(uid) is not None,
                actor=RETENTION_ACTOR,
                by="retention",
            )
        return {
            "dormant": len(dormant),
            "warned": warned,
            "not_warned": len(unwarned) - warned,
            **counts,
        }

    # ---- steps ---------------------------------------------------------------------

    def _dormant(self, ctx: RetentionContext) -> dict[str, datetime | None]:
        """Each dormant account and when it was warned: ``None`` when it
        was not, was used since, or when the 30 days are over and the
        warning email was given up."""
        from stonks.accounts.dormancy import is_dormant, last_seen, newest_token_use
        from stonks.accounts.users import UserRepository

        assert ctx.state is not None
        since = months_before(ctx.now, ctx.settings.dormant_months)
        token_use = newest_token_use(ctx.state)
        # an account whose deletion already waits belongs to the daily cleanup
        warned = {
            r["id"]: datetime.fromisoformat(r["dormant_warned_at"])
            if r["dormant_warned_at"]
            else None
            for r in ctx.state.sql(
                "SELECT id, dormant_warned_at FROM users"
                " WHERE kind = 'human' AND deletion_due_at IS NULL"
            )
        }
        grace = timedelta(days=ctx.settings.dormant_grace_days)
        given_up = self._warning_emails(ctx.state, "status = 'dead'")
        out: dict[str, datetime | None] = {}
        for user in UserRepository(ctx.state).list_all():
            if user.id not in warned or user.role.is_admin:
                continue
            if not is_dormant(user, token_use, since):
                continue
            at = warned[user.id]
            if at and (
                at < last_seen(user, token_use) or (user.id in given_up and at + grace <= ctx.now)
            ):
                at = None
            out[user.id] = at
        return out

    @staticmethod
    def _warning_emails(state: SqliteState, where: str) -> set[str]:
        """The people with a security email since their warning that is in
        the state ``where`` names. The daily cleanup keeps a given up one."""
        return {
            r["id"]
            for r in state.sql(
                "SELECT DISTINCT u.id FROM users u JOIN account_emails e ON e.user_id = u.id"
                " WHERE e.purpose = 'security' AND e.created_at >= u.dormant_warned_at"
                f" AND e.{where}"
            )
        }

    def _warn(self, ctx: RetentionContext, user_id: str) -> bool:
        """Email the warning and start the 30 days, together or not at all."""
        from stonks.accounts.audit import AuditLog
        from stonks.signup.mailer import queue_security_email

        assert ctx.state is not None
        s = ctx.settings
        title = "Your Stonks account will be deleted"
        body = (
            f"You have not signed in for {s.dormant_months} months."
            f" Sign in within {s.dormant_grace_days} days to keep your account."
        )
        with ctx.state.transaction():
            if ctx.mailer is None or not queue_security_email(
                ctx.mailer, ctx.state, user_id, title, body, SIGN_IN_LINK
            ):
                _log.warning("retention.dormant_not_warned", user_id=user_id)
                return False
            ctx.state.execute(
                "UPDATE users SET dormant_warned_at = ? WHERE id = ?", [ctx.iso_now(), user_id]
            )
            AuditLog(ctx.state).record(
                RETENTION_ACTOR,
                "account.dormant_warned",
                "user",
                user_id,
                details={"months": s.dormant_months, "grace_days": s.dormant_grace_days},
            )
        self._publish_warning(ctx, user_id, title, body)
        return True

    def _publish_warning(self, ctx: RetentionContext, user_id: str, title: str, body: str) -> None:
        """The same words on the person's other channels."""
        from stonks.notify.events import Audience, Event

        if ctx.publish is None:
            return
        try:
            ctx.publish(
                Event(
                    category="system",
                    title=title,
                    body=body,
                    audience=Audience.users(user_id),
                    level="warning",
                    dedupe_key=f"retention:dormant:{user_id}",
                    deep_link=SIGN_IN_LINK,
                    skip_channels=("email",),  # it is on its way already
                )
            )
        except Exception as exc:  # a notification never stops the job
            _log.error("retention.dormant_notify_failed", error_type=type(exc).__name__)
