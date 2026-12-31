"""The first ten real orders at an exchange with no test account stay at
its smallest size (REQ-LEAD-COIN-18, owner decision LEAD24).

The broker says how small (``production.live.first_orders``). The rule cuts
each opening order to it and leaves closing orders alone (P28). It runs
after every rule that may drop a small order, so a book whose orders are
large enough still gets its first ones out. A coin whose smallest size
cannot be read opens nothing. No setting turns it off, and it does nothing
at any other broker.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace

from stonks.core.types import Order
from stonks.production.rules import EPS, RiskAdjustment, RiskContext, RiskRule, register_rule
from stonks.production.rules._common import adjustment, is_opening_order


@register_rule
class FirstRealOrders(RiskRule):
    name = "first_real_orders"
    order = 78

    def apply(
        self, orders: Sequence[Order], ctx: RiskContext
    ) -> tuple[list[Order], list[RiskAdjustment]]:
        sizes = ctx.live.first_order_sizes if ctx.live is not None else None
        if sizes is None:
            return list(orders), []
        kept: list[Order] = []
        adjustments: list[RiskAdjustment] = []
        for order in orders:
            most = sizes.get(order.ticker, 0.0)
            if not is_opening_order(order, ctx) or order.quantity <= most:
                kept.append(order)
                continue
            reason = (
                "the first real orders stay at the exchange's smallest size"
                if most > EPS
                else "the exchange's smallest size is not known, so no first order goes out"
            )
            adjustments.append(
                adjustment(order, self.name, most, reason, limit=most, observed=order.quantity)
            )
            if most > EPS:
                kept.append(replace(order, quantity=most))
        return kept, adjustments
