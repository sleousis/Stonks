"""How far a plan's holdings are from its mix (REQ-LEAD-BUY-6, P23).

New money goes to the tickers furthest below their share, which keeps most
mixes close to target without selling. When prices move faster than the
new money, one ticker can still end outside the band the person set. The
plan page then suggests a full rebalance, with its trades, cost and tax,
through the rebalancing planner. A plan never sells by itself.

Weights are shares of the value held. A ticker the plan stopped buying is
left out: no rebalance could buy it.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass

__all__ = ["Drift", "mix_drift"]


@dataclass(frozen=True)
class Drift:
    #: The largest distance of one ticker from its share, as a fraction.
    largest: float
    #: Ticker to (target, now).
    weights: Mapping[str, tuple[float, float]]

    def outside(self, band: float) -> bool:
        return self.largest > band + 1e-9


def mix_drift(
    weights: Mapping[str, float],
    holdings: Mapping[str, float],
    prices: Mapping[str, float],
    *,
    stopped: Collection[str] = (),
) -> Drift | None:
    """The drift of ``holdings`` at ``prices``, or ``None`` when nothing is
    held or a held ticker of the mix has no price."""
    mix = {t: w for t, w in weights.items() if t not in stopped and w > 0}
    total = sum(mix.values())
    if total <= 0 or any(holdings.get(t, 0.0) > 0 and t not in prices for t in mix):
        return None
    values = {t: holdings.get(t, 0.0) * prices.get(t, 0.0) for t in mix}
    held = sum(values.values())
    if held <= 0:
        return None
    out = {t: (mix[t] / total, values[t] / held) for t in mix}
    return Drift(max(abs(now - target) for target, now in out.values()), out)
