"""Whole-series forms give the backtest's value at every bar (REQ-FLOW-LIVE-4,
REQ-FLOW-LIVE-13).

The reference is the path a backtest and the trading run take: the bar
cache's window of the last ``window`` bars, adjusted as of the decision bar,
then :func:`snapshot` and :func:`evaluate`. Bars come with splits, a
dividend, gaps in the dates and missing values.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from stonks.core.corporate_actions import Dividend, Split
from stonks.core.types import Portfolio
from stonks.strategies._common import _Series
from stonks.strategies.flow import block_registry
from stonks.strategies.flow.measure import Measure
from stonks.strategies.rule_based import RuleStrategy
from stonks.strategies.rules.indicators import compute_indicator, required_bars
from stonks.strategies.rules.interpreter import evaluate, snapshot, window_size
from stonks.strategies.rules.sample import SampleLake, synthetic_bars
from stonks.strategies.rules.series import (
    WIDE_FORMS,
    NameBars,
    _rolling,
    _smoothed,
    has_whole_series,
    measure_series,
    rule_series,
)
from stonks.strategies.rules.spec import FundamentalIndicator, validate_spec

GOLDEN = Path(__file__).parent / "flow" / "golden_specs.jsonl"


def _bars(n: int, seed: int, *, holes: bool = True) -> tuple[pd.DataFrame, list[Any]]:
    """A random walk with gaps in the dates, a 4:1 split, a 1:2 reverse
    split, a dividend and a few missing volumes."""
    rng = np.random.default_rng(seed)
    days = pd.bdate_range("2021-01-04", periods=int(n * 1.3))
    keep = np.sort(rng.choice(len(days), size=n, replace=False)) if holes else np.arange(n)
    stamps = days[keep]
    closes = 50.0 * np.exp(np.cumsum(rng.normal(0.0003, 0.02, n)))
    first, second = n // 3, 2 * n // 3
    closes[first:] /= 4.0  # the raw quotes drop at a 4:1 split
    closes[second:] *= 2.0  # and rise at a 1:2 reverse split
    spread = closes * rng.uniform(0.002, 0.03, n)
    volume = rng.integers(1_000, 90_000, n).astype(float)
    if holes:
        volume[rng.choice(n, size=max(1, n // 40), replace=False)] = np.nan
    frame = pd.DataFrame(
        {
            "timestamp": stamps,
            "open": closes * (1 + rng.normal(0, 0.004, n)),
            "high": closes + spread,
            "low": closes - spread,
            "close": closes,
            "volume": volume,
        }
    )
    events = [
        Split("X", stamps[first].date(), 4.0),
        Split("X", stamps[second].date(), 0.5),
        Dividend("X", stamps[n // 2].date(), float(closes[n // 2 - 1]) * 0.01),
    ]
    return frame, events


def _windows(frame: pd.DataFrame, events: list[Any], window: int) -> list[pd.DataFrame]:
    """What the bar cache hands the backtest at each bar."""
    series = _Series(frame, tuple(events))
    return [series.rows(max(0, i + 1 - window), i + 1, "adjusted") for i in range(len(frame))]


def _expected(ind: Any, rows: pd.DataFrame) -> tuple[float, float]:
    if len(rows) < required_bars(ind):
        return math.nan, math.nan
    s = compute_indicator(ind, rows)
    return (float(s.iloc[-2]) if len(s) >= 2 else math.nan), float(s.iloc[-1])


def _same(a: float, b: float) -> bool:
    return (math.isnan(a) and math.isnan(b)) or a == b


def _measure_blocks() -> list[Measure]:
    return [b for b in block_registry().values() if isinstance(b, Measure)]


def _indicator(block: Measure, **settings: Any) -> Any:
    made = block.Settings.model_validate({**block.Settings().model_dump(), **settings})
    spec = validate_spec(
        {
            "version": 1,
            "indicators": [{"id": "m", **block.indicator(made)}],  # type: ignore[dict-item]
            "entry": {
                "type": "compare",
                "left": {"type": "indicator", "id": "m"},
                "op": ">",
                "right": {"type": "constant", "value": 0},
            },
            "rank": {"by": "m"},
        }
    )
    return spec.indicators[0]


@pytest.mark.parametrize("block", _measure_blocks(), ids=lambda b: b.kind)
def test_every_measure_block_has_a_whole_series_form(block: Measure) -> None:
    assert has_whole_series(_indicator(block)), f"{block.kind} ships without a whole-series form"


@pytest.mark.parametrize("block", _measure_blocks(), ids=lambda b: b.kind)
@pytest.mark.parametrize("window_extra", [0, 37])
def test_a_measure_gives_the_backtests_value_at_every_bar(
    block: Measure, window_extra: int
) -> None:
    ind = _indicator(block)
    if isinstance(ind, FundamentalIndicator):
        pytest.skip("tests/unit/test_company_series.py proves the company figures")
    frame, events = _bars(260, seed=len(block.kind) + window_extra)
    window = required_bars(ind) + 1 + window_extra
    pair = measure_series(ind, NameBars.of("X", frame, events), window)
    assert pair is not None
    for i, rows in enumerate(_windows(frame, events, window)):
        prev, cur = _expected(ind, rows)
        assert _same(pair.current[i], cur), (block.kind, i, pair.current[i], cur)
        assert _same(pair.previous[i], prev), (block.kind, i, pair.previous[i], prev)


@pytest.mark.parametrize(
    "spec",
    [
        {"kind": "ema", "period": 30, "source": "close"},
        {"kind": "rsi", "period": 9},
        {"kind": "kama", "period": 7, "fast": 3, "slow": 20},
        {"kind": "zscore", "period": 12, "source": "volume"},
        {"kind": "atr", "period": 5},
        {"kind": "sma", "period": 3, "source": "high"},
    ],
    ids=lambda s: s["kind"],
)
def test_a_start_later_in_the_history_gives_the_same_values(spec: dict[str, Any]) -> None:
    ind = _indicator_from(spec)
    frame, events = _bars(300, seed=5)
    bars = NameBars.of("X", frame, events)
    window = required_bars(ind) + 1
    whole = measure_series(ind, bars, window)
    tail = measure_series(ind, bars, window, start=200)
    assert whole is not None and tail is not None
    assert np.array_equal(whole.current[200:], tail.current, equal_nan=True)
    assert np.array_equal(whole.previous[200:], tail.previous, equal_nan=True)


def _indicator_from(raw: dict[str, Any]) -> Any:
    return validate_spec(
        {
            "version": 1,
            "indicators": [{"id": "m", **raw}],
            "entry": {
                "type": "compare",
                "left": {"type": "indicator", "id": "m"},
                "op": ">",
                "right": {"type": "constant", "value": 0},
            },
            "rank": {"by": "m"},
        }
    ).indicators[0]


@pytest.mark.parametrize("how", ["mean", "std", "max", "min"])
def test_one_rolling_pass_gives_the_numbers_of_a_pass_per_column(how: Any) -> None:
    rng = np.random.default_rng(3)
    for trial in range(25):
        rows, cols = int(rng.integers(2, 200)), int(rng.integers(1, 120))
        steps = np.cumsum(rng.normal(0, 0.02, (rows, cols)), axis=0)
        values = 50 * np.exp(steps) * rng.choice([1.0, 1e-3, 1e6])
        if trial % 3 == 0:
            values[rng.random(values.shape) < 0.05] = np.nan
        if trial % 4 == 0:  # windows shorter than the others are padded at the top
            values[: rows // 2, : cols // 2] = np.nan
        if trial % 5 == 0:
            values[:, 0] = 7.0
        frame, period = pd.DataFrame(values), int(rng.integers(1, rows + 1))
        each = getattr(frame.rolling(period, min_periods=period), how)()
        np.testing.assert_array_equal(_rolling(frame, period, how).to_numpy(), each.to_numpy())


def test_one_smoothing_pass_gives_the_numbers_of_pandas() -> None:
    rng = np.random.default_rng(4)
    for trial in range(40):
        rows, cols = int(rng.integers(1, 200)), int(rng.integers(1, 80))
        values = np.abs(rng.normal(0, 1, (rows, cols))) * rng.choice([1.0, 1e-3, 1e6])
        if trial % 2 == 0:  # many zeros, as gains and losses have
            values = np.where(rng.random(values.shape) < 0.5, 0.0, values)
        if trial % 3 == 0:  # windows that start at different rows
            values[np.arange(rows)[:, None] < rng.integers(0, rows + 1, cols)] = np.nan
        if trial % 7 == 0:  # gaps between numbers
            values[rng.random(values.shape) < 0.05] = np.nan
        if trial % 5 == 0:
            values[:, 0] = 7.0
        frame, period = pd.DataFrame(values), int(rng.integers(1, 60))
        for com in ((period - 1) / 2, (1 - 1 / period) / (1 / period)):
            pandas = frame.ewm(com=com, adjust=False, min_periods=period).mean()
            np.testing.assert_array_equal(_smoothed(values, period, com=com), pandas.to_numpy())


def test_every_whole_series_form_belongs_to_a_block() -> None:
    kinds = set()
    for block in _measure_blocks():
        kinds.add(type(_indicator(block)))
    assert set(WIDE_FORMS) <= kinds


def _golden() -> list[dict[str, Any]]:
    specs = [json.loads(line)["spec"] for line in GOLDEN.read_text(encoding="utf-8").splitlines()]
    return [s for s in specs if not validate_spec(s).uses_fundamentals]


@settings(max_examples=25, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(index=st.integers(min_value=0, max_value=10_000), seed=st.integers(0, 2**16))
def test_a_rule_says_buy_exactly_where_the_backtest_does(index: int, seed: int) -> None:
    golden = _golden()
    spec = validate_spec(golden[index % len(golden)])
    frame, events = _bars(180, seed=seed)
    series = rule_series(spec, NameBars.of("X", frame, events))
    window = window_size(spec)
    for i, rows in enumerate(_windows(frame, events, window)):
        values = snapshot(spec, rows)
        if values is None:
            assert not series.ready[i]
            assert not series.buy[i]
            continue
        assert series.ready[i]
        entry = evaluate(spec.entry, values)
        exit_ = spec.exit is not None and evaluate(spec.exit, values)
        assert (series.entry[i] == 1.0) == entry, i
        if series.exit is not None:
            assert (series.exit[i] == 1.0) == exit_, i
        rank = values[spec.rank.by][1]
        assert bool(series.buy[i]) == (entry and not exit_ and not math.isnan(rank)), i


def test_a_rule_without_the_company_reports_never_buys() -> None:
    """The figure is unknown, so the rule is, and an unknown never buys."""
    spec = validate_spec(
        {
            "version": 1,
            "indicators": [{"id": "ey", "kind": "earnings_yield"}, {"id": "c", "kind": "close"}],
            "entry": {
                "type": "compare",
                "left": {"type": "indicator", "id": "ey"},
                "op": ">",
                "right": {"type": "constant", "value": 0.05},
            },
            "rank": {"by": "c"},
        }
    )
    frame, events = _bars(60, seed=1)
    series = rule_series(spec, NameBars.of("X", frame, events))
    assert np.isnan(series.values["ey"].current).all()
    assert np.isnan(series.entry).all()
    assert not series.buy.any()


class _BarByBar(RuleStrategy):
    """Every window worked out on its own, without the memo either."""

    use_whole_series = False

    def __init__(self, params: Any) -> None:
        super().__init__(params)
        self._memo = None


def _orders_of(strategy_cls: type[RuleStrategy], spec: dict[str, Any], frames: dict) -> list:
    """Every score and order of a simple daily run over ``frames``."""
    strategy = strategy_cls({"spec": spec})
    lake = SampleLake(frames)
    cash, positions = 100_000.0, {}
    seen: list[Any] = []
    stamps = next(iter(frames.values()))["timestamp"]
    for ts in stamps.iloc[40:]:
        at = ts.to_pydatetime()
        picks = []
        for ticker in frames:
            score = strategy.estimate_return(ticker, at, lake)
            seen.append(score)
            if score is not None:
                picks.append((score, ticker))
        prices = {t: float(f.loc[f["timestamp"] == ts, "close"].iloc[0]) for t, f in frames.items()}
        orders = strategy.decide(
            sorted(picks, reverse=True), Portfolio(cash=cash, positions=dict(positions)), prices, at
        )
        for o in orders:
            sign = 1 if o.side == "buy" else -1
            positions[o.ticker] = positions.get(o.ticker, 0.0) + sign * o.quantity
            cash -= sign * o.quantity * prices[o.ticker]
        seen.append([(o.side, o.ticker, round(o.quantity, 9)) for o in orders])
    return seen


@pytest.mark.parametrize("index", range(0, 60, 7))
def test_a_run_trades_the_same_with_and_without_the_whole_series(index: int) -> None:
    golden = _golden()
    spec = golden[index % len(golden)]
    frames = {f"T{i}": synthetic_bars(160, seed=i + index) for i in range(4)}
    for f in frames.values():
        f["adj_close"] = f["close"]
    spec = {**spec, "universe": {"asset_classes": ["equity"]}}
    assert _orders_of(RuleStrategy, spec, frames) == _orders_of(_BarByBar, spec, frames)


def _counting(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """The ``start`` of every whole series the strategy builds."""
    import stonks.strategies.rule_based as rule_based

    starts: list[int] = []
    real = rule_based.rule_series

    def counted(spec: Any, bars: Any, **kwargs: Any) -> Any:
        starts.append(kwargs.get("start", 0))
        return real(spec, bars, **kwargs)

    monkeypatch.setattr(rule_based, "rule_series", counted)
    return starts


def test_a_single_decision_reads_only_its_window(monkeypatch: pytest.MonkeyPatch) -> None:
    """The trading run decides once per name: working the rule out over the
    whole history for that would cost hundreds of times more."""
    starts = _counting(monkeypatch)
    spec = {**_golden()[0], "universe": {"asset_classes": ["equity"]}}
    frames = {f"T{i}": synthetic_bars(300, seed=i) for i in range(3)}
    lake = SampleLake(frames)
    at = frames["T0"]["timestamp"].iloc[-1].to_pydatetime()
    whole = [RuleStrategy({"spec": spec}).estimate_return(t, at, lake) for t in frames]
    window = [_BarByBar({"spec": spec}).estimate_return(t, at, lake) for t in frames]
    assert whole == window
    assert starts == []


def test_a_run_builds_the_series_from_where_it_starts(monkeypatch: pytest.MonkeyPatch) -> None:
    """A backtest over the last bars of a long history never works out the
    bars before its first decision."""
    starts = _counting(monkeypatch)
    spec = {**_golden()[0], "universe": {"asset_classes": ["equity"]}}
    frames = {"T0": synthetic_bars(400, seed=3)}
    lake = SampleLake(frames)
    strategy, plain = RuleStrategy({"spec": spec}), _BarByBar({"spec": spec})
    for ts in frames["T0"]["timestamp"].iloc[300:]:
        at = ts.to_pydatetime()
        assert strategy.estimate_return("T0", at, lake) == plain.estimate_return("T0", at, lake)
    assert len(starts) == 1
    assert starts[0] >= 300
    # an earlier day than the series covers still gets the window's answer
    early = frames["T0"]["timestamp"].iloc[120].to_pydatetime()
    assert strategy.estimate_return("T0", early, lake) == plain.estimate_return("T0", early, lake)
