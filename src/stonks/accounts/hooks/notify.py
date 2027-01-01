"""Notifications: devices, Telegram and calendar links end at once,
settings and the queue go with the erasure. The in-app feed (``alerts``) stays under the pseudonymous id
(Owner ACCT5, REQ-NOTIF-SEC-5)."""

from __future__ import annotations

from typing import ClassVar

from stonks.accounts.hooks.base import AccessReason, AccountDataHook, EraseContext


def unlink_telegram(ctx: EraseContext, reason: str) -> bool:
    """Drop the person's Telegram link and unused link codes. True when a
    chat was linked. The audit row names the chat, so a deletion writes none."""
    if not ctx.has("telegram_links"):
        return False
    links = ctx.state.sql("SELECT chat_id FROM telegram_links WHERE user_id = ?", [ctx.user_id])
    ctx.delete("telegram_links", "user_id = ?", [ctx.user_id])
    ctx.delete("telegram_link_codes", "user_id = ? AND used_at IS NULL", [ctx.user_id])
    if reason != "deletion":
        for row in links:
            _audit(ctx, "telegram.unlink", "telegram_chat", row["chat_id"], reason)
    return bool(links)


def _revoke_push_devices(ctx: EraseContext, reason: str) -> None:
    """Nothing brings them back: the person turns push on again on each
    device (REQ-NOTIF-SEC-3)."""
    open_rows = "user_id = ? AND revoked_at IS NULL"
    devices = ctx.state.sql(
        f"SELECT id FROM push_subscriptions WHERE {open_rows} ORDER BY created_at, id",
        [ctx.user_id],
    )
    ctx.update(
        "push_subscriptions",
        "revoked_at = ?, revoked_reason = ?",
        open_rows,
        [ctx.now, reason, ctx.user_id],
    )
    for row in devices:
        _audit(ctx, "notify.push.revoke", "push_subscription", row["id"], reason)


def _audit(ctx: EraseContext, action: str, kind: str, target: str, reason: str) -> None:
    from stonks.accounts.audit import AuditLog

    AuditLog(ctx.state).record(ctx.actor, action, kind, target, details={"reason": reason})


class NotifyHook(AccountDataHook):
    area = "notify"
    personal: ClassVar[tuple[tuple[str, str], ...]] = (
        ("push_subscriptions", "user_id"),
        ("notification_settings", "user_id"),
        ("notification_prefs", "user_id"),
        ("notification_digest_prefs", "user_id"),
        ("notification_digest_queue", "user_id"),
        ("notification_mutes", "user_id"),
        ("notification_resends", "user_id"),
        ("notification_deliveries", "user_id"),
        ("notification_outbox", "user_id"),
        ("event_alert_prefs", "user_id"),
        ("economic_alert_prefs", "user_id"),
        ("briefing_prefs", "user_id"),
        ("telegram_link_codes", "user_id"),
        ("telegram_links", "user_id"),
        ("calendar_feeds", "user_id"),
        ("calendar_push_states", "user_id"),
        ("calendar_push_links", "user_id"),
    )
    kept: ClassVar[tuple[tuple[str, str], ...]] = (("alerts", "user_id"),)

    def end_access(self, ctx: EraseContext, reason: AccessReason) -> None:
        # Telegram can approve a ticket, so it is a way in like a session.
        unlink_telegram(ctx, reason)
        if reason not in ("user_disabled", "deletion"):
            # Push devices and the calendar link only show things. They stay
            # through a reset, so the notice about it still arrives.
            return
        open_rows = "user_id = ? AND revoked_at IS NULL"
        ctx.update("calendar_feeds", "revoked_at = ?", open_rows, [ctx.now, ctx.user_id])
        if reason == "deletion":
            ctx.delete("push_subscriptions", "user_id = ?", [ctx.user_id])
        else:
            _revoke_push_devices(ctx, reason)

    def discard(self, ctx: EraseContext) -> None:
        # The queue names the feed row, so the feed goes last.
        super().discard(ctx)
        ctx.delete("alerts", "user_id = ?", [ctx.user_id])
