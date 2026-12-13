"""Notifications: devices, Telegram links, calendar links, settings and
the queue go. The in-app feed (``alerts``) stays under the pseudonymous id
(Owner ACCT5, REQ-NOTIF-SEC-5)."""

from __future__ import annotations

from typing import ClassVar

from stonks.accounts.hooks.base import AccountDataHook


class NotifyHook(AccountDataHook):
    area = "notify"
    personal: ClassVar[tuple[tuple[str, str], ...]] = (
        ("push_subscriptions", "user_id"),
        ("notification_settings", "user_id"),
        ("notification_prefs", "user_id"),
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
