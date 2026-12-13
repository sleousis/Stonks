"""Price alerts: the person's rules and what they fired."""

from __future__ import annotations

from typing import ClassVar

from stonks.accounts.hooks.base import AccountDataHook


class PriceAlertsHook(AccountDataHook):
    area = "price_alerts"
    personal: ClassVar[tuple[tuple[str, str], ...]] = (
        ("price_alert_events", "owner_id"),
        ("price_alert_rules", "owner_id"),
    )
