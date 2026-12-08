"""Exits of the swing playbook engine (_swing_setups/_exits.py): every
rule in its order, and the classic equivalence (design 4.4)."""

from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

from stonks.strategies.examples._swing_setups._exits import manage, review_flags
from stonks.strategies.examples._swing_setups._indicators import Bank
from stonks.strategies.examples._swing_types import Bars, ExitInputs, Held, Plan
from stonks.strategies.examples.investments_swing import InvestmentsSwing, Position

from ._swing_setup_kit import bars_of, classic_params, playbook_params, random_frame


def _bars(closes, opens=None, highs=None, lows=None, vols=None) -> Bars:
    c = np.asarray(closes, dtype=float)
    n = len(c)
    return Bars(
        stamps=pd.bdate_range("2025-01-02", periods=n).to_numpy(),
        open=np.asarray(opens if opens is not None else np.r_[c[:1], c[:-1]], dtype=float),
        high=np.asarray(highs if highs is not None else c + 0.5, dtype=float),
        low=np.asarray(lows if lows is not None else c - 0.5, dtype=float),
        close=c,
        volume=np.asarray(vols if vols is not None else np.full(n, 1e6), dtype=float),
    )


def _plan(entry=100.0, stop=95.0, target=110.0, *, family="breakout", pivot=99.0, **kw) -> Plan:
    return Plan(
        setup=kw.pop("setup", "breakout"),
        family=family,
        label="test",
        bar=0,
        signal_bar=0,
        entry=entry,
        max_entry=kw.pop("max_entry", entry),
        stop=stop,
        targets=(target,),
        pivot=pivot,
        **kw,
    )


def _held(plan: Plan, bar: int = 0) -> Held:
    return Held(plan, bar, fill=plan.entry, risk=plan.risk, stop=plan.stop)


def _xin(n, ahead=math.inf) -> ExitInputs:
    return ExitInputs(np.full(n, float(ahead)), None)


def _run(held, i, bars, params, xin=None):
    return manage(held, i, bars, Bank(bars), xin or _xin(len(bars)), params)


PB = playbook_params()
CL = classic_params()


def test_the_buy_limit_is_modelled_as_sent():
    """C7: over the maximum entry the limit fills at the limit when the low
    reaches it, else never; at or under it the fill is the open."""
    held = _held(_plan(max_entry=102.0))
    gap_and_hold = _bars([100, 104], opens=[100, 103], lows=[99.5, 102.5])
    _, out = _run(held, 1, gap_and_hold, PB)
    assert out.action == "exit" and out.reason == "limit_unfilled"
    gap_and_dip = _bars([100, 104], opens=[100, 103], lows=[99.5, 101.0])
    after, out = _run(held, 1, gap_and_dip, PB)
    assert out.action != "exit" and after.fill == 102.0
    _, out = _run(held, 1, gap_and_hold, {**PB, "max_fill_policy": "ignore"})
    assert out.action != "exit"


def test_r_from_the_fill():
    bars = _bars([100, 101], opens=[100, 101.5])
    held = _held(_plan(max_entry=102.0))
    after, _ = _run(held, 1, bars, PB)
    assert after.fill == 101.5 and after.risk == pytest.approx(6.5)
    after, _ = _run(held, 1, bars, {**PB, "r_from_fill": False})
    assert after.fill == 100.0


def test_intraday_stop_touch():
    bars = _bars([100, 97], lows=[99, 94.9])
    held = _held(_plan())
    assert _run(held, 1, bars, PB)[1].reason == "stop"
    assert _run(held, 1, bars, {**PB, "stop_trigger": "close"})[1].action == "hold"


def test_rebound_target_exits_all():
    bars = _bars([100, 111])
    held = _held(_plan(exit_plan="target_exits_all", family="rebound", pivot=math.nan))
    assert _run(held, 1, bars, PB)[1].reason == "target"


def test_max_hold_and_missing_close():
    bars = _bars([100] * 3 + [math.nan])
    p = {**PB, "max_hold_bars": 3}
    _, out = _run(_held(_plan()), 3, bars, p)
    assert out.reason == "max_hold"
    _, out = _run(_held(_plan()), 2, _bars([100, 100, math.nan]), PB)
    assert out.action == "hold"


@pytest.mark.parametrize(("ahead", "leaves"), [(0, False), (1, True), (2, True), (3, False)])
def test_earnings_exit_before_the_reaction(ahead, leaves):
    bars = _bars([100, 101])
    _, out = _run(_held(_plan()), 1, bars, PB, _xin(2, ahead))
    assert (out.reason == "earnings") is leaves
    _, out = _run(_held(_plan()), 1, bars, {**PB, "earnings_hold": "hold"}, _xin(2, ahead))
    assert out.reason != "earnings"


def test_impulse_red_exits_only_elder_plans():
    falling = list(130 - 30 * np.linspace(0, 1, 60) ** 2)  # an accelerating decline
    bars = _bars(falling)
    p = {**PB, "stop_trigger": "close"}
    elder = _held(_plan(130, 50, 200, exit_plan="impulse", elder=True, family="pullback"), 50)
    plain = _held(_plan(130, 50, 200, family="pullback"), 50)
    assert _run(elder, 59, bars, p)[1].reason == "impulse_red"
    assert _run(plain, 59, bars, p)[1].reason != "impulse_red"


def test_partial_at_target_or_r_multiple():
    bars = _bars([100, 108])
    p = {**PB, "partial_policy": "all"}
    _, out = _run(_held(_plan()), 1, bars, p)
    assert out.action == "hold"
    _, out = _run(_held(_plan()), 1, bars, {**p, "partial_at": "r_multiple", "partial_r": 1.5})
    assert out.action == "partial" and out.held.partial_taken


def test_playbook_sells_no_universal_share_and_trails_from_the_first_target():
    """R-1282-1: no invented sale share; the trail starts at the target."""
    bars = _bars([100, 111])
    after, out = _run(_held(_plan(family="trend", pivot=math.nan)), 1, bars, PB)
    assert out.action == "hold"
    assert after.trail_on and not after.partial_taken


def test_the_daily_flag_sells_a_third_at_3r():
    """R-163-1: the flag's own plan, 1/3 at 3R, the rest under EMA10."""
    flag = _plan(setup="daily_flag", family="trend", pivot=math.nan, target=200.0)
    _, out = _run(_held(flag), 1, _bars([100, 114]), PB)
    assert out.action == "hold"
    after, out = _run(_held(flag), 1, _bars([100, 116]), PB)
    assert out.action == "partial"
    assert after.partial_fraction == pytest.approx(1 / 3)


def test_a_rebound_under_the_prior_low_in_its_first_sessions_fails():
    """R-1179-1: a one-day rise then a break of the prior day's low."""
    rebound = _plan(100, 90, 120, family="rebound", pivot=math.nan, exit_plan="target_exits_all")
    bars = _bars([100, 98], lows=[99.0, 97.5])
    _, out = _run(_held(rebound), 1, bars, PB)
    assert out.reason == "rebound_failed"
    _, out = _run(_held(rebound), 1, bars, {**PB, "rebound_fail_exit": False})
    assert out.action == "hold"


def test_a_range_breakout_back_under_its_middle_is_flagged_never_exited():
    """R-1138-1: suspend and review, never infer an exit."""
    plan = _plan(100, 90, 130, setup="range_breakout", evidence={"range_mid": 97.0})
    bars = _bars([100] * 25 + [96.0])
    flags = review_flags(_held(plan), 25, bars, Bank(bars), PB)
    assert "range_reentry_mid" in flags
    _, out = _run(_held(plan), 25, bars, {**PB, "stop_trigger": "close"})
    assert out.reason != "range_reentry_mid"


def test_breakeven_after_1r():
    bars = _bars([100, 106])
    after, _ = _run(_held(_plan()), 1, bars, {**CL, "breakeven_at_1r": True})
    assert after.stop == 100.0 and after.up_1r


def test_trail_modes():
    bars = _bars([100, 106, 107], lows=[99, 104, 106])
    held = _held(_plan())
    after, _ = _run(held, 1, bars, {**PB, "trail_mode": "prior_day_low"})
    assert after.stop == 104  # up 1R on a breakout: trailing; never lowered
    after2, _ = _run(after, 2, bars, {**PB, "trail_mode": "prior_day_low"})
    assert after2.stop == 106
    velez = _held(_plan(family="pullback", exit_plan="velez", setup="velez_pullback"))
    moved, _ = _run(velez, 1, _bars([100, 101], lows=[99, 100.2]), PB)
    assert moved.stop == pytest.approx(100.2)


def test_ema_trail_exit():
    rising = list(np.linspace(80, 120, 40)) + [100.0]
    bars = _bars(rising)
    held = Held(_plan(90, 85, 200), 30, fill=90, risk=5, stop=85, up_1r=True)
    assert _run(held, 40, bars, {**PB, "stop_trigger": "close"})[1].reason == "trail"


def test_failed_breakout_on_volume():
    bars = _bars([100] * 25 + [98.5], vols=[1e6] * 25 + [3e6])
    held = _held(_plan(stop=90, target=150), 24)
    assert _run(held, 25, bars, PB)[1].reason == "failed_breakout"
    quiet = _bars([100] * 25 + [98.5], vols=[1e6] * 25 + [0.5e6])
    assert _run(held, 25, quiet, PB)[1].action == "hold"


def test_time_stop():
    bars = _bars([100] * 12)
    _, out = _run(_held(_plan(stop=90, target=150, pivot=95)), 10, bars, PB)
    assert out.reason == "time_stop"


def test_review_flags_never_exit():
    bars = _bars(list(np.linspace(80, 120, 40)) + [110.0])
    held = Held(_plan(100, 90, 200), 30, fill=100, risk=10, stop=90)
    flags = review_flags(held, 40, bars, Bank(bars), PB)
    assert "lost_ema8" in flags
    assert _run(held, 40, bars, {**PB, "trail_mode": "higher_low"})[1].action != "exit"


@pytest.mark.parametrize("seed", range(4))
def test_classic_values_equal_the_classic_manage(seed):
    """Property: with every exit switch at its classic value, ``manage``
    gives the classic ``_manage`` result on random bars and positions."""
    frame = random_frame(seed, n=400)
    bars = bars_of(frame)
    bank = Bank(bars)
    params = classic_params(index_ticker="")
    legacy = {s.name for s in InvestmentsSwing.parameter_spec()}
    strat = InvestmentsSwing({k: v for k, v in params.items() if k in legacy})
    vm, ema = bank.get("vmean:20"), bank.get("ema:21")
    rng = np.random.default_rng(seed)
    xin = _xin(len(bars))
    for _ in range(300):
        bar = int(rng.integers(30, 380))
        i = bar + int(rng.integers(1, 15))
        entry = float(bars.close[bar])
        stop = entry * (1 - rng.uniform(0.01, 0.1))
        target = entry * (1 + rng.uniform(0.01, 0.2))
        branch = rng.choice(["breakout", "range_breakout", "oversold_rebound"])
        family = "rebound" if branch == "oversold_rebound" else "breakout"
        pivot = math.nan if family == "rebound" else entry * 0.99
        partial, up = bool(rng.random() < 0.3), bool(rng.random() < 0.3)
        plan = Plan(
            str(branch),
            family,
            "x",
            bar,
            bar,
            entry,
            entry,
            stop,
            (target,),
            pivot,
            exit_plan="target_exits_all" if family == "rebound" else "standard",
        )
        held = Held(plan, bar, entry, entry - stop, stop, partial, up)
        pos = Position(str(branch), bar, entry, entry - stop, stop, target, pivot, partial, up)
        new_pos, new_out = manage(held, i, bars, bank, xin, params)
        old_pos, old_out = strat._manage(
            pos, i, float(bars.close[i]), float(bars.volume[i]), float(vm[i]), float(ema[i])
        )
        assert new_out.action == old_out.action and new_out.reason == old_out.reason
        assert new_out.bars_held == old_out.bars_held
        if old_pos is not None:
            assert new_pos is not None
            assert (new_pos.stop, new_pos.partial_taken, new_pos.up_1r) == (
                old_pos.stop,
                old_pos.partial_taken,
                old_pos.up_1r,
            )
