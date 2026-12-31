"""Coins trade in the portfolio's own currency (REQ-LEAD-COIN-13).

``BTC-USD.CC`` and ``BTC-EUR.CC`` are two markets with two prices. A
portfolio that trades coins in EUR opens nothing priced in USD or in a
stablecoin. The currency is the exchange account's, or the one chosen for
the portfolio (:mod:`stonks.accounts.coins`). A close passes (P28). With no
currency chosen the rule does nothing.
"""

from __future__ import annotations

from typing import Any

from stonks.accounts.coins import coin_quote
from stonks.core.types import Order
from stonks.production.rules import OrderRule, Recorder, RiskBook, RiskContext, register_rule
from stonks.production.rules._common import is_opening


@register_rule
class CoinCurrency(OrderRule):
    name = "coin_currency"
    order = 6

    def enabled(self, policy: Any) -> bool:
        return True

    def check(
        self, order: Order, qty: float, book: RiskBook, ctx: RiskContext, record: Recorder
    ) -> float | None:
        priced_in = coin_quote(order.ticker)
        if (
            ctx.coin_currency is None
            or priced_in in (None, ctx.coin_currency)
            or not is_opening(order, book.positions)
        ):
            return qty
        reason = (
            f"this portfolio trades coins in {ctx.coin_currency},"
            f" and {order.ticker} is priced in {priced_in}"
        )
        record(order, self.name, 0.0, reason, limit=0.0, observed=qty)
        return None
