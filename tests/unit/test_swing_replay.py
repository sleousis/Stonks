"""The playbook engine's replay (_swing_setups/_replay.py): the settle
point, classic equivalence, read-length independence, skip versus
occupy, adds and the over-maximum-entry exit (design 4.5)."""

from __future__ import annotations

import math

import numpy as np
import pytest

from stonks.strategies.examples._swing_setups._indicators import Bank
from stonks.strategies.examples._swing_setups._replay import (
    replay_plans,
    settle_point,
    watch_status,
)
from stonks.strategies.examples._swing_types import Bars, GateDecision, Outcome, Plan
from stonks.strategies.examples.investments_swing import InvestmentsSwing

from ._swing_setup_kit import (
    allow_all,
    bars_of,
    classic_params,
    loose,
    no_exits,
    playbook_params,
    random_frame,
    scan,
)


def _cut(bars: Bars, end: int) -> Bars:
    return Bars(
        *(getattr(bars, k)[:end] for k in ("stamps", "open", "high", "low", "close", "volume"))
    )


def _run(bars: Bars, plans, end: int, gate, params) -> Outcome:
    """Replay the first ``end`` bars from bar 290."""
    sub = _cut(bars, end)
    return replay_plans(sub, Bank(sub), plans[:end], gate, no_exits(end), 290, params)


def test_settle_point_matches_the_classic_one():
    rng = np.random.default_rng(0)
    for _ in range(50):
        triggers = rng.random(400) < 0.03
        plans = [object() if t else None for t in triggers]
        assert settle_point(plans, 60, 252) == InvestmentsSwing._settle_point(triggers, 60, 252)


@pytest.mark.parametrize("seed", range(5))
def test_replay_with_classic_values_equals_the_classic_replay(seed):
    frame = random_frame(seed)
    params = classic_params(**loose(index_ticker=""))
    legacy = {s.name for s in InvestmentsSwing.parameter_spec()}
    strat = InvestmentsSwing({k: v for k, v in params.items() if k in legacy})
    plain = frame[["close", "high", "low", "volume"]]
    old = strat.scan_entries(plain, None)
    bars = bars_of(frame)
    new = scan(bars, params)
    for end in range(300, len(frame) + 1, 9):
        o = strat.replay(plain.iloc[:end], old[:end], 251)
        sub = _cut(bars, end)
        n = replay_plans(sub, Bank(sub), new[:end], allow_all, no_exits(end), 251, params)
        assert (o.action, o.bars_held, o.reason) == (n.action, n.bars_held, n.reason), end
        if o.position is not None:
            h = n.held
            assert (o.position.bar, o.position.stop, o.position.partial_taken) == (
                h.bar,
                h.stop,
                h.partial_taken,
            )


def _flat_bars(n=320, price=100.0) -> Bars:
    frame = random_frame(1, n=n)
    frame["close"] = price
    frame["open"] = price
    frame["high"] = price + 0.5
    frame["low"] = price - 0.5
    return bars_of(frame)


def _plan(bar, entry=100.0, stop=95.0, target=115.0, setup="breakout", max_entry=None) -> Plan:
    return Plan(
        setup, "breakout", "t", bar, bar, entry, max_entry or entry, stop, (target,), pivot=90.0
    )


def test_skip_does_not_occupy_but_a_block_does():
    bars = _flat_bars()
    plans: list[Plan | None] = [None] * len(bars)
    plans[300] = _plan(300)
    plans[301] = _plan(301)
    p = playbook_params()

    def skip_first(i, plan):
        return GateDecision(0.0, occupy=i != 300)

    out = _run(bars, plans, 302, skip_first, p)
    assert out.action == "enter" and out.held.bar == 301

    def block_first(i, plan):
        return GateDecision(0.0, occupy=True)

    out = _run(bars, plans, 302, block_first, p)
    assert out.action == "hold" and out.held.bar == 300


def test_alternate_takes_the_bar_when_the_first_is_blocked():
    bars = _flat_bars()
    plans: list[Plan | None] = [None] * len(bars)
    alt = _plan(305, setup="range_breakout")
    first = _plan(305)
    from dataclasses import replace

    plans[305] = replace(first, alternates=(alt,))

    def gate(i, plan):
        return GateDecision(1.0 if plan.setup == "range_breakout" else 0.0)

    out = _run(bars, plans, 306, gate, playbook_params())
    assert out.action == "enter" and out.held.plan.setup == "range_breakout"


def test_an_unfilled_limit_leaves_no_trade_and_the_exit_bar_opens_nothing():
    """A gap over the maximum entry whose low never comes back to the limit:
    the buy limit never fills, so no trade is recorded (no chase, C7)."""
    bars = _flat_bars()
    opens, lows = bars.open.copy(), bars.low.copy()
    opens[311], lows[311] = 103.0, 102.0
    bars = Bars(bars.stamps, opens, bars.high, lows, bars.close, bars.volume)
    plans: list[Plan | None] = [None] * len(bars)
    plans[310] = _plan(310, max_entry=101.0)
    plans[311] = _plan(311)
    out = _run(bars, plans, 312, allow_all, playbook_params())
    assert out.action == "exit" and out.reason == "limit_unfilled"
    assert not out.closed_this_month


def test_a_gap_over_the_maximum_entry_fills_at_the_limit_when_the_low_reaches_it():
    bars = _flat_bars()
    opens = bars.open.copy()
    opens[311] = 103.0
    bars = Bars(bars.stamps, opens, bars.high, bars.low, bars.close, bars.volume)
    plans: list[Plan | None] = [None] * len(bars)
    plans[310] = _plan(310, max_entry=101.0)
    out = _run(bars, plans, 312, allow_all, playbook_params())
    assert out.long and out.held is not None
    assert out.held.fill == 101.0


def test_adds_need_a_winning_position_and_a_fresh_retest():
    frame = random_frame(2, n=330)
    close = np.r_[np.full(310, 100.0), np.linspace(100, 112, 20)]
    frame["close"], frame["open"] = close, close
    frame["high"], frame["low"] = close + 0.5, close - 0.5
    bars = bars_of(frame)
    plans: list[Plan | None] = [None] * len(bars)
    plans[310] = _plan(310, stop=97.0, target=150.0, max_entry=101.0)
    plans[325] = _plan(325, entry=float(close[325]), stop=106.0, target=150.0, setup="pivot_retest")
    p = playbook_params(allow_adds=True)
    out = _run(bars, plans, 326, allow_all, p)
    assert out.action == "add" and out.held.tranches == 2 and out.held.stop >= 106.0
    out = _run(bars, plans, 326, allow_all, playbook_params())
    assert out.action == "hold" and out.held.tranches == 1


def test_answer_does_not_depend_on_the_read_length():
    frame = random_frame(3, n=700)
    params = playbook_params(**loose(index_ticker="", trend_gate_ema=0))
    bars = bars_of(frame)
    plans = scan(bars, params)
    settle = settle_point(plans, int(params["max_hold_bars"]), 252)
    assert settle is not None
    full = replay_plans(bars, Bank(bars), plans, allow_all, no_exits(len(bars)), settle + 1, params)
    # the same bars read from a later start (a shorter read) give the same answer
    lo = settle - 260
    short = Bars(
        *(getattr(bars, k)[lo:] for k in ("stamps", "open", "high", "low", "close", "volume"))
    )
    plans_s = scan(short, params)
    out = replay_plans(
        short, Bank(short), plans_s, allow_all, no_exits(len(short)), settle + 1 - lo, params
    )
    assert (full.action, full.bars_held, full.reason) == (out.action, out.bars_held, out.reason)


def test_watch_status():
    bars = _flat_bars()
    p = playbook_params()
    bank = Bank(bars)
    assert watch_status(bars, bank, p, [None, _plan(len(bars) - 1)], None) == "confirmed"
    assert watch_status(bars, bank, p, [_plan(300, stop=101.0), None], None) == "invalidated"
    assert watch_status(bars, bank, p, [None], None) in ("near_pivot", "watch")
    assert watch_status(bars, bank, p, [None], True) in ("near_pivot", "awaiting_confirmation")
    assert math.isfinite(float(bars.close[-1]))
