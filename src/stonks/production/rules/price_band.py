"""Fat-finger price bands (roadmap 19.6).

Every order of a live or paper book leaves with a collared limit price:

- a buy may pay at most the reference plus ``band_pct``, and at most the
  ask plus ``nbbo_band_pct`` when a live quote exists;
- a sell may take at least the reference minus ``band_pct``, and at least
  the bid minus ``nbbo_band_pct`` when a live quote exists;
- with only a delayed quote or the lake close, the band tightens to
  ``delayed_band_pct`` (never looser than ``band_pct``).

A market order becomes a limit at the collar. An existing limit is only
ever tightened. Stop orders (protective stops) pass untouched. A
stop-limit order fills only after its trigger, so its limit is banded
around the trigger instead: a buy pays at most the trigger plus
``band_pct``, a sell takes at least the trigger minus it (REQ-EXEC-MAN-13).

An opening order whose reference moved more than ``max_gap_pct`` from its
decision price is dropped. An opening order with no reference at all is
dropped. A closing order is never dropped (P28): with no reference it goes
out unbanded and the adjustment says so. Only prices change, never a
quantity. Acts on live and paper books (``ctx.controls``, REQ-PORT-PRE-9),
never on a backtest. On by default at 5% (REQ-PORT-PRE-4).
At a broker that rests no limit order (``MarketOrdersOnly``, eToro) an
order stays market, and an opening order whose reference moved more than
the band (or ``max_gap_pct`` when tighter) since its decision is dropped.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from stonks.core.types import Order
from stonks.production.asked_price import with_asked
from stonks.production.live.quotes import Reference, reference_price
from stonks.production.rules import RiskAdjustment, RiskContext, RiskRule, register_rule
from stonks.production.rules._common import adjustment, is_opening_order, settings_of


class PriceBandSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    #: Limit within this fraction of the reference (5% by default,
    #: REQ-PORT-PRE-4); ``None`` is off, and then a live book opens nothing.
    band_pct: float | None = Field(default=0.05, gt=0.0, lt=1.0)
    #: And within this fraction outside the bid or ask of a live quote.
    nbbo_band_pct: float = Field(default=0.01, gt=0.0, lt=1.0)
    #: The band with only a delayed quote or the lake close.
    delayed_band_pct: float = Field(default=0.01, gt=0.0, lt=1.0)
    #: Drop an opening order when the price moved more than this since the
    #: decision; ``None`` never drops.
    max_gap_pct: float | None = Field(default=None, gt=0.0, lt=1.0)

    @property
    def active(self) -> bool:
        return self.band_pct is not None


def collar(order: Order, ref: Reference, settings: PriceBandSettings) -> float:
    """The worst price ``order`` may trade at under the band."""
    band = settings.band_pct or 0.0
    if not ref.is_live:
        band = min(band, settings.delayed_band_pct)
    if order.side == "buy":
        limit = ref.price * (1 + band)
        if ref.ask is not None:
            limit = min(limit, ref.ask * (1 + settings.nbbo_band_pct))
        return limit
    limit = ref.price * (1 - band)
    if ref.bid is not None:
        limit = max(limit, ref.bid * (1 - settings.nbbo_band_pct))
    return limit


@register_rule
class PriceBand(RiskRule):
    name = "price_band"
    order = 9

    def enabled(self, policy: Any) -> bool:
        settings = settings_of(policy, self.name)
        return settings is not None and settings.active

    def apply(
        self, orders: Sequence[Order], ctx: RiskContext
    ) -> tuple[list[Order], list[RiskAdjustment]]:
        settings: PriceBandSettings | None = settings_of(ctx.policy, self.name)
        controls = ctx.controls
        if settings is None or not settings.active or controls is None:
            return list(orders), []
        kept: list[Order] = []
        adjustments: list[RiskAdjustment] = []
        for order in orders:
            if order.order_type == "stop":
                kept.append(order)
                continue
            if order.order_type == "stop_limit" and order.stop_price is not None:
                banded = _band_stop_limit(order, settings.band_pct)
                if banded is not order:
                    adjustments.append(
                        adjustment(
                            order,
                            self.name,
                            order.quantity,
                            f"limit set to {banded.limit_price:.4f} "
                            f"(trigger {order.stop_price:.4f})",
                        )
                    )
                kept.append(banded)
                continue
            opening = is_opening_order(order, ctx)
            ref = reference_price(ctx, order.ticker)
            if ref is None:
                if opening:
                    adjustments.append(
                        adjustment(order, self.name, 0.0, "no reference price; cannot band it")
                    )
                else:
                    adjustments.append(
                        adjustment(
                            order,
                            self.name,
                            order.quantity,
                            "no reference price; closing order sent unbanded",
                        )
                    )
                    kept.append(order)
                continue
            gap = _gap(order, ref)
            limit = settings.max_gap_pct
            if controls.market_orders_only:
                # no limit can rest at this broker: the band bounds the move
                # since the decision instead, and the order stays market
                band = settings.band_pct or 0.0
                limit = band if limit is None else min(limit, band)
            if opening and limit is not None and gap is not None and gap > limit:
                adjustments.append(
                    adjustment(
                        order,
                        self.name,
                        0.0,
                        f"price moved {gap:.2%} since the decision (limit {limit:.2%})",
                        limit=limit,
                        observed=gap,
                    )
                )
                continue
            if controls.market_orders_only:
                kept.append(order)
                continue
            banded = _banded(order, collar(order, ref, settings))
            if banded.limit_price != order.limit_price or banded.order_type != order.order_type:
                adjustments.append(
                    adjustment(
                        order,
                        self.name,
                        order.quantity,
                        f"limit set to {banded.limit_price:.4f} "
                        f"(reference {ref.price:.4f}, {ref.source})",
                    )
                )
            kept.append(banded)
        return kept, adjustments


def _gap(order: Order, ref: Reference) -> float | None:
    decided = order.decision_price
    if decided is None or decided <= 0:
        return None
    return abs(ref.price / decided - 1.0)


def _banded(order: Order, limit: float) -> Order:
    if order.order_type == "market":
        # the ledger names what was decided, so no page shows a limit nobody set
        return replace(with_asked(order), order_type="limit", limit_price=limit)
    current = order.limit_price
    if current is None:
        return replace(order, limit_price=limit)
    tighter = min(current, limit) if order.side == "buy" else max(current, limit)
    return order if tighter == current else replace(order, limit_price=tighter)


def _band_stop_limit(order: Order, band_pct: float | None) -> Order:
    """A stop-limit's limit within ``band_pct`` of its trigger (only ever
    tightened)."""
    assert order.stop_price is not None and order.limit_price is not None
    if band_pct is None:
        return order
    if order.side == "buy":
        bound = order.stop_price * (1.0 + band_pct)
        tighter = min(order.limit_price, bound)
    else:
        bound = order.stop_price * (1.0 - band_pct)
        tighter = max(order.limit_price, bound)
    return order if tighter == order.limit_price else replace(order, limit_price=tighter)
