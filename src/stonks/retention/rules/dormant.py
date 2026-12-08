"""Dormant accounts (REQ-QUAL-OPEN-23, Owner QUAL8 and ACCT11).

An account with no sign-in for ``dormant_months`` (24) gets a warning: the
person is notified (push, Telegram or email, as they set it) and admins
see it in the feed. ``dormant_grace_days`` (30) after the warning, if the
person still has not signed in, the account is erased the way a person
deletes their own (:class:`~stonks.accounts.erasure.AccountErasure`): the
personal data goes, and the audit log and trade and tax records stay under
the pseudonymous user id.

Admins are never erased this way: they run the install. An erasure the
erasure service refuses (a live portfolio, open orders) is left for an
admin and reported. Accounts never confirmed are removed after 7 days by
the ``account_cleanup`` job, not here.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from stonks.logging import get_logger
from stonks.retention.base import (
    RETENTION_ACTOR,
    RetentionContext,
    RetentionRule,
    months_before,
    register_rule,
)
from stonks.retention.settings import RetentionSettings

_log = get_logger("stonks.retention.dormant")

SIGN_IN_LINK = "/login"


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat(timespec="seconds")


@register_rule
class DormantAccountsRule(RetentionRule):
    id = "dormant_accounts"
    store = "state"
    tables = ("users",)
    personal = True
    removed_by = "the daily retention job: a warning first, the erasure 30 days later"
    order = 40

    def keep(self, settings: RetentionSettings) -> str:
        return (
            f"until {settings.dormant_months} months without a sign-in,"
            f" then {settings.dormant_grace_days} days after a warning"
        )

    def apply(self, ctx: RetentionContext) -> dict[str, int]:
        assert ctx.state is not None
        s = ctx.settings
        dormant_since = _iso(months_before(ctx.now, s.dormant_months))
        rows = ctx.state.sql(
            "SELECT id, display_name, created_at, last_login_at, dormant_warned_at"
            " FROM users WHERE kind = 'human' AND deleted_at IS NULL AND role <> 'admin'"
            " AND COALESCE(last_login_at, created_at) < ?",
            [dormant_since],
        )
        warned = erased = blocked = 0
        grace = timedelta(days=s.dormant_grace_days)
        for row in rows:
            warned_at = row["dormant_warned_at"]
            last = row["last_login_at"]
            fresh_warning = warned_at is None or (last is not None and last > warned_at)
            if fresh_warning:
                warned += 1
                if not ctx.dry_run:
                    self._warn(ctx, row)
                continue
            if datetime.fromisoformat(str(warned_at)) + grace > ctx.now:
                continue
            if ctx.dry_run:
                erased += 1
                continue
            if self._erase(ctx, row["id"]):
                erased += 1
            else:
                blocked += 1
        return {"dormant": len(rows), "warned": warned, "erased": erased, "blocked": blocked}

    # ---- steps ---------------------------------------------------------------------

    def _warn(self, ctx: RetentionContext, row: Any) -> None:
        from stonks.accounts.audit import AuditLog

        assert ctx.state is not None
        s = ctx.settings
        with ctx.state.transaction():
            ctx.state.execute(
                "UPDATE users SET dormant_warned_at = ? WHERE id = ?", [ctx.iso_now(), row["id"]]
            )
            AuditLog(ctx.state).record(
                RETENTION_ACTOR,
                "account.dormant_warned",
                "user",
                row["id"],
                details={"months": s.dormant_months, "grace_days": s.dormant_grace_days},
            )
        self._publish_warning(ctx, row["id"])

    def _publish_warning(self, ctx: RetentionContext, user_id: str) -> None:
        from stonks.notify.events import Audience, Event

        if ctx.publish is None:
            return
        days = ctx.settings.dormant_grace_days
        try:
            ctx.publish(
                Event(
                    category="system",
                    title="Your Stonks account will be deleted",
                    body=(
                        f"You have not signed in for {ctx.settings.dormant_months} months."
                        f" Sign in within {days} days to keep your account."
                    ),
                    audience=Audience.users(user_id),
                    level="warning",
                    dedupe_key=f"retention:dormant:{user_id}",
                    deep_link=SIGN_IN_LINK,
                )
            )
        except Exception as exc:  # a notification never stops the job
            _log.error("retention.dormant_notify_failed", error_type=type(exc).__name__)

    def _erase(self, ctx: RetentionContext, user_id: str) -> bool:
        from stonks.accounts.erasure import AccountErasure, ErasureRefused

        assert ctx.state is not None
        try:
            AccountErasure(ctx.state, clock=lambda: ctx.now, data_dir=ctx.data_dir).erase(
                user_id, actor=RETENTION_ACTOR, by="retention"
            )
        except ErasureRefused as exc:
            _log.warning("retention.dormant_erase_refused", user_id=user_id, code=exc.code)
            return False
        return True
