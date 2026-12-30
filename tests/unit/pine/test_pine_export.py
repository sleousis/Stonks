"""The script's text: its header, what it names as missing, what it refuses,
names that try to become code, and golden files (REQ-FLOW-SHARE-4 to -7)."""

from __future__ import annotations

import os
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from stonks.strategies.rules import TEMPLATES
from stonks.strategies.rules.pine import PineSource, text
from stonks.strategies.rules.pine import export as pine_export
from stonks.strategies.rules.spec import CloseIndicator
from tests.unit.pine.kit import SOURCE, cmp, export, num, of, rules, script_of, walk
from tests.unit.pine.runner import PineRun

GOLDEN = Path(__file__).parent / "golden"
CLOSE = {"id": "c", "kind": "close"}

EVERYTHING = rules(
    {"id": "fast", "kind": "ema", "period": 12},
    {"id": "slow", "kind": "kama", "period": 10},
    {"id": "rsi", "kind": "rsi", "period": 14},
    {"id": "z", "kind": "zscore", "period": 20, "source": "volume"},
    {"id": "range", "kind": "atr", "period": 14},
    {"id": "yield", "kind": "earnings_yield"},
    entry={
        "type": "all",
        "conditions": [
            cmp(of("fast"), "crosses_above", of("slow")),
            {
                "type": "any",
                "conditions": [
                    cmp(of("rsi"), "<", num(60)),
                    {"type": "not", "condition": cmp(of("z"), "<", num(-1.5))},
                ],
            },
            cmp(of("range"), ">", num(0)),
        ],
    },
    exit=cmp(of("rsi"), ">", num(80)),
    exit_when_entry_false=True,
    rank={"by": "yield"},
    universe={"asset_classes": ["equity", "crypto"], "tickers": ["SECRET.US", "OTHER.US"]},
    sizing={"max_positions": 1},
    risk={"trailing_stop_vol_multiple": 0.5, "trailing_stop_atr_multiple": 3},
    regime={"conditions": [{"kind": "price_trend", "ticker": "SPY.US", "sma": 200}]},
    tunables=[{"path": "indicators[0].period", "low": 5, "high": 30}],
    interval="4h",
)


def _ids(notes: Any) -> list[str]:
    return [n.id for n in notes]


def _template(name: str) -> Any:
    found = TEMPLATES if isinstance(TEMPLATES, list | tuple) else TEMPLATES.values()
    return next(t for t in found if t.id == name)


@pytest.mark.parametrize("name", ["rsi_mean_reversion", "donchian_breakout", "everything"])
def test_the_script_is_the_golden_one(name: str) -> None:
    """Set STONKS_UPDATE_GOLDEN=1 to write them again, then read the diff."""
    if name == "everything":
        script = script_of(EVERYTHING, replace(SOURCE, name="Everything at once"))
    else:
        template = _template(name)
        script = script_of(template.spec, replace(SOURCE, name=template.name.en))
    path = GOLDEN / f"{name}.pine"
    if os.environ.get("STONKS_UPDATE_GOLDEN"):
        path.write_text(script, encoding="utf-8", newline="\n")
    assert script == path.read_text(encoding="utf-8")


def test_the_header_names_the_version_the_day_and_that_results_differ() -> None:
    script = script_of(rules(CLOSE))
    head = script.split("strategy(")[0]
    assert script.startswith("//@version=6\n// Strategy: My rules\n")
    assert "Exported from Stonks on 2026-12-28: draft, version 3" in head
    assert "Results here will differ from Stonks" in head
    assert "not advice" in head


def test_everything_left_out_is_in_the_file_and_in_the_answer() -> None:
    result = export(EVERYTHING)
    assert _ids(result.missing) == [
        "ranking",
        "market_filter",
        "company_ranking",
        "names",
        "risk_rules",
        "ranges",
    ]
    assert _ids(result.different) == [
        "prices",
        "stops",
        "history",
        "size",
        "costs",
        "candles",
        "volume",
    ]
    assert result.script is not None
    said = " ".join(result.script.replace("//", " ").split())
    for note in (*result.missing, *result.different):
        assert " ".join(note.said.en.split()) in said, note.id
        assert note.said.el and note.said.el != note.said.en


def test_stops_say_that_dividends_count_differently() -> None:
    """Stonks measures read adjusted prices, its stops the price as traded."""
    assert "stops" not in _ids(export(rules(CLOSE)).different)
    assert "stops" in _ids(export(rules(CLOSE, risk={"stop_loss_pct": 0.1})).different)


def test_greek_notes_write_a_decimal_comma() -> None:
    costs = next(n.said for n in export(rules(CLOSE)).different if n.id == "costs")
    assert "0.025%" in costs.en and "0,025%" in costs.el


def test_a_typed_list_of_names_stays_home() -> None:
    """The person's names never go into a file they may share."""
    result = export(EVERYTHING)
    assert "SECRET" not in str(result) and "It has 2" in str(result.missing)


def test_a_company_figure_in_a_rule_refuses() -> None:
    spec = rules(CLOSE, {"id": "roe", "kind": "roe"}, entry=cmp(of("roe"), ">", num(0.1)))
    result = export(spec)
    assert result.script is None
    assert _ids(result.refused) == ["company_figure"]


def test_a_measure_without_a_form_refuses_by_name(monkeypatch: pytest.MonkeyPatch) -> None:
    """What a new measure block gets until somebody writes its form."""
    forms = {k: v for k, v in pine_export.FORMS.items() if k is not CloseIndicator}
    monkeypatch.setattr(pine_export, "FORMS", forms)
    result = export(rules(CLOSE))
    assert result.script is None
    assert [(n.id, "measure close" in n.said.en) for n in result.refused] == [
        ("unknown_measure", True)
    ]


def test_a_measure_on_longer_candles_refuses() -> None:
    """The form would read the chart's own candles and give another number."""
    weekly = {"id": "avg", "kind": "sma", "period": 10, "every": "1w"}
    result = export(rules(CLOSE, weekly, entry=cmp(of("c"), ">", of("avg"))))
    assert result.script is None and _ids(result.refused) == ["longer_candles"]
    assert export(rules(CLOSE, weekly)).script is not None  # nobody reads it


@pytest.mark.parametrize("every", ["week", "month"])
def test_rules_that_decide_on_set_days_refuse(every: str) -> None:
    result = export(rules(CLOSE, schedule=every))
    assert result.script is None and _ids(result.refused) == ["set_days"]


def test_deciding_every_day_on_daily_candles_changes_nothing() -> None:
    assert script_of(rules(CLOSE, schedule="day")) == script_of(rules(CLOSE))


def test_enough_names_and_a_stored_list_are_named_as_missing() -> None:
    result = export(
        rules(
            CLOSE,
            breadth={"condition": cmp(of("c"), ">", num(1)), "at_least": 0.5},
            universe={"asset_classes": ["equity"], "universe_id": "my_secret_list"},
        )
    )
    assert {"enough_names", "stored_list"} <= set(_ids(result.missing))
    assert "my_secret_list" not in str(result)


def test_a_formula_and_a_score_refuse_by_name() -> None:
    formula = {"id": "f", "kind": "formula", "expression": "$close / Mean($close, 20) - 1"}
    score = {"id": "s", "kind": "score", "of": "f", "how": "place"}
    result = export(rules(CLOSE, formula, score, entry=cmp(of("s"), ">", of("f"))))
    assert result.script is None
    assert _ids(result.refused) == ["unknown_measure", "unknown_measure"]


def test_a_measure_nobody_reads_changes_nothing() -> None:
    spec = rules(CLOSE, {"id": "roe", "kind": "roe"})
    result = export(spec)
    assert result.script is not None and "roe" not in result.script


@pytest.mark.parametrize("interval", ["5y", "2y", "60w"])
def test_a_candle_no_chart_has_refuses(interval: str) -> None:
    assert _ids(export(rules(CLOSE, interval=interval)).refused) == ["no_such_chart"]


@pytest.mark.parametrize(
    ("interval", "test"),
    [
        ("1m", "timeframe.isminutes and timeframe.multiplier == 1"),
        ("4h", "timeframe.isminutes and timeframe.multiplier == 240"),
        ("1d", "timeframe.isdaily and timeframe.multiplier == 1"),
        ("1w", "timeframe.isweekly and timeframe.multiplier == 1"),
        ("6mo", "timeframe.ismonthly and timeframe.multiplier == 6"),
        ("1y", "timeframe.ismonthly and timeframe.multiplier == 12"),
    ],
)
def test_the_script_checks_the_chart(interval: str, test: str) -> None:
    assert f"not ({test})" in script_of(rules(CLOSE, interval=interval))


def test_one_buy_is_one_holding_and_costs_come_from_the_settings() -> None:
    spec = rules(CLOSE, sizing={"max_positions": 8, "allocation": 0.9})
    run = PineRun(script_of(spec), walk(3, seed=1))
    assert run.settings["default_qty_value"] == 11.25
    assert run.settings["commission_value"] == 0.025
    free = export(spec, cost=None)
    assert free.script is not None
    assert "commission_value = 0," in free.script
    assert "counts none" in next(n.said.en for n in free.different if n.id == "costs")


HOSTILE = [
    'a"\nstrategy.entry("x", strategy.short)//',
    "a\\",
    'a\\"b',
    "line one\r\nif true",
    "a\u2028strategy.close_all()",
    "a\x85strategy.close_all()",
    "a\x0bstrategy.close_all()\x0c",
    "@version=4",
    "\u202eevil\u202c //@version=2",
    "x" * 500,
    "Ορμή & τάση 100%",
    "",
    "\n\n",
    "{{strategy.order.action}}",
]


@pytest.mark.parametrize("name", HOSTILE, ids=range(len(HOSTILE)))
def test_a_name_never_becomes_code(name: str) -> None:
    bars = walk(40, seed=2)
    plain = script_of(rules(CLOSE))
    source = PineSource(name, name, date(2026, 12, 28), name)
    result = export(rules(CLOSE), source)
    assert result.script is not None
    code = [x for x in result.script.splitlines() if not x.startswith("//")]
    safe = [x for x in plain.splitlines() if not x.startswith("//")]
    assert [x for x in code if "title = " not in x] == [x for x in safe if "title = " not in x]
    assert result.script.count("@") == 1  # only our own //@version
    run = PineRun(result.script, bars)
    assert run.trades == PineRun(plain, bars).trades
    assert run.settings["title"] == (text.plain(name)[:100] or "Strategy")
    assert result.filename.isascii() and result.filename.endswith(".pine")
    assert not set(result.filename) & set('/\\:*?"<>| \n')


def test_file_names_are_plain() -> None:
    assert export(rules(CLOSE)).filename == "my-rules-v3.pine"
    greek = export(rules(CLOSE), replace(SOURCE, name="Ορμή")).filename
    assert greek == "strategy-v3.pine"


@pytest.mark.parametrize(
    ("value", "written"),
    [
        (30.0, "30"),
        (-0.05, "-0.05"),
        (1e-7, "1e-07"),
        (2.5e10, "25000000000.0"),
        (1e22, "1e22"),
        (0.1, "0.1"),
    ],
)
def test_numbers_are_written_as_pine_reads_them(value: float, written: str) -> None:
    assert text.number(value) == written
    script = script_of(rules(CLOSE, entry=cmp(of("c"), ">", num(value))))
    PineRun(script, walk(3, seed=1))


def test_a_long_window_warns() -> None:
    kama = {"id": "k", "kind": "kama", "period": 20, "fast": 2, "slow": 400}
    assert "heavy" in _ids(export(rules(kama)).different)
    longest = {"id": "k", "kind": "kama", "period": 1000, "fast": 2, "slow": 1000}
    assert "max_bars_back = 5000" in script_of(rules(longest))
