"""The report of an ``investments_swing`` entry: four separate verdicts
(R-1154-1), gate states where missing data is ``unavailable`` and never a
fail (R-1330-1, R-3005-1), and a JSON-safe ``decision_context`` that names
the setup, its plan and its evidence (R-1641-1, R-3201-1)."""

from __future__ import annotations

import json
import math

import numpy as np

from stonks.strategies.examples._swing_report import decision_context, json_safe, verdicts
from stonks.strategies.examples._swing_types import Evidence, GateResult, Plan


def _plan(family="breakout", setup="breakout", **kw) -> Plan:
    base = {
        "setup": setup,
        "family": family,
        "label": "initial breakout",
        "bar": 300,
        "signal_bar": 300,
        "entry": 50.0,
        "max_entry": 51.0,
        "stop": 47.0,
        "targets": (60.0, 65.0),
        "pivot": 50.0,
    }
    base.update(kw)
    return Plan(**base)


def _evidence(minervini=None, **kw) -> Evidence:
    base = {
        "rs_rank": 88.0,
        "strength": {"rs20_spy": np.float64(0.04), "vf_tests": 2},
        "sector": {"etf": "XLK.US", "leader": True},
        "flow": {"demand_days": np.int64(3)},
        "ownership": {"insiders": "unavailable"},
        "business": {"verdict": "unavailable"},
        "catalyst": "unavailable",
        "minervini": minervini or {"c1": GateResult("pass", True), "c2": GateResult("pass", True)},
    }
    base.update(kw)
    return Evidence(**base)


def test_four_separate_verdicts_for_a_breakout():
    v = verdicts(_plan(), _evidence(), {}, {"min_rr": 2.0})
    assert set(v) == {"swing_framework", "oversold_rebound", "breakout", "minervini"}
    assert v["breakout"]["state"] == "pass"
    assert v["oversold_rebound"]["state"] == "fail"
    assert v["minervini"]["state"] == "pass"
    assert v["swing_framework"]["state"] == "pass"


def test_a_rebound_passes_its_own_verdict_only():
    v = verdicts(_plan(family="rebound", setup="oversold_rebound"), _evidence(), {}, {})
    assert v["oversold_rebound"]["state"] == "pass"
    assert v["breakout"]["state"] == "fail"


def test_a_retest_counts_as_a_breakout_verdict():
    v = verdicts(_plan(family="retest", setup="pivot_retest"), _evidence(), {}, {})
    assert v["breakout"]["state"] == "pass"


def test_minervini_unavailable_is_not_a_fail():
    ev = _evidence(minervini={"c1": GateResult("pass"), "c8": GateResult("unavailable")})
    assert verdicts(_plan(), ev, {}, {})["minervini"]["state"] == "unavailable"
    ev = _evidence(minervini={"c1": GateResult("fail", note="below SMA200")})
    got = verdicts(_plan(), ev, {}, {})["minervini"]
    assert got["state"] == "fail"
    assert "c1" in " ".join(got["reasons"])


def test_unavailable_gates_never_fail_the_framework():
    gates = {"sector": GateResult("unavailable"), "catalyst": GateResult("unavailable")}
    assert verdicts(_plan(), _evidence(), gates, {})["swing_framework"]["state"] == "pass"
    gates = {"sector": GateResult("fail", "XLU.US")}
    got = verdicts(_plan(), _evidence(), gates, {})["swing_framework"]
    assert got["state"] == "fail"
    assert "sector" in got["reasons"][0]


def test_decision_context_is_json_safe_and_names_the_plan():
    plan = _plan(evidence={"rs_line_high": np.bool_(True), "nan": math.nan})
    ctx = decision_context(
        ticker="AAA.US",
        plan=plan,
        multiplier=0.5,
        score=1.2,
        evidence=_evidence(),
        verdicts=verdicts(plan, _evidence(), {}, {}),
        gates={"sector": GateResult("n/a", "XLK.US")},
        status="confirmed",
        params={"report_evidence": True, "min_rr": 2.0, "rr_cost_bps": 10},
    )
    text = json.dumps(ctx)  # raises on numpy or NaN-free violations of JSON types
    back = json.loads(text)
    assert back["setup"] == "breakout"
    assert back["family"] == "breakout"
    assert back["label"] == "initial breakout"
    assert back["max_entry"] == 51.0
    assert back["stop"] == 47.0
    assert back["targets"] == [60.0, 65.0]
    assert back["reward_risk"] == (60.0 - 51.0) / (51.0 - 47.0)
    assert back["status"] == "confirmed"
    assert back["gates"]["sector"]["state"] == "n/a"
    assert back["evidence"]["rs_rank"] == 88.0
    assert back["evidence"]["flow"]["demand_days"] == 3
    assert back["plan_evidence"]["rs_line_high"] is True
    assert back["plan_evidence"]["nan"] is None


def test_decision_context_without_report_evidence_keeps_the_plan_only():
    plan = _plan()
    ctx = decision_context(
        ticker="AAA.US",
        plan=plan,
        multiplier=1.0,
        score=0.9,
        evidence=_evidence(),
        verdicts={},
        gates={},
        status=None,
        params={"report_evidence": False},
    )
    assert "evidence" not in ctx
    assert ctx["setup"] == "breakout"


def test_json_safe_handles_nested_numpy_and_results():
    got = json_safe({"a": (np.float32(1.5), GateResult("pass", np.int64(2))), "b": math.inf})
    assert got == {"a": [1.5, {"state": "pass", "value": 2, "note": ""}], "b": None}
