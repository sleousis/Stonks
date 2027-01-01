"""Evaluate a validated :class:`RuleSpec` against a bar window.

The interpreter walks the typed condition tree node by node; there is no
string parsing and no ``eval``. Each indicator is reduced to a
``(previous, current)`` pair: comparisons read ``current``, the
``crosses_*`` operators read both.

A company figure can be unknown (no report yet, a fund, a stale report).
A comparison with an unknown figure is itself unknown, also under ``not``,
and a rule holds only when it is true whatever the unknown part turns out
to be. So missing data never buys or sells by itself.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping

import numpy as np
import pandas as pd

from stonks.features.indicators import true_range
from stonks.strategies.rules.indicators import last_pair, required_bars, window_bars
from stonks.strategies.rules.spec import (
    AllCondition,
    AnyCondition,
    CompareCondition,
    ConstantOperand,
    FundamentalIndicator,
    NotCondition,
    RiskExits,
    RuleSpec,
    ScoreIndicator,
    ScoreSizing,
    VolatilitySizing,
    referenced_indicators,
)

Values = Mapping[str, tuple[float, float]]
#: ``(kind, bar position)`` -> the company's figure known at that bar of the
#: window (``-1`` the current one), NaN when unknown.
FundamentalLookup = Callable[[str, int], float]


def window_size(spec: RuleSpec) -> int:
    """Bars to fetch per evaluation: the longest warm-up plus one previous
    bar for the ``crosses_*`` operators."""
    need = max(window_bars(ind) for ind in spec.indicators)
    if spec.risk.has_trailing_stop:
        need = max(need, spec.risk.trailing_stop_period + 1)
    if isinstance(spec.sizing.own, VolatilitySizing):
        need = max(need, spec.sizing.own.period + 1)
    return need + 1


def yearly_volatility(bars: pd.DataFrame, period: int, bars_per_year: float) -> float | None:
    """How much the closes of the last ``period`` moves swing in a year, or
    ``None`` with too few bars or a price that never moved."""
    if bars is None or len(bars) < period + 1:
        return None
    close = bars["close"].iloc[-(period + 1) :].astype(float).to_numpy()
    if not np.all(np.isfinite(close)) or np.any(close <= 0):
        return None
    annual = float(np.diff(np.log(close)).std(ddof=1)) * math.sqrt(bars_per_year)
    return annual if math.isfinite(annual) and annual > 1e-9 else None


def stop_distance(risk: RiskExits, width: float | None, close: float) -> float | None:
    """How far below ``close`` the nearest stop of a buy at ``close`` sits, as
    a share of it. ``None`` while a trailing stop has no width yet: the size
    would then rest on a stop that is not the nearest."""
    if risk.has_trailing_stop and width is None:
        return None
    found = [] if risk.stop_loss_pct is None else [risk.stop_loss_pct]
    if width is not None and close > 0:
        found.append(width / close)
    nearest = min(found, default=0.0)
    return nearest if math.isfinite(nearest) and nearest > 0 else None


def stop_width(risk: RiskExits, bars: pd.DataFrame, bars_per_year: float) -> float | None:
    """Price distance of the trailing stop below the high-water mark on the
    last bar of ``bars``: the tighter of the vol and ATR stops that are
    set, or ``None`` when neither is set or there are too few bars."""
    period = risk.trailing_stop_period
    if not risk.has_trailing_stop or bars is None or len(bars) < period + 1:
        return None
    window = bars.iloc[-(period + 1) :]
    close = window["close"].astype(float).reset_index(drop=True)
    widths: list[float] = []
    if risk.trailing_stop_vol_multiple is not None:
        sigma = float(np.log(close).diff().std(ddof=1))
        if math.isfinite(sigma):
            annual = sigma * math.sqrt(bars_per_year)
            widths.append(risk.trailing_stop_vol_multiple * annual * float(close.iloc[-1]))
    if risk.trailing_stop_atr_multiple is not None:
        high = window["high"].astype(float).reset_index(drop=True)
        low = window["low"].astype(float).reset_index(drop=True)
        tr = true_range(high, low, close).iloc[1:]
        atr_value = float(tr.mean())
        if math.isfinite(atr_value):
            widths.append(risk.trailing_stop_atr_multiple * atr_value)
    return min(widths) if widths else None


def used_indicators(spec: RuleSpec) -> set[str]:
    return referenced_indicators(spec.entry) | referenced_indicators(spec.exit) | {spec.rank.by}


def read_indicators(spec: RuleSpec) -> set[str]:
    """Every indicator a decision reads: the ones of :func:`used_indicators`,
    what a score compares and what the share of names that say yes asks."""
    used = used_indicators(spec)
    if spec.breadth is not None:
        used |= referenced_indicators(spec.breadth.condition)
    if isinstance(spec.sizing.own, ScoreSizing):
        used.add(spec.sizing.own.by)
    return used | {ind.of for ind in spec.scores if ind.id in used}


def bar_values(
    spec: RuleSpec, bars: pd.DataFrame, fundamentals: FundamentalLookup | None = None
) -> dict[str, tuple[float, float]]:
    """``{indicator id: (previous, current)}`` of everything a decision reads
    from one name's bars and reports, NaN where there is no value. Scores are
    not among them: they need every name of the day."""
    read = read_indicators(spec)
    values: dict[str, tuple[float, float]] = {}
    for ind in spec.indicators:
        if ind.id not in read or isinstance(ind, ScoreIndicator):
            continue
        if isinstance(ind, FundamentalIndicator):
            values[ind.id] = _figure(ind, len(bars), fundamentals)
        elif len(bars) < required_bars(ind):
            values[ind.id] = (math.nan, math.nan)
        else:
            values[ind.id] = last_pair(ind, bars)
    return values


def warm(spec: RuleSpec, values: Values) -> bool:
    """Whether every price indicator the rules use has a value."""
    used = used_indicators(spec)
    return not any(
        math.isnan(values[ind.id][1])
        for ind in spec.indicators
        if ind.id in used and not isinstance(ind, FundamentalIndicator | ScoreIndicator)
    )


def snapshot(
    spec: RuleSpec,
    bars: pd.DataFrame,
    fundamentals: FundamentalLookup | None = None,
    scores: Values | None = None,
) -> dict[str, tuple[float, float]] | None:
    """``{indicator id: (previous, current)}`` on the last bar of ``bars``,
    or ``None`` while any price indicator the spec uses is still warming up.
    A company figure ``fundamentals`` does not know is NaN, and so is a score
    ``scores`` does not have."""
    if bars is None or bars.empty:
        return None
    values = bar_values(spec, bars, fundamentals)
    if not warm(spec, values):
        return None
    return with_scores(spec, values, scores)


def with_scores(
    spec: RuleSpec, values: Values, scores: Values | None
) -> dict[str, tuple[float, float]]:
    """``values`` with the scores the rules use, NaN for a name with none."""
    used = read_indicators(spec)
    unknown = (math.nan, math.nan)
    return dict(values) | {
        ind.id: (scores or {}).get(ind.id, unknown) for ind in spec.scores if ind.id in used
    }


def figure_values(
    spec: RuleSpec, n_bars: int, fundamentals: FundamentalLookup | None
) -> dict[str, tuple[float, float]]:
    """The company figures of :func:`snapshot` on a window of ``n_bars``
    bars (at least one), for a caller that has the price indicators."""
    used = used_indicators(spec)
    return {
        ind.id: _figure(ind, n_bars, fundamentals)
        for ind in spec.indicators
        if ind.id in used and isinstance(ind, FundamentalIndicator)
    }


def _figure(
    ind: FundamentalIndicator, n_bars: int, fundamentals: FundamentalLookup | None
) -> tuple[float, float]:
    lookup = fundamentals or (lambda _kind, _position: math.nan)
    previous = lookup(ind.kind, -2) if n_bars >= 2 else math.nan
    return previous, lookup(ind.kind, -1)


def evaluate(cond: object, values: Values) -> bool:
    """Whether a condition tree is surely true (see the module doc)."""
    return _truth(cond, values) is True


def _truth(cond: object, values: Values) -> bool | None:
    """Three-valued truth; ``None`` when it hangs on an unknown value."""
    if isinstance(cond, AllCondition | AnyCondition):
        decides = isinstance(cond, AnyCondition)
        parts = [_truth(c, values) for c in cond.conditions]
        if decides in parts:
            return decides
        return None if None in parts else not decides
    if isinstance(cond, NotCondition):
        inner = _truth(cond.condition, values)
        return None if inner is None else not inner
    if isinstance(cond, CompareCondition):
        return _compare(cond, values)
    raise TypeError(f"not a condition node: {type(cond).__name__}")


def _operand(operand: object, values: Values) -> tuple[float, float]:
    if isinstance(operand, ConstantOperand):
        return operand.value, operand.value
    return values[operand.id]  # type: ignore[attr-defined]


def _compare(cond: CompareCondition, values: Values) -> bool | None:
    l_prev, l_cur = _operand(cond.left, values)
    r_prev, r_cur = _operand(cond.right, values)
    if math.isnan(l_cur) or math.isnan(r_cur):
        return None
    op = cond.op
    if op == "<":
        return l_cur < r_cur
    if op == "<=":
        return l_cur <= r_cur
    if op == ">":
        return l_cur > r_cur
    if op == ">=":
        return l_cur >= r_cur
    if math.isnan(l_prev) or math.isnan(r_prev):
        return False
    if op == "crosses_above":
        return l_prev <= r_prev and l_cur > r_cur
    if op == "crosses_below":
        return l_prev >= r_prev and l_cur < r_cur
    raise ValueError(f"unknown operator {op!r}")
