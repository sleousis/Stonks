"""An exported script buys and sells on the same candles as the rules it came
from (REQ-FLOW-SHARE-5), for one name, with fills at the next open."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from stonks.strategies.rules import TEMPLATES
from tests.unit.pine.kit import cmp, export, num, of, our_trades, rules, script_of, walk
from tests.unit.pine.runner import Chart, PineError, PineRun
from tests.unit.pine.test_pine_formulas import NO_FORM

GOLDEN = Path(__file__).parents[1] / "flow" / "golden_specs.jsonl"


def _exportable() -> list[tuple[str, dict[str, Any]]]:
    """The Studio's golden rules a script can hold, without the parts it
    names as missing (the market filter, enough names say yes and the list)."""
    out = []
    for line in GOLDEN.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        spec = copy.deepcopy(row["spec"])
        spec.pop("regime", None)
        classes = spec.get("universe", {}).get("asset_classes", ["equity"])
        spec["universe"] = {"asset_classes": classes}
        figures = [i for i in spec["indicators"] if i["kind"] in _FIGURES]
        no_form = [i for i in spec["indicators"] if i["kind"] in NO_FORM or i.get("every")]
        refused = figures or no_form or spec.get("schedule", "day") != "day"
        refused = refused or spec.get("pair") or spec.get("sizing", {}).get("own")
        spec.pop("breadth", None)
        if spec.get("interval", "1d") == "1d" and not refused:
            out.append((row["id"], spec))
    return out


_FIGURES = {"earnings_yield", "fcf_yield", "roe", "gross_margin", "leverage"}
CASES = _exportable()


@pytest.mark.parametrize(("name", "spec"), CASES, ids=[c[0] for c in CASES])
def test_the_studios_golden_rules_trade_the_same_days(name: str, spec: dict[str, Any]) -> None:
    kind = spec["universe"]["asset_classes"][0]
    bars = walk(420, seed=11, still=True)
    chart = Chart(symbol_type="crypto" if kind == "crypto" else "stock")
    assert PineRun(script_of(spec), bars, chart).trades == our_trades(spec, bars, kind)


def test_the_golden_rules_do_trade() -> None:
    """The comparison above is worth nothing on rules that never buy."""
    assert len(CASES) >= 20
    bars = walk(420, seed=11, still=True)
    traded = [name for name, spec in CASES if PineRun(script_of(spec), bars).trades]
    assert len(traded) >= len(CASES) // 2


STOPS = [
    {"stop_loss_pct": 0.04},
    {"take_profit_pct": 0.05},
    {"trailing_stop_vol_multiple": 0.25, "trailing_stop_period": 10},
    {"trailing_stop_atr_multiple": 1.5, "trailing_stop_period": 14},
    {
        "stop_loss_pct": 0.06,
        "take_profit_pct": 0.09,
        "trailing_stop_vol_multiple": 0.5,
        "trailing_stop_atr_multiple": 2.0,
        "trailing_stop_period": 20,
    },
]


@pytest.mark.parametrize("seed", [1, 2, 3])
@pytest.mark.parametrize("risk", STOPS, ids=lambda r: "_".join(k[:14] for k in r))
@pytest.mark.parametrize("asset_class", ["equity", "crypto"])
def test_stops_sell_on_the_same_candle(risk: dict[str, Any], seed: int, asset_class: str) -> None:
    spec = rules(
        {"id": "fast", "kind": "ema", "period": 5},
        {"id": "slow", "kind": "sma", "period": 15},
        entry=cmp(of("fast"), ">", of("slow")),
        risk=risk,
        universe={"asset_classes": ["equity", "crypto"]},
    )
    bars = walk(320, seed=seed)
    ours = our_trades(spec, bars, asset_class)
    chart = Chart(symbol_type="crypto" if asset_class == "crypto" else "stock")
    assert PineRun(script_of(spec), bars, chart).trades == ours
    assert ours


@pytest.mark.parametrize("seed", [4, 5])
def test_nested_rules_and_an_ending_buy_rule_agree(seed: int) -> None:
    spec = rules(
        {"id": "rsi", "kind": "rsi", "period": 3},
        {"id": "k", "kind": "kama", "period": 5, "fast": 2, "slow": 10},
        {"id": "close", "kind": "close"},
        entry={
            "type": "any",
            "conditions": [
                {
                    "type": "all",
                    "conditions": [
                        cmp(of("rsi"), "crosses_above", num(30)),
                        {"type": "not", "condition": cmp(of("close"), "<=", of("k"))},
                    ],
                },
                {
                    "type": "not",
                    "condition": {
                        "type": "any",
                        "conditions": [
                            cmp(of("rsi"), ">=", num(45)),
                            cmp(of("close"), "crosses_below", of("k")),
                        ],
                    },
                },
            ],
        },
        exit_when_entry_false=True,
    )
    bars = walk(300, seed=seed, still=True)
    trades = PineRun(script_of(spec), bars).trades
    assert trades == our_trades(spec, bars)
    assert len(trades) > 5


def test_every_starting_idea_exports_or_says_why() -> None:
    for template in TEMPLATES if isinstance(TEMPLATES, list | tuple) else TEMPLATES.values():
        result = export(template.spec)
        assert (result.script is None) == bool(result.refused), template.id


def test_the_wrong_chart_stops_the_script() -> None:
    bars = walk(5, seed=1)
    script = script_of(rules({"id": "c", "kind": "close"}))
    with pytest.raises(PineError, match="Change the chart to 1 day"):
        PineRun(script, bars, Chart(multiplier=3))
    with pytest.raises(PineError, match="Use normal candles"):
        PineRun(script, bars, Chart(standard=False))
    hourly = script_of(rules({"id": "c", "kind": "close"}, interval="4h"))
    PineRun(hourly, bars, Chart(unit="isminutes", multiplier=240))
    with pytest.raises(PineError, match="Change the chart to 4 hours"):
        PineRun(hourly, bars)


def test_a_symbol_without_volume_stops_rules_that_read_it() -> None:
    bars = walk(5, seed=1).assign(volume=0.0)
    with pytest.raises(PineError, match="this symbol has none"):
        PineRun(script_of(rules({"id": "v", "kind": "volume"})), bars)
