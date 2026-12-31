"""What an order asked for, next to what the price band made of it.

The price band rule (``production/rules/price_band.py``) sends a market
order as a limit order at the worst price it may trade at, and tightens a
looser limit. The ledger keeps the order as it was sent. A person reads
what was asked: a market order stays a market order, and the band's price
is named apart, so no page shows a limit nobody set.

- A manual order keeps what the person chose in its decision context
  (:data:`ASKED_KEY`).
- The band names the market order it changed, and the pipeline names a limit a
  strategy decided itself (:func:`with_asked`).
- An older order of a trading run names neither. Runs decide market orders, so
  a limit on it is the band's. Option orders are the exception: their limit at
  the mid is the decision itself.
- Anything else, and a manual order from before this was kept, reads as
  stored.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any

from stonks.core.options import is_option_id
from stonks.core.types import Order

#: Where a manual order's decision context keeps the chosen type and limit.
ASKED_KEY = "asked"


@dataclass(frozen=True)
class AskedPrice:
    order_type: str
    limit_price: float | None = None
    #: The worst price the order may trade at, when the price band set or
    #: tightened it. ``None``: the order went out as asked.
    price_limit: float | None = None

    def fields(self) -> dict[str, Any]:
        """The three fields every API view of an order carries."""
        return {
            "asked_order_type": self.order_type,
            "asked_limit_price": self.limit_price,
            "price_limit": self.price_limit,
        }


def with_asked(order: Order) -> Order:
    """``order`` naming the type it was decided with, unless it already does.
    Only the type: a limit is read from the order itself, which follows splits
    and currencies."""
    context = order.decision_context or {}
    if ASKED_KEY in context:
        return order
    asked = {"order_type": order.order_type}
    return replace(order, decision_context={**context, ASKED_KEY: asked})


def asked_price(
    order_type: str,
    limit_price: float | None,
    *,
    ticker: str,
    tick_id: str | None,
    context: Mapping[str, Any] | str | None = None,
) -> AskedPrice:
    """What the stored order asked for (see the module doc)."""
    asked = _context(context).get(ASKED_KEY)
    if isinstance(asked, Mapping) and isinstance(asked.get("order_type"), str):
        limit = asked.get("limit_price")
        limit = float(limit) if isinstance(limit, int | float) else None
        if limit is None and asked["order_type"] == "limit":
            return AskedPrice("limit", limit_price)
        changed = limit_price is not None and (
            limit is None or not math.isclose(limit_price, limit, rel_tol=1e-9)
        )
        return AskedPrice(asked["order_type"], limit, limit_price if changed else None)
    if tick_id is not None and order_type == "limit" and not is_option_id(ticker):
        return AskedPrice("market", None, limit_price)
    return AskedPrice(order_type, limit_price)


def _context(value: Mapping[str, Any] | str | None) -> Mapping[str, Any]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return value if isinstance(value, Mapping) else {}


__all__ = ["ASKED_KEY", "AskedPrice", "asked_price", "with_asked"]
