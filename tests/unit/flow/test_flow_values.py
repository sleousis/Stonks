"""Block values as you edit (REQ-FLOW-LIVE-1, -3, -5, -11, -12, REQ-FLOW-SPEED-2)."""

from __future__ import annotations

import time
from typing import Any

import numpy as np
import pandas as pd
import pytest

from stonks.strategies.flow.values import (
    Cancelled,
    SeriesCache,
    ValuesRequest,
    block_values,
)
from stonks.strategies.rules.sample import synthetic_bars
from stonks.strategies.rules.series import NameBars, rule_series
from stonks.strategies.rules.spec import validate_spec
from tests.unit.flow.kit import DIP_RULES, block, dip

#: Words that would make a value a performance figure (P2).
PERFORMANCE = ("return", "sharpe", "drawdown", "drop", "profit", "pnl", "equity", "cagr", "curve")


def _names(n: int = 20, bars: int = 560) -> list[NameBars]:
    return [
        NameBars.of(f"N{i:02d}.US", synthetic_bars(bars, seed=i + 1, start="2023-01-02"))
        for i in range(n)
    ]


def _values(doc: dict[str, Any], names: list[NameBars] | None = None, **kw: Any) -> dict[str, Any]:
    names = names if names is not None else _names()
    return block_values(ValuesRequest(doc, names, kw.pop("ticker", "N00.US")), **kw)


def _block(answer: dict[str, Any], block_id: str) -> dict[str, Any]:
    return next(b for b in answer["blocks"] if b["id"] == block_id)


def test_every_block_has_a_value_for_the_stock_and_the_day() -> None:
    answer = _values(dip())
    assert answer["ticker"] == "N00.US"
    assert answer["names"] == 20
    assert len(answer["days"]) == 500 and answer["day"] == answer["days"][-1]
    rsi = _block(answer, "rsi")
    assert rsi["kind"] == "number" and len(rsi["chart"]) == 500
    assert rsi["value"] is not None and rsi["reason"] is None
    buy = _block(answer, "buy")
    assert buy["kind"] == "yes_no" and buy["value"] in (True, False)
    assert buy["count"]["of"] == 20
    assert _block(answer, "names")["count"] == {"yes": 20, "of": 20}
    hold = _block(answer, "hold")
    assert hold["kind"] == "picks" and hold["holdings"]["places"] == 5
    assert answer["summary"]["of"] == 20


def test_a_measure_value_is_the_value_the_backtest_uses() -> None:
    names = _names(3)
    answer = _values(dip(), names)
    spec = validate_spec(
        {
            **DIP_RULES,
            "indicators": [
                {"id": "rsi", "kind": "rsi", "period": 14},
                {"id": "avg", "kind": "sma", "period": 50},
                {"id": "close", "kind": "close"},
            ],
            "entry": {
                "type": "compare",
                "left": {"type": "indicator", "id": "rsi"},
                "op": "<",
                "right": {"type": "constant", "value": 30},
            },
            "exit": None,
            "rank": {"by": "rsi", "order": "asc"},
        }
    )
    series = rule_series(spec, names[0], start=len(names[0]) - 500)
    chart = _block(answer, "rsi")["chart"]
    assert np.allclose(
        np.array(chart, dtype=float), series.values["rsi"].current, equal_nan=True, rtol=0, atol=0
    )


def _keys_and_words(value: Any) -> list[str]:
    out: list[str] = []
    if isinstance(value, dict):
        for k, v in value.items():
            out.append(str(k))
            out += _keys_and_words(v)
    elif isinstance(value, list):
        for v in value:
            out += _keys_and_words(v)
    return out


def test_no_value_is_ever_a_performance_figure() -> None:
    answer = _values(dip())
    keys = " ".join(_keys_and_words(answer)).lower()
    for word in PERFORMANCE:
        assert word not in keys, word


def test_a_broken_block_leaves_the_others_their_values() -> None:
    doc = dip()
    block(doc, "avg")["set"] = {"period": 0}
    answer = _values(doc)
    assert _block(answer, "avg")["reason"] == "unfinished"
    assert _block(answer, "rsi")["value"] is not None
    assert _block(answer, "sell")["value"] in (True, False)
    assert _block(answer, "buy")["reason"] == "upstream"
    assert _block(answer, "hold")["reason"] in ("unfinished", "upstream")


def test_a_failing_measure_keeps_the_rest(monkeypatch: pytest.MonkeyPatch) -> None:
    from stonks.strategies.flow import values as module

    real = module.measure_series

    def boom(ind: Any, *a: Any, **kw: Any) -> Any:
        if getattr(ind, "id", "") == "avg":
            raise RuntimeError("boom")
        return real(ind, *a, **kw)

    monkeypatch.setattr(module, "measure_series", boom)
    answer = _values(dip())
    assert _block(answer, "avg")["reason"] == "error"
    assert _block(answer, "rsi")["value"] is not None
    assert _block(answer, "sell")["value"] in (True, False)
    assert _block(answer, "buy")["reason"] == "upstream"


def test_a_change_works_out_only_that_block_and_the_ones_after_it() -> None:
    names, cache = _names(), SeriesCache()
    first = _values(dip(), names, cache=cache)
    assert set(first["worked_out"]) == {"rsi", "avg", "close"}
    doc = dip()
    block(doc, "sell")["set"] = {"all": [["a", ">", 60]]}
    assert _values(doc, names, cache=cache)["worked_out"] == []
    block(doc, "avg")["set"] = {"period": 40}  # the RSI still sets the window
    assert _values(doc, names, cache=cache)["worked_out"] == ["avg"]


def test_a_newer_edit_stops_the_preview() -> None:
    with pytest.raises(Cancelled):
        _values(dip(), cancelled=lambda: True)


def test_values_that_compare_names_say_they_cover_the_sample() -> None:
    hold = _block(_values(dip()), "hold")
    assert hold["scope"] == {"en": "among these 20 stocks", "el": "ανάμεσα σε αυτές τις 20 μετοχές"}
    assert 0 <= hold["holdings"]["free"] <= 5 and len(hold["holdings"]["held"]) <= 5


def test_a_limit_is_a_line_on_the_block_it_reads() -> None:
    buy = _block(_values(dip()), "buy")
    assert {"path": "all[0]", "reads": "rsi", "op": "<", "limit": 30.0} in buy["rows"]


def test_a_stock_without_bars_says_missing() -> None:
    answer = _values(dip(), ticker="ZZZ.US")
    assert _block(answer, "rsi")["reason"] == "missing"


def test_a_company_figure_with_no_report_is_not_published() -> None:
    doc = dip()
    doc["blocks"].insert(
        1, {"id": "ey", "kind": "measure.earnings_yield", "v": 1, "in": {"prices": "names"}}
    )
    assert _block(_values(doc), "ey")["reason"] == "not_published"


def test_measure_and_decide_values_of_20_names_and_500_bars_are_fast() -> None:
    """REQ-FLOW-SPEED-2 on synthetic data: the bar is 300 ms at p95 with a
    warm cache and 2 s on first open on the reference PC. CI machines are
    slower and shared, so this test only guards against a large regression."""
    names, cache = _names(), SeriesCache()
    started = time.perf_counter()
    _values(dip(), names, cache=cache)
    first = time.perf_counter() - started
    doc = dip()
    block(doc, "sell")["set"] = {"all": [["a", ">", 60]]}
    started = time.perf_counter()
    _values(doc, names, cache=cache)
    warm = time.perf_counter() - started
    assert first < 10.0 and warm < 3.0, (first, warm)


def test_dates_come_from_the_chosen_stock() -> None:
    names = _names(2)
    answer = _values(dip(), names)
    last = pd.Timestamp(names[0].timestamps[-1]).date().isoformat()
    assert answer["day"] == last
