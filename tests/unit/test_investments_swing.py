"""The ``investments_swing`` strategy (docs/strategies/investments-swing.md):
the three entry branches, the exits, the entry context and the sizing."""

from __future__ import annotations

import math
from dataclasses import replace
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from stonks.core.types import Portfolio
from stonks.lab.catalog import strategy_catalog
from stonks.store.lake import DuckDBLake
from stonks.strategies.base import strategy_metadata
from stonks.strategies.examples import investments_swing as swing
from stonks.strategies.examples._swing_context import Regime, context_tickers
from stonks.strategies.examples.investments_swing import (
    Entry,
    InvestmentsSwing,
    position_shares,
)

END = date(2025, 6, 30)  # a Monday


def _strategy(**params) -> InvestmentsSwing:
    """These tests pin the classic rules: the full playbook extension's
    rules are off (``rule_preset=classic``, design 7)."""
    return InvestmentsSwing({"rule_preset": "classic", **params})


def _with_dates(frame: pd.DataFrame, end: date = END) -> pd.DataFrame:
    frame = frame.copy()
    frame.index = pd.bdate_range(end=end, periods=len(frame))
    return frame


def _frame(closes, highs, lows, vols) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "close": np.asarray(closes, dtype=float),
            "high": np.asarray(highs, dtype=float),
            "low": np.asarray(lows, dtype=float),
            "volume": np.asarray(vols, dtype=float),
        }
    )


# ---- built series ----------------------------------------------------------------


def _breakout_bars(
    signal_close: float = 101.0,
    signal_volume: float = 2.4e6,
    *,
    trend: tuple[float, float] = (50.0, 100.0),
    after: tuple[float, ...] = (),
) -> pd.DataFrame:
    """A year-long uptrend, a 35 bar base that contracts in three thirds
    (pivot 100, low 76, last third 96 to 99 on drying volume), then the
    signal bar and optional bars after it."""
    trend_n = 290
    closes = list(trend[0] * np.exp(np.linspace(0, np.log(trend[1] / trend[0]), trend_n)))
    highs = [c * 1.005 for c in closes]
    lows = [c * 0.995 for c in closes]
    vols = [1e6] * trend_n
    for lo, hi, n, vol in (
        (76.0, 99.0, 12, 0.9e6),
        (86.0, 98.0, 12, 0.8e6),
        (96.0, 99.0, 11, 0.5e6),
    ):
        for k in range(n):
            c = hi - 0.5 if k % 2 == 0 else lo + 0.5
            closes.append(c)
            highs.append(hi if k % 2 == 0 else c + 0.3)
            lows.append(lo if k % 2 == 1 else c - 0.3)
            vols.append(vol)
    highs[trend_n] = 100.0
    closes.append(signal_close)
    highs.append(signal_close + 0.5)
    lows.append(98.5)
    vols.append(signal_volume)
    for c in after:
        closes.append(c)
        highs.append(c + 0.5)
        lows.append(c - 0.5)
        vols.append(1e6)
    return _with_dates(_frame(closes, highs, lows, vols))


def _range_bars(signal_close: float = 52.5, signal_volume: float = 2.5e6) -> pd.DataFrame:
    """A 46 to 52 triangle wave with a ten bar period, then a breakout."""
    wave = np.array([46, 47.2, 48.4, 49.6, 50.8, 52, 50.8, 49.6, 48.4, 47.2], dtype=float)
    closes = list(np.resize(wave, 299))
    highs = [c + 0.1 for c in closes]
    lows = [c - 0.1 for c in closes]
    vols = [1e6] * 299
    closes.append(signal_close)
    highs.append(signal_close + 0.2)
    lows.append(51.5)
    vols.append(signal_volume)
    return _with_dates(_frame(closes, highs, lows, vols))


def _rebound_bars(trigger_close: float = 87.0, before_trigger: float = 85.7) -> pd.DataFrame:
    """Flat at 100, a slide to 85.5, a turn (the gate bar, high 86.4, low
    85.0) and a close above the gate bar's high."""
    closes = [100.0] * 288 + [98, 96, 94, 92, 90, 88, 86.5, 85.5, before_trigger]
    highs = [c + 0.3 for c in closes]
    lows = [c - 0.3 for c in closes]
    highs[-1], lows[-1] = 86.4, 85.0
    closes.append(trigger_close)
    highs.append(trigger_close + 0.3)
    lows.append(85.8)
    return _with_dates(_frame(closes, highs, lows, [1e6] * len(closes)))


def _index(bars: pd.DataFrame, path: np.ndarray | None = None) -> pd.Series:
    values = np.full(len(bars), 100.0) if path is None else path
    return pd.Series(values, index=bars.index, dtype=float)


def _last_entry(strategy: InvestmentsSwing, bars: pd.DataFrame, index=None) -> Entry | None:
    return strategy.scan_entries(bars, _index(bars) if index is None else index)[-1]


# ---- breakout ----------------------------------------------------------------------


def test_breakout_triggers_with_structural_stop_and_measured_move():
    entry = _last_entry(_strategy(setups="breakout"), _breakout_bars())
    assert entry is not None
    assert entry.branch == "breakout"
    assert entry.entry == 101.0
    assert entry.stop == 96.0  # the low of the last contraction third
    assert entry.pivot == 100.0
    assert entry.target == 124.0  # pivot plus base height (100 - 76)


def test_breakout_needs_volume():
    assert _last_entry(_strategy(setups="breakout"), _breakout_bars(signal_volume=0.8e6)) is None


def test_breakout_rejects_an_extended_close():
    assert _last_entry(_strategy(setups="breakout"), _breakout_bars(signal_close=106.0)) is None


def test_breakout_needs_the_trend_template():
    falling = _breakout_bars(trend=(160.0, 100.0))
    assert _last_entry(_strategy(setups="breakout"), falling) is None
    loose = _strategy(setups="breakout", require_trend_template=False, require_rs_high=False)
    assert _last_entry(loose, falling) is not None


def test_breakout_needs_the_rs_line_high():
    bars = _breakout_bars()
    path = np.full(len(bars), 100.0)
    path[-36:] = np.linspace(100.0, 135.0, 36)  # the index runs away during the base
    index = _index(bars, path)
    assert _last_entry(_strategy(setups="breakout"), bars, index) is None
    loose = _strategy(setups="breakout", require_rs_high=False)
    assert _last_entry(loose, bars, index) is not None


def test_breakout_without_index_data_fails_the_rs_check():
    bars = _breakout_bars()
    assert _strategy(setups="breakout").scan_entries(bars, None)[-1] is None


def test_min_rr_rejects():
    # reward 23, risk 5: 4.6R
    assert _last_entry(_strategy(setups="breakout", min_rr=4.0), _breakout_bars()) is not None
    assert _last_entry(_strategy(setups="breakout", min_rr=5.0), _breakout_bars()) is None


# ---- range breakout -----------------------------------------------------------------


def test_range_breakout_triggers_with_atr_stop():
    bars = _range_bars()
    entry = _last_entry(_strategy(setups="range_breakout"), bars)
    assert entry is not None
    assert entry.branch == "range_breakout"
    assert entry.pivot == pytest.approx(52.1)
    assert entry.target == pytest.approx(52.1 + (52.1 - 45.9))
    tr = np.maximum(
        bars["high"] - bars["low"],
        np.maximum(
            abs(bars["high"] - bars["close"].shift()), abs(bars["low"] - bars["close"].shift())
        ),
    )
    atr14 = float(tr.iloc[-14:].mean())
    assert entry.stop == pytest.approx(max(45.9, 52.1 - 1.5 * atr14))
    assert entry.stop > 45.9  # never the range bottom by default


def test_range_breakout_needs_a_tight_range_and_touches():
    bars = _range_bars()
    assert _last_entry(_strategy(setups="range_breakout", max_range_height=0.10), bars) is None
    assert _last_entry(_strategy(setups="range_breakout", min_touches=3), bars) is None
    assert _last_entry(_strategy(setups="range_breakout"), _range_bars(signal_volume=1e6)) is None


# ---- oversold rebound -----------------------------------------------------------------


def test_rebound_triggers_on_a_close_above_the_gate_bar():
    bars = _rebound_bars()
    entry = _last_entry(_strategy(setups="oversold_rebound"), bars)
    assert entry is not None
    assert entry.branch == "oversold_rebound"
    assert entry.entry == 87.0
    assert entry.stop == 85.0  # lowest low of the last five sessions
    middle = float(bars["close"].iloc[-20:].mean())
    assert entry.target == pytest.approx(middle)
    assert math.isnan(entry.pivot)


def test_rebound_needs_a_correction_first():
    bars = _rebound_bars()
    assert _last_entry(_strategy(setups="oversold_rebound", min_correction=0.2), bars) is None


def test_rebound_is_cancelled_by_a_close_below_the_gate_low():
    def bars(before_trigger: float) -> pd.DataFrame:
        # the bar before the trigger is a gate too, but its high (88) is out
        # of reach, so only the earlier gate bar (high 85.8, low 85.2) counts
        out = _rebound_bars(before_trigger=before_trigger)
        out.iloc[-2, out.columns.get_loc("high")] = 88.0
        out.iloc[-2, out.columns.get_loc("low")] = before_trigger - 0.2
        return out

    s = _strategy(setups="oversold_rebound")
    assert s.scan_entries(bars(85.4), None)[-1] is not None
    assert s.scan_entries(bars(84.0), None)[-1] is None


def test_setups_param_switches_branches():
    assert _last_entry(_strategy(setups="range_breakout"), _breakout_bars()) is None
    assert _last_entry(_strategy(setups="breakout"), _rebound_bars()) is None


# ---- exits ------------------------------------------------------------------------------


def _path(after: list[float], vols: list[float] | None = None):
    """40 flat bars at 100 (the entry bar is the last of them), then ``after``."""
    closes = [100.0] * 40 + list(after)
    vols = [1e6] * 40 + (list(vols) if vols is not None else [1e6] * len(after))
    return _frame(closes, [c + 0.2 for c in closes], [c - 0.2 for c in closes], vols)


def _replay(after, entry: Entry, vols=None, **params):
    bars = _path(after, vols)
    entries: list[Entry | None] = [None] * len(bars)
    entries[39] = entry
    return _strategy(**params).replay(bars, entries, start=39)


BRK = Entry("breakout", entry=100.0, stop=95.0, target=110.0, pivot=99.0)
REB = Entry("oversold_rebound", entry=100.0, stop=95.0, target=120.0, pivot=math.nan)


def test_entry_bar_reports_enter():
    state = _replay([], BRK)
    assert state.action == "enter"
    assert state.position is not None and state.position.entry == 100.0


def test_stop_exit():
    assert _replay([101.0], BRK).action == "hold"
    state = _replay([101.0, 94.0], BRK)
    assert (state.action, state.reason) == ("exit", "stop")


def test_partial_sale_once_at_target():
    state = _replay([102.0, 104.0, 110.0], BRK)
    assert state.action == "partial"
    after = _replay([102.0, 104.0, 110.0, 111.0], BRK)
    assert after.action == "hold"
    assert after.position is not None and after.position.partial_taken
    assert _replay([102.0, 104.0, 110.0, 111.0, 112.0], BRK).action == "hold"


def test_rebound_target_exits_everything():
    state = _replay([103.0, 121.0], REB)
    assert (state.action, state.reason) == ("exit", "target")


def test_breakeven_moves_the_stop_only_when_on():
    on = _replay([105.0, 99.5], REB, breakeven_at_1r=True)
    assert (on.action, on.reason) == ("exit", "stop")
    assert _replay([105.0, 99.5], REB).action == "hold"


def test_trail_after_the_partial():
    state = _replay([105.0, 110.0, 108.0, 101.0], BRK)
    assert (state.action, state.reason) == ("exit", "trail")


def test_trail_before_the_partial_once_up_1r():
    up = Entry("breakout", entry=100.0, stop=95.0, target=120.0, pivot=99.0)
    state = _replay([106.0, 100.4], up)
    assert (state.action, state.reason) == ("exit", "trail")
    # never up 1R: a close under the average is no exit yet
    assert _replay([104.0, 100.2], up).action == "hold"


def test_failed_breakout_needs_volume():
    state = _replay([100.5, 98.0], BRK, vols=[1e6, 3e6])
    assert (state.action, state.reason) == ("exit", "failed_breakout")
    assert _replay([100.5, 98.0], BRK).action == "hold"


def test_time_stop():
    wide = Entry("oversold_rebound", entry=100.0, stop=90.0, target=120.0, pivot=math.nan)
    assert _replay([99.5] * 9, wide).action == "hold"
    state = _replay([99.5] * 10, wide)
    assert (state.action, state.reason) == ("exit", "time_stop")


def test_max_hold():
    far = Entry("oversold_rebound", entry=100.0, stop=50.0, target=1000.0, pivot=math.nan)
    path = list(100.0 + 0.5 * np.arange(1, 61))
    assert _replay(path[:59], far).action == "hold"
    state = _replay(path, far)
    assert (state.action, state.reason) == ("exit", "max_hold")


def test_no_entry_on_an_exit_bar_and_a_new_entry_after():
    bars = _path([101.0, 94.0, 95.0])
    entries: list[Entry | None] = [None] * len(bars)
    entries[39] = BRK
    entries[41] = Entry("breakout", entry=94.0, stop=90.0, target=110.0, pivot=93.0)
    s = _strategy()
    assert s.replay(bars.iloc[:42], entries[:42], start=39).action == "exit"
    entries[42] = Entry("breakout", entry=95.0, stop=90.0, target=110.0, pivot=93.0)
    assert s.replay(bars, entries, start=39).action == "enter"


# ---- sizing ---------------------------------------------------------------------------


def test_position_shares_arithmetic():
    # 100k * 1% / 5 = 200 shares; 20% of 100k at 101 caps at 198
    assert position_shares(100_000, 0.01, 1.0, 5.0, 101.0, 0.20) == 198
    assert position_shares(100_000, 0.01, 0.5, 5.0, 101.0, 0.20) == 100
    assert position_shares(100_000, 0.01, 0.0, 5.0, 101.0, 0.20) == 0
    assert position_shares(100_000, 0.01, 1.0, 0.0, 101.0, 0.20) == 0
    assert position_shares(100_000, 0.01, 1.0, 5.0, 0.0, 0.20) == 0


# ---- lake scenarios -------------------------------------------------------------------


def _lake_frame(ticker: str, bars: pd.DataFrame) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "ticker": ticker,
            "date": [d.date() for d in bars.index],
            "open": bars["close"].to_numpy(),
            "high": bars["high"].to_numpy(),
            "low": bars["low"].to_numpy(),
            "close": bars["close"].to_numpy(),
            "adj_close": bars["close"].to_numpy(),
            "volume": bars["volume"].to_numpy(),
        }
    )


def _filler(bars: pd.DataFrame, daily: float) -> pd.DataFrame:
    closes = 80.0 * np.exp(daily * np.arange(len(bars)))
    return _frame(closes, closes * 1.01, closes * 0.99, np.full(len(bars), 1e6)).set_index(
        bars.index
    )


FILLERS = ["F1.US", "F2.US", "F3.US", "F4.US"]


@pytest.fixture
def make_lake(tmp_path):
    made: list[DuckDBLake] = []

    def make(series: dict[str, pd.DataFrame]) -> DuckDBLake:
        lake = DuckDBLake(tmp_path / f"l{len(made)}.duckdb")
        lake.migrate()
        lake.upsert_prices(
            pd.concat([_lake_frame(t, b) for t, b in series.items()], ignore_index=True)
        )
        made.append(lake)
        return lake

    yield make
    for lake in made:
        lake.close()


def _series(main: str, bars: pd.DataFrame) -> dict[str, pd.DataFrame]:
    out = {main: bars, "SPY.US": _filler(bars, 0.0).assign(close=100.0, high=100.5, low=99.5)}
    for i, t in enumerate(FILLERS):
        out[t] = _filler(bars, -0.0005 * (i + 1))
    return out


def _regime(name: str) -> Regime:
    mults = {"uptrend": (1.0, 1.0), "mixed": (0.5, 1.0), "correction": (0.0, 0.5)}[name]
    return Regime(name, mults[0], mults[1], 0.5, None, None)  # type: ignore[arg-type]


@pytest.fixture
def regime(monkeypatch):
    state = {"name": "uptrend"}
    monkeypatch.setattr(swing, "market_regime", lambda *a, **k: _regime(state["name"]))
    return state


def _universe(main: str) -> str:
    return ",".join([main, *FILLERS])


def _ask(strategy: InvestmentsSwing, lake, as_of, tickers) -> dict[str, float | None]:
    return {t: strategy.estimate_return(t, as_of, lake) for t in tickers}


def test_breakout_entry_scores_by_rs_rank_and_buys_by_risk(make_lake, regime):
    bars = _breakout_bars()
    lake = make_lake(_series("BRK.US", bars))
    s = _strategy(universe=_universe("BRK.US"), vix_ticker="")
    scores = _ask(s, lake, END, ["BRK.US", *FILLERS])
    assert scores["BRK.US"] == pytest.approx(1.0)  # top RS rank, no bonus
    assert all(scores[t] is None for t in FILLERS)
    score = scores["BRK.US"]
    assert score is not None
    picks = [(score, "BRK.US")]
    orders = s.decide(picks, Portfolio(cash=100_000.0, positions={}), {"BRK.US": 101.0}, END)
    assert [(o.side, o.ticker, o.quantity) for o in orders] == [("buy", "BRK.US", 198)]


def test_mixed_regime_halves_breakout_risk(make_lake, regime):
    regime["name"] = "mixed"
    lake = make_lake(_series("BRK.US", _breakout_bars()))
    s = _strategy(universe=_universe("BRK.US"), vix_ticker="")
    r = s.estimate_return("BRK.US", END, lake)
    assert r is not None
    orders = s.decide([(r, "BRK.US")], Portfolio(cash=100_000.0), {"BRK.US": 101.0}, END)
    assert [o.quantity for o in orders] == [100]


def test_correction_blocks_breakouts_but_allows_half_size_rebounds(make_lake, regime):
    regime["name"] = "correction"
    lake = make_lake(_series("BRK.US", _breakout_bars()))
    s = _strategy(universe=_universe("BRK.US"), vix_ticker="")
    assert s.estimate_return("BRK.US", END, lake) is None

    reb_lake = make_lake(_series("REB.US", _rebound_bars()))
    s = _strategy(universe=_universe("REB.US"), vix_ticker="", max_position_weight=0.5)
    r = s.estimate_return("REB.US", END, reb_lake)
    assert r is not None and r > 0
    orders = s.decide([(r, "REB.US")], Portfolio(cash=100_000.0), {"REB.US": 87.0}, END)
    # 100k * 1% * 0.5 / (87 - 85) = 250 shares
    assert [(o.side, o.quantity) for o in orders] == [("buy", 250)]


def test_rs_rank_gate_blocks_a_weak_breakout(make_lake, regime):
    bars = _breakout_bars()
    series = _series("BRK.US", bars)
    for i, t in enumerate(FILLERS):  # every other name rose faster
        series[t] = _filler(bars, 0.004 + 0.0005 * i)
    lake = make_lake(series)
    s = _strategy(universe=_universe("BRK.US"), vix_ticker="")
    assert s.estimate_return("BRK.US", END, lake) is None
    loose = _strategy(universe=_universe("BRK.US"), vix_ticker="", min_rs_rank=0.0)
    assert loose.estimate_return("BRK.US", END, lake) is not None


def _report(ticker: str, day: date) -> dict:
    return {
        "ticker": ticker,
        "period_end": day - timedelta(days=30),
        "report_date": day,
        "before_after_market": "before",
        "currency": "USD",
        "eps_estimate": 1.0,
        "eps_actual": None,
        "eps_difference": None,
        "surprise_percent": None,
        "source": "t",
        "updated_at": datetime(2026, 1, 1),
    }


def test_earnings_blackout_blocks_new_entries(make_lake, regime):
    lake = make_lake(_series("BRK.US", _breakout_bars()))
    frame = pd.DataFrame([_report("BRK.US", END + timedelta(days=2))])
    lake.con.register("_e", frame)
    lake.con.execute("INSERT INTO earnings_calendar BY NAME SELECT * FROM _e")
    lake.con.unregister("_e")
    s = _strategy(universe=_universe("BRK.US"), vix_ticker="")
    assert s.estimate_return("BRK.US", END, lake) is None
    off = _strategy(universe=_universe("BRK.US"), vix_ticker="", earnings_blackout_days=0)
    assert off.estimate_return("BRK.US", END, lake) is not None


def test_partial_sale_through_decide_once(make_lake, regime):
    bars = _breakout_bars(after=(103.0, 108.0, 115.0, 125.0, 126.0))
    lake = make_lake(_series("BRK.US", bars))
    days = [d.date() for d in bars.index[-6:]]
    signal_day, partial_day, next_day = days[0], days[4], days[5]
    s = _strategy(universe=_universe("BRK.US"), vix_ticker="")
    assert s.estimate_return("BRK.US", signal_day, lake) is not None

    r = s.estimate_return("BRK.US", partial_day, lake)
    assert r is not None
    held = Portfolio(cash=0.0, positions={"BRK.US": 100.0})
    orders = s.decide([(r, "BRK.US")], held, {"BRK.US": 125.0}, partial_day)
    assert [(o.side, o.quantity) for o in orders] == [("sell", 50.0)]

    r = s.estimate_return("BRK.US", next_day, lake)
    assert r is not None
    held = Portfolio(cash=0.0, positions={"BRK.US": 50.0})
    assert s.decide([(r, "BRK.US")], held, {"BRK.US": 126.0}, next_day) == []


def test_an_exit_sells_the_whole_position(make_lake, regime):
    bars = _breakout_bars(after=(103.0, 94.0))
    lake = make_lake(_series("BRK.US", bars))
    s = _strategy(universe=_universe("BRK.US"), vix_ticker="")
    day = bars.index[-1].date()
    assert s.estimate_return("BRK.US", day, lake) is None
    held = Portfolio(cash=0.0, positions={"BRK.US": 40.0})
    orders = s.decide([], held, {"BRK.US": 94.0}, day)
    assert [(o.side, o.ticker, o.quantity) for o in orders] == [("sell", "BRK.US", 40.0)]


def test_state_does_not_depend_on_how_far_back_bars_are_read(make_lake, regime):
    bars = _breakout_bars(after=(103.0, 108.0, 115.0))
    lake = make_lake(_series("BRK.US", bars))
    day = bars.index[-1].date()
    s = _strategy(universe=_universe("BRK.US"), vix_ticker="", max_hold_bars=20)
    # 300 bars settle before the signal; 2000 reach the start of the series
    short = s._ticker_state("BRK.US", day, lake, first_n=300)
    long = s._ticker_state("BRK.US", day, lake, first_n=2000)
    assert short is not None and long is not None
    assert short.settled
    assert short.state.action == long.state.action == "hold"
    assert short.state.bars_held == long.state.bars_held == 3
    # positions match but for the bar number, which counts from the read's start
    assert short.state.position is not None and long.state.position is not None
    assert replace(short.state.position, bar=0) == replace(long.state.position, bar=0)


def test_decide_without_an_evaluation_only_sells():
    s = _strategy()
    held = Portfolio(cash=1_000.0, positions={"A.US": 3.0, "B.US": 2.0})
    orders = s.decide([(0.5, "A.US"), (0.4, "C.US")], held, {"C.US": 10.0}, END)
    assert [(o.side, o.ticker, o.quantity) for o in orders] == [("sell", "B.US", 2.0)]


def test_max_positions_caps_new_entries(make_lake, regime):
    lake = make_lake(_series("BRK.US", _breakout_bars()))
    s = _strategy(universe=_universe("BRK.US"), vix_ticker="", max_positions=2)
    r = s.estimate_return("BRK.US", END, lake)
    held = Portfolio(cash=100_000.0, positions={"X.US": 1.0, "Y.US": 1.0})
    picks = [(r, "BRK.US"), (0.5, "X.US"), (0.5, "Y.US")]
    assert s.decide(picks, held, {"BRK.US": 101.0}, END) == []


# ---- catalog and metadata ---------------------------------------------------------------


def test_catalogued_with_metadata():
    assert strategy_catalog()["investments_swing"] is InvestmentsSwing
    meta = strategy_metadata(InvestmentsSwing)
    assert meta.alpha_family == "trend"
    assert meta.premise == "trend"
    assert meta.required_history_bars >= 252
    assert meta.label_horizon_bars > 0
    assert meta.applicable_asset_classes == ("equity",)
    assert meta.hypothesis
    assert set(InvestmentsSwing.data_tables) >= {"earnings_calendar", "insider_transactions"}


def test_data_tickers_are_the_context_tickers():
    s = _strategy()
    assert s.data_tickers() == context_tickers("SPY.US", "VIX.INDX")
    assert "SPY.US" not in _strategy(index_ticker="").data_tickers()


def test_every_spec_parameter_is_declared():
    names = {p.name for p in InvestmentsSwing.parameter_spec()}
    expected = {
        "setups", "universe", "index_ticker", "vix_ticker", "require_trend_template",
        "sma200_rising_bars", "min_above_low", "max_below_high", "min_rs_rank", "base_bars",
        "max_base_depth", "max_last_contraction", "vol_mult", "vol_window", "max_extension",
        "require_rs_high", "range_bars", "max_range_height", "min_touches", "touch_tolerance",
        "stop_atr_mult", "min_correction", "band_tolerance", "trigger_window", "stop_lookback",
        "min_rr", "earnings_blackout_days", "partial_fraction", "breakeven_at_1r", "trail_ema",
        "time_stop_bars", "max_hold_bars", "breadth_low", "breadth_high", "vix_stress",
        "sector_priority", "insider_priority", "insider_days", "risk_per_trade",
        "max_position_weight", "max_positions",
    }  # fmt: skip
    assert expected <= names
    fixed = {p.name for p in InvestmentsSwing.parameter_spec() if not p.tunable}
    assert {"setups", "universe", "index_ticker", "vix_ticker"} <= fixed
    # a small search space: every corner can be checked and few trials count
    tuned = [p for p in InvestmentsSwing.parameter_spec() if p.tunable]
    assert 0 < len(tuned) <= 10


def test_unknown_setup_is_refused():
    with pytest.raises(ValueError):
        _strategy(setups="breakout,cup_handle")


# ---- review fixes -----------------------------------------------------------------------


def test_breakout_with_a_long_sma200_rising_window():
    """The Trend Template gets enough bars for every tunable
    ``sma200_rising_bars`` (up to 63), not just the 52 week window."""
    for bars_up in (52, 53, 63):
        s = _strategy(setups="breakout", sma200_rising_bars=bars_up)
        entry = _last_entry(s, _breakout_bars())
        assert entry is not None and entry.branch == "breakout", bars_up
    assert _strategy(sma200_rising_bars=63).param_metadata()["required_history_bars"] >= 263


def test_empty_index_ticker_disables_the_rs_line_check():
    bars = _breakout_bars()
    entry = _strategy(setups="breakout", index_ticker="").scan_entries(bars, None)[-1]
    assert entry is not None and entry.branch == "breakout"


def test_partial_on_the_max_hold_bar_exits_instead():
    """A position never lives past ``max_hold_bars``, even when the target
    is first reached on that bar (the settle point relies on it)."""
    path = [101.0] * 19 + [131.0, 131.0]
    entry = Entry("breakout", entry=100.0, stop=90.0, target=130.0, pivot=99.0)
    state = _replay(path[:20], entry, max_hold_bars=20)
    assert (state.action, state.reason, state.bars_held) == ("exit", "max_hold", 20)


def test_a_missing_close_on_the_max_hold_bar_still_exits():
    far = Entry("oversold_rebound", entry=100.0, stop=50.0, target=1000.0, pivot=math.nan)
    path = [101.0] * 19 + [math.nan]
    state = _replay(path, far, max_hold_bars=20)
    assert (state.action, state.reason, state.bars_held) == ("exit", "max_hold", 20)


def test_settle_point_holds_with_a_partial_on_the_max_hold_bar():
    """Short and long reads agree when the target is first reached on the
    max hold bar."""
    s = _strategy(max_hold_bars=20)
    path = [101.0] * 19 + [131.0, 131.0]
    bars = _path(path)
    entries: list[Entry | None] = [None] * len(bars)
    entries[39] = Entry("breakout", entry=100.0, stop=90.0, target=130.0, pivot=99.0)
    full = s.replay(bars, entries, start=39)
    triggers = np.array([e is not None for e in entries])
    # every flat-proving window ends no earlier than the exit
    for settle in range(len(bars) - 1):
        window = triggers[max(0, settle - 19) : settle + 1]
        if settle >= 39 and not window.any():
            assert s.replay(bars, entries, start=settle + 1).action == full.action
    assert full.action == "flat"


def test_rejected_breakout_falls_back_to_a_range_breakout_on_the_same_bar(make_lake, regime):
    """The RS rank gate rejects the breakout, but the range breakout of the
    same bar has no RS rank gate: it is taken, and later days manage it as
    a range breakout."""
    bars = _breakout_bars(after=(102.0,))
    series = _series("BRK.US", bars)
    for i, t in enumerate(FILLERS):  # every other name rose faster
        series[t] = _filler(bars, 0.004 + 0.0005 * i)
    lake = make_lake(series)
    params = {
        "universe": _universe("BRK.US"),
        "vix_ticker": "",
        "setups": "breakout,range_breakout",
        "max_range_height": 0.16,
        "min_rr": 1.0,
    }
    signal_day, next_day = (d.date() for d in bars.index[-2:])
    s = _strategy(**params)
    assert s.estimate_return("BRK.US", signal_day, lake) is not None
    assert s._last is not None
    assert s._last.entries["BRK.US"][0].branch == "range_breakout"
    fresh = _strategy(**params)
    assert fresh.estimate_return("BRK.US", next_day, lake) is not None
    assert fresh._last is not None
    state = fresh._last.states["BRK.US"]
    assert state.action == "hold"
    assert state.position is not None and state.position.branch == "range_breakout"
    # with a high enough rank the breakout keeps its priority
    top = _strategy(**{**params, "min_rs_rank": 0.0})
    top.estimate_return("BRK.US", signal_day, lake)
    assert top._last is not None and top._last.entries["BRK.US"][0].branch == "breakout"


def test_index_series_covers_the_ticker_frame_whatever_the_gaps(make_lake):
    """The RS line's index is read over the ticker frame's dates, not by
    bar count, so a ticker with missing days still gets a full year."""
    bars = _breakout_bars()
    series = _series("BRK.US", bars)
    series["BRK.US"] = bars.drop(bars.index[100:110])  # ten missing sessions
    lake = make_lake(series)
    s = _strategy(universe=_universe("BRK.US"), vix_ticker="")
    cache = s._bar_caches.for_lake(lake)
    end = datetime.combine(END, datetime.min.time())
    frame = cache.last_n_bars("BRK.US", swing.Interval.DAY_1, end, 300)
    first = pd.Timestamp(frame["timestamp"].iloc[0])
    index_close = s._index_close(cache, "SPY.US", end, first)
    assert index_close is not None
    assert index_close.index[0] == first
    assert index_close.index[-1] == pd.Timestamp(END)


def test_context_of_a_past_day_is_computed_once_per_backtest(make_lake, monkeypatch):
    """A backtest hands the strategy a new point-in-time view every day;
    the RS ranks and the regime of a past day read only bars up to that
    day, so the views of one run share them instead of recomputing them
    each day (``_resolve`` asks for every past bar with two branches)."""
    from stonks.store.pit import PitSession

    lake = make_lake(_series("BRK.US", _breakout_bars()))
    calls: list[datetime] = []

    def counted(lake_, at, *args, **kwargs):
        calls.append(at)
        return _regime("uptrend")

    monkeypatch.setattr(swing, "market_regime", counted)
    s = _strategy(universe=_universe("BRK.US"), vix_ticker="")
    session = PitSession(lake)
    past = datetime(2025, 6, 20)
    universe = [*FILLERS, "BRK.US"]
    for day in (datetime(2025, 6, 26), datetime(2025, 6, 27), datetime(2025, 6, 30)):
        view = session.at(day, decision_interval=swing.Interval.DAY_1)
        s._regime_at(view, universe, past)
        s._ranks_at(view, universe, past)
    assert calls == [past]
    # another run (a permuted lake in the lab) never shares them
    other = PitSession(lake).at(datetime(2025, 6, 30), decision_interval=swing.Interval.DAY_1)
    s._regime_at(other, universe, past)
    assert calls == [past, past]


def test_indicators_of_many_names_are_each_names_own_bit_for_bit():
    """The indicators run on all names of a day at once; each name must get
    exactly what the per-name pandas and KDJ calls give it alone."""
    from stonks.features.indicators import atr
    from stonks.features.swing import bollinger, kdj

    rng = np.random.default_rng(11)
    s = _strategy()
    windows = []
    for k, n in enumerate([432, 432, 300, 432, 300]):
        close = 50 * np.exp(np.cumsum(rng.normal(0, 0.02, n)))
        high, low = close * (1 + rng.random(n) * 0.02), close * (1 - rng.random(n) * 0.02)
        volume = rng.integers(1, 5, n) * 1e6
        if k == 1:
            close[[30, 31, 200]] = np.nan
            volume[100] = np.nan
        stamps = pd.bdate_range("2020-01-01", periods=n).to_numpy()
        windows.append(swing._Window(stamps, close, high, low, volume))
    together = s._indicators(windows)
    p = s.params
    for w, ind in zip(windows, together, strict=True):
        alone = s._indicators([w])[0]
        c, h, lo, v = (pd.Series(x) for x in (w.close, w.high, w.low, w.volume))
        expected = {
            "vmean": v.shift(1).rolling(int(p["vol_window"])).mean(),
            "pivot": h.shift(1).rolling(int(p["base_bars"])).max(),
            "upper": h.shift(1).rolling(int(p["range_bars"])).max(),
            "lower": lo.shift(1).rolling(int(p["range_bars"])).min(),
            "atr": atr(h, lo, c, 14, method="sma"),
            "j": kdj(h, lo, c, n=9)["j"],
            "middle": bollinger(c, 20, 2.0)["middle"],
            "high60": h.rolling(60).max(),
            "ema": c.ewm(span=int(p["trail_ema"]), adjust=False).mean(),
        }
        for name, series in expected.items():
            want = series.to_numpy(dtype=float).tobytes()
            assert getattr(ind, name).tobytes() == want, name
            assert getattr(alone, name).tobytes() == want, name


def test_breakout_setups_are_reused_while_their_bars_do_not_change(make_lake, monkeypatch):
    """A bar's base and Trend Template are checked again only when its bars
    changed (a new split or dividend rescales them), not on every day it
    stays in the window."""
    bars = _breakout_bars(after=(102.0, 103.0))
    lake = make_lake(_series("BRK.US", bars))
    calls: list[int] = []
    real = swing.detect_base

    def counted(*args, **kwargs):
        calls.append(1)
        return real(*args, **kwargs)

    monkeypatch.setattr(swing, "detect_base", counted)
    s = _strategy(universe=_universe("BRK.US"), vix_ticker="")
    days = [d.date() for d in bars.index[-3:]]
    s.estimate_return("BRK.US", days[0], lake)
    first = len(calls)
    assert first > 0
    s.estimate_return("BRK.US", days[1], lake)
    s.estimate_return("BRK.US", days[2], lake)
    assert len(calls) == first  # the same bars: nothing checked again
    fresh = _strategy(universe=_universe("BRK.US"), vix_ticker="")
    calls.clear()
    fresh.estimate_return("BRK.US", days[2], lake)
    assert len(calls) > 0  # a new instance computes them itself
    assert s._last is not None and fresh._last is not None
    assert s._last.states == fresh._last.states
