"""A lab run of a strategy with one setting (REQ-FLOW-HONEST-4, -17)."""

from __future__ import annotations

from datetime import date

import numpy as np
import pytest

from stonks.lab.dataset import LabDataset
from stonks.lab.objectives import SharpeObjective
from stonks.lab.parallel import ParallelSettings
from stonks.lab.runner import LabRunner, LabRunResult
from stonks.lab.survival.base import SurvivalSuite
from stonks.lab.survival.data_snooping import DataSnoopingTest
from stonks.lab.survival.deflated_sharpe import DeflatedSharpeTest
from stonks.lab.survival.pbo import PBOTest
from stonks.lab.trials import LineageEvidence, LookSeries, TrialLedger
from stonks.lab.tuning.random import RandomTuner
from stonks.store.state import SqliteState
from stonks.strategies.rule_based import RuleStrategy
from tests.integration.test_rule_strategy_integration import TREND, UNIVERSE


def _run(lake, *tests, **runner) -> LabRunResult:
    dataset = LabDataset(
        lake=lake,
        universe=UNIVERSE,
        start=date(2025, 10, 1),
        end=date(2026, 4, 1),
        train_ratio=0.6,
    )
    suite = SurvivalSuite(list(tests) or [DeflatedSharpeTest()])
    tuner = RandomTuner(0, parallel=ParallelSettings(max_workers=1))
    return LabRunner(
        tuner=tuner, objective=SharpeObjective(), suite=suite, budget=20, **runner
    ).run(RuleStrategy.bind(TREND), dataset)


def test_a_fixed_rule_is_one_trial_not_twenty_copies(lake_trending, tmp_path):
    """REQ-FLOW-HONEST-4: the budget of 20 used to run 20 identical copies,
    which have no spread, so the luck bar was zero whatever the count."""
    with SqliteState(tmp_path / "state.sqlite") as state:
        state.migrate()
        ledger = TrialLedger(state, tmp_path / "artifacts")
        result = _run(lake_trending, ledger=ledger)
        run = ledger.run(result.run_id)
        assert run is not None and run["budget"] == 1
        assert len(ledger.trials(result.run_id)) == 1
    (report,) = result.survival_reports
    assert result.n_trials_run == 1
    assert report.metrics["n_trials"] == 1
    assert report.metrics["dsr"] == pytest.approx(report.metrics["psr0"])


def test_earlier_looks_raise_the_luck_bar(lake_trending):
    """The same returns judged after 44 earlier looks."""
    (first,) = _run(lake_trending).survival_reports
    (last,) = _run(lake_trending, lineage=LineageEvidence(n_before=44)).survival_reports
    assert last.metrics["n_trials"] == 45
    assert last.metrics["sr_per_bar"] == first.metrics["sr_per_bar"]
    assert last.metrics["sr0_per_bar"] > first.metrics["sr0_per_bar"] == 0
    rng = np.random.default_rng(0)
    series = tuple(LookSeries(rng.normal(0.001, 0.01, 250)) for _ in range(44))
    evidence = LineageEvidence(n_before=44, series=series)
    (spread,) = _run(lake_trending, lineage=evidence).survival_reports
    assert spread.metrics["n_series"] == 45
    assert spread.metrics["sr0_per_bar"] > 0


def test_tests_of_a_search_are_not_needed_with_one_setting(lake_trending):
    """REQ-FLOW-HONEST-17: neither a pass nor a fail, and no verdict alone."""
    result = _run(lake_trending, PBOTest(), DataSnoopingTest())
    assert [r.not_needed for r in result.survival_reports] == [True, True]
    assert {r.notes for r in result.survival_reports} == {"Not needed: one setting"}
    assert result.verdict == "fail"  # nothing judged it
