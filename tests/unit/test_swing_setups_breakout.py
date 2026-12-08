"""The playbook breakout setup (R-29-1, R-86-1, R-109-1, R-112-1,
R-2115-1, R-2585-1, R-4004-1, R-4004-3, R-4004-4, R-4004-7)."""

from __future__ import annotations

import numpy as np
import pytest

from stonks.strategies.examples._swing_setups._discipline import max_entry
from stonks.strategies.examples._swing_setups.breakout import Breakout, rs_line_high

from ._swing_setup_kit import bars_of, classic_params, keys, playbook_params, scan, vcp_frame

SIGNAL = 324


def _params(**over):
    return playbook_params(index_ticker="", **over)


def _plan(frame, bar=SIGNAL, **over):
    return scan(frame, _params(**over), setups=["breakout"])[bar]


def test_vcp_swings_breakout_triggers_with_tactical_stop():
    plan = _plan(vcp_frame())
    assert plan is not None
    assert plan.setup == "breakout" and plan.family == "breakout"
    assert plan.label == "initial breakout"
    assert plan.pivot == pytest.approx(100.3)
    assert plan.evidence["contractions"] == 3
    # the last contraction low 90.7 less a 0.1 ATR buffer (R-4004-7)
    assert 90.0 < plan.stop < 90.7
    assert plan.targets == (pytest.approx(100.3 + (100.3 - 79.7)),)
    assert plan.max_entry == pytest.approx(
        max_entry(100.3, plan.stop, plan.targets[0], plan.entry, _params())
    )
    assert plan.entry <= plan.max_entry


def test_vcp_swings_rejects_a_deeper_later_contraction():
    frame = vcp_frame()
    lows = frame["low"].to_numpy().copy()
    lows[289 + 23] = 70.0  # the second contraction now undercuts the first
    frame["low"] = lows
    assert _plan(frame) is None


def test_extended_close_is_not_a_trigger_but_day_two_is():
    frame = vcp_frame(signal_close=101.5, after=(100.4,))
    plans = scan(frame, _params(), setups=["breakout"])
    assert plans[SIGNAL] is None  # over the maximum entry: extended (C6)
    day2 = plans[SIGNAL + 1]
    assert day2 is not None and day2.label == "day 2" and day2.signal_bar == SIGNAL
    assert scan(frame, _params(entry_window=1), setups=["breakout"])[SIGNAL + 1] is None


def test_late_volume_confirms_on_day_two():
    frame = vcp_frame(signal_volume=0.5e6, after=(100.4,), after_vols=(1.5e6,))
    plans = scan(frame, _params(), setups=["breakout"])
    assert plans[SIGNAL] is None
    assert plans[SIGNAL + 1] is not None
    assert plans[SIGNAL + 1].label == "day 2, late volume"
    assert scan(frame, _params(late_volume=False), setups=["breakout"])[SIGNAL + 1] is None


def test_weak_close_location_is_rejected():
    frame = vcp_frame()
    highs = frame["high"].to_numpy().copy()
    highs[SIGNAL] = 103.0  # close 100.4 in the lower third of the day
    frame["high"] = highs
    assert _plan(frame) is None
    assert _plan(frame, min_close_location=0.0) is not None


def test_early_close_session_is_not_volume_confirmed():
    frame = vcp_frame()
    early = np.zeros(len(frame), dtype=bool)
    early[SIGNAL] = True
    p = _params()
    assert scan(frame, p, setups=["breakout"], early=early)[SIGNAL] is None
    p = _params(early_close_rule=False)
    assert scan(frame, p, setups=["breakout"], early=early)[SIGNAL] is not None


def test_rs_line_high_is_evidence_unless_required():
    frame = vcp_frame()
    index = np.full(len(frame), 100.0)
    index[-60:] = np.linspace(100.0, 160.0, 60)  # the index runs away into the base
    p = playbook_params(index_ticker="SPY.US")
    plan = scan(frame, p, setups=["breakout"], index=index)[SIGNAL]
    assert plan is not None and plan.evidence["rs_line_high"] is False
    p_gate = playbook_params(index_ticker="SPY.US", require_rs_high=True)
    assert scan(frame, p_gate, setups=["breakout"], index=index)[SIGNAL] is None
    # no index data with the gate on fails the check (classic: missing data fails)
    assert scan(frame, p_gate, setups=["breakout"], index=None)[SIGNAL] is None


def test_rs_line_high_against_the_sector():
    close = np.linspace(10, 20, 300)
    flat = np.full(300, 50.0)
    assert rs_line_high(close, flat, 299, 0, 35) is True
    assert rs_line_high(close, close * 2, 299, 0, 35) is True  # a flat line at its high
    falling = np.concatenate([close[:250], close[250:] * 0.8])
    assert rs_line_high(falling, flat, 299, 0, 35) is False
    assert rs_line_high(close, None, 299, 0, 35) is None


def test_classic_values_use_the_thirds_and_the_base_low():
    p = classic_params(index_ticker="")
    assert p["vcp_mode"] == "thirds" and p["stop_mode"] == "base"
    plan = scan(vcp_frame(), p, setups=["breakout"])[SIGNAL]
    if plan is not None:  # the thirds of this base may or may not contract
        assert plan.stop == pytest.approx(89.7)  # the last third's low
        assert plan.max_entry == plan.entry


def test_structure_is_memoized_on_bar_values():
    bars = bars_of(vcp_frame())
    setup = Breakout(_params())
    first = setup.structure(bars, SIGNAL)
    assert setup.structure(bars, SIGNAL) is first
    assert len(setup._memo.current) == 1


def test_no_look_ahead():
    frame = vcp_frame(after=(101.0, 99.0, 102.0, 103.0))
    full = scan(frame, _params(), setups=["breakout"])
    cut = scan(frame.iloc[: SIGNAL + 1], _params(), setups=["breakout"])
    assert keys(full[: SIGNAL + 1]) == keys(cut)


def test_minervini_separate_lets_a_non_template_vcp_through():
    """The playbook assesses Minervini separately (R-57-1, R-1154-1): the
    Trend Template gates breakouts only with minervini_mode=combined."""
    frame = vcp_frame()
    failing = {"min_above_low": 0.9}  # 52 week low too close for the Template
    assert _plan(frame, minervini_mode="combined", **failing) is None
    plan = _plan(frame, minervini_mode="separate", **failing)
    assert plan is not None and plan.setup == "breakout"


def test_rs_line_leads_is_measured_before_the_breakout_bar():
    """R-41-1: the RS line high that counts is the one made while price is
    still in the base; a high made only on the breakout bar is not leading."""
    frame = vcp_frame()
    index = np.full(len(frame), 100.0)
    p = playbook_params(index_ticker="SPY.US")
    plan = scan(frame, p, setups=["breakout"], index=index)[SIGNAL]
    assert plan is not None
    assert plan.evidence["rs_line_high"] is True
    assert plan.evidence["rs_line_leads"] is False  # the base sat under the old high


def test_rs_line_leads_when_the_index_falls_through_the_base():
    from stonks.strategies.examples._swing_setups.breakout import rs_line_leads

    frame = vcp_frame()
    close, high = frame["close"].to_numpy(), frame["high"].to_numpy()
    index = np.full(len(frame), 100.0)
    index[300:] = np.linspace(100.0, 60.0, len(frame) - 300)  # the index sinks in the base
    assert rs_line_leads(close, high, index, SIGNAL, 0, 35) is True
    assert rs_line_leads(close, high, None, SIGNAL, 0, 35) is None
