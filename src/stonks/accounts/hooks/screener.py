"""Screens, screen alerts and watchlists."""

from __future__ import annotations

from typing import ClassVar

from stonks.accounts.hooks.base import AccountDataHook


class ScreenerHook(AccountDataHook):
    area = "screener"
    personal: ClassVar[tuple[tuple[str, str], ...]] = (
        ("screen_alert_events", "owner_id"),
        ("screen_alerts", "owner_id"),
        ("screens", "owner_id"),
        ("watchlists", "owner_id"),
    )
