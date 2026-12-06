"""Position sizing of the ``investments_swing`` playbook engine (design
section 4.3; R-1721-1, R-2998-1, R-3003-1, R-3418-1, R-3781-1, R-3970-1,
R-4411-1)."""

from __future__ import annotations

import math

import numpy as np
import pytest

from stonks.strategies.examples._swing_sizing import size_order, sizing_classic_values
from stonks.strategies.examples._swing_types import Plan
from stonks.strategies.examples.investments_swing import position_shares

BASE = {"risk_per_trade": 0.01, "max_position_weight": 0.20}
CLASSIC = {**BASE, **sizing_classic_values(), "rr_cost_bps": 0.0}
PLAYBOOK = {**BASE, "rr_cost_bps": 10.0}


def _plan(entry: float = 100.0, stop: float = 95.0, max_entry: float | None = None) -> Plan:
    return Plan(
        setup="breakout",
        family="breakout",
        label="initial breakout",
        bar=0,
        signal_bar=0,
        entry=entry,
        max_entry=entry if max_entry is None else max_entry,
        stop=stop,
        targets=(entry + 3 * (entry - stop),),
    )


def test_classic_values_equal_position_shares_capped_by_cash():
    rng = np.random.default_rng(0)
    for _ in range(500):
        entry = float(rng.uniform(5, 500))
        stop = entry * float(rng.uniform(0.8, 0.99))
        equity = float(rng.uniform(1e4, 1e6))
        cash = float(rng.uniform(0, equity))
        mult = float(rng.choice([0.25, 0.5, 1.0]))
        price = entry * float(rng.uniform(0.98, 1.02))
        plan = _plan(entry, stop)
        want = position_shares(equity, 0.01, mult, entry - stop, price, 0.20)
        want = min(want, math.floor(cash / price)) if cash > 0 else 0
        got = size_order(plan, equity, equity * 1.5, mult, price, cash, 1e9, CLASSIC)
        assert got == want


def test_costs_are_part_of_the_loss_per_share():
    plan = _plan(100.0, 95.0)
    # 10 bps a side on entry and stop: 0.195 per share
    got = size_order(plan, 100_000, 100_000, 1.0, 100.0, 100_000, None, PLAYBOOK)
    assert got == math.floor(1000 / (5.0 + 0.195))


def test_the_default_sizes_on_today_equity():
    """R-554-1: use today's capital, not a prior account high."""
    plan = _plan(100.0, 90.0)
    up = size_order(plan, 120_000, 100_000, 1.0, 100.0, 1e9, None, PLAYBOOK)
    flat = size_order(plan, 100_000, 100_000, 1.0, 100.0, 1e9, None, PLAYBOOK)
    assert up > flat


def test_month_start_equity_caps_the_reference():
    plan = _plan(100.0, 90.0)
    p = {**PLAYBOOK, "equity_ref": "month_min"}
    up = size_order(plan, 120_000, 100_000, 1.0, 100.0, 1e9, None, p)
    flat = size_order(plan, 100_000, 100_000, 1.0, 100.0, 1e9, None, p)
    assert up == flat  # a winning month does not size up (R-2998-1)
    down = size_order(plan, 80_000, 100_000, 1.0, 100.0, 1e9, None, p)
    assert down < flat


def test_max_trade_risk_is_a_ceiling():
    plan = _plan(100.0, 90.0)
    got = size_order(
        plan, 100_000, 100_000, 1.0, 100.0, 1e9, None, {**PLAYBOOK, "risk_per_trade": 0.03}
    )
    assert got == math.floor(100_000 * 0.02 / (10.0 + 0.19))


def test_liquidity_cap_bounds_the_order():
    plan = _plan(100.0, 99.0)  # a tight stop wants many shares
    got = size_order(plan, 1e6, 1e6, 1.0, 100.0, 1e9, 1_000_000.0, PLAYBOOK)
    assert got == math.floor(1_000_000 * 0.02 / 100.0)
    no_adv = size_order(plan, 1e6, 1e6, 1.0, 100.0, 1e9, None, PLAYBOOK)
    assert no_adv > got


def test_wider_stop_means_fewer_shares_not_a_tighter_stop():
    """R-1023-1, R-4411-1: volatility changes size, never the stop."""
    tight = size_order(_plan(100.0, 97.0), 1e5, 1e5, 1.0, 100.0, 1e9, None, PLAYBOOK)
    wide = size_order(_plan(100.0, 90.0), 1e5, 1e5, 1.0, 100.0, 1e9, None, PLAYBOOK)
    assert wide < tight


@pytest.mark.parametrize(
    ("equity", "mult", "price", "stop"),
    [
        (0.0, 1.0, 100.0, 95.0),
        (1e5, 0.0, 100.0, 95.0),
        (1e5, 1.0, 0.0, 95.0),
        (1e5, 1.0, 100.0, 101.0),
        (float("nan"), 1.0, 100.0, 95.0),
    ],
)
def test_bad_inputs_size_zero(equity, mult, price, stop):
    assert size_order(_plan(100.0, stop), equity, equity, mult, price, 1e9, None, PLAYBOOK) == 0


def test_sizing_uses_the_maximum_entry():
    plan = _plan(100.0, 95.0, max_entry=102.0)
    got = size_order(plan, 100_000, 100_000, 1.0, 100.0, 1e9, None, CLASSIC)
    assert got == math.floor(1000 / 7.0)
