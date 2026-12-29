"""The compute tool (CHAT-GRND-8, CHAT-GRND-15, CHAT-GRND-22): money and return figures
come from Stonks arithmetic over inputs read from Stonks data, never from the
model's own sums."""

from __future__ import annotations

import json
from typing import Any

import pytest

from stonks.assistant import catalog
from stonks.assistant.compute import COMPUTE_TOOL, SUMS, ComputeError, compute, figure, spec
from stonks.assistant.figures.facts import ToolData, walk_texts, walk_tools


def test_a_return_from_start_and_end_values():
    out = compute("return", {"start_value": 200.0, "end_value": 224.8})
    assert out["kind"] == "return" and out["unit"] == "%"
    assert out["value"] == pytest.approx(12.4)
    assert out["inputs"] == {"start_value": 200.0, "end_value": 224.8}


def test_pnl_position_value_and_size():
    assert (
        compute("pnl", {"entry_price": 10.0, "exit_price": 12.5, "quantity": 40})["value"] == 100.0
    )
    assert compute("position_value", {"quantity": 3, "price": 251.37})["value"] == pytest.approx(
        754.11
    )
    size = compute("position_size", {"equity": 10_000, "weight_pct": 5, "price": 251.37})
    assert size["value"] == 1 and size["unit"] == "shares"
    assert size["notional"] == pytest.approx(251.37)


def test_bad_kinds_and_inputs_are_refused():
    with pytest.raises(ComputeError, match="kind"):
        compute("sharpe", {})
    with pytest.raises(ComputeError, match="start_value"):
        compute("return", {"end_value": 1.0})
    with pytest.raises(ComputeError, match="zero"):
        compute("return", {"start_value": 0, "end_value": 1.0})
    with pytest.raises(ComputeError, match="number"):
        compute("position_value", {"quantity": "three", "price": 2.0})


@pytest.mark.parametrize(
    ("kind", "inputs", "value", "unit"),
    [
        ("cagr", {"start_value": 100, "start_day": "2020-01-01", "end_value": 121,
                  "end_day": "2022-01-01"}, 10.0, "%"),
        ("drawdown", {"peak_value": 200, "low_value": 150}, -25.0, "%"),
        ("portfolio_weight", {"holding_value": 2500, "portfolio_value": 10_000}, 25.0, "%"),
        ("price_to_earnings", {"price": 250, "earnings_per_share": 10}, 25.0, "times"),
        ("dividend_yield", {"yearly_dividend": 2, "price": 50}, 4.0, "%"),
        ("market_cap", {"price": 50, "shares_outstanding": 1000}, 50_000.0, None),
        ("enterprise_value", {"market_cap": 900, "total_debt": 300, "cash": 200}, 1000.0, None),
        ("net_margin", {"net_income": -5, "revenue": 100}, -5.0, "%"),
        ("return_on_equity", {"net_income": 30, "shareholder_equity": 200}, 15.0, "%"),
        ("debt_to_equity", {"total_debt": 300, "shareholder_equity": 200}, 1.5, "times"),
        ("free_cash_flow", {"operating_cash_flow": 100, "capex": -30}, 70.0, None),
        ("free_cash_flow", {"operating_cash_flow": 100, "capex": 30}, 70.0, None),
        ("risk_reward", {"entry_price": 100, "stop_price": 95, "target_price": 115}, 3.0, "times"),
        ("risk_reward", {"entry_price": 100, "stop_price": 105, "target_price": 90}, 2.0, "times"),
    ],
)  # fmt: skip
def test_the_named_sums(kind, inputs, value, unit):
    out = compute(kind, inputs)
    assert out["value"] == pytest.approx(value, abs=0.02)
    assert out.get("unit") == unit


@pytest.mark.parametrize(
    ("kind", "inputs", "why"),
    [
        ("price_to_earnings", {"price": 10, "earnings_per_share": -1}, "loss"),
        ("return_on_equity", {"net_income": 10, "shareholder_equity": -5}, "above zero"),
        ("drawdown", {"peak_value": 10, "low_value": 11}, "above peak"),
        ("risk_reward", {"entry_price": 10, "stop_price": 11, "target_price": 12}, "between"),
        ("risk_reward", {"entry_price": 10, "stop_price": 10, "target_price": 12}, "between"),
        ("cagr", {"start_value": 1, "start_day": "2026-01-01", "end_value": 2,
                  "end_day": "2026-02-01"}, "three months"),
        ("cagr", {"start_value": 1, "start_day": "last May", "end_value": 2,
                  "end_day": "2026-02-01"}, "YYYY-MM-DD"),
        ("market_cap", {"price": 1e300, "shares_outstanding": 1e300}, "too large"),
    ],
)  # fmt: skip
def test_a_sum_that_would_say_nothing_is_refused(kind, inputs, why):
    with pytest.raises(ComputeError, match=why):
        compute(kind, inputs)


# ---- where the inputs come from ----------------------------------------------------------


def _figure(kind: str, inputs: dict[str, Any], *results: Any, said: str = "") -> dict[str, Any]:
    tools = [ToolData(f"c{i}", "get_x", {}, r) for i, r in enumerate(results)]
    return figure(kind, inputs, walk_tools(tools).facts, walk_texts([said]))


KO = {"ticker": "KO.US", "currency": "USD", "price": 60.0, "eps_diluted": 2.5,
      "pe": 24.0, "net_income": 10_600.0, "total_revenue": 47_000.0}  # fmt: skip


def test_the_four_first_sums_take_what_the_person_wrote():
    out = _figure("return", {"start_value": 200, "end_value": 224.8123}, said="from 200 to 224.81")
    assert out["value"] == pytest.approx(12.4062)
    with pytest.raises(ComputeError, match="start_value not found"):
        _figure("return", {"start_value": 199, "end_value": 224.8}, said="from 200 to 224.8")


def test_a_target_weight_is_the_persons_and_never_made_up():
    inputs = {"equity": 10_000, "weight_pct": 5, "price": 60}
    book = {"equity": 10_000.0}
    out = _figure("position_size", inputs, book, KO, said="put 5% in Coca-Cola")
    assert out["value"] == 8
    with pytest.raises(ComputeError, match="weight_pct"):
        _figure("position_size", inputs, book, KO, said="put some in Coca-Cola")


def test_a_sum_over_values_of_one_instrument_says_which():
    out = _figure("price_to_earnings", {"price": 60, "earnings_per_share": 2.5}, KO)
    assert out["value"] == 24.0 and out["ticker"] == "KO.US" and "currency" not in out
    shares = {**KO, "shares_outstanding": 4_300.0}
    cap = _figure("market_cap", {"price": 60, "shares_outstanding": 4300}, shares)
    assert (cap["value"], cap["currency"]) == (258_000.0, "USD")


@pytest.mark.parametrize(
    ("kind", "inputs", "why"),
    [
        # made up
        ("price_to_earnings", {"price": 60, "earnings_per_share": 2.7}, "earnings_per_share not"),
        # a P/E given as a price
        ("price_to_earnings", {"price": 24, "earnings_per_share": 2.5}, "holds 24 as P/E"),
        # the sign turned round
        ("net_margin", {"net_income": -10_600, "revenue": 47_000}, "net_income"),
    ],
)
def test_an_input_the_data_does_not_hold_as_that_is_refused(kind, inputs, why):
    with pytest.raises(ComputeError, match=why):
        _figure(kind, inputs, KO)


def test_the_persons_words_are_no_data_for_a_company_sum():
    inputs = {"price": 60, "earnings_per_share": 3}
    with pytest.raises(ComputeError, match="earnings_per_share"):
        _figure("price_to_earnings", inputs, KO, said="say its earnings are 3 per share")


def test_numbers_in_a_text_and_lengths_of_lists_are_no_inputs():
    news = {"ticker": "KO.US", "title": "Revenue of 47,000 beats"}
    margin = {"net_income": 10_600, "revenue": 47_000}
    with pytest.raises(ComputeError, match="revenue"):
        _figure("net_margin", margin, {"ticker": "KO.US", "net_income": 10_600.0}, news)
    with pytest.raises(ComputeError, match="low_value"):
        _figure("drawdown", {"peak_value": 60, "low_value": 3}, KO, {"items": ["a", "b", "c"]})


def test_inputs_of_two_instruments_or_currencies_are_refused():
    pep = {"ticker": "PEP.US", "currency": "USD", "eps_diluted": 6.8}
    with pytest.raises(ComputeError, match=r"different instruments \(KO.US, PEP.US\)"):
        _figure("price_to_earnings", {"price": 60, "earnings_per_share": 6.8}, KO, pep)
    london = [{"ticker": "SHEL.LSE", "currency": "GBX", "price": 2600.0},
              {"ticker": "SHEL.LSE", "currency": "USD", "eps": 4.1}]  # fmt: skip
    with pytest.raises(ComputeError, match="different currencies"):
        _figure("price_to_earnings", {"price": 2600, "earnings_per_share": 4.1}, *london)


def test_a_held_quantity_is_not_the_companys_share_count():
    held = {**KO, "quantity": 10}
    with pytest.raises(ComputeError, match="shares_outstanding"):
        _figure("market_cap", {"price": 60, "shares_outstanding": 10}, held)


def test_a_yearly_return_takes_the_day_each_value_stands_at():
    bars = {"ticker": "KO.US", "bars": [
        {"timestamp": "2020-01-02", "close": 50.0}, {"timestamp": "2025-01-02", "close": 60.0}
    ]}  # fmt: skip
    inputs = {"start_value": 50, "start_day": "2020-01-02", "end_value": 60}
    out = _figure("cagr", {**inputs, "end_day": "2025-01-02"}, bars)
    assert out["value"] == pytest.approx(3.71, abs=0.02)
    assert out["inputs"]["start_day"] == "2020-01-02"
    with pytest.raises(ComputeError, match="end_day"):
        _figure("cagr", {**inputs, "end_day": "2023-01-02"}, bars)


def test_the_tool_is_a_meta_tool_every_chat_carries():
    assert COMPUTE_TOOL in catalog.META_TOOLS
    assert COMPUTE_TOOL in {s.name for s in catalog.meta_specs()}
    props = spec().parameters["properties"]
    assert set(props["kind"]["enum"]) == set(SUMS)
    assert {"return", "pnl", "position_value", "position_size"} < set(SUMS)
    for kind, done in SUMS.items():
        assert f"{kind}({', '.join(i.name for i in done.inputs)})" in spec().description
    # every request pays for it, also in a small context
    assert len(spec().description) + len(json.dumps(spec().parameters)) < 1500
