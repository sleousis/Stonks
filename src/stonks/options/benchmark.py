"""Buy and hold of the underlyings, shown next to an options backtest
(REQ-ADV-OPTBT-11, P15).

An options result means little alone: a covered call that made 8 percent
while its stock made 20 percent gave up most of the move. So every options
backtest also reports what the starting cash would have done held in the
underlyings over the same days.

The cash is split evenly between the underlyings on the first day. A share
whose underlying has no price yet waits in cash until its first price in the
window, and a day with no price keeps the last one. Pass the closes the
strategy sees (split and dividend adjusted, P13), so the benchmark is a
total return.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date


def buy_and_hold(
    closes: Mapping[str, Mapping[date, float]],
    underlyings: Sequence[str],
    days: Sequence[date],
    cash: float,
) -> list[float] | None:
    """The value on each of ``days`` of ``cash`` split evenly between
    ``underlyings`` and held. ``None`` when there are no days or no
    underlying has a price on any of them."""
    names = list(dict.fromkeys(underlyings))
    if not days or not names:
        return None
    if not any(closes.get(u, {}).get(d) for u in names for d in days):
        return None
    share = cash / len(names)
    units: dict[str, float] = {}
    last: dict[str, float] = {}
    curve: list[float] = []
    for day in days:
        value = 0.0
        for u in names:
            price = closes.get(u, {}).get(day)
            if price is not None and price > 0:
                last[u] = float(price)
                units.setdefault(u, share / float(price))
            value += units[u] * last[u] if u in units else share
        curve.append(value)
    return curve
