"""The playbook oversold rebound (R-1168-1, R-1176-1, R-1178-1, R-1180-1,
R-4128-4, R-952-1)."""

from __future__ import annotations

import pytest

from ._swing_setup_kit import classic_params, keys, playbook_params, rebound_frame, scan

TRIGGER = 297


def _p(**over):
    return playbook_params(index_ticker="", **over)


def _plan(frame, params):
    return scan(frame, params, setups=["oversold_rebound"])[TRIGGER]


def test_rebound_triggers_with_the_six_november_rules():
    plan = _plan(rebound_frame(), _p())
    assert plan is not None
    assert plan.family == "rebound" and plan.exit_plan == "target_exits_all"
    assert plan.signal_bar == TRIGGER - 1
    assert plan.stop == pytest.approx(85.2)  # the 5 session low
    assert plan.invalidation == pytest.approx(85.3)  # the gate bar's low
    assert plan.evidence["band_location"] in ("middle", "lower")
    assert plan.max_entry == pytest.approx(min(86.4 * 1.02, plan.max_entry))


def test_falling_gate_close_fails_the_rising_close_rule():
    frame = rebound_frame(gate_close=85.4)
    assert _plan(frame, _p()) is None
    loose = _p(rebound_rising_close=False, rebound_stabilize=False)
    assert _plan(frame, loose) is not None


def test_lower_low_fails_stabilisation():
    frame = rebound_frame(gate_low=85.0)  # under the prior low of 85.2
    assert _plan(frame, _p()) is None
    assert _plan(frame, _p(rebound_stabilize=False)) is not None


def test_classic_values_reproduce_the_classic_gate():
    plan = _plan(rebound_frame(), classic_params(index_ticker=""))
    assert plan is not None and plan.max_entry == plan.entry
    assert plan.targets == (pytest.approx(plan.targets[0]),)


def test_no_look_ahead():
    frame = rebound_frame()
    full = scan(frame, _p(), setups=["oversold_rebound"])
    assert keys(full[:TRIGGER]) == keys(
        scan(frame.iloc[:TRIGGER], _p(), setups=["oversold_rebound"])
    )
