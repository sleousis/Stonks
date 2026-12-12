"""A live book opens nothing while a live safeguard is unset or zero
(REQ-PORT-PRE-4, REQ-EXEC-SAFE-13).

The shipped config sets four finite live safeguards: owner decision PORT1
gives ``live_notional_caps.max_order_notional`` (5,000),
``max_day_notional`` (25,000) and ``price_band.band_pct`` (5%), in the
portfolio currency, and ``max_orders_per_run.max_opening_orders`` (25)
caps the opening orders of one run. A portfolio or owner limit can only
tighten them (``MERGE_RULES``). When a config clears one, or sets it to
zero, this rule drops every opening order of a live book and names the
setting, so real money never trades without all four. A negative value
never loads (the settings models refuse it). Closing orders always pass
(P28). Paper books and backtests (``ctx.live`` unset) are never touched,
so it is always on.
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
    ("max_orders_per_run", "max_opening_orders"),
)


def missing_caps(policy: Any) -> list[str]:
    """The required live caps ``policy`` leaves unset, as ``rule.field``."""
    return [key for key, _ in _problems(policy) if _ == "unset"]


def _problems(policy: Any) -> list[tuple[str, str]]:
    """``(rule.field, "unset" or "zero")`` for every required safeguard
    that is not a positive number."""
    found: list[tuple[str, str]] = []
    for rule, field in REQUIRED_CAPS:
        settings = settings_of(policy, rule)
        value = getattr(settings, field, None) if settings is not None else None
        if value is None:
            found.append((f"{rule}.{field}", "unset"))
        elif value <= 0:
            found.append((f"{rule}.{field}", "zero"))
    return found


@register_rule
class LiveCapsRequired(RiskRule):
    name = "live_caps_required"
    order = 8

    def apply(
        self, orders: Sequence[Order], ctx: RiskContext
    ) -> tuple[list[Order], list[RiskAdjustment]]:
        if ctx.live is None:
            return list(orders), []
        problems = _problems(ctx.policy)
        if not problems:
            return list(orders), []
        named = ", ".join(f"{key} ({what})" for key, what in problems)
        reason = f"live safeguard unset or zero: {named}; a live book opens nothing"
        kept: list[Order] = []
        adjustments: list[RiskAdjustment] = []
        for order in orders:
            if is_opening_order(order, ctx):
                adjustments.append(adjustment(order, self.name, 0.0, reason))
            else:
                kept.append(order)
        return kept, adjustments
