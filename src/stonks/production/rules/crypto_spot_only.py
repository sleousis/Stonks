"""Coins are traded spot only (REQ-LEAD-COIN-23, LEAD18).

Stonks offers no crypto perpetual futures and no coin futures for paper or
live trading. The EU regulator said in February 2026 that perpetual
futures are likely to fall under its retail limits for contracts for
difference. Every order that opens or grows a position in a coin
derivative (:func:`~stonks.core.instruments.is_crypto_derivative`) is
dropped, from a strategy, a manual order or a plan alike. A close passes
(P28), so nothing that somehow got in is trapped.

The rule has no settings and is always on: no portfolio, owner or admin
setting turns it off.
"""

from __future__ import annotations

from typing import Any

from stonks.core.instruments import is_crypto_derivative
from stonks.core.types import Order
from stonks.production.rules import OrderRule, Recorder, RiskBook, RiskContext, register_rule
from stonks.production.rules._common import is_opening

#: What the trader reads on a dropped order.
SPOT_ONLY_REASON = (
    "Stonks trades coins only as spot. Crypto perpetual futures and coin futures are not offered"
)


@register_rule
class CryptoSpotOnly(OrderRule):
    name = "crypto_spot_only"
    order = 5

    def enabled(self, policy: Any) -> bool:
        return True

    def check(
        self, order: Order, qty: float, book: RiskBook, ctx: RiskContext, record: Recorder
    ) -> float | None:
        if not is_crypto_derivative(order.ticker, ctx.asset_classes.get(order.ticker)):
            return qty
        if not is_opening(order, book.positions):
            return qty
        record(order, self.name, 0.0, SPOT_ONLY_REASON, limit=0.0, observed=qty)
        return None
