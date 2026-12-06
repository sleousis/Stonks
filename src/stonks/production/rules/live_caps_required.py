"""A live book opens nothing while a live cap is unset (REQ-PORT-PRE-4).

The shipped config sets three finite live caps (owner decision PORT1):
``live_notional_caps.max_order_notional`` (5,000), ``max_day_notional``
(25,000) and ``price_band.band_pct`` (5%), in the portfolio currency. A
portfolio or owner limit can only tighten them (``MERGE_RULES``). When a
config clears one of the three, this rule drops every opening order of a
live book and names the missing cap, so real money never trades without
all three. Closing orders always pass (P28). Paper books and backtests
(``ctx.live`` unset) are never touched, so it is always on.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from stonks.core.types import Order
from stonks.production.rules import RiskAdjustment, RiskContext, RiskRule, register_rule
from stonks.production.rules._common import adjustment, is_opening_order, settings_of

#: ``(rule, field)`` of each cap a live book needs.
REQUIRED_CAPS: tuple[tuple[str, str], ...] = (
    ("live_notional_caps", "max_order_notional"),
    ("live_notional_caps", "max_day_notional"),
    ("price_band", "band_pct"),
)


def missing_caps(policy: Any) -> list[str]:
    """The required live caps ``policy`` leaves unset, as ``rule.field``."""
    missing: list[str] = []
    for rule, field in REQUIRED_CAPS:
        settings = settings_of(policy, rule)
        if settings is None or getattr(settings, field, None) is None:
            missing.append(f"{rule}.{field}")
    return missing


@register_rule
class LiveCapsRequired(RiskRule):
    name = "live_caps_required"
    order = 8

    def apply(
        self, orders: Sequence[Order], ctx: RiskContext
    ) -> tuple[list[Order], list[RiskAdjustment]]:
        if ctx.live is None:
            return list(orders), []
        missing = missing_caps(ctx.policy)
        if not missing:
            return list(orders), []
        reason = "live cap unset: " + ", ".join(missing) + "; a live book opens nothing"
        kept: list[Order] = []
        adjustments: list[RiskAdjustment] = []
        for order in orders:
            if is_opening_order(order, ctx):
                adjustments.append(adjustment(order, self.name, 0.0, reason))
            else:
                kept.append(order)
        return kept, adjustments
