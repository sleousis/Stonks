"""The price band of an intraday order (REQ-ADV-ROUTER-7).

The daily trading run collars its orders with the ``price_band`` risk rule.
An intraday order is collared by the same rule, with the same settings
(``[production.risk.rules.price_band]``), in the router: the last step
before the broker, so nothing the engine sends skips it (a decision, an
order after a failed step). A flatten order is the one exception: it goes
as the session built it, a limit with its own tight collar or, in the last
minutes before the close, a market order on purpose so the book is flat at
the close (``engine/sessions.flatten_orders``).

The reference price is the last bar close the engine saw, so the rule uses
its tighter band for a price that is not a live quote
(``delayed_band_pct``, 1%). Both live and paper books run it. A book with no
risk policy (a research replay) has no band.

Fails closed: when the rule raises, an opening order is refused and a
closing order goes out as it was (P28).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING

from stonks.core.types import Order, Portfolio
from stonks.engine.order_words import PRICE_BAND_PREFIX
from stonks.engine.sessions import FLATTEN_STRATEGY_ID
from stonks.execution.brokers.base import OrderRejectedError
from stonks.logging import get_logger

if TYPE_CHECKING:
    from stonks.config import RiskPolicy

__all__ = ["PriceCollar", "band_is_on"]

_log = get_logger("stonks.engine.price_collar")


def band_is_on(policy: RiskPolicy) -> bool:
    from stonks.production.rules.price_band import PriceBand

    return policy.enabled and PriceBand().enabled(policy)


class PriceCollar:
    """``collar(order)`` gives the order to send, or raises
    ``OrderRejectedError`` for an opening order the band refuses."""

    def __init__(
        self,
        policy: RiskPolicy,
        *,
        portfolio: Callable[[], Portfolio],
        marks: Callable[[], Mapping[str, float]],
        portfolio_id: str | None = None,
    ) -> None:
        self._policy = policy
        self._portfolio = portfolio
        self._marks = marks
        self._portfolio_id = portfolio_id

    def __call__(self, order: Order) -> Order:
        # the rules package reaches the config, imported where it runs
        from stonks.production.live.paper_controls import PaperControls
        from stonks.production.rules import RiskContext
        from stonks.production.rules.price_band import PriceBand

        if order.strategy_id == FLATTEN_STRATEGY_ID:
            return order
        try:
            # only an order that does not say whether it opens needs the book
            portfolio = self._portfolio() if order.position_effect is None else Portfolio(cash=0.0)
            ctx = RiskContext(
                portfolio=portfolio,
                prices=self._marks(),
                asset_classes={},
                policy=self._policy,
                portfolio_id=self._portfolio_id,
                # the band only reads quotes and the broker's order types
                # here, and the engine has neither
                paper=PaperControls(portfolio_id=self._portfolio_id or ""),
            )
            kept, adjustments = PriceBand().apply([order], ctx)
        except Exception as exc:
            _log.error("price_collar.failed", client_id=order.client_id, error=str(exc))
            # without a stated effect a sell is read as an exit
            effect = order.position_effect or ("open" if order.side == "buy" else "close")
            if effect == "close":
                return order
            raise OrderRejectedError(
                f"{PRICE_BAND_PREFIX}could not be checked: {exc}", reason="price_band"
            ) from exc
        if not kept:
            why = adjustments[0].reason if adjustments else "refused"
            raise OrderRejectedError(f"{PRICE_BAND_PREFIX}{why}", reason="price_band")
        return kept[0]
