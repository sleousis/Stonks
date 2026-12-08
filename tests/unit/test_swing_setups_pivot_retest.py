"""The pivot retest (R-951-1, R-1132-1, R-2870-1, R-4004-5)."""

from __future__ import annotations

from ._swing_setup_kit import keys, playbook_params, scan, vcp_frame

SIGNAL = 324


def _frame(pull=99.5, pull_vol=0.5e6, trigger=100.4, trigger_vol=1.5e6):
    frame = vcp_frame(signal_close=101.0, after=(pull, trigger), after_vols=(pull_vol, trigger_vol))
    lows = frame["low"].to_numpy().copy()
    lows[-1] = trigger - 0.5
    frame["low"] = lows
    return frame


def _plans(frame, **over):
    return scan(frame, playbook_params(index_ticker="", **over), setups=["pivot_retest"])


def test_retest_after_an_extended_breakout():
    plan = _plans(_frame())[SIGNAL + 2]
    assert plan is not None
    assert plan.family == "retest" and plan.label == "pivot retest"
    assert plan.signal_bar == SIGNAL
    assert plan.evidence["retest_bar"] == SIGNAL + 1
    assert plan.stop >= plan.invalidation  # never under the original stop
    assert plan.stop < 99.2  # the retest low less the buffer


def test_heavy_pullback_volume_is_no_retest():
    assert _plans(_frame(pull_vol=3e6))[SIGNAL + 2] is None


def test_trigger_needs_volume_and_the_pivot_reclaimed():
    assert _plans(_frame(trigger_vol=0.3e6))[SIGNAL + 2] is None
    assert _plans(_frame(trigger=100.2))[SIGNAL + 2] is None  # under the pivot


def test_retest_window():
    assert _plans(_frame(), retest_window=1)[SIGNAL + 2] is None


def test_no_look_ahead():
    frame = _frame()
    full = _plans(frame)
    p = playbook_params(index_ticker="")
    assert keys(full[: SIGNAL + 2]) == keys(
        scan(frame.iloc[: SIGNAL + 2], p, setups=["pivot_retest"])
    )
