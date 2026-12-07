"""The playbook range breakout (R-1114-1, R-1126-1, R-1134-1, R-1136-1,
R-1140-1)."""

from __future__ import annotations

import numpy as np
import pytest

from stonks.strategies.examples._swing_setups.range_breakout import sector_confirms

from ._swing_setup_kit import frame_of, keys, playbook_params, scan

WAVE = np.array([46, 47.2, 48.4, 49.6, 50.8, 52, 50.8, 49.6, 48.4, 47.2], dtype=float)


def _frame(tail):
    """A 46 to 52 triangle wave for 299 bars, then ``tail`` bars of
    ``(close, high, low, volume)``."""
    closes = list(np.resize(WAVE, 299))
    highs = [c + 0.1 for c in closes]
    lows = [c - 0.1 for c in closes]
    vols = [1e6] * 299
    for c, h, lo, v in tail:
        closes.append(c)
        highs.append(h)
        lows.append(lo)
        vols.append(v)
    return frame_of(closes, highs, lows, vols)


def _p(**over):
    return playbook_params(index_ticker="", **over)


def test_range_breakout_triggers():
    plan = scan(_frame([(52.5, 52.7, 51.5, 2.5e6)]), _p(), setups=["range_breakout"])[299]
    assert plan is not None and plan.family == "breakout"
    assert plan.pivot == pytest.approx(52.1)
    assert plan.stop > 45.9
    assert plan.targets[0] == pytest.approx(52.1 + (52.1 - 45.9))


def test_false_breakout_never_triggers():
    # a pierce of the top that closes back inside the range
    frame = _frame([(51.9, 53.0, 51.0, 3e6)])
    assert scan(frame, _p(), setups=["range_breakout"])[299] is None


def test_day_two_with_late_volume():
    frame = _frame([(52.4, 52.6, 51.8, 1e6), (52.5, 52.7, 52.0, 2.5e6)])
    plans = scan(frame, _p(), setups=["range_breakout"])
    assert plans[299] is None
    assert plans[300] is not None and plans[300].label == "day 2, late volume"


def test_sector_confirmation_is_evidence():
    sector = np.linspace(10, 20, 300)
    assert sector_confirms(sector, 299) is True
    assert sector_confirms(sector[::-1].copy(), 299) is False
    assert sector_confirms(None, 299) is None
    frame = _frame([(52.5, 52.7, 51.5, 2.5e6)])
    plan = scan(frame, _p(), setups=["range_breakout"], sector=sector)[299]
    assert plan is not None and plan.evidence["sector_confirms"] is True


def test_no_look_ahead():
    frame = _frame([(52.5, 52.7, 51.5, 2.5e6), (53.0, 53.2, 52.4, 1e6), (51.0, 52.0, 50.5, 3e6)])
    full = scan(frame, _p(), setups=["range_breakout"])
    assert keys(full[:300]) == keys(scan(frame.iloc[:300], _p(), setups=["range_breakout"]))
