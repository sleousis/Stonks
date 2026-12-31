"""Time and missing data in a flow (REQ-FLOW-TIME-2 to -5, design section 9).

No block may look forward. Each one is checked by cutting later data off
and by scrambling it: no earlier output may change. A missing value stays
unknown, never becomes zero or no, never buys or sells by itself, and says
which of five reasons applies.
"""

from __future__ import annotations

import copy
from datetime import date
from typing import Any

import numpy as np
import pandas as pd
import pytest
from pydantic import TypeAdapter

from stonks.core.corporate_actions import Dividend, Split
from stonks.strategies.flow.clock import TEST_FILLS, clock_words
from stonks.strategies.flow.measure import CompanyFigure, Measure
from stonks.strategies.flow.registry import block_registry
from stonks.strategies.flow.values import (
    DATA_REASONS,
    REASONS,
    STALE_DAYS,
    ValuesRequest,
    _replay,
    block_values,
)
from stonks.strategies.rules.company import CompanyReports
from stonks.strategies.rules.sample import synthetic_bars
from stonks.strategies.rules.series import (
    NameBars,
    Pair,
    RuleSeries,
    has_whole_series,
    measure_series,
    rule_series,
)
from stonks.strategies.rules.spec import Indicator, validate_spec
from tests.unit.flow.kit import DIP_RULES, dip

_INDICATOR: TypeAdapter[Any] = TypeAdapter(Indicator)

#: Bars before the cut. Every output before it must stay the same.
CUT = 380
BARS = 520
WINDOW = 260


def _frame(seed: int = 3) -> pd.DataFrame:
    return synthetic_bars(BARS, seed=seed, start="2023-01-02")


def _events(frame: pd.DataFrame) -> tuple[Split | Dividend, ...]:
    """A split and a dividend after the cut: later data the blocks must not see."""
    later = [pd.Timestamp(t).date() for t in frame["timestamp"].iloc[[CUT + 20, CUT + 60]]]
    return (Split("X.US", later[0], 4.0), Dividend("X.US", later[1], 1.5))


def _scrambled(frame: pd.DataFrame) -> pd.DataFrame:
    """The same bars up to the cut, the later rows shuffled and changed."""
    out = frame.copy()
    rng = np.random.default_rng(11)
    later = out.iloc[CUT:].copy()
    cols = [c for c in ("open", "high", "low", "close", "volume") if c in later.columns]
    shuffled = later[cols].to_numpy()[rng.permutation(len(later))] * 1.7
    out.loc[out.index[CUT:], cols] = shuffled
    return out


def _measures() -> list[tuple[str, Any]]:
    out = []
    for kind, block in block_registry().items():
        if not isinstance(block, Measure) or isinstance(block, CompanyFigure):
            continue  # a figure reads reports: tests/unit/test_company_series.py cuts those
        raw = block.indicator(block.Settings.model_validate(dict(block.start)))
        assert raw is not None, kind
        out.append((kind, _INDICATOR.validate_python({"id": "m", **raw})))
    return out


# ---- REQ-FLOW-TIME-2: no block looks forward -------------------------------------------

LOOK_AHEAD_SETTINGS = {"shift", "lag", "lead", "offset", "center", "centred", "centered", "whole"}


def test_every_block_declares_the_tables_it_reads() -> None:
    allowed = {"bars", "splits", "dividends", "statements", "macro", "membership"}
    for kind, block in block_registry().items():
        assert set(block.reads) <= allowed, kind
        if isinstance(block, CompanyFigure):
            assert "statements" in block.reads, kind
        elif isinstance(block, Measure):
            assert {"bars", "splits", "dividends"} <= set(block.reads), kind
        # A check of the whole market reads a market ticker or who is asked.
        # A pair measures the gap of its two stocks itself, and a size how much
        # a name swings.
        measures = kind in ("decide.pairs", "size.volatility")
        market = "market" in block.outputs or measures
        if block.lane in ("decide", "how_much", "holdings") and not market:
            assert block.reads == (), f"{kind} reads only its inputs"


def test_no_block_offers_a_negative_shift_a_centred_window_or_a_whole_history_scale() -> None:
    for kind, block in block_registry().items():
        schema = block.Settings.model_json_schema()
        names = set(schema.get("properties", {}))
        assert not names & LOOK_AHEAD_SETTINGS, kind
        if block.lane != "measure":
            continue
        for name, field in schema.get("properties", {}).items():
            if field.get("type") == "integer":
                assert field.get("minimum", field.get("exclusiveMinimum", -1)) >= 1, (kind, name)


@pytest.mark.parametrize(("kind", "ind"), _measures(), ids=[k for k, _ in _measures()])
def test_cutting_later_bars_off_leaves_every_earlier_value(kind: str, ind: Any) -> None:
    assert has_whole_series(ind), f"{kind} has no whole-series form"
    frame = _frame()
    whole = NameBars.of("X.US", frame, _events(frame))
    cut = NameBars.of("X.US", frame.iloc[:CUT], ())
    full = measure_series(ind, whole, WINDOW)
    short = measure_series(ind, cut, WINDOW)
    assert full is not None and short is not None
    np.testing.assert_array_equal(full.current[:CUT], short.current)
    np.testing.assert_array_equal(full.previous[:CUT], short.previous)


@pytest.mark.parametrize(("kind", "ind"), _measures(), ids=[k for k, _ in _measures()])
def test_scrambling_later_bars_leaves_every_earlier_value(kind: str, ind: Any) -> None:
    frame = _frame()
    plain = measure_series(ind, NameBars.of("X.US", frame, ()), WINDOW)
    mixed = _scrambled(frame)
    scrambled = measure_series(ind, NameBars.of("X.US", mixed, _events(mixed)), WINDOW)
    assert plain is not None and scrambled is not None
    np.testing.assert_array_equal(plain.current[:CUT], scrambled.current[:CUT])


def _charts(answer: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Each block's chart by day."""
    days = answer["days"]
    return {
        b["id"]: dict(zip(days, b["chart"], strict=True))
        for b in answer["blocks"]
        if b.get("chart") is not None
    }


def _names(frames: dict[str, pd.DataFrame], stop: int | None = None) -> list[NameBars]:
    return [NameBars.of(t, f.iloc[:stop] if stop else f, ()) for t, f in frames.items()]


def test_a_whole_flow_shows_the_same_earlier_values_after_later_data_changes() -> None:
    """Every number and yes or no of every block, cut off and scrambled."""
    frames = {f"N{i}.US": _frame(seed=i + 1) for i in range(4)}
    shown = BARS

    def values(names: list[NameBars]) -> dict[str, dict[str, Any]]:
        return _charts(block_values(ValuesRequest(dip(), names, "N0.US", shown)))

    whole = values(_names(frames))
    cut = values(_names(frames, CUT))
    scrambled = values(_names({t: _scrambled(f) for t, f in frames.items()}))
    assert set(cut) >= {"rsi", "avg", "close", "buy", "sell"}
    for block_id, by_day in cut.items():
        for day, value in by_day.items():
            assert whole[block_id][day] == value, (block_id, day)
            assert scrambled[block_id][day] == value, (block_id, day)


def _reports(ticker: str = "N0.US", *, filed: str = "2024-02-01", restated: str = "2024-06-03"):
    """Four quarters filed on one day (return on equity 0.2), whose profit
    was restated to a loss that Stonks saw later."""
    ends = [date(2023, 3, 31), date(2023, 6, 30), date(2023, 9, 30), date(2023, 12, 31)]
    first = {
        "ticker": ticker,
        "period_end": ends,
        "frequency": "Q",
        "available_date": pd.Timestamp(filed).date() + pd.Timedelta(days=1),
        "known_at": pd.Timestamp(filed),
    }
    income = pd.DataFrame({**first, "net_income": 10.0, "revenue": 100.0, "gross_profit": 40.0})
    again = income.assign(net_income=-10.0, known_at=pd.Timestamp(restated))
    both = pd.concat([income, again]).sort_values(["period_end", "known_at"], ignore_index=True)
    balance = pd.DataFrame({**first, "total_stockholder_equity": 200.0})
    return CompanyReports(ticker, {"income_statement": both, "balance_sheet": balance})


def test_a_company_figure_is_read_as_known_on_each_day() -> None:
    """The chart and the value show what was known on each day (P12): not
    published, then the report as filed, then its restatement once seen."""
    names = [NameBars.of("N0.US", _frame(), ())]
    reports = {"N0.US": _reports()}
    answer = block_values(ValuesRequest(_with_figure(), names, "N0.US", BARS, reports=reports))
    chart = dict(zip(answer["days"], _value(answer, "roe")["chart"], strict=True))
    assert chart["2024-02-01"] is None, "filed that day: used from the next one"
    assert chart["2024-02-02"] == pytest.approx(0.2)
    assert chart["2024-05-31"] == pytest.approx(0.2)
    assert chart["2024-06-03"] == pytest.approx(-0.2)
    for day, value in (("2024-05-31", 0.2), ("2024-06-04", -0.2)):
        request = ValuesRequest(_with_figure(), names, "N0.US", day=day, reports=reports)
        roe = _value(block_values(request), "roe")
        assert roe["value"] == pytest.approx(value) and roe["reason"] is None


def test_a_rule_on_a_company_figure_has_its_values_too() -> None:
    """Conditions, picks and holdings read the figure of every name shown."""
    doc = _with_figure()
    rule = next(b for b in doc["blocks"] if b["id"] == "buy")
    rule["in"], rule["set"] = {"a": "roe"}, {"all": [["a", ">", 0.1]]}
    names = [NameBars.of(f"N{i}.US", _frame(seed=i + 1), ()) for i in range(3)]
    reports = {t: _reports(t) for t in ("N0.US", "N1.US")}

    def buy(day: str) -> dict[str, Any]:
        request = ValuesRequest(doc, names, "N0.US", day=day, reports=reports)
        return _value(block_values(request), "buy")

    known = buy("2024-05-31")
    assert known["value"] is True and known["reason"] is None
    assert known["count"] == {"yes": 2, "unknown": 1, "of": 3}
    assert buy("2024-06-04")["value"] is False
    early = buy("2024-01-31")
    assert early["value"] is None and early["reason"] == "not_published"


# ---- REQ-FLOW-TIME-3: unknown stays unknown -------------------------------------------


def _value(answer: dict[str, Any], block_id: str) -> dict[str, Any]:
    return next(b for b in answer["blocks"] if b["id"] == block_id)


def _with_figure() -> dict[str, Any]:
    doc = copy.deepcopy(dip())
    doc["blocks"].insert(1, {"id": "roe", "kind": "measure.roe", "v": 1, "in": {"prices": "names"}})
    return doc


def test_a_missing_value_is_unknown_and_never_zero_or_no() -> None:
    frame = _frame()
    frame.loc[frame.index[-30:], "close"] = np.nan
    names = [NameBars.of("N0.US", frame, ()), NameBars.of("N1.US", _frame(seed=8), ())]
    answer = block_values(ValuesRequest(dip(), names, "N0.US"))
    close = _value(answer, "close")
    assert close["value"] is None and close["reason"] == "warming_up"
    assert close["chart"][-30:] == [None] * 30
    # Buy reads close > average: with no close it is unknown, never "no",
    # unless another row of "all" already says no (Kleene logic, as the backtest).
    doc = copy.deepcopy(dip())
    rule = next(b for b in doc["blocks"] if b["id"] == "buy")
    rule["set"] = {"all": [["b", ">", "c"]]}
    buy = _value(block_values(ValuesRequest(doc, names, "N0.US")), "buy")
    assert buy["value"] is None and buy["chart"][-30:] == [None] * 30
    assert buy["count"]["unknown"] == 1 and buy["count"]["of"] == 2


def test_unknown_never_buys_and_never_sells() -> None:
    rules = validate_spec(DIP_RULES)
    frame = _frame()
    frame.loc[frame.index[200:260], "close"] = np.nan
    series = rule_series(rules, NameBars.of("N0.US", frame, ()))
    unknown_entry = np.isnan(series.entry)
    assert unknown_entry.any()
    assert not series.buy[unknown_entry].any()
    assert series.exit is not None
    assert not (series.exit[np.isnan(series.exit)] == 1.0).any()


def test_a_held_name_with_no_price_keeps_its_stop_armed_and_says_so() -> None:
    rules = validate_spec({**DIP_RULES, "risk": {"stop_loss_pct": 0.05}})
    frame = synthetic_bars(6, seed=2, start="2024-01-02")
    frame.loc[frame.index[-1], "close"] = np.nan
    bars = NameBars.of("N0.US", frame, ())
    n = len(bars)
    flat = Pair(np.full(n, 10.0), np.full(n, 10.0))
    buy = np.zeros(n, dtype=bool)
    buy[0] = True
    series = RuleSeries(
        start=0,
        values={ind.id: flat for ind in rules.indicators},
        ready=np.ones(n, dtype=bool),
        entry=np.where(buy, 1.0, 0.0),
        exit=np.full(n, np.nan),
        buy=buy,
    )
    held = _replay(rules, [bars], {"N0.US": series}, bars.timestamps, "N0.US")
    assert held["held"] == ["N0.US"], "no price on the last day never sells by itself"
    assert held["unpriced"] == ["N0.US"]
    assert held["sold"] == []


# ---- REQ-FLOW-TIME-4: five reasons ----------------------------------------------------


def test_the_five_reasons_are_said_in_both_languages() -> None:
    assert DATA_REASONS == ("warming_up", "not_published", "stale", "missing", "not_member")
    for reason in DATA_REASONS:
        words = REASONS[reason]
        assert words.en and words.el and words.en != words.el


def test_warming_up_when_too_few_candles() -> None:
    names = [NameBars.of("N0.US", synthetic_bars(10, seed=1, start="2024-01-02"), ())]
    answer = block_values(ValuesRequest(dip(), names, "N0.US"))
    assert _value(answer, "avg")["reason"] == "warming_up"


def test_missing_when_the_stock_has_no_prices() -> None:
    names = [NameBars.of("N1.US", _frame(), ())]
    answer = block_values(ValuesRequest(dip(), names, "N0.US"))
    assert _value(answer, "rsi")["reason"] == "missing"


def test_stale_when_the_last_price_is_more_than_a_week_old() -> None:
    names = [NameBars.of("N0.US", _frame(), ())]
    last = pd.Timestamp(names[0].timestamps[-1]).date()
    late = date.fromordinal(last.toordinal() + STALE_DAYS + 3).isoformat()
    on_time = date.fromordinal(last.toordinal() + 3).isoformat()
    stale = block_values(ValuesRequest(dip(), names, "N0.US", day=late))
    assert _value(stale, "rsi")["reason"] == "stale"
    assert _value(stale, "rsi")["chart"], "the chart still shows the days that had prices"
    fresh = block_values(ValuesRequest(dip(), names, "N0.US", day=on_time))
    assert _value(fresh, "rsi")["reason"] is None


def test_not_a_member_when_the_strategy_could_not_choose_the_stock() -> None:
    names = [NameBars.of("N0.US", _frame(), ()), NameBars.of("N1.US", _frame(seed=4), ())]
    members = frozenset({"N1.US"})
    answer = block_values(ValuesRequest(dip(), names, "N0.US", members=members))
    assert _value(answer, "buy")["reason"] == "not_member"
    assert _value(answer, "rsi")["reason"] is None, "its own measures still show"
    inside = block_values(ValuesRequest(dip(), names, "N1.US", members=members))
    assert _value(inside, "buy")["reason"] is None


def test_not_published_when_no_report_was_out_by_the_day() -> None:
    names = [NameBars.of("N0.US", _frame(), ())]
    answer = block_values(ValuesRequest(_with_figure(), names, "N0.US"))
    assert _value(answer, "roe")["reason"] == "not_published"


# ---- REQ-FLOW-TIME-5: when it decides and when it trades -----------------------------


def test_a_daily_flow_decides_after_the_close_and_trades_at_the_next_open() -> None:
    assert TEST_FILLS == "next_open"
    words = clock_words("1d")
    assert words.en == "Decides after the close, trades at the next open."
    assert words.el and words.el != words.en
    assert clock_words("1h").en == (
        "Decides when each candle closes, trades at the open of the next one."
    )


def test_a_paper_portfolio_that_fills_at_the_close_is_said_apart() -> None:
    words = clock_words("1d", "close")
    assert "test trades at the next open" in words.en and "paper portfolio" in words.en
    assert clock_words("1h", "close").en != clock_words("1h").en
