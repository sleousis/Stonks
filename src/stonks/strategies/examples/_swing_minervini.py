"""The authentic Minervini assessment of the ``investments_swing``
playbook engine (docs/strategies/investments-swing.md, design section
4.3).

:func:`minervini_assess` checks the eight Trend Template conditions on
the last completed bar, each ``pass``, ``fail`` or ``unavailable`` (never
a pass for missing data, R-2157-1, R-41-2):

1. price above the 150 and 200 day averages;
2. the 150 day above the 200 day;
3. the 200 day rising for at least ``sma200_rising_bars`` sessions (one
   month; four to five preferred);
4. the 50 day above the 150 and 200 day;
5. price above the 50 day;
6. price at least 25% above the 52 week low (the 2017 edition, the
   default; ``minervini_edition=2013`` uses 30%, R-2157-1);
7. price within 25% of the 52 week high;
8. RS rank at least ``min_rs_rank`` (70).

``template`` is ``pass`` when all eight pass, ``fail`` when one fails,
else ``unavailable``. With ``minervini_mode=combined`` (the default) it
is a gate for the breakout family: a combined shortlist needs strength on
both separate assessments (R-2117-1, R-3520-1, R-884-1, R-953-1,
R-1498-1). ``separate`` reports it and turns it into a ranking item.

``composite`` reports the owner's adapted 20 condition list (R-2153-1,
R-4655-1, R-2124-1 to R-2124-4, R-3239-1) as a mapping of item number to
state. It is report only, never a gate. Items 1 to 8 come from the
template and 18 (constructive action: price above a rising 50 day) from
the bars; the setup items (9 to 11, 17, 20) are filled by the report from
the plan; earnings, sales, sponsorship, catalyst and sector items stay
``unavailable`` here.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import numpy as np
import pandas as pd

from stonks.features.swing import trend_template
from stonks.strategies.examples._swing_data import Spec
from stonks.strategies.examples._swing_types import Bars, GateResult

__all__ = [
    "CONDITIONS",
    "minervini_assess",
    "minervini_classic_values",
    "minervini_params",
]

CONDITIONS: tuple[str, ...] = (
    "price_above_sma150_sma200",
    "sma150_above_sma200",
    "sma200_rising",
    "sma50_above_sma150_sma200",
    "price_above_sma50",
    "above_52w_low",
    "near_52w_high",
    "rs_rank",
)

SPEC = Spec(
    (
        "minervini_mode",
        "categorical",
        "separate",
        "combined",
        ["combined", "separate"],
        "separate: Minervini is its own assessment and only ranks; combined: the "
        "Trend Template and the RS rank gate breakouts (classic).",
    ),
    (
        "minervini_edition",
        "categorical",
        "2017",
        "2017",
        ["2017", "2013"],
        "Trend Template edition: 2017 (25% over the low) or 2013 (30%).",
    ),
)


def minervini_params() -> list[Any]:
    return SPEC.list()


def minervini_classic_values() -> dict[str, Any]:
    return SPEC.classic_values()


def _state(value: bool | None) -> GateResult:
    if value is None:
        return GateResult("unavailable")
    return GateResult("pass" if value else "fail")


def minervini_assess(
    bars: Bars, rs_rank: float | None, params: Mapping[str, Any]
) -> dict[str, GateResult]:
    """Each condition, ``template`` and ``composite`` (module doc)."""
    close = pd.Series(np.asarray(bars.close, dtype=float))
    high = pd.Series(np.asarray(bars.high, dtype=float))
    low = pd.Series(np.asarray(bars.low, dtype=float))
    edition = str(SPEC.get(params, "minervini_edition"))
    min_above_low = 0.30 if edition == "2013" else float(params.get("min_above_low", 0.25))
    result = trend_template(
        close,
        high,
        low,
        rs_rank,
        min_above_low=min_above_low,
        max_below_high=float(params.get("max_below_high", 0.25)),
        min_rs_rank=float(params.get("min_rs_rank", 70.0)),
        sma200_rising_bars=int(params.get("sma200_rising_bars", 21)),
    )
    out: dict[str, GateResult] = {k: _state(result.checks.get(k)) for k in CONDITIONS}
    states = [out[k].state for k in CONDITIONS]
    if all(s == "pass" for s in states):
        out["template"] = GateResult("pass", edition)
    elif any(s == "fail" for s in states):
        out["template"] = GateResult("fail", edition)
    else:
        out["template"] = GateResult("unavailable", edition)
    composite: dict[int, str] = {i + 1: out[k].state for i, k in enumerate(CONDITIONS)}
    for item in (9, 10, 11, 17, 20):
        composite[item] = "n/a"  # setup items: the report fills them from the plan
    for item in (12, 13, 14, 15, 16, 19):
        composite[item] = "unavailable"
    c = np.asarray(close, dtype=float)
    sma50 = np.asarray(close.rolling(50, min_periods=50).mean(), dtype=float)
    if len(c) >= 71 and np.isfinite(sma50[-1]) and np.isfinite(sma50[-21]):
        composite[18] = "pass" if c[-1] > sma50[-1] and sma50[-1] > sma50[-21] else "fail"
    else:
        composite[18] = "unavailable"
    out["composite"] = GateResult("n/a", dict(sorted(composite.items())), "report only")
    return out
