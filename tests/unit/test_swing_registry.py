"""The setup registry, the indicator bank and the classic equivalence of
the playbook engine's scan (design sections 3.2, 4.2, 7)."""

from __future__ import annotations

import math

import numpy as np
import pytest

from stonks.strategies.examples import _swing_setups as reg
from stonks.strategies.examples import investments_swing as legacy
from stonks.strategies.examples._swing_setups._indicators import Bank, build_banks
from stonks.strategies.examples._swing_types import Bars
from stonks.strategies.examples.investments_swing import InvestmentsSwing

from ._swing_setup_kit import (
    bars_of,
    classic_params,
    loose,
    random_frame,
    scan,
)

DEFAULT_ON = ("breakout", "range_breakout", "oversold_rebound", "pivot_retest", "daily_flag")


def test_registry_discovers_every_setup_in_priority_order():
    ids = [c.id for c in reg.setup_classes()]
    assert ids[:5] == list(DEFAULT_ON)
    assert len(ids) == 25 and len(set(ids)) == 25
    assert reg.default_setups() == ",".join(DEFAULT_ON)
    priorities = [c.priority for c in reg.setup_classes()]
    assert priorities == sorted(priorities)
    assert all(c.priority >= 100 for c in reg.setup_classes()[5:])


def test_parse_setups_orders_and_rejects_unknown_ids():
    assert reg.parse_setups("daily_flag, breakout") == ("breakout", "daily_flag")
    with pytest.raises(ValueError, match="unknown"):
        reg.parse_setups("breakout,nope")


def test_parameters_are_unique_prefixed_and_have_classic_values():
    names = [s.name for s in reg.setup_params()]
    assert len(names) == len(set(names))
    classic = reg.setups_classic_values()
    assert set(classic) == set(names)
    legacy = {s.name for s in InvestmentsSwing.parameter_spec()} - set(names)
    for cls in reg.setup_classes():
        for spec in cls.params():
            assert spec.name.startswith(cls.param_prefixes()), spec.name
            assert spec.name not in legacy
    # only the two named knobs are tunable (design 3.5)
    assert {s.name for s in reg.setup_params() if s.tunable} == {
        "max_entry_pct",
        "min_close_location",
    }


def test_supplementary_setups_are_never_initial_breakouts():
    assert all(not c.default_on for c in reg.setup_classes()[5:])
    assert all(c.default_on for c in reg.setup_classes()[:5])


def _window(bars: Bars, n: int) -> Bars:
    return Bars(
        *(getattr(bars, k)[-n:] for k in ("stamps", "open", "high", "low", "close", "volume"))
    )


NAMES = sorted(
    {
        "vmean:20",
        "hh:35",
        "ll:20",
        "hhi:60",
        "lli:252",
        "atr:14",
        "ema:21",
        "sma:50",
        "bb_mid:20",
        "bb_low:20",
        "kdj_k",
        "kdj_d",
        "kdj_j",
        "rsi:14",
        "macd_hist",
        "impulse",
        "weekly_impulse",
        "obv",
        "clv",
        "range",
        "nr:7",
        "swing_high:5",
        "swing_low:5",
        "stoch_k",
        "stoch_d",
        "fi:2",
        "er:10",
        "hci:20",
    }
)


def test_bank_columns_equal_the_one_window_values_bit_for_bit():
    windows = [_window(bars_of(random_frame(s)), 400) for s in range(3)]
    windows.append(_window(bars_of(random_frame(9)), 380))  # another length
    banks = build_banks(windows, frozenset(NAMES))
    for w, bank in zip(windows, banks, strict=True):
        alone = Bank(w)
        for name in NAMES:
            np.testing.assert_array_equal(bank.get(name), alone.get(name), err_msg=name)


def test_bank_matches_the_classic_indicators():
    frame = random_frame(4)
    strat = InvestmentsSwing({"index_ticker": ""})
    w = legacy._Window.of(frame[["close", "high", "low", "volume"]])
    classic = strat._indicators([w])[0]
    bank = Bank(bars_of(frame))
    np.testing.assert_array_equal(classic.vmean, bank.get("vmean:20"))
    np.testing.assert_array_equal(classic.pivot, bank.get("hh:35"))
    np.testing.assert_array_equal(classic.upper, bank.get("hh:20"))
    np.testing.assert_array_equal(classic.lower, bank.get("ll:20"))
    np.testing.assert_array_equal(classic.atr, bank.get("atr:14"))
    np.testing.assert_array_equal(classic.middle, bank.get("bb_mid:20"))
    np.testing.assert_array_equal(classic.high60, bank.get("hhi:60"))
    np.testing.assert_array_equal(classic.ema, bank.get("ema:21"))
    np.testing.assert_array_equal(classic.j, bank.get("kdj_j"))


def test_unknown_indicator_name_raises():
    with pytest.raises(KeyError):
        Bank(bars_of(random_frame(0))).get("nope:3")


def _same(a, b) -> bool:
    if (a is None) != (b is None):
        return False
    if a is None:
        return True
    pivot_same = a.pivot == b.pivot or (math.isnan(a.pivot) and math.isnan(b.pivot))
    return (
        a.branch == b.setup
        and a.entry == b.entry
        and a.stop == b.stop
        and a.target == b.targets[0]
        and len(b.targets) == 1
        and b.max_entry == b.entry
        and pivot_same
        and [x.branch for x in a.alternates] == [x.setup for x in b.alternates]
    )


@pytest.mark.parametrize("seed", range(6))
@pytest.mark.parametrize(
    "setups", ["breakout", "range_breakout", "oversold_rebound", ",".join(reg.CLASSIC_SETUPS)]
)
def test_scan_with_classic_values_equals_the_classic_scan(seed, setups):
    """Design 3.4: the playbook engine at classic values gives the classic
    engine's triggers, bar for bar."""
    frame = random_frame(seed)
    params = classic_params(**loose(setups=setups, index_ticker=""))
    legacy = {s.name for s in InvestmentsSwing.parameter_spec()}
    strat = InvestmentsSwing({k: v for k, v in params.items() if k in legacy})
    old = strat.scan_entries(frame[["close", "high", "low", "volume"]], None)
    new = scan(frame, params)
    assert sum(e is not None for e in old) > 0 or setups == "breakout"
    for i, (a, b) in enumerate(zip(old, new, strict=True)):
        assert _same(a, b), i


def test_scan_with_the_rs_gate_matches_the_classic_scan():
    from tests.unit.test_investments_swing import _breakout_bars, _index

    bars = _breakout_bars()
    path = np.full(len(bars), 100.0)
    path[-36:] = np.linspace(100.0, 135.0, 36)
    for index in (_index(bars), _index(bars, path)):
        params = classic_params(setups="breakout")
        legacy = {s.name for s in InvestmentsSwing.parameter_spec()}
        strat = InvestmentsSwing({k: v for k, v in params.items() if k in legacy})
        old = strat.scan_entries(bars, index)
        new = scan(bars, params, index=index.to_numpy())
        assert all(_same(a, b) for a, b in zip(old, new, strict=True))


def test_indicator_needs_cover_active_setups():
    params = classic_params()
    needs = reg.indicator_needs(["breakout", "oversold_rebound"], params)
    assert {"hh:35", "kdj_j", "bb_mid:20", "hhi:60", "vmean:20", "ema:21"} <= needs
    playbook = reg.indicator_needs(["daily_flag"], {**params, "trend_gate_ema": 200})
    assert {"ema:10", "ema:20", "ema:50", "ema:200"} <= playbook
