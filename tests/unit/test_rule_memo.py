"""The rule indicator memo answers bit for bit what the per-bar path does
(performance plan row 5): windows, indicators, both Studio templates, splits
and dividends, the replay of a held position, and no look-ahead."""

from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

from stonks.core.interval import Interval
from stonks.core.types import Portfolio
from stonks.store.pit import PitSession
from stonks.strategies._common import BarCache
from stonks.strategies.rule_based import RuleStrategy
from stonks.strategies.rules import TEMPLATES
from stonks.strategies.rules.indicators import (
    compute_indicator,
    compute_windows,
    indicator_columns,
)
from stonks.strategies.rules.sample import SampleLake, synthetic_bars
from stonks.strategies.rules.spec import validate_spec

DAY = Interval.parse("1d")


class _ActionsLake(SampleLake):
    """A sample lake with splits and dividends."""

    def __init__(self, frames, actions: pd.DataFrame) -> None:
        super().__init__(frames)
        self._actions = actions

    def get_corporate_actions(self, tickers):
        return self._actions[self._actions["ticker"].isin(tickers)].reset_index(drop=True)


def _lake(n: int = 420) -> _ActionsLake:
    frames = {f"T{i}": synthetic_bars(n, seed=i + 3) for i in range(4)}
    stamps = frames["T0"]["timestamp"]
    # T0 splits 2:1 and pays dividends, T1 pays dividends, T2 has an adj_close
    # trail of its own, T3 has nothing: every adjustment path is covered
    actions = pd.DataFrame(
        [
            ("T0", stamps.iloc[260].date(), "split", 2.0),
            ("T0", stamps.iloc[150].date(), "dividend", 0.8),
            ("T0", stamps.iloc[330].date(), "dividend", 0.4),
            ("T1", stamps.iloc[240].date(), "dividend", 1.1),
            ("T1", stamps.iloc[300].date(), "split", 3.0),
        ],
        columns=["ticker", "ex_date", "kind", "value"],
    )
    t2 = frames["T2"]
    frames["T2"] = t2.assign(adj_close=t2["close"] * np.linspace(0.9, 1.0, len(t2)))
    return _ActionsLake(frames, actions)


def _dates(lake: SampleLake, ticker: str = "T0") -> list:
    return [t.to_pydatetime() for t in lake._frames[ticker]["timestamp"]]


# ---- indicators over many windows --------------------------------------------


ALL_KINDS = [
    {"id": "c", "kind": "close"},
    {"id": "v", "kind": "volume"},
    {"id": "s", "kind": "sma", "period": 7},
    {"id": "so", "kind": "sma", "period": 5, "source": "open"},
    {"id": "e", "kind": "ema", "period": 6},
    {"id": "r", "kind": "rsi", "period": 3},
    {"id": "roc", "kind": "roc", "period": 4},
    {"id": "z", "kind": "zscore", "period": 5},
    {"id": "a", "kind": "atr", "period": 4},
    {"id": "dh", "kind": "donchian_high", "period": 6},
    {"id": "dl", "kind": "donchian_low", "period": 6},
    {"id": "er", "kind": "efficiency_ratio", "period": 5},
    {"id": "k", "kind": "kama", "period": 4, "fast": 2, "slow": 6},
]


def _all_kinds_spec() -> dict:
    return {
        "version": 1,
        "name": "every kind",
        "indicators": ALL_KINDS,
        "entry": {
            "type": "all",
            "conditions": [
                {
                    "type": "compare",
                    "left": {"type": "indicator", "id": ind["id"]},
                    "op": ">",
                    "right": {"type": "constant", "value": -1e9},
                }
                for ind in ALL_KINDS
            ],
        },
        "rank": {"by": "c"},
        "sizing": {"max_positions": 2, "allocation": 1.0},
    }


@pytest.mark.parametrize("kind", [k["kind"] for k in ALL_KINDS])
def test_compute_windows_matches_one_window_at_a_time(kind):
    spec = validate_spec(_all_kinds_spec())
    (ind,) = [i for i in spec.indicators if i.kind == kind][:1]
    rng = np.random.default_rng(7)
    bars = synthetic_bars(120, seed=11)
    bars.loc[rng.choice(120, 6, replace=False), "close"] = np.nan  # gaps
    bars.loc[40:46, ["high", "low", "close", "open"]] = 50.0  # a flat stretch
    n, ends = 30, np.arange(30, 121)
    rows = ends[None, :] - n + np.arange(n)[:, None]
    columns = {c: bars[c].to_numpy(dtype=float)[rows] for c in indicator_columns(ind)}
    got = compute_windows(ind, columns)
    for j, end in enumerate(ends):
        window = bars.iloc[end - n : end].reset_index(drop=True)
        want = compute_indicator(ind, window).to_numpy(dtype=float)
        np.testing.assert_array_equal(got[:, j], want, err_msg=f"{kind} window {j}")


# ---- adjusted windows ---------------------------------------------------------


@pytest.mark.parametrize("ticker", ["T0", "T1", "T2", "T3"])
def test_adjusted_windows_match_as_of_reads(ticker):
    lake = _lake()
    cache = BarCache(lake)
    dates = _dates(lake, ticker)
    n = 25
    cols = ["open", "high", "low", "close", "volume"]
    ends = np.arange(n, len(dates) + 1)
    got = cache.adjusted_windows(ticker, DAY, ends, n, cols)
    for j, end in enumerate(ends):
        as_of = dates[end - 1]
        assert cache.bar_count(ticker, DAY, as_of) == end
        _, want = cache.last_n_arrays(ticker, DAY, as_of, n, cols)
        for c in cols:
            np.testing.assert_array_equal(got[c][:, j], want[c])
        frame = cache.last_n_bars(ticker, DAY, as_of, n)
        for c in cols:
            np.testing.assert_array_equal(got[c][:, j], frame[c].to_numpy(dtype=float))


def test_adjusted_windows_to_a_later_anchor_match_one_long_read():
    lake = _lake()
    cache = BarCache(lake)
    dates = _dates(lake)
    as_of, n = dates[-1], 20
    long = cache.last_n_bars("T0", DAY, as_of, 300)
    end = cache.bar_count("T0", DAY, as_of)
    ends = np.arange(end - 280, end + 1)
    got = cache.adjusted_windows(
        "T0", DAY, ends, n, ["close", "volume"], np.full(ends.shape, end - 1)
    )
    for j, e in enumerate(ends):
        rows = long.iloc[e - end + 300 - n : e - end + 300]
        np.testing.assert_array_equal(got["close"][:, j], rows["close"].to_numpy(dtype=float))
        np.testing.assert_array_equal(got["volume"][:, j], rows["volume"].to_numpy(dtype=float))


def test_a_clamped_cache_never_hands_out_a_window_past_its_cutoff():
    lake = _lake()
    dates = _dates(lake)
    session = PitSession(lake)
    view = session.at(dates[200])
    from stonks.strategies._common import LakeBarCaches

    cache = LakeBarCaches().for_lake(view)
    limit = cache.bar_limit("T0", DAY)
    assert limit == cache.bar_count("T0", DAY, dates[200]) == 201
    with pytest.raises(ValueError):
        cache.adjusted_windows("T0", DAY, np.array([limit + 1]), 10, ["close"])
    assert cache.unclamped.bar_limit("T0", DAY) == len(dates)


# ---- the strategy: memo against the per-bar path ----------------------------


class _Memo(RuleStrategy):
    """Reads its windows from the memo: a rule whose measures all have a
    whole-series form takes that first (``tests/unit/test_rule_series.py``)."""

    use_whole_series = False


def _pair(spec) -> tuple[RuleStrategy, RuleStrategy]:
    memo = _Memo({"spec": spec})
    plain = _Memo({"spec": spec})
    plain._memo = None
    return memo, plain


def _same(a, b) -> bool:
    if a is None or b is None:
        return a is b
    return a == b or (math.isnan(a) and math.isnan(b))


SPECS = {
    **{
        name: t.spec for name, t in TEMPLATES.items() if not validate_spec(t.spec).uses_fundamentals
    },
    "every_kind": _all_kinds_spec(),
}


@pytest.mark.parametrize("name", sorted(SPECS))
@pytest.mark.parametrize("pit", [False, True], ids=["lake", "pit"])
def test_estimates_are_bit_identical_with_and_without_the_memo(name, pit):
    lake = _lake()
    memo, plain = _pair(SPECS[name])
    session = PitSession(lake) if pit else None
    hits = 0
    for as_of in _dates(lake)[150:]:
        seen = session.at(as_of) if session is not None else lake
        for ticker in lake.tickers:
            a = memo.estimate_return(ticker, as_of, seen)
            b = plain.estimate_return(ticker, as_of, seen)
            assert _same(a, b), (name, ticker, as_of, a, b)
            hits += a is not None
            assert memo._evals.get(ticker) == plain._evals.get(ticker)
    assert hits > 0 or name == "every_kind"


def test_both_studio_templates_are_covered():
    assert {"sma_trend_following", "rsi_mean_reversion"} <= set(SPECS)


@pytest.mark.parametrize("name", ["sma_trend_following", "rsi_mean_reversion"])
def test_replayed_entry_and_trail_are_identical(name):
    spec = dict(TEMPLATES[name].spec)
    spec["risk"] = {
        "stop_loss_pct": 0.5,
        "trailing_stop_vol_multiple": 3.0,
        "trailing_stop_period": 20,
    }
    lake = _lake()
    dates = _dates(lake)
    for at in (dates[300], dates[380], dates[-1]):
        memo, plain = _pair(spec)
        for s in (memo, plain):
            for ticker in lake.tickers:
                s.estimate_return(ticker, at, lake)
            held = Portfolio(cash=0.0, positions=dict.fromkeys(lake.tickers, 10.0))
            prices = {t: float(lake._frames[t]["close"].iloc[-1]) for t in lake.tickers}
            s.decide([(1.0, t) for t in lake.tickers], held, prices, at)
        assert memo._entry_refs == plain._entry_refs
        assert memo._trails == plain._trails


@pytest.mark.parametrize("strategy_cls", [RuleStrategy, _Memo], ids=["series", "memo"])
def test_future_bars_do_not_change_a_decision(strategy_cls):
    """P12: the memo and the whole series work bars out ahead of a decision,
    so a decision must answer the same when every later bar is replaced."""
    lake = _lake()
    dates = _dates(lake)
    cut = 300
    later = {
        t: f.assign(
            close=np.where(np.arange(len(f)) > cut, f["close"] * 3.0, f["close"]),
            high=np.where(np.arange(len(f)) > cut, f["high"] * 3.0, f["high"]),
        )
        for t, f in lake._frames.items()
    }
    other = _ActionsLake(later, lake._actions)
    for name in ("sma_trend_following", "rsi_mean_reversion"):
        a = strategy_cls({"spec": TEMPLATES[name].spec})
        b = strategy_cls({"spec": TEMPLATES[name].spec})
        sa, sb = PitSession(lake), PitSession(other)
        for as_of in dates[200 : cut + 1]:
            for ticker in lake.tickers:
                ra = a.estimate_return(ticker, as_of, sa.at(as_of))
                rb = b.estimate_return(ticker, as_of, sb.at(as_of))
                assert _same(ra, rb), (name, ticker, as_of)


def test_memo_computes_each_window_once_per_run():
    lake = _lake()
    strategy = _Memo({"spec": TEMPLATES["rsi_mean_reversion"].spec})
    calls = 0
    real = strategy._memo._compute

    def counting(*args, **kwargs):
        nonlocal calls
        calls += 1
        return real(*args, **kwargs)

    strategy._memo._compute = counting
    session = PitSession(lake)
    for as_of in _dates(lake)[210:400]:
        strategy.estimate_return("T3", as_of, session.at(as_of))
    assert calls == 1  # 190 decisions inside one chunk


@pytest.mark.parametrize("name", ["sma_trend_following", "rsi_mean_reversion"])
def test_replay_after_a_walk_keys_on_the_adjustment_factor(name):
    """A walk fills the memo with windows adjusted as of their own last bar.
    A replay later reads the same windows adjusted as of today, so a split or
    a dividend in between must not hand back the walk's values."""
    lake = _lake()
    dates = _dates(lake)
    at = dates[400]
    memo, plain = _pair({**TEMPLATES[name].spec, "risk": {"stop_loss_pct": 0.5}})
    for s in (memo, plain):
        for as_of in dates[150:400]:
            for ticker in lake.tickers:
                s.estimate_return(ticker, as_of, lake)
        for ticker in lake.tickers:
            s.estimate_return(ticker, at, lake)
        held = Portfolio(cash=0.0, positions=dict.fromkeys(lake.tickers, 10.0))
        prices = {t: float(lake._frames[t]["close"].iloc[400]) for t in lake.tickers}
        s.decide([(1.0, t) for t in lake.tickers], held, prices, at)
    assert memo._entry_refs == plain._entry_refs
    assert memo._trails == plain._trails
    assert memo._entry_refs  # the replay found a signal run to rebuild


@pytest.mark.parametrize("ticker", ["T0", "T1", "T2", "T3"])
def test_memo_windows_to_a_later_anchor_match_snapshot(ticker):
    """Each replay window read from the memo equals ``snapshot`` over the
    same rows of one long read, also after a walk filled the memo with the
    same windows on an older adjustment basis."""
    from stonks.strategies.rules.interpreter import snapshot

    lake = _lake()
    dates = _dates(lake, ticker)
    strategy = _Memo({"spec": TEMPLATES["rsi_mean_reversion"].spec})
    window = strategy._window
    for as_of in dates[window:]:
        strategy.estimate_return(ticker, as_of, lake)
    cache = strategy._bar_caches.for_lake(lake)
    at = dates[-1]
    end = cache.bar_count(ticker, DAY, at)
    long = cache.last_n_bars(ticker, DAY, at, end)
    ends = list(range(window, end + 1))
    got = strategy._memo.windows(cache, lake, ticker, DAY, ends, anchor=end - 1)
    for e, values in zip(ends, got, strict=True):
        want = snapshot(strategy.spec, long.iloc[e - window : e])
        assert values == want, (ticker, e)


@pytest.mark.parametrize("name", ["sma_trend_following", "rsi_mean_reversion"])
def test_a_first_decision_works_no_later_window_out(name):
    """A rule with a whole series reads one window at a name's first
    decision, so the trading run never pays for windows nobody asks for."""
    lake = _lake()
    strategy = RuleStrategy({"spec": TEMPLATES[name].spec})
    plain = _pair(TEMPLATES[name].spec)[1]
    asked = []
    strategy._memo.values = lambda *args: asked.append(args)
    at = _dates(lake)[300]
    for ticker in lake.tickers:
        assert _same(
            strategy.estimate_return(ticker, at, lake), plain.estimate_return(ticker, at, lake)
        )
    assert asked == []
