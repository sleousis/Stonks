"""One day is scored the same in the lab and in the daily run.

A strategy that ranks (an empty ``universe`` param) ranks the names its view
of the lake lists. The lab lists the run's names, the tickers the strategy
declares and the benchmark (REQ-LAB-RUN-18). The daily run, its worker
processes, the intraday engine and the replay before a stage change list the
same names (REQ-PORT-TICK-25), so the strategy that trades is the one that was
tested, and a run reads its own names and never every series in the lake.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from stonks.config import Settings
from stonks.core.interval import Interval
from stonks.core.protocols import SurvivalReport
from stonks.core.stream import StreamBar
from stonks.core.types import Portfolio
from stonks.engine.driver import BarClose
from stonks.engine.step import DecisionStep, StepBook
from stonks.lab.backtesting import run_backtest
from stonks.lab.dataset import LabDataset, listed_tickers
from stonks.production import scoring
from stonks.production.live.replay import replay_strategies
from stonks.production.ranker import Ranker
from stonks.production.settings_builder import build_tick_settings
from stonks.production.tick import run_tick
from stonks.registry.store import StrategyRegistry
from stonks.store.pit import PitSession
from stonks.store.state import SqliteState
from tests.fixtures.governance import seed_status
from tests.fixtures.ranks import (
    DAY,
    LISTED,
    PARAMS,
    PICKS,
    RUN,
    Ranks,
    RanksInAWorker,
    ranking_lake,
)


@pytest.fixture(scope="module")
def lake(tmp_path_factory):
    lake = ranking_lake(tmp_path_factory.mktemp("ranks") / "lake.duckdb")
    yield lake
    lake.close()


@pytest.fixture(autouse=True)
def _forget():
    Ranks.forget()
    yield
    Ranks.forget()


@pytest.fixture
def registry(tmp_path):
    state = SqliteState(tmp_path / "state.sqlite")
    state.migrate()
    yield StrategyRegistry(state=state, artifacts_dir=tmp_path / "artifacts")
    state.close()


def _register(registry, strategy, sid, status="active"):
    reports = [SurvivalReport(test_id="oos", passed=True, metrics={})]
    registry.register(strategy, reports=reports, strategy_id=sid)
    if status != "shadow":
        seed_status(registry, sid, status)


def _lab_scores(lake) -> dict[str, float]:
    """What a lab backtest over ``RUN`` scores on the day."""

    class Keeps(Ranks):
        scores: dict[str, float]

        def estimate_return(self, ticker, as_of, lake):
            value = super().estimate_return(ticker, as_of, lake)
            if value is not None:
                self.scores[ticker] = value
            return value

    strategy = Keeps(PARAMS)
    strategy.scores = {}
    dataset = LabDataset(lake=lake, universe=list(RUN), start=DAY - timedelta(days=30), end=DAY)
    run_backtest(strategy, dataset.for_strategy(strategy), (DAY, DAY))
    return strategy.scores


def _seen() -> tuple[set[tuple[str, ...]], set[str]]:
    return set(Ranks.listed), set(Ranks.ranked)


def test_the_lab_ranks_the_names_of_the_run(lake):
    assert _lab_scores(lake) == PICKS
    assert _seen() == ({LISTED}, set(LISTED))


@pytest.mark.parametrize("strategy", [Ranks, RanksInAWorker])
def test_the_daily_run_scores_what_the_lab_scores(lake, registry, strategy, monkeypatch):
    # two tasks, so two processes, and each still ranks among all the names
    monkeypatch.setattr(scoring, "CHUNK", 5)
    _register(registry, strategy(PARAMS), "ranks")
    workers = 2 if strategy.parallel_scoring else 1
    ranker = Ranker(
        registry=registry,
        lake=lake,
        universe=RUN,
        workers=workers,
        min_parallel_estimates=1,
        session=PitSession(lake, listed=listed_tickers(RUN, "auto")),
    )
    scores = ranker.score(DAY).scores["ranks"]
    in_this_process = _seen()
    assert scores == _lab_scores(lake) == PICKS
    if workers == 1:
        assert in_this_process == ({LISTED}, set(LISTED))
    else:
        assert in_this_process == (set(), set())


def test_every_ranker_of_a_run_lists_the_names_of_the_run(lake, registry):
    _register(registry, Ranks(PARAMS), "live")
    _register(registry, Ranks({**PARAMS, "skip_bars": 20}), "trial", status="shadow")
    settings = build_tick_settings(Settings(), RUN)
    result = run_tick(registry._state, lake, registry, settings, as_of=DAY)
    assert result.status != "error"
    assert _seen() == ({LISTED}, set(LISTED))


def test_a_run_over_a_few_tickers_still_ranks_them_among_all_the_chosen_names(lake, registry):
    """``stonks tick --tickers`` narrows what is traded, not the ranking: the
    best of two weak names is not a pick."""
    _register(registry, Ranks(PARAMS), "live")
    config = Settings.model_validate({"production": {"universe": RUN}})
    weak = build_tick_settings(config, ["T00.US", "T01.US"], scoped=True)
    result = run_tick(registry._state, lake, registry, weak, as_of=DAY)
    assert _seen() == ({LISTED}, set(LISTED))
    assert result.orders_placed == 0


def test_the_intraday_engine_scores_what_the_lab_scores(lake):
    decided = []
    step = DecisionStep(
        {"ranks": Ranks(PARAMS)},
        [StepBook(id="book")],
        lake,
        universe=RUN,
        listed=listed_tickers(RUN, "auto"),
        portfolio=lambda _book: Portfolio(cash=10_000.0),
        interval=Interval.HOUR_1,
        on_decision=decided.append,
        fresh_reads=True,
    )
    start = datetime(DAY.year, DAY.month, DAY.day, 14, tzinfo=UTC)
    bars = tuple(StreamBar(t, start, Interval.HOUR_1, 60, 61, 59, 60, 1_000) for t in RUN)
    step.on_bar_close(
        BarClose(at=start + timedelta(hours=1), interval=Interval.HOUR_1, bars=bars, sequence=1)
    )
    [decision] = decided
    assert {t: r for r, t in decision.result.target_book.meta["picks"]} == PICKS
    assert _seen() == ({LISTED}, set(LISTED))


def test_the_replay_scores_what_the_lab_scores(lake):
    report = replay_strategies(
        lake,
        {"ranks": lambda: Ranks(PARAMS)},
        RUN,
        DAY,
        sessions=1,
        listed=listed_tickers(RUN, "auto"),
    )
    assert report.passed and report.strategies[0].decisions == len(PICKS)
    assert _seen() == ({LISTED}, set(LISTED))
