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
    assert plan.max_entry == pytest.approx(min(86.4 * 1.05, plan.max_entry))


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


class _FakeBank:
    def __init__(self, **values):
        self.values = values

    def get(self, name):
        return self.values[name]


def _gate_after(j_values):
    """The gate on the last of three bars whose J line is ``j_values``,
    every other condition met (a deep correction, under the middle band)."""
    import numpy as np

    from stonks.strategies.examples._swing_setups.oversold_rebound import OversoldRebound
    from stonks.strategies.examples._swing_types import Bars

    p = _p(rebound_rising_close=False, rebound_stabilize=False)
    n = len(j_values)
    close = np.full(n, 80.0)
    bars = Bars(
        stamps=np.arange(n).astype("datetime64[D]").astype("datetime64[ns]"),
        open=close, high=close + 1, low=close - 1, close=close, volume=np.full(n, 1e6),
    )  # fmt: skip
    bank = _FakeBank(**{
        "kdj_j": np.asarray(j_values, dtype=float),
        "bb_mid:20": np.full(n, 90.0),
        f"hhi:{int(p['correction_bars'])}": np.full(n, 100.0),
    })  # fmt: skip
    return bool(OversoldRebound(p).gates(bars, bank)[-1])


def test_a_prior_negative_j_then_a_positive_j_is_not_a_gate():
    """R-1168-1 (10 Nov): the current J must be under zero; a previous
    negative J then a positive one is a later-stage recovery."""
    assert _gate_after([-8.0, -5.0, 3.0]) is False
    assert _gate_after([-8.0, -9.0, -5.0]) is True
