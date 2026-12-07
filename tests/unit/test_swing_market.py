"""Market state of the ``investments_swing`` playbook engine: the classic
regime, the exposure layer and VIX stress (design section 4.3; R-8-1,
R-16-1, R-108-1, R-2995-1, R-3033-1, R-1022-1, R-1023-1, R-3232-1,
R-2777-1, R-319-1)."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from stonks.strategies._common import LakeBarCaches
from stonks.strategies.examples._swing_context import (
    context_classic_values,
    context_params,
    market_regime,
    playbook_context_tickers,
)
from stonks.strategies.examples._swing_market import (
    FAMILIES,
    exposure_ramp,
    market_classic_values,
    market_state,
)
from tests.unit._swing_lake import AS_OF, DATES, N, frame, lake_factory, trend

UNIVERSE = [f"U{i}.US" for i in range(12)]
CLASSIC = {**market_classic_values(), "vix_ticker": "VIX.INDX"}
PLAYBOOK: dict = {"vix_ticker": "VIX.INDX"}


@pytest.fixture
def make_lake(tmp_path):
    yield from lake_factory(tmp_path)


def _walks(seed: int = 1) -> dict[str, np.ndarray]:
    rng = np.random.default_rng(seed)
    out = {}
    for t in UNIVERSE:
        out[t] = 100 * np.exp(np.cumsum(rng.normal(0.0003, 0.015, N)))
    return out


def _vix(level: np.ndarray) -> dict[str, np.ndarray]:
    return {"VIX.INDX": np.asarray(level, dtype=float)}


def test_classic_values_equal_market_regime_on_every_day(make_lake):
    """With the layer off and ``vix_mode=level`` the state is today's
    regime, day by day."""
    rng = np.random.default_rng(7)
    spy = 100 * np.exp(np.cumsum(rng.normal(0.0002, 0.012, N)))
    vix = 20 + 12 * np.sin(np.arange(N) / 9.0)
    lake = make_lake({"SPY.US": spy, **_vix(vix), **_walks()})
    caches = LakeBarCaches()
    for day in DATES[-40:]:
        d = day.date()
        state = market_state(lake, UNIVERSE, d, CLASSIC, caches)
        regime = market_regime(lake, d, UNIVERSE, bar_caches=caches)
        assert state.regime == regime.name
        assert state.exposure == 1.0
        for family in FAMILIES:
            want = (
                regime.rebound_mult if family in ("rebound", "reversal") else regime.breakout_mult
            )
            assert state.family_mult[family] == want


def test_exposure_ramp_falls_at_once_and_rises_one_step_per_ramp():
    """R-16-1: defence at once, gradual restore after confirmed improvement."""
    score = np.array([1.0, 1.0, 0.3, 0.3, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0])
    out = exposure_ramp(score, 0.25, 5)
    assert out[:2].tolist() == [1.0, 1.0]
    assert out[2] == 0.25  # falls straight to the score's level
    assert out[3] == 0.25
    # five sessions at or above the next level before each step up
    assert out[4:8].tolist() == [0.25] * 4
    assert out[8] == 0.5
    assert out[9:13].tolist() == [0.5] * 4
    assert out[13] == 0.75


def test_exposure_ramp_resets_when_the_improvement_reverses():
    score = np.array([0.0, 0.6, 0.6, 0.6, 0.6, 0.1, 0.6, 0.6, 0.6, 0.6, 0.6])
    out = exposure_ramp(score, 0.25, 5)
    assert out[5] == 0.0  # the run broke before five sessions
    assert out[10] == 0.25  # a fresh run of five


def test_exposure_ramp_without_evidence_is_neutral():
    assert exposure_ramp(np.array([np.nan, np.nan]), 0.25, 5).tolist() == [1.0, 1.0]


def test_empty_lake_never_raises_and_is_mixed(make_lake):
    lake = make_lake({})
    state = market_state(lake, UNIVERSE, AS_OF, PLAYBOOK)
    assert state.regime == "mixed"
    assert state.exposure == 1.0  # no evidence never cuts risk by itself
    assert state.family_mult["breakout"] == 0.5
    assert state.family_mult["rebound"] == 1.0
    assert state.evidence["items"]["breadth"] == "unavailable"


def test_market_state_fails_soft_on_a_broken_lake():
    state = market_state(object(), UNIVERSE, AS_OF, PLAYBOOK)
    assert state.regime == "mixed"


def _up_lake(make_lake, vix):
    up = {t: trend(0.002) for t in UNIVERSE}
    return make_lake(
        {
            "SPY.US": trend(0.001),
            "RSP.US": trend(0.0012),
            "QQQ.US": trend(0.0012),
            "TLT.US": trend(0.0005),
            "HYG.US": trend(0.0005),
            "UUP.US": trend(-0.0005),
            "GLD.US": trend(0.0),
            **_vix(vix),
            **up,
        }
    )


def test_constructive_evidence_keeps_full_exposure(make_lake):
    lake = _up_lake(make_lake, np.full(N, 14.0))
    state = market_state(lake, UNIVERSE, AS_OF, PLAYBOOK)
    assert state.regime == "uptrend"
    items = state.evidence["items"]
    assert items["index_sma200"] == "constructive"
    assert items["index_ema"] == "constructive"
    assert items["breadth"] == "constructive"
    assert items["width"] == "constructive"
    assert items["nasdaq"] == "constructive"
    assert items["cross_market"] == "constructive"
    assert state.evidence["cross_market"] == "supportive"
    assert state.exposure == 1.0
    assert state.family_mult["breakout"] == 1.0


def test_adverse_evidence_cuts_exposure_at_once(make_lake):
    down = {t: trend(-0.002) for t in UNIVERSE}
    lake = make_lake(
        {
            "SPY.US": trend(-0.001),
            "RSP.US": trend(-0.0015),
            "QQQ.US": trend(-0.0012),
            "TLT.US": trend(-0.0005),
            "HYG.US": trend(-0.0005),
            "UUP.US": trend(0.0005),
            **_vix(np.linspace(15, 35, N)),
            **down,
        }
    )
    state = market_state(lake, UNIVERSE, AS_OF, PLAYBOOK)
    assert state.regime == "correction"
    assert state.exposure == 0.0
    assert state.evidence["cross_market"] == "adverse"
    assert all(v == 0.0 for v in state.family_mult.values())


def test_rising_vix_stress_scales_risk_but_30_is_only_reported(make_lake):
    """R-1022-1, R-1023-1: level and trend; 30 is a checkpoint, not a trigger."""
    rising = np.concatenate([np.full(N - 10, 15.0), np.linspace(18.0, 25.0, 10)])
    lake = _up_lake(make_lake, rising)
    state = market_state(lake, UNIVERSE, AS_OF, PLAYBOOK)
    assert state.evidence["vix_stress"] is True
    # no invented fixed cut by default (R-1023-1); the VIX item lowers exposure
    assert state.family_mult["breakout"] == pytest.approx(state.exposure)
    cut = market_state(lake, UNIVERSE, AS_OF, {**PLAYBOOK, "stress_mult": 0.5})
    assert cut.family_mult["breakout"] == pytest.approx(cut.exposure * 0.5)


def test_high_but_falling_vix_has_no_stress_in_trend_mode(make_lake):
    falling = np.concatenate([np.full(N - 10, 40.0), np.linspace(38.0, 33.0, 10)])
    lake = _up_lake(make_lake, falling)
    state = market_state(lake, UNIVERSE, AS_OF, PLAYBOOK)
    assert state.evidence["vix_stress"] is False
    assert state.evidence["vix_over_30"] is True
    # the classic level rule halves on the same lake
    classic = market_state(lake, UNIVERSE, AS_OF, CLASSIC)
    assert classic.family_mult["breakout"] == 0.5


def test_no_bar_after_the_decision_is_used(make_lake, tmp_path):
    """P12: the state of a day is the same whether or not later bars exist."""
    walks = _walks(3)
    full = make_lake({"SPY.US": trend(0.0008), **_vix(np.full(N, 18.0)), **walks})
    cut = N - 30
    short_series = {"SPY.US": trend(0.0008)[:cut], "VIX.INDX": np.full(cut, 18.0)}
    short_series.update({t: c[:cut] for t, c in walks.items()})
    short = make_lake({})
    short.upsert_prices(
        pd.concat([frame(t, c, DATES[:cut]) for t, c in short_series.items()], ignore_index=True)
    )
    day = DATES[cut - 1].date()
    a = market_state(full, UNIVERSE, day, PLAYBOOK)
    b = market_state(short, UNIVERSE, day, PLAYBOOK)
    assert a.exposure == b.exposure
    assert a.evidence["items"] == b.evidence["items"]
    assert a.family_mult == b.family_mult


def test_failed_breakout_rate_reads_only_completed_checks(make_lake):
    lake = _up_lake(make_lake, np.full(N, 14.0))
    state = market_state(lake, UNIVERSE, AS_OF, PLAYBOOK)
    # steady uptrends break out every day and never fail
    assert state.evidence["failed_breakouts_value"] == 0.0
    assert state.evidence["items"]["failed_breakouts"] == "constructive"


def test_context_params_have_classic_values_and_no_tunables():
    names = [p.name for p in context_params()]
    assert len(names) == len(set(names))
    assert set(names) == set(context_classic_values())
    assert not any(p.tunable for p in context_params())


def test_playbook_context_tickers():
    assert playbook_context_tickers({}) == (
        "RSP.US",
        "QQQ.US",
        "TLT.US",
        "UUP.US",
        "HYG.US",
        "GLD.US",
    )
    assert playbook_context_tickers({"cross_market": False}) == ("RSP.US", "QQQ.US")
    assert playbook_context_tickers({"regime_layer": False}) == ()
