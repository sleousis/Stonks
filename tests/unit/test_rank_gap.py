"""Separate buy and sell ranks (REQ-LEAD-RANK-12): a ranking strategy buys
names above a buy rank and sells a held name only below a lower sell rank,
and the result shows turnover, cost and return with and without the gap,
both counted as trials."""

from __future__ import annotations

from datetime import date, datetime

import numpy as np
import pandas as pd
import pytest

from stonks.core.types import Portfolio
from stonks.lab.rank_gap import (
    RANK_GAP_TUNER,
    compare_rank_gap,
    gap_holdings,
    month_ends,
    rank_gap_weights,
    record_rank_gap,
)
from stonks.lab.trials import TrialLedger
from stonks.store.state import SqliteState
from stonks.strategies.examples.factor_strategy import FactorStrategy

NAMES = [f"N{i:02d}.US" for i in range(10)]


def test_a_held_name_stays_until_it_falls_below_the_sell_rank():
    scores = {t: float(10 - i) for i, t in enumerate(NAMES)}  # N00 best
    # no gap: the top 2 only
    assert gap_holdings(scores, [], 0.2, 0.2) == {"N00.US", "N01.US"}
    # N04 is held and ranks 5th: inside the top 50%, so it stays
    assert gap_holdings(scores, ["N04.US"], 0.2, 0.5) == {"N00.US", "N01.US", "N04.US"}
    # N06 ranks 7th: below the sell rank, so it goes
    assert gap_holdings(scores, ["N06.US"], 0.2, 0.5) == {"N00.US", "N01.US"}
    # without a gap the held name goes too
    assert gap_holdings(scores, ["N04.US"], 0.2, 0.2) == {"N00.US", "N01.US"}
    # a sell rank above the buy rank means no gap
    assert gap_holdings(scores, ["N04.US"], 0.2, 0.1) == {"N00.US", "N01.US"}
    assert gap_holdings({}, ["N04.US"], 0.2, 0.5) == set()


def _noisy_scores(days: pd.DatetimeIndex, seed: int = 3) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    base = np.linspace(1.0, 0.0, len(NAMES))
    return pd.DataFrame(
        base + rng.normal(0, 0.3, (len(days), len(NAMES))), index=days, columns=NAMES
    )


def _closes(days: pd.DatetimeIndex, seed: int = 5) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    rets = rng.normal(0.0003, 0.01, (len(days), len(NAMES)))
    return pd.DataFrame(100.0 * np.exp(np.cumsum(rets, axis=0)), index=days, columns=NAMES)


def test_weights_change_on_month_ends_only():
    days = pd.bdate_range("2024-01-01", "2024-06-30")
    ends = month_ends(days)
    assert list(ends.strftime("%m-%d")) == ["01-31", "02-29", "03-29", "04-30", "05-31", "06-28"]
    weights = rank_gap_weights(_noisy_scores(days), 0.2, 0.5)
    changes = weights.diff().abs().sum(axis=1)
    assert set(changes[changes > 0].index) <= set(ends)
    assert (weights.loc[ends].sum(axis=1).round(9) == 1.0).all()
    assert weights.loc[: ends[0]].iloc[:-1].to_numpy().sum() == 0.0  # flat before the first
    with pytest.raises(ValueError):
        rank_gap_weights(_noisy_scores(days), 0.0, 0.5)


def test_the_gap_cuts_turnover_and_the_comparison_shows_both():
    days = pd.bdate_range("2022-01-01", "2024-12-31")
    result = compare_rank_gap(
        _closes(days), _noisy_scores(days), buy_pct=0.2, sell_pct=0.5, cost_bps=25.0
    )
    gap, plain = result.with_gap, result.without_gap
    assert (gap.buy_pct, gap.sell_pct) == (0.2, 0.5)
    assert (plain.buy_pct, plain.sell_pct) == (0.2, 0.2)
    assert gap.turnover < plain.turnover
    assert gap.cost < plain.cost
    assert gap.cost == pytest.approx(gap.turnover * 25.0 / 10_000.0)
    # costs are taken from the gross return
    assert plain.total_return < plain.gross_return
    assert gap.mean_names >= plain.mean_names == 2.0
    body = result.to_dict()
    assert set(body) == {"with_gap", "without_gap", "cost_bps", "window", "n_tickers"}
    assert body["window"] == ["2022-01-03", "2024-12-31"] and body["n_tickers"] == 10
    with pytest.raises(ValueError, match="sell rank"):
        compare_rank_gap(_closes(days), _noisy_scores(days), buy_pct=0.2, sell_pct=0.2)


def test_both_ways_are_counted_as_trials(tmp_path):
    days = pd.bdate_range("2023-01-01", "2023-12-31")
    result = compare_rank_gap(_closes(days), _noisy_scores(days), buy_pct=0.2, sell_pct=0.4)
    state = SqliteState(tmp_path / "state.sqlite")
    state.migrate()
    try:
        ledger = TrialLedger(state, tmp_path / "artifacts")
        cls = "stonks.strategies.examples.factor_strategy:FactorStrategy"
        run_id = record_rank_gap(ledger, result, strategy_class=cls, params={"factor": "mom_6_1"})
        assert ledger.n_trials(cls) == 2
        trials = ledger.trials(run_id)
        assert [(t.params["top_pct"], t.params["sell_pct"]) for t in trials] == [
            (0.2, 0.2),
            (0.2, 0.4),
        ]
        assert trials[1].score == result.with_gap.total_return
        assert ledger.run(run_id)["tuner"] == RANK_GAP_TUNER
    finally:
        state.close()


# ---- the strategy ---------------------------------------------------------------------


class _Lake:
    """Enough of a lake for a strategy whose factor values are given: every
    name still trades."""

    def get_bars(self, ticker, interval, start, end):
        row = dict.fromkeys(("open", "high", "low", "close", "volume"), 100.0)
        return pd.DataFrame([{"ticker": ticker, "timestamp": datetime(2024, 2, 29), **row}])


def _strategy(**params) -> FactorStrategy:
    return FactorStrategy({"universe": ",".join(NAMES), "factor": "mom_6_1"} | params)


def test_the_factor_strategy_keeps_held_names_above_its_sell_rank(monkeypatch):
    strategy = _strategy(top_pct=0.2, sell_pct=0.5)
    values = {t: float(10 - i) for i, t in enumerate(NAMES)}
    monkeypatch.setattr(strategy.factor, "values_at", lambda lake, tickers, as_of: values)
    lake, day = _Lake(), datetime(2024, 2, 29)
    picks = [(r, t) for t in NAMES if (r := strategy.estimate_return(t, day, lake)) is not None]
    # only the buy slice has a rank, so a book sized from ranks never buys the band
    assert {t for _, t in picks} == {"N00.US", "N01.US"}
    prices = dict.fromkeys(NAMES, 100.0)
    held = Portfolio(cash=100_000.0, positions={"N04.US": 10.0, "N07.US": 10.0})
    orders = strategy.decide(picks, held, prices, date(2024, 2, 29))
    buys = {o.ticker for o in orders if o.side == "buy"}
    sells = {o.ticker for o in orders if o.side == "sell"}
    # the 5th name is held and stays (topped up to an equal weight), the 8th goes
    assert sells == {"N07.US"}
    assert buys == {"N00.US", "N01.US", "N04.US"}
    # names ranked 3rd and 4th are inside the band but not held: never bought
    assert not buys & {"N02.US", "N03.US"}


def test_without_a_sell_rank_the_strategy_works_as_before(monkeypatch):
    strategy = _strategy(top_pct=0.2)
    assert strategy.params["sell_pct"] == 0.0
    values = {t: float(10 - i) for i, t in enumerate(NAMES)}
    monkeypatch.setattr(strategy.factor, "values_at", lambda lake, tickers, as_of: values)
    lake, day = _Lake(), datetime(2024, 2, 29)
    picks = [(r, t) for t in NAMES if (r := strategy.estimate_return(t, day, lake)) is not None]
    assert {t for _, t in picks} == {"N00.US", "N01.US"}
    held = Portfolio(cash=0.0, positions={"N04.US": 10.0})
    orders = strategy.decide(picks, held, dict.fromkeys(NAMES, 100.0), date(2024, 2, 29))
    assert "N04.US" in {o.ticker for o in orders if o.side == "sell"}
    with pytest.raises(ValueError, match="sell_pct"):
        _strategy(sell_pct=1.5)
