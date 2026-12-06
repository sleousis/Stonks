"""Shared builders for the swing playbook setup tests (not a test module)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np
import pandas as pd

from stonks.strategies.examples._swing_presets import preset_values
from stonks.strategies.examples._swing_setups import (
    default_setups,
    instantiate,
    scan_plans,
    setup_params,
    setups_classic_values,
)
from stonks.strategies.examples._swing_setups._base import warm_bars
from stonks.strategies.examples._swing_setups._indicators import build_banks
from stonks.strategies.examples._swing_types import (
    Bars,
    ExitInputs,
    GateDecision,
    Plan,
    ScanInputs,
)
from stonks.strategies.examples.investments_swing import InvestmentsSwing

#: The origin/main defaults of the three parameters whose default changes.
LEGACY_OVERRIDES: dict[str, Any] = {
    "require_rs_high": True,
    "band_tolerance": 0.01,
    "setups": "breakout,range_breakout,oversold_rebound",
}


def _strategy_defaults() -> dict[str, Any]:
    return {s.name: s.default for s in InvestmentsSwing.parameter_spec()}


def playbook_params(**over: Any) -> dict[str, Any]:
    """Every parameter at its playbook default, then ``over``."""
    out = _strategy_defaults()
    for s in setup_params():
        out.setdefault(s.name, s.default)
    out.update(require_rs_high=False, band_tolerance=0.0, setups=default_setups())
    out.update(over)
    return out


def classic_params(**over: Any) -> dict[str, Any]:
    """Every parameter at its classic value, then ``over``."""
    out = playbook_params()
    out.update(LEGACY_OVERRIDES)
    out.update(setups_classic_values())
    out.update(preset_values("classic"))
    out["rule_preset"] = "classic"
    out.update(over)
    return out


def bars_of(frame: pd.DataFrame) -> Bars:
    close = frame["close"].to_numpy(dtype=float)
    if "open" in frame:
        open_ = frame["open"].to_numpy(dtype=float)
    else:
        open_ = np.concatenate([[close[0]], close[:-1]])
    return Bars(
        stamps=pd.DatetimeIndex(frame.index).to_numpy(dtype="datetime64[ns]"),
        open=open_,
        high=frame["high"].to_numpy(dtype=float),
        low=frame["low"].to_numpy(dtype=float),
        close=close,
        volume=frame["volume"].to_numpy(dtype=float),
    )


def frame_of(
    closes: Sequence[float],
    highs: Sequence[float],
    lows: Sequence[float],
    vols: Sequence[float],
    opens: Sequence[float] | None = None,
    end: str = "2025-06-30",
) -> pd.DataFrame:
    data = {
        "close": np.asarray(closes, dtype=float),
        "high": np.asarray(highs, dtype=float),
        "low": np.asarray(lows, dtype=float),
        "volume": np.asarray(vols, dtype=float),
    }
    if opens is not None:
        data["open"] = np.asarray(opens, dtype=float)
    frame = pd.DataFrame(data)
    frame.index = pd.bdate_range(end=end, periods=len(frame))
    return frame


def inputs_for(
    bars: Bars,
    params: Mapping[str, Any],
    *,
    index: np.ndarray | None = None,
    sector: np.ndarray | None = None,
    early: np.ndarray | None = None,
) -> ScanInputs:
    n = len(bars)
    return ScanInputs(
        index_close=index,
        sector_close=sector,
        early_close=np.zeros(n, dtype=bool) if early is None else early,
        reaction_session=np.zeros(n, dtype=bool),
        first=warm_bars(int(params["sma200_rising_bars"])) - 1,
    )


def scan(
    frame: pd.DataFrame | Bars,
    params: Mapping[str, Any],
    *,
    setups: Sequence[str] | None = None,
    index: np.ndarray | None = None,
    sector: np.ndarray | None = None,
    early: np.ndarray | None = None,
) -> list[Plan | None]:
    bars = frame if isinstance(frame, Bars) else bars_of(frame)
    names = list(setups) if setups is not None else str(params["setups"]).split(",")
    active = instantiate(names, params)
    bank = build_banks([bars], frozenset(), params)[0]
    inputs = inputs_for(bars, params, index=index, sector=sector, early=early)
    return scan_plans(active, bars, bank, inputs)


def no_exits(n: int) -> ExitInputs:
    return ExitInputs(sessions_to_reaction=np.full(n, np.inf), weekly_impulse=None)


def allow_all(i: int, plan: Plan) -> GateDecision:
    del i, plan
    return GateDecision(1.0)


def random_frame(seed: int, n: int = 700, drift: float = 0.0006) -> pd.DataFrame:
    """A random walk with bursts of volume and calm stretches, so bases,
    ranges, breakouts and sell-offs all occur."""
    rng = np.random.default_rng(seed)
    vol_scale = np.where(rng.random(n) < 0.15, 0.025, 0.008)
    rets = rng.normal(drift, vol_scale)
    close = 50 * np.exp(np.cumsum(rets))
    spread = np.abs(rng.normal(0, 0.01, n)) * close + 0.01 * close * 0.2
    high = close + spread * rng.random(n)
    low = close - spread * rng.random(n)
    open_ = np.clip(
        np.concatenate([[close[0]], close[:-1]]) * (1 + rng.normal(0, 0.004, n)), low, high
    )
    volume = 1e6 * np.exp(rng.normal(0, 0.5, n))
    frame = pd.DataFrame(
        {"open": open_, "high": high, "low": low, "close": close, "volume": volume}
    )
    frame.index = pd.bdate_range(end="2025-06-30", periods=n)
    return frame


def loose(**over: Any) -> dict[str, Any]:
    """Thresholds loose enough that random walks trigger often."""
    base = {
        "require_trend_template": False,
        "require_rs_high": False,
        "vol_mult": 1.2,
        "min_rr": 1.0,
        "max_base_depth": 0.5,
        "max_last_contraction": 0.15,
        "max_range_height": 0.3,
        "min_correction": 0.05,
    }
    base.update(over)
    return base


def path(points: Sequence[tuple[int, float]]) -> np.ndarray:
    """A piecewise linear close path through ``(bar, price)`` points."""
    xs, ys = zip(*points, strict=True)
    return np.interp(np.arange(xs[-1] + 1), xs, ys)


def frame_from_closes(
    closes: Sequence[float],
    vols: Sequence[float] | float = 1e6,
    *,
    wick: float | Sequence[float] = 0.3,
    end: str = "2025-06-30",
) -> pd.DataFrame:
    c = np.asarray(closes, dtype=float)
    v = np.full(len(c), float(vols)) if np.isscalar(vols) else np.asarray(vols, dtype=float)
    wick = np.full(len(c), float(wick)) if np.isscalar(wick) else np.asarray(wick, dtype=float)
    opens = np.concatenate([[c[0]], c[:-1]])
    return frame_of(c, c + wick, c - wick, v, opens=opens, end=end)


def vcp_frame(
    signal_close: float = 100.4,
    signal_volume: float = 2.5e6,
    after: Sequence[float] = (),
    after_vols: Sequence[float] | None = None,
) -> pd.DataFrame:
    """A year-long uptrend to 100, then a 35 bar base with three swing
    contractions (100 to 80, 97 to 89, 95 to 91) on drying volume, then
    the signal bar and optional closes after it (volume 1e6)."""
    trend = 50 * np.exp(np.linspace(0, np.log(2.0), 290))
    base = path([(0, 100.0), (8, 80.0), (16, 97.0), (23, 89.0), (29, 95.0), (33, 91.0), (34, 92.0)])
    closes = [*trend[:-1], *base, signal_close, *after]
    tail = list(after_vols) if after_vols is not None else [1e6] * len(after)
    vols = [1e6] * 289 + list(np.linspace(1e6, 0.4e6, 35)) + [signal_volume] + tail
    frame = frame_from_closes(closes, vols)
    frame.iloc[324, frame.columns.get_loc("low")] = signal_close - 1.0
    return frame


def rebound_frame(
    gate_close: float = 85.9, gate_low: float = 85.3, trigger_close: float = 87.0
) -> pd.DataFrame:
    """Flat at 100, a slide to 85.5, a gate bar (high 86.4) and a trigger
    close above the gate bar's high."""
    closes = [100.0] * 288 + [98, 96, 94, 92, 90, 88, 86.5, 85.5, gate_close, trigger_close]
    frame = frame_from_closes(closes)
    g = len(closes) - 2
    frame.iloc[g, frame.columns.get_loc("high")] = 86.4
    frame.iloc[g, frame.columns.get_loc("low")] = gate_low
    frame.iloc[g + 1, frame.columns.get_loc("low")] = 85.8
    return frame


def flag_frame(trigger_close: float = 79.0, trigger_volume: float = 3e6) -> pd.DataFrame:
    """A rise from 30 to 60, a 4 bar thrust to 78 (30%), a 3 bar tight
    flag at 77.5 to 78 on low volume, then the trigger bar."""
    trend = list(np.linspace(30.0, 60.0, 260))
    thrust = [64.5, 69.0, 73.5, 78.0]
    zone = [77.6, 77.9, 77.5]
    closes = [*trend, *thrust, *zone, trigger_close]
    wick = [1.0] * (260 + 4) + [0.3] * 3 + [0.6]
    vols = [1e6] * 260 + [2e6] * 4 + [0.6e6] * 3 + [trigger_volume]
    return frame_from_closes(closes, vols, wick=wick)


def keys(plans: Sequence[Plan | None]) -> list[tuple[Any, ...] | None]:
    """Plans as comparable tuples (a NaN field equals a NaN field)."""

    def key(plan: Plan | None) -> tuple[Any, ...] | None:
        if plan is None:
            return None
        values = (
            plan.setup,
            plan.label,
            plan.bar,
            plan.signal_bar,
            plan.entry,
            plan.max_entry,
            plan.stop,
            plan.targets,
            plan.pivot,
            plan.invalidation,
            plan.exit_plan,
        )
        return tuple(None if isinstance(v, float) and np.isnan(v) else v for v in values) + (
            tuple(key(a) for a in plan.alternates),
        )

    return [key(p) for p in plans]
