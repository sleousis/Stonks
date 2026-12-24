"""A strategy that raises on one ticker never stops the run: the backtest,
the lab run and the tick's signal phase skip that ticker and go on
(REQ-STRAT-XC-1)."""

from __future__ import annotations

from datetime import date, datetime

import pytest

from stonks.lab.backtesting import run_backtest, run_backtest_with_fills
from stonks.lab.dataset import LabDataset
from stonks.lab.objectives import SharpeObjective
from stonks.lab.runner import LabRunner
from stonks.lab.signal_eval import score_panel
from stonks.lab.survival.base import SurvivalSuite
from stonks.lab.survival.oos import OutOfSampleTest
from stonks.lab.tuning.grid import GridTuner
from stonks.production.ranker import Ranker
from stonks.registry.store import StrategyRegistry
from stonks.sandbox import SandboxCallError, SandboxTimeout
from stonks.strategies.examples.momentum import Momentum
from stonks.strategies.soft_fail import TickerScorer
from tests.fixtures.flaky import RaisesOnAll, RaisesOnDown, RaisesOnUpFromFebruary
from tests.fixtures.governance import seed_status

UNIVERSE = ["DOWN.US", "UP.US"]
PARAMS = {"lookback_days": 5, "threshold": 0.0, "allocation": 1.0}


def _dataset(lake, universe=UNIVERSE) -> LabDataset:
    return LabDataset(
        lake=lake,
        universe=list(universe),
        start=date(2025, 10, 1),
        end=date(2026, 4, 1),
        train_ratio=0.6,
    )


@pytest.mark.parametrize("construction", [False, True])
def test_a_backtest_skips_the_ticker(lake_trending, construction):
    from stonks.portfolio.settings import ConstructionSettings

    ds = _dataset(lake_trending)
    clean = _dataset(lake_trending, ["UP.US"])
    if construction:
        ds.construction = clean.construction = ConstructionSettings()
    report = run_backtest(RaisesOnDown(PARAMS), ds, ds.full_window)
    expected = run_backtest(Momentum(PARAMS), clean, clean.full_window)
    assert report.final_return > 0
    assert report.final_return == pytest.approx(expected.final_return)


@pytest.mark.parametrize("method", [None, "single_winner", "equal_weight_top_n"])
@pytest.mark.parametrize("universe", [["UP.US"], ["UP.US", "FLAT.US"]])
def test_a_backtest_keeps_a_held_ticker_it_could_not_score(lake_trending, method, universe):
    """As the daily run does. A failed score is not a reason to sell."""
    from stonks.portfolio.settings import ConstructionSettings

    ds = _dataset(lake_trending, universe)
    if method is not None:
        ds.construction = ConstructionSettings(method=method)
    _, fills = run_backtest_with_fills(RaisesOnUpFromFebruary(PARAMS), ds, ds.full_window)
    assert {f.ticker for f in fills} == {"UP.US"}
    assert {f.side for f in fills} == {"buy"}


def test_a_backtest_of_a_broken_strategy_still_fails(lake_trending):
    ds = _dataset(lake_trending)
    with pytest.raises(ZeroDivisionError, match="broken"):
        run_backtest(RaisesOnAll(PARAMS), ds, ds.full_window)


def test_a_lab_run_finishes_with_a_verdict(lake_trending):
    runner = LabRunner(
        tuner=GridTuner(grid_size=2),
        objective=SharpeObjective(),
        suite=SurvivalSuite(tests=[OutOfSampleTest(min_sharpe=-10.0, max_drawdown_limit=-0.99)]),
        budget=2,
    )
    result = runner.run(strategy_cls=RaisesOnDown, dataset=_dataset(lake_trending))
    assert result.verdict in ("pass", "fail")
    assert isinstance(result.strategy, RaisesOnDown)
    assert result.survival_reports[0].test_id == "oos"


def test_signal_scores_leave_the_ticker_empty(lake_trending):
    ds = _dataset(lake_trending)
    panel = score_panel(RaisesOnDown(PARAMS), ds, ds.full_window, max_workers=1)
    assert panel["DOWN.US"].isna().all()
    assert panel["UP.US"].notna().any()
    with pytest.raises(RuntimeError, match="raised on every ticker: ZeroDivisionError"):
        score_panel(RaisesOnAll(PARAMS), ds, ds.full_window, max_workers=1)


def test_the_tick_scores_the_other_tickers(lake_trending, state, tmp_path):
    registry = StrategyRegistry(state=state, artifacts_dir=tmp_path / "artifacts")
    sid = registry.register(RaisesOnDown(PARAMS), reports=[], strategy_id="flaky")
    seed_status(registry, sid, "active")
    signals = Ranker(registry=registry, lake=lake_trending, universe=UNIVERSE).score(
        date(2026, 4, 1)
    )
    assert list(signals.scores[sid]) == ["UP.US"]


class _Raises:
    id = "raises"

    def __init__(self, exc: Exception) -> None:
        self.exc = exc
        self.calls = 0

    def estimate_return(self, ticker, as_of, lake):
        self.calls += 1
        raise self.exc


def test_a_stopped_sandbox_worker_is_not_one_tickers_problem():
    """Every other ticker would wait for the same timeout (P49)."""
    at = datetime(2026, 4, 1)
    with pytest.raises(SandboxTimeout):
        TickerScorer(_Raises(SandboxTimeout("too slow"))).estimate("A.US", at, None)
    scorer = TickerScorer(_Raises(SandboxCallError("KeyError", "x")))
    assert scorer.estimate("A.US", at, None) is None
    assert scorer.failures == {"A.US": 1}
    with pytest.raises(SandboxCallError):
        scorer.raise_if_never_scored()
