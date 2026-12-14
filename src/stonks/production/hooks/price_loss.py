"""The ``price_loss`` trade gate (REQ-DATA-LOSS-2, REQ-DATA-LOSS-4).

It drops a portfolio's opening orders while a position has no fresh price
from any source, and a real-money portfolio's while its price source is gone
(:mod:`stonks.production.price_loss`). It writes nothing: the stored halt of
a lost source is kept by the tick and the health run.
"""

from __future__ import annotations

from stonks.production.hooks import GateContext, GateVerdict, TradeGate, register_gate
from stonks.production.price_loss import stale_reason


@register_gate
class PriceLossGate(TradeGate):
    name = "price_loss"
    #: After ``risk_halts``: of two verdicts on buys the first is named, and a
    #: refused order names the stored halt behind it (REQ-API-WRITE-7).
    order = 20

    def check(self, ctx: GateContext) -> GateVerdict | None:
        prices = ctx.prices
        if prices is None:
            return None
        reasons = []
        if prices.vendor is not None and prices.vendor.gone:
            reasons.append(prices.vendor.reason)
        if prices.stale:
            reasons.append(stale_reason(prices.stale))
        if not reasons:
            return None
        return GateVerdict(halt="buys", reason="; ".join(reasons), gate=self.name)
