"""The share-count cap (REQ-EXEC-SAFE-11, REQ-PORT-PRE-3).

Next to the notional caps (``live_caps.py``), no single opening order of
a live or paper book may ask for more shares than its instrument's cap,
so a bad price cannot turn a sane amount into an absurd share count:

- ``max_order_shares`` (1,000 by default) is the cap of every instrument.
  It can never be turned off, so an instrument with no cap of its own
  still has one (FIA-2024 1.1: no order without a size limit);
- ``per_instrument`` lowers the cap of named instruments, for example a
  thin stock. A value above ``max_order_shares`` never raises it.

An opening order above the cap is clipped to it. Closing orders are never
touched (P28). Acts on live and paper books (``ctx.controls`` set,
REQ-PORT-PRE-9), never on a backtest. Portfolio and
owner overrides can only tighten (``MERGE_RULES``).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field

from stonks.core.types import Order
from stonks.production.rules import EPS, RiskAdjustment, RiskContext, RiskRule, register_rule
from stonks.production.rules._common import adjustment, is_opening_order, settings_of

__all__ = ["LiveShareCapsSettings", "tighter_share_caps"]

_Shares = Annotated[float, Field(gt=0.0)]


class LiveShareCapsSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    #: Most shares one opening order may ask for, in any instrument.
    max_order_shares: _Shares = 1_000.0
    #: A lower cap for named instruments (``AAPL.US = 200``).
    per_instrument: dict[str, _Shares] = Field(default_factory=dict)

    @property
    def active(self) -> bool:
        return True

    def cap_for(self, ticker: str) -> float:
        """The share cap of ``ticker``: its own when lower, else the default."""
        own = self.per_instrument.get(ticker)
        return self.max_order_shares if own is None else min(own, self.max_order_shares)


def tighter_share_caps(
    current: Mapping[str, float], given: Mapping[str, float]
) -> dict[str, float]:
    """Both lists of per-instrument caps, the lower one where both name an
    instrument. Adding a cap only lowers it, since it can never pass the
    default."""
    merged = dict(current)
    for ticker, cap in given.items():
        merged[ticker] = min(cap, merged.get(ticker, cap))
    return merged


@register_rule
class LiveShareCaps(RiskRule):
    name = "live_share_caps"
    order = 9

    def enabled(self, policy: Any) -> bool:
        return settings_of(policy, self.name) is not None

    def apply(
        self, orders: Sequence[Order], ctx: RiskContext
    ) -> tuple[list[Order], list[RiskAdjustment]]:
        settings: LiveShareCapsSettings | None = settings_of(ctx.policy, self.name)
        if settings is None or ctx.controls is None:
            return list(orders), []
        kept: list[Order] = []
        adjustments: list[RiskAdjustment] = []
        for order in orders:
            cap = settings.cap_for(order.ticker)
            if not is_opening_order(order, ctx) or order.quantity <= cap + EPS:
                kept.append(order)
                continue
            adjustments.append(
                adjustment(
                    order,
                    self.name,
                    cap,
                    f"{order.quantity:,.0f} shares over the live share cap of {cap:,.0f}"
                    f" for {order.ticker}",
                    limit=cap,
                    observed=order.quantity,
                )
            )
            kept.append(replace(order, quantity=cap))
        return kept, adjustments
