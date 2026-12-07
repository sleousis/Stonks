"""The daily flag (R-158-1, R-160-1, R-161-1, R-162-1, R-163-1)."""

from __future__ import annotations

import pytest

from ._swing_setup_kit import flag_frame, keys, playbook_params, scan

TRIGGER = 267


def _plan(frame, **over):
    return scan(frame, playbook_params(index_ticker="", **over), setups=["daily_flag"])[TRIGGER]


def test_flag_triggers():
    plan = _plan(flag_frame())
    assert plan is not None
    assert plan.family == "trend" and plan.label.startswith("daily flag")
    assert plan.pivot == pytest.approx(78.2)  # the zone high
    assert plan.stop == pytest.approx(77.2)  # the zone low
    assert plan.targets[0] > plan.pivot


def test_flag_needs_volume():
    assert _plan(flag_frame(trigger_volume=0.8e6)) is None


def test_thrust_must_reach_twenty_percent():
    assert _plan(flag_frame(), flag_thrust_min=0.4) is None


def test_atr_floor():
    assert _plan(flag_frame(), flag_min_atr_pct=0.1) is None


def test_no_look_ahead():
    frame = flag_frame()
    p = playbook_params(index_ticker="")
    full = scan(frame, p, setups=["daily_flag"])
    assert keys(full[:TRIGGER]) == keys(scan(frame.iloc[:TRIGGER], p, setups=["daily_flag"]))
