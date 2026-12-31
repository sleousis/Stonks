"""Limits at the mid for live option orders (roadmap 17.8).

Option orders are never market orders. Each leg is priced from its live
quote: the mid, moved toward the far side by ``collar_share`` of the half
spread (0 keeps it at the mid, 1 puts it at the touch). A combo's net
limit is the sum of its legs' limits times their ratios, positive for a
debit and negative for a credit, the way the broker quotes it.

A leg with no two-sided quote, a delayed quote, or a spread wider than
``max_spread_pct`` of its mid, is not priced: the combo is not made and the caller says why.

An order of shares alone (a paper covered strategy buying what it writes
against) is limited :data:`SHARE_COLLAR` beyond the underlying's price.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace

from stonks.core.combos import ComboOrder
from stonks.options.chain import OptionQuote

#: How far past the last price a share order's limit sits.
SHARE_COLLAR = 0.005


@dataclass(frozen=True)
class Priced:
    """A combo with its net limit, or why it could not be priced."""

    combo: ComboOrder | None
    reason: str | None = None
    #: The limit per share of each leg, by instrument.
    leg_limits: Mapping[str, float] | None = None


def leg_limit(
    quote: OptionQuote | None, side: str, *, collar_share: float, max_spread_pct: float
) -> tuple[float | None, str | None]:
    """The limit of one leg, or ``None`` and the reason."""
    if quote is None:
        return None, "no live quote"
    if quote.delayed:
        return None, f"only a delayed quote for {quote.contract_id}"
    mid, half = quote.mid, quote.half_spread
    if mid is None or half is None or mid <= 0:
        return None, f"no two-sided quote for {quote.contract_id}"
    spread = quote.spread_pct
    if spread is not None and spread > max_spread_pct:
        return None, (
            f"{quote.contract_id} spread is {spread:.0%} of the mid, over {max_spread_pct:.0%}"
        )
    step = collar_share * half
    return (mid + step if side == "buy" else mid - step), None


def price_combo(
    combo: ComboOrder,
    quotes: Mapping[str, OptionQuote],
    *,
    collar_share: float,
    max_spread_pct: float,
    spots: Mapping[str, float] | None = None,
) -> Priced:
    """``combo`` with its net limit at the mids. A combo that mixes shares
    and options is refused (buy-writes go out as two orders). An order of
    shares alone is priced from ``spots`` when the caller gives them."""
    if spots is not None and len(combo.legs) == 1 and combo.legs[0].shares is not None:
        leg = combo.legs[0]
        spot = spots.get(leg.instrument)
        if spot is None or spot <= 0:
            return Priced(None, f"no price for {leg.instrument}")
        # one unit is one share here, so the net limit is per share
        units = replace(leg, ratio=1.0)
        limit = round(spot * (1.0 + leg.sign * SHARE_COLLAR), 4)
        return Priced(
            replace(
                combo,
                legs=(units,),
                quantity=combo.quantity * leg.ratio,
                net_limit=leg.sign * limit,
            ),
            leg_limits={leg.instrument: limit},
        )
    net = 0.0
    limits: dict[str, float] = {}
    for leg in combo.legs:
        if leg.contract is None:
            return Priced(None, f"{combo.client_id}: a stock leg is not priced at the mid")
        price, why = leg_limit(
            quotes.get(leg.instrument),
            leg.side,
            collar_share=collar_share,
            max_spread_pct=max_spread_pct,
        )
        if price is None:
            return Priced(None, why)
        limits[leg.instrument] = price
        net += (1.0 if leg.side == "buy" else -1.0) * leg.ratio * price
    return Priced(replace(combo, net_limit=round(net, 6)), leg_limits=limits)
