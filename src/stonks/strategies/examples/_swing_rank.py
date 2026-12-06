"""Ranking of today's candidates in the ``investments_swing`` playbook
engine (docs/strategies/investments-swing.md, design section 4.3).

:func:`score` orders candidates, best first. It never passes or fails a
gate: supplementary evidence ranks, it does not veto (design section 1).

- ``rank_mode=classic``: today's formula, the RS rank over 100 plus
  ``sector_priority`` in a top three sector plus ``insider_priority``
  after declared insider buying.
- ``rank_mode=playbook``: evidence in families, each with a cap, so
  overlapping evidence is not counted twice (R-1651-1). Every weight is an
  assumption; an ``unavailable`` item adds 0 (R-1330-1).

  ============  ====  =====================================================
  family        cap   items
  ============  ====  =====================================================
  price/RS      1.0   RS rank / 100; +0.15 RS line 52 week high against the
                      market (R-41-1, a priority indication); +0.15 more
                      against both market and sector (R-41-3, R-43-1);
                      +0.1 for two or more VF leadership tests (R-2255-1);
                      +0.1 for a sector positive on all four windows
                      (R-2254-1)
  sector        0.3   +0.25 in a top three sector (R-7-2, R-110-2); +0.05
                      positive RS20 against the sector (R-4125-1)
  reward        0.25  +0.15 at 3R or more, +0.1 more at 4R (R-578-1,
                      R-2159-1, R-3947-1), on the maximum entry and costs
  flow          0.2   +0.05 each: repeated demand days (R-1423-1), rising
                      OBV (R-1420-1), up/down volume at least 1.1
                      (R-2779-2), CAN SLIM volume 1.4x (R-1086-1)
  ownership     0.25  +0.1 declared insider buying, up to +0.05 more for a
                      purchase large against the owner's holding
                      (R-1050-1), +0.05 a cluster of three, +0.1
                      corroborated 13F adding (R-1938-1, R-2083-1)
  business      0.25  +0.15 stronger (+0.05 mixed), +0.05 CAN SLIM C,
                      +0.05 CAN SLIM A, +0.05 accelerating EPS (R-1619-1,
                      R-1623-1)
  catalyst      0.15  +0.15 recently triggered, +0.1 upcoming (R-2045-1)
  Minervini     0.2   ``minervini_mode=separate`` only: +0.2 for the full
                      template, else 0.1 times the share of conditions
                      passed (R-2117-1)
  ============  ====  =====================================================

``report_evidence`` (on in the playbook preset) asks the strategy to put
the families and their items in ``decision_context`` (R-1641-1).
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

from stonks.strategies.examples._swing_data import Spec
from stonks.strategies.examples._swing_types import Evidence, Plan, SectorView

__all__ = ["CAPS", "families", "rank_classic_values", "rank_params", "score"]

CAPS: Mapping[str, float] = {
    "price_rs": 1.0,
    "sector": 0.3,
    "reward": 0.25,
    "flow": 0.2,
    "ownership": 0.25,
    "business": 0.25,
    "catalyst": 0.15,
    "minervini": 0.2,
}

SPEC = Spec(
    (
        "rank_mode",
        "categorical",
        "playbook",
        "classic",
        ["playbook", "classic"],
        "playbook: capped evidence families; classic: RS rank plus two bonuses.",
    ),
    (
        "report_evidence",
        "bool",
        True,
        False,
        None,
        "Put verdicts, statuses and evidence in each order's decision context.",
    ),
)


def rank_params() -> list[Any]:
    return SPEC.list()


def rank_classic_values() -> dict[str, Any]:
    return SPEC.classic_values()


def _true(m: Mapping[str, Any], key: str) -> bool:
    return m.get(key) is True


def families(
    plan: Plan, ev: Evidence, view: SectorView, ticker: str, params: Mapping[str, Any]
) -> dict[str, float]:
    """The capped score of each family (module doc)."""
    s, sec, flow, own, biz = ev.strength, ev.sector, ev.flow, ev.ownership, ev.business
    raw: dict[str, float] = dict.fromkeys(CAPS, 0.0)
    raw["price_rs"] = (ev.rs_rank or 0.0) / 100.0
    if _true(s, "rs_high_market"):
        raw["price_rs"] += 0.15
        if _true(s, "rs_high_both"):
            raw["price_rs"] += 0.15
    if int(s.get("vf_tests", 0) or 0) >= 2:
        raw["price_rs"] += 0.1
    if (sec.get("persistence") or 0) >= 4:
        raw["price_rs"] += 0.1
    etf = view.ticker_etf.get(ticker)
    if etf is not None and etf in view.leaders:
        raw["sector"] += 0.25
    rs20 = s.get("rs20_sector")
    if isinstance(rs20, int | float) and rs20 > 0:
        raw["sector"] += 0.05
    if plan.targets:
        bps = float(params.get("rr_cost_bps", 0.0))
        cost = (plan.max_entry + plan.targets[0]) * bps / 1e4
        rr = plan.reward_risk(at=plan.max_entry, cost=cost)
        if math.isfinite(rr) and rr >= 3.0:
            raw["reward"] += 0.15
            if rr >= 4.0:
                raw["reward"] += 0.1
    for key in ("repeated_demand", "obv_rising", "ud_constructive", "canslim_volume"):
        if _true(flow, key):
            raw["flow"] += 0.05
    if (own.get("declared_buyers") or 0) > 0:
        raw["ownership"] += 0.1
        # R-1050-1: a purchase large for its owner weighs more, no threshold
        share = own.get("purchase_holding_share")
        if isinstance(share, float) and math.isfinite(share):
            raw["ownership"] += 0.05 * min(max(share, 0.0), 1.0)
    if (own.get("insider_cluster") or 0) >= 3:
        raw["ownership"] += 0.05
    if _true(own, "inst_corroborated"):
        raw["ownership"] += 0.1
    verdict = biz.get("verdict")
    raw["business"] += 0.15 if verdict == "stronger" else (0.05 if verdict == "mixed" else 0.0)
    for key in ("canslim_c", "canslim_a"):
        item = biz.get(key)
        if getattr(item, "state", None) == "pass":
            raw["business"] += 0.05
    if _true(biz, "eps_accelerating"):
        raw["business"] += 0.05
    if str(params.get("catalyst_mode", "rank")) != "off":
        raw["catalyst"] += {"recently_triggered": 0.15, "upcoming": 0.1}.get(ev.catalyst, 0.0)
    if str(params.get("minervini_mode", "combined")) == "separate" and ev.minervini:
        template = ev.minervini.get("template")
        if template is not None and template.state == "pass":
            raw["minervini"] = 0.2
        else:
            conds = [v for k, v in ev.minervini.items() if k not in ("template", "composite")]
            if conds:
                raw["minervini"] = 0.1 * sum(c.state == "pass" for c in conds) / len(conds)
    return {k: min(v, CAPS[k]) for k, v in raw.items()}


def score(
    plan: Plan, ev: Evidence, view: SectorView, ticker: str, params: Mapping[str, Any]
) -> float:
    """The ranking score of one candidate (module doc)."""
    if str(SPEC.get(params, "rank_mode")) == "classic":
        value = (ev.rs_rank or 0.0) / 100.0
        bonus = 0.0
        etf = view.ticker_etf.get(ticker)
        sector_bonus = float(params.get("sector_priority", 0.25))
        insider_bonus = float(params.get("insider_priority", 0.25))
        if sector_bonus > 0 and view.leaders and etf is not None and etf in view.leaders:
            bonus += sector_bonus
        if insider_bonus > 0 and (ev.ownership.get("declared_buyers") or 0) > 0:
            bonus += insider_bonus
        return value + bonus
    return float(sum(families(plan, ev, view, ticker, params).values()))
