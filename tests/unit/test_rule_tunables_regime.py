"""Studio rules: tunable values (REQ-STRAT-STUDIO-20) and the market regime
gate on new buys (REQ-STRAT-STUDIO-21)."""

from __future__ import annotations

import copy
from datetime import datetime

import pandas as pd
import pytest

from stonks.core.types import Portfolio
from stonks.strategies.rule_based import RuleStrategy
from stonks.strategies.rules import RuleSpecError, apply_tunables, validate_spec
from stonks.strategies.rules.sample import SampleLake, synthetic_bars


def _base() -> dict:
    return {
        "version": 1,
        "name": "test",
        "indicators": [
            {"id": "fast", "kind": "sma", "period": 5},
            {"id": "slow", "kind": "sma", "period": 20},
            {"id": "rsi", "kind": "rsi", "period": 14},
        ],
        "entry": {
            "type": "all",
            "conditions": [
                {
                    "type": "compare",
                    "left": {"type": "indicator", "id": "fast"},
                    "op": ">",
                    "right": {"type": "indicator", "id": "slow"},
                },
                {
                    "type": "compare",
                    "left": {"type": "indicator", "id": "rsi"},
                    "op": "<",
                    "right": {"type": "constant", "value": 70},
                },
            ],
        },
        "rank": {"by": "fast"},
    }


def _tuned(*tunables: dict) -> dict:
    return _base() | {"tunables": list(tunables)}


FAST = {"path": "indicators[0].period", "low": 3, "high": 10}
RSI_LEVEL = {"path": "entry.conditions[1].right.value", "low": 60, "high": 80}


def _paths(spec: dict) -> list[str]:
    with pytest.raises(RuleSpecError) as info:
        validate_spec(spec)
    return [i.path for i in info.value.issues]


# ---- tunables ---------------------------------------------------------------


def test_a_spec_without_tunables_or_gate_keeps_its_json_shape():
    dumped = validate_spec(_base()).model_dump(mode="json")
    assert "tunables" not in dumped and "regime" not in dumped


def test_tunables_name_a_period_or_a_number_in_a_rule():
    spec = validate_spec(_tuned(FAST, RSI_LEVEL))
    assert [t.param_name for t in spec.tunables] == [
        "tune_indicators_0_period",
        "tune_entry_conditions_1_right_value",
    ]


def test_at_most_three_values_are_tunable():
    """Owner decision STRAT6."""
    four = [
        FAST,
        RSI_LEVEL,
        {"path": "indicators[1].period", "low": 15, "high": 40},
        {"path": "indicators[2].period", "low": 7, "high": 21},
    ]
    assert _paths(_tuned(*four)) == ["tunables"]


@pytest.mark.parametrize(
    ("tunable", "path"),
    [
        ({"path": "rank.by", "low": 1, "high": 2}, "tunables[0].path"),
        ({"path": "indicators[9].period", "low": 1, "high": 2}, "tunables[0].path"),
        ({"path": "indicators[0].period", "low": 10, "high": 3}, "tunables[0]"),
        ({"path": "indicators[0].period", "low": 6, "high": 10}, "tunables[0]"),
        ({"path": "indicators[0].period", "low": 2.5, "high": 10}, "tunables[0]"),
    ],
)
def test_a_bad_tunable_is_pointed_at(tunable, path):
    assert _paths(_tuned(tunable)) == [path]


def test_the_same_value_cannot_be_marked_twice():
    assert _paths(_tuned(FAST, FAST)) == ["tunables[1].path"]


def test_apply_tunables_sets_each_value_and_keeps_the_type():
    spec = _tuned(FAST, RSI_LEVEL)
    out = apply_tunables(
        spec, {"tune_indicators_0_period": 8, "tune_entry_conditions_1_right_value": 65}
    )
    assert out["indicators"][0]["period"] == 8
    assert isinstance(out["indicators"][0]["period"], int)
    assert out["entry"]["conditions"][1]["right"]["value"] == 65.0
    assert spec["indicators"][0]["period"] == 5  # the input is not changed


@pytest.mark.parametrize("value", [2, 11, 4.5, True])
def test_apply_tunables_refuses_a_value_outside_its_range(value):
    with pytest.raises(ValueError):
        apply_tunables(_tuned(FAST), {"tune_indicators_0_period": value})


def test_the_strategy_lists_its_tunables_for_the_lab():
    bound = RuleStrategy.bind(_tuned(FAST, RSI_LEVEL))
    space = {p.name: p for p in bound.parameter_spec()}
    fast = space["tune_indicators_0_period"]
    assert (fast.kind, fast.bounds, fast.default, fast.tunable) == ("int", (3, 10), 5, True)
    level = space["tune_entry_conditions_1_right_value"]
    assert (level.kind, level.bounds, level.default) == ("float", (60.0, 80.0), 70.0)
    assert space["spec"].tunable is False


def test_a_tuned_instance_bakes_its_values_into_the_spec():
    """The registry saves ``spec`` only, so a reload trades the tuned rules."""
    bound = RuleStrategy.bind(_tuned(FAST))
    strategy = bound({"tune_indicators_0_period": 7})
    assert strategy.spec.indicators[0].period == 7
    assert set(strategy.params) == {"spec"}
    again = RuleStrategy(copy.deepcopy(strategy.params))
    assert again.spec.indicators[0].period == 7


# ---- regime gate ------------------------------------------------------------

TREND_GATE = {"conditions": [{"kind": "price_trend", "ticker": "MKT.US", "sma": 50}]}
VIX_GATE = {
    "conditions": [
        {
            "kind": "macro",
            "indicator": "vix_spot",
            "transform": "level",
            "threshold": 30,
            "risk_off_when": "above",
            "publication_lag_days": 0,
            "max_staleness_days": 5,
        }
    ]
}


def test_the_gate_takes_conditions_from_the_regime_registry():
    for gate in (TREND_GATE, VIX_GATE):
        assert validate_spec(_base() | {"regime": gate}).regime is not None


@pytest.mark.parametrize(
    ("gate", "path"),
    [
        ({"conditions": [{"kind": "nope"}]}, "regime.conditions[0]"),
        ({"conditions": [{"kind": "price_trend", "sma": 1}]}, "regime.conditions[0]"),
        (TREND_GATE | {"k": 2}, "regime.k"),
    ],
)
def test_a_bad_gate_is_pointed_at(gate, path):
    assert _paths(_base() | {"regime": gate}) == [path]


def test_the_strategy_reads_the_gates_ticker():
    strategy = RuleStrategy({"spec": _base() | {"regime": TREND_GATE}})
    assert "MKT.US" in strategy.data_tickers()


def test_a_macro_gate_reads_the_macro_table():
    assert "macro_indicators" in RuleStrategy.data_tables_for(
        {"spec": _base() | {"regime": VIX_GATE}}
    )


def _falling_market(n: int) -> pd.DataFrame:
    frame = synthetic_bars(n, seed=3)
    closes = [200.0 - i * 0.5 for i in range(n)]
    return frame.assign(open=closes, high=closes, low=closes, close=closes, adj_close=closes)


def _run(spec: dict) -> tuple[list[str], list[str]]:
    """(buys on a flat book, sells of a held name) on the last sample bar."""
    frames = {
        "A.US": synthetic_bars(300, seed=1),
        "MKT.US": _falling_market(300),
    }
    lake = SampleLake(frames)
    strategy = RuleStrategy({"spec": spec | {"exit_when_entry_false": True}})
    as_of = frames["A.US"]["timestamp"].iloc[-1]
    as_of = as_of.to_pydatetime() if hasattr(as_of, "to_pydatetime") else as_of
    score = strategy.estimate_return("A.US", as_of, lake)
    picks = [(score, "A.US")] if score is not None else [(1.0, "A.US")]
    price = float(frames["A.US"]["close"].iloc[-1])
    buys = strategy.decide(picks, Portfolio(cash=10_000.0), {"A.US": price}, as_of)
    held = Portfolio(cash=0.0, positions={"B.US": 10.0})
    sells = strategy.decide([], held, {"B.US": 50.0}, as_of)
    return [o.side for o in buys], [o.side for o in sells]


def _always() -> dict:
    spec = _base()
    spec["entry"] = {
        "type": "compare",
        "left": {"type": "indicator", "id": "fast"},
        "op": ">",
        "right": {"type": "constant", "value": 0},
    }
    return spec


def test_a_shut_gate_holds_back_buys_and_lets_sells_through():
    open_buys, _ = _run(_always())
    assert open_buys == ["buy"]
    shut_buys, shut_sells = _run(_always() | {"regime": TREND_GATE})
    assert shut_buys == []
    assert shut_sells == ["sell"]


def test_an_unjudged_gate_stays_open():
    gate = {"conditions": [{"kind": "price_trend", "ticker": "NONE.US", "sma": 50}]}
    buys, _ = _run(_always() | {"regime": gate})
    assert buys == ["buy"]


def test_gate_reads_nothing_after_the_decision():
    """P12: the gate sees only bars on or before ``as_of``."""
    frames = {"A.US": synthetic_bars(300, seed=1), "MKT.US": _falling_market(300)}
    lake = SampleLake(frames)
    strategy = RuleStrategy({"spec": _always() | {"regime": TREND_GATE}})
    early = frames["MKT.US"]["timestamp"].iloc[10]
    early = early.to_pydatetime() if hasattr(early, "to_pydatetime") else early
    assert isinstance(early, datetime)
    strategy.estimate_return("A.US", early, lake)
    # 11 bars are too few for a 50-bar average: the gate cannot judge, stays open
    assert strategy.regime_shut(early) is False
