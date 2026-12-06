"""The shared entry discipline and the levels (_discipline.py,
_levels.py): maximum entry, costs in R, close location, the trend gate,
early closes, the entry window, resistance targets and the tactical
stop (R-4004-1, R-55-1, R-2997-1, R-4004-3, R-3233-1, R-4032-1, R-2115-1,
R-1893-1, R-2212-1, R-4004-7, R-811-1)."""

from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

from stonks.strategies.examples._swing_setups._base import Raw
from stonks.strategies.examples._swing_setups._discipline import (
    finish,
    max_entry,
    volume_confirmed,
    window_triggers,
)
from stonks.strategies.examples._swing_setups._levels import (
    attainable_targets,
    resistance,
    tactical_stop,
)
from stonks.strategies.examples._swing_types import Bars, ScanInputs

from ._swing_setup_kit import classic_params, playbook_params


class FakeBank:
    def __init__(self, **values):
        self.values = {k.replace("__", ":"): np.asarray(v, dtype=float) for k, v in values.items()}

    def get(self, name):
        return self.values[name]


def _bars(close, high=None, low=None, volume=None) -> Bars:
    c = np.asarray(close, dtype=float)
    n = len(c)
    return Bars(
        pd.bdate_range("2025-01-02", periods=n).to_numpy(),
        c,
        np.asarray(high if high is not None else c + 1, dtype=float),
        np.asarray(low if low is not None else c - 1, dtype=float),
        c,
        np.asarray(volume if volume is not None else np.ones(n), dtype=float),
    )


def _raw(**kw):
    base = {
        "setup": "breakout",
        "family": "breakout",
        "label": "x",
        "bar": 0,
        "signal_bar": 0,
        "stop": 95.0,
        "measured": 120.0,
        "pivot": 100.0,
    }
    base.update(kw)
    return Raw(**base)


def _bank(close=100.5, ema=90.0, clv=0.8, swing_high=math.nan, n=1):
    return FakeBank(
        ema__200=np.full(n, ema),
        clv=np.full(n, clv),
        atr__14=np.full(n, 2.0),
        swing_high__5=np.full(n, swing_high),
        swing_low__5=np.full(n, math.nan),
    )


def test_max_entry_formula():
    p = playbook_params(rr_cost_bps=0.0)
    # the pivot plus 5% is the outer reference (R-1633-1); the 2R price decides here
    assert max_entry(100.0, 95.0, 120.0, 100.5, p) == pytest.approx(min(105.0, (120 + 2 * 95) / 3))
    assert max_entry(100.0, 90.0, 160.0, 100.5, p) == pytest.approx(105.0)
    assert max_entry(100.0, 95.0, 120.0, 100.5, classic_params()) == 100.5


def test_max_entry_with_costs_leaves_exactly_min_rr():
    p = playbook_params(rr_cost_bps=10.0)
    top = max_entry(100.0, 95.0, 112.0, 100.0, p)
    cost = (top + 112.0) * 10 / 1e4
    assert (112.0 - top - cost) / (top - 95.0 + cost) == pytest.approx(2.0)


def test_finish_checks_extension_costs_and_rr():
    p = playbook_params()
    plan = finish(_raw(), _bars([100.5]), _bank(), p)
    assert plan is not None and plan.entry == 100.5 and plan.max_entry >= 100.5
    assert plan.evidence["rr"] >= 2.0 - 1e-9
    # a close above the maximum entry is extended
    top = plan.max_entry
    assert finish(_raw(), _bars([top + 0.5]), _bank(), p) is None
    # costs can sink a marginal reward over risk
    tight = _raw(stop=96.0, measured=109.0)
    assert finish(tight, _bars([100.2]), _bank(), playbook_params(rr_cost_bps=0.0)) is not None
    assert finish(tight, _bars([100.2]), _bank(), playbook_params(rr_cost_bps=50.0)) is None


def test_trend_gate_spares_rebounds_and_reversals():
    p = playbook_params()
    under = _bank(ema=110.0)
    assert finish(_raw(), _bars([100.5]), under, p) is None
    rebound = _raw(family="rebound", pivot=math.nan, ref=100.0)
    assert finish(rebound, _bars([100.5]), under, p) is not None
    assert finish(_raw(), _bars([100.5]), under, playbook_params(trend_gate_ema=0)) is not None


def test_close_location_gate_only_for_breakouts_and_retests():
    p = playbook_params()
    weak = _bank(clv=0.3)
    assert finish(_raw(), _bars([100.5]), weak, p) is None
    assert finish(_raw(family="trend"), _bars([100.5]), weak, p) is not None


def test_classic_values_keep_the_close_check():
    p = classic_params()
    plan = finish(_raw(stop=97.0), _bars([104.0]), _bank(), p)
    assert plan is not None and plan.max_entry == 104.0  # no maximum entry
    assert plan.targets == (120.0,)  # 16 / 7 >= 2
    assert finish(_raw(stop=97.0, measured=110.0), _bars([104.0]), _bank(), p) is None  # 6 / 7


def test_early_close_is_never_volume_confirmed():
    bars = _bars([1.0] * 4, volume=[1, 1, 1, 5])
    bank = FakeBank(vmean__20=[np.nan, 1, 1, 1])
    early = np.array([False, False, False, True])
    inputs = ScanInputs(None, None, early, np.zeros(4, bool), 0)
    assert not volume_confirmed(bars, bank, inputs, playbook_params())[3]
    assert volume_confirmed(bars, bank, inputs, playbook_params(early_close_rule=False))[3]


def test_window_triggers():
    close = np.array([101.0, 101.5, 102.0, 99.0])
    vol = np.array([True, False, False, False])
    p = playbook_params(entry_window=3)
    assert window_triggers(0, close, 100.0, 105.0, vol, p) == [
        (0, "initial breakout"),
        (1, "day 2"),
        (2, "day 3"),
    ]
    late = np.array([False, False, True, False])
    assert window_triggers(0, close, 100.0, 105.0, late, p) == [(2, "day 3, late volume")]
    assert window_triggers(0, close, 100.0, 105.0, late, {**p, "late_volume": False}) == []
    # a close back under the level ends the window
    back = np.array([101.0, 99.5, 102.0])
    assert window_triggers(0, back, 100.0, 105.0, np.array([False, False, True]), p) == []


def test_resistance_caps_the_measured_move():
    p = playbook_params()
    highs = np.full(300, np.nan)
    highs[200], highs[250], highs[280] = 115.0, 100.4, 130.0
    bank = FakeBank(swing_high__5=highs)
    assert resistance(bank, 299, 100.0, p) == 115.0  # 100.4 is within 0.5% of the entry
    assert attainable_targets(120.0, 100.0, bank, 299, p) == (115.0, 120.0)
    assert attainable_targets(110.0, 100.0, bank, 299, p) == (110.0,)
    assert attainable_targets(120.0, 100.0, bank, 299, {**p, "target_mode": "measured"}) == (120.0,)
    empty = FakeBank(swing_high__5=np.full(300, np.nan))
    assert attainable_targets(120.0, 100.0, empty, 299, p) == (120.0,)  # price discovery


def test_fib_targets():
    p = playbook_params(target_mode="fib")
    bank = FakeBank(swing_high__5=np.full(10, np.nan))
    got = attainable_targets(150.0, 101.0, bank, 9, p, pivot=100.0, leg_low=80.0)
    assert got == (pytest.approx(104.72), pytest.approx(112.36))


def test_tactical_stop():
    p = playbook_params()
    lows = np.full(50, np.nan)
    lows[40] = 96.0
    bank = FakeBank(atr__14=np.full(50, 2.0), swing_low__5=lows)
    # the higher of the contraction low and the swing low, less 0.1 ATR
    assert tactical_stop(100.0, 94.0, bank, 49, p) == pytest.approx(95.8)
    # never above the pivot less 0.5 ATR
    lows[45] = 99.8
    assert tactical_stop(100.0, 94.0, bank, 49, p) == pytest.approx(99.0)
    assert tactical_stop(100.0, 94.0, bank, 49, {**p, "stop_mode": "base"}) == 94.0
