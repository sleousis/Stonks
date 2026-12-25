"""The market filter as blocks (REQ-STRAT-STUDIO-21).

The Hold block carries the regime gate of version 1 rules: buy only while a
market ticker is above its average, or while the VIX is calm. It opens from
rules and compiles back to the same rules. A gate or tunables the blocks
cannot hold are named in ``left_out``, never dropped without a word.
"""

from __future__ import annotations

import copy
from typing import Any

from stonks.strategies.flow.checking import check
from stonks.strategies.flow.rules_v1 import open_rules
from stonks.strategies.rules.meaning import meaning_hash
from stonks.strategies.rules.spec import validate_spec
from tests.unit.flow.kit import DIP, DIP_RULES

TREND = {"kind": "price_trend", "ticker": "QQQ.US", "sma": 100}
VIX = {
    "kind": "macro",
    "indicator": "vix_spot",
    "transform": "level",
    "threshold": 25.0,
    "risk_off_when": "above",
    "publication_lag_days": 0,
    "max_staleness_days": 5,
}


def _with_hold(**settings: Any) -> dict[str, Any]:
    doc = copy.deepcopy(DIP)
    hold = next(b for b in doc["blocks"] if b["kind"] == "decide.hold")
    hold["set"] |= settings
    return doc


def _rules(doc: dict[str, Any]) -> dict[str, Any]:
    result = check(doc)
    assert result.rules is not None, result.problems
    return result.rules.model_dump(mode="json")


def test_no_filter_compiles_to_rules_without_a_gate():
    assert "regime" not in _rules(copy.deepcopy(DIP))


def test_the_market_above_its_average_becomes_a_trend_sign():
    rules = _rules(
        _with_hold(market_above_average=True, market_ticker="QQQ.US", market_average=100)
    )
    assert rules["regime"] == {"conditions": [TREND], "k": 1}


def test_a_calm_vix_becomes_a_vix_level_sign():
    rules = _rules(_with_hold(calm_vix_at_most=25.0))
    assert rules["regime"] == {"conditions": [VIX], "k": 1}


def test_both_signs_each_hold_back_buys():
    rules = _rules(
        _with_hold(
            market_above_average=True,
            market_ticker="QQQ.US",
            market_average=100,
            calm_vix_at_most=25.0,
        )
    )
    assert rules["regime"] == {"conditions": [TREND, VIX], "k": 1}


def test_a_gate_opens_as_blocks_and_compiles_to_the_same_rules():
    spec = validate_spec(DIP_RULES | {"regime": {"conditions": [TREND, VIX]}}).model_dump(
        mode="json"
    )
    opened = open_rules(spec)
    assert opened.left_out == ()
    hold = next(b for b in opened.document.blocks if b.kind == "decide.hold")
    assert hold.set["market_above_average"] is True
    assert hold.set["market_ticker"] == "QQQ.US"
    assert hold.set["calm_vix_at_most"] == 25.0
    again = _rules(opened.document.as_json())
    assert meaning_hash(again) == meaning_hash(spec)
    assert again["regime"] == spec["regime"]


def test_a_gate_the_blocks_cannot_hold_is_named():
    vol = {"kind": "realized_vol", "ticker": "SPY.US", "window": 20, "pct": 0.8}
    spec = DIP_RULES | {"regime": {"conditions": [vol]}}
    opened = open_rules(spec)
    assert "regime" in opened.left_out


def test_tunables_are_named_when_opened_as_blocks():
    spec = DIP_RULES | {
        "tunables": [{"path": "indicators[0].period", "low": 10, "high": 20}],
    }
    assert "tunables" in open_rules(spec).left_out


def test_the_gate_changes_what_the_rules_mean():
    plain = validate_spec(DIP_RULES).model_dump(mode="json")
    gated = plain | {"regime": {"conditions": [TREND], "k": 1}}
    tuned = plain | {"tunables": [{"path": "indicators[0].period", "low": 10, "high": 20}]}
    assert meaning_hash(gated) != meaning_hash(plain)
    assert meaning_hash(tuned) != meaning_hash(plain)
