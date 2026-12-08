"""Ranking of the ``investments_swing`` playbook engine (design section
4.3; R-1651-1, R-41-1, R-7-2, R-2159-1, R-1330-1)."""

from __future__ import annotations

import pytest

from stonks.strategies.examples._swing_rank import CAPS, families, rank_classic_values, score
from stonks.strategies.examples._swing_types import Evidence, GateResult, Plan, SectorView

VIEW = SectorView(
    leaders=("XLK.US", "XLE.US", "XLV.US"),
    ticker_etf={"A.US": "XLK.US", "B.US": "XLU.US"},
    proxied=frozenset(),
    etf_returns={},
)


def _plan(target: float = 115.0) -> Plan:
    return Plan(
        setup="breakout",
        family="breakout",
        label="initial breakout",
        bar=0,
        signal_bar=0,
        entry=100.0,
        max_entry=100.0,
        stop=95.0,
        targets=(target,),
    )


def _ev(**kw) -> Evidence:
    base = {
        "rs_rank": 80.0,
        "strength": {},
        "sector": {},
        "flow": {},
        "ownership": {},
        "business": {},
        "catalyst": "unavailable",
        "minervini": {},
    }
    base.update(kw)
    return Evidence(**base)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("ticker", "buyers", "want"),
    [
        ("A.US", 0, 0.8 + 0.25),
        ("A.US", 2, 0.8 + 0.25 + 0.25),
        ("B.US", 1, 0.8 + 0.25),
        ("C.US", 0, 0.8),
    ],
)
def test_classic_mode_is_todays_formula(ticker, buyers, want):
    params = {**rank_classic_values(), "sector_priority": 0.25, "insider_priority": 0.25}
    ev = _ev(ownership={"declared_buyers": buyers} if buyers else {})
    assert score(_plan(), ev, VIEW, ticker, params) == pytest.approx(want)


def test_classic_mode_with_no_rank_scores_bonuses_only():
    params = rank_classic_values()
    assert score(_plan(), _ev(rs_rank=None), VIEW, "C.US", params) == 0.0


def test_unavailable_evidence_adds_nothing():
    got = families(_plan(target=106.0), _ev(), VIEW, "C.US", {})
    assert got["price_rs"] == pytest.approx(0.8)
    assert sum(v for k, v in got.items() if k != "price_rs") == 0.0


def test_families_are_capped_so_overlaps_do_not_double_count():
    ev = _ev(
        rs_rank=99.0,
        strength={"rs_high_market": True, "rs_high_both": True, "vf_tests": 3, "rs20_sector": 0.02},
        sector={"persistence": 4.0},
        flow={
            "repeated_demand": True,
            "obv_rising": True,
            "ud_constructive": True,
            "canslim_volume": True,
        },
        ownership={"declared_buyers": 4, "insider_cluster": 3, "inst_corroborated": True},
        business={
            "verdict": "stronger",
            "canslim_c": GateResult("pass"),
            "canslim_a": GateResult("pass"),
            "eps_accelerating": True,
        },
        catalyst="recently_triggered",
    )
    got = families(_plan(target=125.0), ev, VIEW, "A.US", {})
    for name, cap in CAPS.items():
        assert got[name] <= cap + 1e-12
    assert got["price_rs"] == 1.0  # 0.99 + 0.15 + 0.15 + 0.1 + 0.1, capped
    assert got["sector"] == pytest.approx(0.3)
    assert got["reward"] == pytest.approx(0.25)  # 5R: 3R and 4R bonuses
    assert got["flow"] == pytest.approx(0.2)
    assert got["ownership"] == pytest.approx(0.25)
    assert got["business"] == pytest.approx(0.25)
    assert got["catalyst"] == pytest.approx(0.15)
    assert got["minervini"] == 0.0  # combined mode: a gate, not a rank


def test_three_r_ranks_higher_than_two_r():
    """R-2159-1: under 2R fails elsewhere, 2R to 3R acceptable, 3R+ preferred."""
    two = score(_plan(target=110.0), _ev(), VIEW, "C.US", {})
    three = score(_plan(target=115.0), _ev(), VIEW, "C.US", {})
    assert three == pytest.approx(two + 0.15)


def test_costs_lower_the_reward_multiple():
    # exactly 3R before costs, under 3R after 10 bps a side
    clean = families(_plan(target=115.0), _ev(), VIEW, "C.US", {})
    costly = families(_plan(target=115.0), _ev(), VIEW, "C.US", {"rr_cost_bps": 10.0})
    assert clean["reward"] == 0.15 and costly["reward"] == 0.0


def test_rs_line_high_is_a_bonus_not_a_gate():
    """C1, R-41-1: a priority indication; both market and sector weigh more."""
    none = score(_plan(), _ev(), VIEW, "C.US", {})
    market = score(_plan(), _ev(strength={"rs_high_market": True}), VIEW, "C.US", {})
    both = score(
        _plan(), _ev(strength={"rs_high_market": True, "rs_high_both": True}), VIEW, "C.US", {}
    )
    assert none < market < both


def test_minervini_ranks_only_in_separate_mode():
    ev = _ev(
        minervini={
            "price_above_sma50": GateResult("pass"),
            "rs_rank": GateResult("fail"),
            "template": GateResult("fail"),
        }
    )
    sep = families(_plan(), ev, VIEW, "C.US", {"minervini_mode": "separate"})
    assert sep["minervini"] == pytest.approx(0.05)
    full = _ev(minervini={"template": GateResult("pass")})
    assert families(_plan(), full, VIEW, "C.US", {"minervini_mode": "separate"})["minervini"] == 0.2


def test_catalyst_off_adds_nothing():
    ev = _ev(catalyst="recently_triggered")
    assert families(_plan(), ev, VIEW, "C.US", {"catalyst_mode": "off"})["catalyst"] == 0.0
