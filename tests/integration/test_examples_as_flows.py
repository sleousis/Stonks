"""Shipped example strategies built again as blocks (REQ-FLOW-GOAL-4).

Each case opens as blocks, runs as a Studio strategy next to the example
itself, and must hold the same names on every day. The table in
``docs/strategies/README.md`` says "rebuilt" for exactly these, and names the
missing block for every other example."""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from stonks.backtest.engine import BacktestConfig, Backtester
from stonks.backtest.simulated_broker import SimulatedBroker
from stonks.core.types import Portfolio
from stonks.lab.catalog import strategy_catalog
from stonks.store.lake import DuckDBLake
from stonks.strategies.flow import check, open_rules
from stonks.strategies.rule_based import RuleStrategy
from stonks.strategies.rules.templates._base import cmp, const, ind
from tests.integration.test_template_trades import TICKERS, build_stored_bars

DOC = Path(__file__).parents[2] / "docs" / "strategies" / "README.md"
ONE = TICKERS[0]


def rules(indicators: list[dict[str, Any]], entry: Any, leave: Any, **more: Any) -> dict[str, Any]:
    names = more.pop("names", None)
    return {
        "version": 1,
        "name": "Rebuilt",
        "interval": "1d",
        "universe": {"asset_classes": ["equity"], **({"tickers": names} if names else {})},
        "indicators": indicators,
        "entry": entry,
        "exit": leave,
        "exit_when_entry_false": False,
        "rank": {"by": more.pop("by", indicators[0]["id"]), "order": "desc"},
        "sizing": {"max_positions": more.pop("most", 1), "allocation": 1.0},
        "risk": {"stop_loss_pct": None, "take_profit_pct": None},
        **more,
    }


def measure(name: str, kind: str, period: int | None = None, **more: Any) -> dict[str, Any]:
    return {"id": name, "kind": kind, **({"period": period} if period else {}), **more}


def every(*conditions: Any) -> dict[str, Any]:
    return {"type": "all", "conditions": list(conditions)}


def either(*conditions: Any) -> dict[str, Any]:
    return {"type": "any", "conditions": list(conditions)}


_LEAVE_DIP = either(
    cmp(ind("close"), ">", ind("sma5")),
    cmp(ind("rsi2"), ">", const(70.0)),
)
ON_ONE = {"ticker": ONE, "interval": "1d", "asset_classes": ["equity"]}


def top_fifth(formula: str) -> dict[str, Any]:
    """The best fifth by one figure, changed on the last session of a month."""
    return rules(
        [
            measure("figure", "formula", expression=formula),
            measure("place", "score", of="figure", how="place"),
        ],
        cmp(ind("place"), ">", const(0.8)),
        cmp(ind("place"), "<=", const(0.8)),
        most=16,
        schedule="month",
    )


#: example -> (its params, the rules that rebuild it, the names both may trade)
REBUILT: dict[str, tuple[dict[str, Any], dict[str, Any], list[str]]] = {
    "buy_and_hold": (
        {"ticker": ONE},
        rules(
            [measure("close", "close")],
            cmp(ind("close"), ">", const(0.0)),
            cmp(ind("close"), "<", const(0.0)),
            names=[ONE],
        ),
        [ONE],
    ),
    "ma_crossover": (
        ON_ONE,
        rules(
            [measure("fast", "sma", 10), measure("slow", "sma", 30)],
            cmp(ind("fast"), ">", ind("slow")),
            cmp(ind("fast"), "<=", ind("slow")),
            names=[ONE],
        ),
        [ONE],
    ),
    "donchian_breakout": (
        ON_ONE,
        rules(
            [
                measure("close", "close"),
                measure("high", "formula", expression="Max(Ref($close, 1), 19)"),
                measure("low", "formula", expression="Min(Ref($close, 1), 19)"),
            ],
            cmp(ind("close"), ">", ind("high")),
            cmp(ind("close"), "<", ind("low")),
            names=[ONE],
        ),
        [ONE],
    ),
    "rsi2_reversion": (
        {},
        rules(
            [
                measure("close", "close"),
                measure("sma200", "sma", 200),
                measure("sma5", "sma", 5),
                measure("rsi2", "rsi", 2),
            ],
            every(
                cmp(ind("close"), ">", ind("sma200")),
                cmp(ind("rsi2"), "<", const(10.0)),
                {"type": "not", "condition": _LEAVE_DIP},
            ),
            _LEAVE_DIP,
        ),
        [ONE],
    ),
    "momentum": (
        {},
        rules(
            [measure("rise", "formula", expression="Ref($close, 21) / Ref($close, 147) - 1")],
            cmp(ind("rise"), ">", const(0.0)),
            cmp(ind("rise"), "<=", const(0.0)),
        ),
        [ONE],
    ),
    "tsmom": (
        {"rebalance": "daily"},
        rules(
            [
                measure(
                    "trend",
                    "formula",
                    expression="Sign($close / Ref($close, 125) - 1) + Sign($close / Ref($close, 250)"
                    " - 1)",
                )
            ],
            cmp(ind("trend"), ">", const(0.0)),
            cmp(ind("trend"), "<=", const(0.0)),
            names=[ONE],
        ),
        [ONE],
    ),
    "low_vol_defensive": ({}, top_fifth("-Std($close / Ref($close, 1) - 1, 60)"), TICKERS),
    "factor": ({}, top_fifth("Ref($close, 21) / Ref($close, 252) - 1"), TICKERS),
    "seasonality": ({}, top_fifth("Ref($close, 231) / Ref($close, 252) - 1"), TICKERS),
}


@pytest.fixture(scope="module")
def lake(tmp_path_factory) -> Iterator[DuckDBLake]:
    made = build_stored_bars(tmp_path_factory.mktemp("bars") / "lake.duckdb")
    # Good Friday closed that month: the made up bars trade on every weekday,
    # and "the last session of the month" would mean two different days
    made.con.execute("DELETE FROM bars WHERE CAST(timestamp AS DATE) = '2024-03-29'")
    yield made
    made.close()


def _held(
    lake: DuckDBLake, strategy: Any, universe: list[str]
) -> list[tuple[str, tuple[str, ...]]]:
    """The names held after each day something changed."""
    broker = SimulatedBroker(portfolio=Portfolio(cash=100_000.0))
    config = BacktestConfig(start=date(2023, 6, 1), end=date(2024, 12, 31), universe=universe)
    Backtester(strategies=[strategy], broker=broker, lake=lake, config=config).run()
    quantity: dict[str, float] = defaultdict(float)
    days: dict[str, tuple[str, ...]] = {}
    for fill in sorted(broker.fills, key=lambda f: (f.filled_at, f.side == "buy")):
        quantity[fill.ticker] += fill.quantity if fill.side == "buy" else -fill.quantity
        days[fill.filled_at.date().isoformat()] = tuple(
            sorted(t for t, q in quantity.items() if q > 1e-6)
        )
    out: list[tuple[str, tuple[str, ...]]] = []
    for day, names in sorted(days.items()):
        if not out or out[-1][1] != names:
            out.append((day, names))
    return out


@pytest.mark.parametrize("name", REBUILT)
def test_the_blocks_hold_what_the_example_holds(lake, name):
    params, spec, universe = REBUILT[name]
    found = check(open_rules(spec).document.as_json())
    assert found.rules is not None, [p.message.en for p in found.problems]
    mine = _held(lake, RuleStrategy({"spec": found.rules.model_dump(mode="json")}), universe)
    example = strategy_catalog()[name](params)
    theirs = _held(lake, example, universe)
    assert theirs and mine == theirs


def _table() -> dict[str, str]:
    text = DOC.read_text(encoding="utf-8")
    part = text.split("## Rebuilt from blocks", 1)[1].split("\n## ", 1)[0]
    return dict(re.findall(r"^\| `(\w+)` \| (.+?) \|$", part, flags=re.MULTILINE))


def test_the_page_lists_every_example_as_rebuilt_or_with_its_missing_block():
    table = _table()
    assert set(table) == set(strategy_catalog())
    assert {n for n, said in table.items() if said == "Rebuilt"} == set(REBUILT)
