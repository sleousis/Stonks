"""The supplementary setups (off by default): each one triggers on its
pattern, every plan passes the shared discipline, none uses a later bar,
and none is ever labelled an initial breakout (R-1710-1)."""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

from stonks.strategies.examples._swing_setups import instantiate, scan_plans, setup_classes
from stonks.strategies.examples._swing_setups._indicators import build_banks
from stonks.strategies.examples._swing_types import Bars

from ._swing_setup_kit import (
    bars_of,
    frame_from_closes,
    inputs_for,
    keys,
    loose,
    playbook_params,
    random_frame,
    vcp_frame,
)

OPTIONAL = [c.id for c in setup_classes() if not c.default_on]
UP = list(50 * np.exp(np.linspace(0, np.log(2), 280)))


def _scan(setup, frame, *, reaction=None, **over):
    p = playbook_params(index_ticker="", **over)
    bars = frame if isinstance(frame, Bars) else bars_of(frame)
    inputs = inputs_for(bars, p)
    if reaction is not None:
        inputs = replace(inputs, reaction_session=reaction)
    bank = build_banks([bars], frozenset(), p)[0]
    return scan_plans(instantiate([setup], p), bars, bank, inputs)


def _set(frame, row, **cols):
    for name, value in cols.items():
        frame.iloc[row, frame.columns.get_loc(name)] = value
    return frame


def test_there_are_twenty_supplementary_setups():
    assert len(OPTIONAL) == 20


def _random_inputs(seed):
    frame = random_frame(seed, n=650, drift=0.001 if seed % 2 else -0.0003)
    reaction = np.zeros(len(frame), dtype=bool)
    reaction[::40] = True
    return frame, reaction


@pytest.mark.parametrize("setup", OPTIONAL)
def test_plans_pass_the_discipline_and_never_look_ahead(setup):
    over = loose(trend_gate_ema=0, min_close_location=0.0)
    for seed in range(4):
        frame, reaction = _random_inputs(seed)
        full = _scan(setup, frame, reaction=reaction, **over)
        cut = 560
        part = _scan(setup, frame.iloc[:cut], reaction=reaction[:cut], **over)
        assert keys(full[:cut]) == keys(part)
        for plan in full:
            if plan is None:
                continue
            assert plan.setup == setup
            assert plan.label != "initial breakout"
            assert plan.stop < plan.entry <= plan.max_entry
            assert list(plan.targets) == sorted(plan.targets)
            assert plan.targets[0] > plan.max_entry


REACHABLE = [
    "first_pullback",
    "coiled_spring",
    "third_watch",
    "inside_day",
    "bow_tie",
    "trend_knockout",
    "trend_pivot_pullback",
    "moving_momentum",
    "ma18_breakout",
    "support_bounce",
    "elder_divergence",
    "triple_screen",
]


@pytest.mark.parametrize("setup", REACHABLE)
def test_setup_triggers_on_random_markets(setup):
    over = loose(trend_gate_ema=0, min_close_location=0.0)
    found = sum(
        p is not None for seed in range(6) for p in _scan(setup, _random_inputs(seed)[0], **over)
    )
    assert found > 0


def test_velez_pullback():
    plan = _scan("velez_pullback", frame_from_closes(UP + [99.5, 99.0, 98.5, 99.3]), min_rr=0.5)[-1]
    assert plan is not None and plan.exit_plan == "velez"
    assert plan.stop == pytest.approx(98.2)  # the lower of the last two lows
    assert plan.targets[0] == pytest.approx(100.3)  # the prior swing high
    # two lower bars are not three
    assert (
        _scan("velez_pullback", frame_from_closes(UP + [99.5, 99.0, 99.3]), min_rr=0.5)[-1] is None
    )


def test_outside_day():
    frame = frame_from_closes(UP + [99.5, 98.5, 97.5, 97.0, 98.5, 99.0])
    _set(frame, len(frame) - 2, low=96.0, high=98.6)
    plan = _scan("outside_day", frame, target_mode="measured")[-1]
    assert plan is not None and plan.stop == 96.0
    weak = _set(frame.copy(), len(frame) - 2, high=101.0)  # close in the lower half
    assert _scan("outside_day", weak, target_mode="measured")[-1] is None


def test_landry_pullback():
    plan = _scan("landry_pullback", frame_from_closes(UP + [99, 97.5, 96, 97.0]))[-1]
    assert plan is not None and plan.evidence["lower_highs"] == 3
    assert plan.stop == pytest.approx(95.7)
    too_deep = frame_from_closes(UP + [95, 90, 84, 85.0])
    assert _scan("landry_pullback", too_deep)[-1] is None


def test_kiss_ma():
    frame = frame_from_closes(UP + [99.8, 100.5], wick=0.05)
    _set(frame, len(frame) - 2, low=97.0)
    plan = _scan("kiss_ma", frame)[-1]
    assert plan is not None and plan.stop == 97.0
    assert _scan("kiss_ma", frame, kiss_ma_daylight=400)[-1] is None


def test_first_thrust():
    down = list(np.linspace(100, 60, 250)) + list(np.linspace(60, 58, 30))
    frame = frame_from_closes(down + [66.0, 66.8], vols=[1e6] * 280 + [3e6, 1e6])
    _set(frame, len(frame) - 2, low=64.0)
    plan = _scan("first_thrust", frame)[-1]
    assert plan is not None and plan.family == "reversal" and plan.stop == 64.0
    quiet = frame_from_closes(down + [66.0, 66.8])
    _set(quiet, len(quiet) - 2, low=64.0)
    assert _scan("first_thrust", quiet)[-1] is None  # the thrust needs volume


def test_ema20_pivot():
    frame = frame_from_closes(UP + [97.0, 99.0, 99.5, 99.2, 99.85], vols=[1e6] * 284 + [2.5e6])
    plan = _scan("ema20_pivot", frame)[-1]
    assert plan is not None and plan.pivot == pytest.approx(99.8)
    light = frame_from_closes(UP + [97.0, 99.0, 99.5, 99.2, 99.85], vols=[1e6] * 284 + [1.5e6])
    assert _scan("ema20_pivot", light)[-1] is None  # under twice the mean volume


def test_early_entry_is_labelled_early():
    frame = vcp_frame(signal_close=96.0, signal_volume=2e6)
    plan = _scan("early_entry", frame, target_mode="measured")[-1]
    assert plan is not None and plan.label == "early entry"
    assert plan.pivot == pytest.approx(95.3)  # the tightest 3 bar envelope's top
    assert plan.entry < plan.evidence["base_pivot"]


def test_post_earnings_needs_the_calendar():
    frame = frame_from_closes(UP + [105.0, 105.5], vols=[1e6] * 280 + [3e6, 1e6])
    _set(frame, 280, open=104.0, low=103.8)
    reaction = np.zeros(len(frame), dtype=bool)
    reaction[280] = True
    plan = _scan("post_earnings", frame, reaction=reaction)[-1]
    assert plan is not None and plan.family == "event"
    assert plan.evidence["mode"] == "continuation"
    assert _scan("post_earnings", frame)[-1] is None  # no calendar: unavailable
    assert (
        _scan("post_earnings", frame, reaction=reaction, post_earnings_mode="reversal")[-1] is None
    )


def test_elder_setups_refuse_a_red_impulse():
    falling = frame_from_closes(list(130 - 30 * np.linspace(0, 1, 300) ** 2))
    for setup in ("triple_screen", "elder_divergence"):
        assert all(p is None for p in _scan(setup, falling, trend_gate_ema=0))
