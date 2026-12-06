"""Targets and stops from price structure.

- Resistance (R-601-1, R-1142-1, R-1893-1, R-4004-11): the nearest
  confirmed swing high within ``resistance_lookback`` bars that lies above
  ``entry * (1 + 0.005)`` (the 0.5% is an assumption). A target beyond it
  counts only in price discovery (no swing high above), so
  ``target_mode=resistance`` caps the measured move at it and keeps the
  measured move as the second target (R-1226-1, R-1266-1, R-2480-1).
- ``fib``: B + 0.236 and B + 0.618 of the last leg (R-2212-1, an option).
- The tactical stop (R-4004-7, R-811-1, R-874-1, R-875-1, R-1305-1): the
  higher of the last contraction low and the latest swing low under the
  pivot, minus ``stop_buffer_atr`` ATR, never above ``pivot - 0.5 ATR``
  so the stop keeps room for normal volatility (the 0.5 is an
  assumption).
- Structure is mapped before the entry from prior swing highs and lows
  and base boundaries (R-596-1, R-2492-1, R-3641-1); the plan keeps every
  target so the R to each can be reported (R-1635-1, R-4004-10); a fresh
  base after a large earlier rise still qualifies (R-2569-1); the ATR
  room checks that a stop is outside ordinary noise (R-2482-1); the ABCD
  extension is a management level only, never an entry (R-2208-1).
- The swing pivot (R-532-1): a bar with ``swing_k`` lower highs on each
  side, confirmed ``swing_k`` bars later, so no level uses a later bar.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

import numpy as np

from stonks.core.params import ParameterSpec
from stonks.strategies.examples._swing_setups._base import spec
from stonks.strategies.examples._swing_types import IndicatorBank

__all__ = [
    "LEVEL_PARAMS",
    "attainable_targets",
    "level_needs",
    "resistance",
    "tactical_stop",
]

#: How far over the entry a swing high must be to count as resistance (A).
RESISTANCE_CLEARANCE = 0.005
#: The volatility room under the pivot, in ATRs (A, R-811-1).
PIVOT_ROOM_ATR = 0.5
ATR = "atr:14"

LEVEL_PARAMS: list[ParameterSpec] = [
    spec(
        "target_mode",
        "categorical",
        "resistance",
        ["measured", "resistance", "fib"],
        "First target: the measured move, capped at the nearest resistance, or Fibonacci.",
    ),
    spec(
        "resistance_lookback",
        "int",
        252,
        (63, 504),
        "Sessions searched for overhead swing highs.",
    ),
    spec("swing_k", "int", 5, (2, 10), "Bars on each side that make a swing pivot."),
    spec(
        "stop_mode",
        "categorical",
        "tactical",
        ["base", "tactical"],
        "Breakout stop: the base's last contraction low, or the tactical structure stop.",
    ),
    spec("stop_buffer_atr", "float", 0.1, (0.0, 0.5), "ATRs under the structure for the stop."),
]
LEVEL_CLASSIC: dict[str, Any] = {"target_mode": "measured", "stop_mode": "base"}


def level_needs(params: Mapping[str, Any]) -> frozenset[str]:
    k = int(params["swing_k"])
    out = {ATR}
    if str(params["target_mode"]) != "measured":
        out.add(f"swing_high:{k}")
    if str(params["stop_mode"]) == "tactical":
        out.add(f"swing_low:{k}")
    return frozenset(out)


def resistance(ind: IndicatorBank, bar: int, entry: float, params: Mapping[str, Any]) -> float:
    """The nearest confirmed swing high above the entry, NaN in price
    discovery."""
    k = int(params["swing_k"])
    lookback = int(params["resistance_lookback"])
    highs = ind.get(f"swing_high:{k}")[max(0, bar - lookback + k) : bar + 1]
    with np.errstate(invalid="ignore"):
        above = highs[highs > entry * (1 + RESISTANCE_CLEARANCE)]
    return float(above.min()) if len(above) else math.nan


def attainable_targets(
    measured: float,
    entry: float,
    ind: IndicatorBank,
    bar: int,
    params: Mapping[str, Any],
    *,
    pivot: float = math.nan,
    leg_low: float = math.nan,
) -> tuple[float, ...]:
    """Ascending targets; ``targets[0]`` is the first attainable one."""
    mode = str(params["target_mode"])
    if mode == "measured" or not math.isfinite(entry):
        return (measured,)
    if mode == "fib" and math.isfinite(pivot) and math.isfinite(leg_low) and pivot > leg_low:
        leg = pivot - leg_low
        fibs = tuple(x for x in (pivot + 0.236 * leg, pivot + 0.618 * leg) if x > entry)
        if fibs:
            return fibs
    res = resistance(ind, bar, entry, params)
    if math.isfinite(res) and res < measured:
        return (res, measured)
    return (measured,)


def tactical_stop(
    pivot: float,
    contraction_low: float,
    ind: IndicatorBank,
    bar: int,
    params: Mapping[str, Any],
) -> float:
    """The tactical stop of a breakout on ``bar`` from a base with
    ``pivot`` and ``contraction_low``; the classic low with
    ``stop_mode=base``."""
    if str(params["stop_mode"]) != "tactical":
        return contraction_low
    k = int(params["swing_k"])
    atr = float(ind.get(ATR)[bar])
    if not math.isfinite(atr):
        return contraction_low
    lows = ind.get(f"swing_low:{k}")[: bar + 1]
    with np.errstate(invalid="ignore"):
        under = lows[np.isfinite(lows) & (lows < pivot)]
    structure = contraction_low
    if len(under) and float(under[-1]) > structure:
        structure = float(under[-1])
    stop = structure - float(params["stop_buffer_atr"]) * atr
    return min(stop, pivot - PIVOT_ROOM_ATR * atr)
