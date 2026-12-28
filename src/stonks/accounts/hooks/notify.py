"""Notifications: devices and Telegram links go at once, calendar links,
settings and the queue with the erasure. The in-app feed (``alerts``) stays under the pseudonymous id
(Owner ACCT5, REQ-NOTIF-SEC-5)."""

from __future__ import annotations

from typing import ClassVar

from stonks.accounts.hooks.base import AccountDataHook, EraseContext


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

    def stop(self, ctx: EraseContext) -> None:
        # Telegram can approve a ticket, so it is a way in like a session.
        for table in ("push_subscriptions", "telegram_link_codes", "telegram_links"):
            ctx.delete(table, "user_id = ?", [ctx.user_id])

    def discard(self, ctx: EraseContext) -> None:
        # The queue names the feed row, so the feed goes last.
        super().discard(ctx)
        ctx.delete("alerts", "user_id = ?", [ctx.user_id])
