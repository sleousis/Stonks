"""LabRunner records every run in the trial ledger (BL-04) with a manifest (BL-06)."""

from __future__ import annotations

import json
import math
import time
from dataclasses import dataclass
from datetime import date

import numpy as np
import pandas as pd
import pytest

from stonks.config import Settings
from stonks.core.protocols import SurvivalReport, TunerResult
from stonks.core.timing import timed
from stonks.lab.dataset import LabDataset
from stonks.lab.runner import LAB_RUN_CRASH_MESSAGE, LAB_RUN_STOPPED_MESSAGE, LabRunner
from stonks.lab.survival.base import SurvivalSuite
from stonks.lab.trials import LabRunContext, TrialLedger
from stonks.registry.artifact import ArtifactBundle
from stonks.store.state import SqliteState
from stonks.strategies.examples.buy_and_hold import BuyAndHold

CLASS_PATH = f"{BuyAndHold.__module__}:{BuyAndHold.__name__}"


@dataclass
class _Tuned:  # TunerResult plus BL-07's duck-typed ``trials``
    best_params: dict
    best_score: float
    history: list
    trials: list | None = None


@dataclass
class _Outcome:
    score: float
    returns: object
    n_bars: int


class _Tuner:
    seed = 11

    def __init__(self, n=3, fail_last=False, with_returns=False, ledger=None):
        self.n, self.fail_last, self.with_returns, self.ledger = n, fail_last, with_returns, ledger
        self.open_runs_seen: list[dict] = []

    def tune(self, strategy_cls, param_space, objective, dataset, budget):
        if self.ledger is not None:  # pre-registration must already be on disk
            self.open_runs_seen = [r for r in self.ledger.runs() if r["finished_at"] is None]
        history = []
        for i in range(self.n):
            score = float("nan") if self.fail_last and i == self.n - 1 else 0.1 * (i + 1)
            history.append(({"ticker": "X.US", "allocation": 0.1 * (i + 1)}, score))
        best = history[0]
        trials = None
        if self.with_returns:
            idx = pd.date_range("2024-01-01", periods=20, freq="D")
            rng = np.random.default_rng(0)
            trials = [
                _Outcome(s, pd.Series(rng.normal(0, 0.01, 20), index=idx), 20) for _, s in history
            ]
        return _Tuned(best[0], best[1], history, trials)


class _Objective:
    name = "fake"
    direction = "maximize"

    def score(self, strategy, dataset):
        return 0.0


class _BindRunTest:
    id = "bind_run"

    def __init__(self):
        self.ctx: LabRunContext | None = None
        self.ran_after_bind = False

    def bind_run(self, ctx):
        self.ctx = ctx

    def run(self, strategy, context):
        self.ran_after_bind = self.ctx is not None
        return SurvivalReport(test_id=self.id, passed=True, metrics={})


class _FailingTest:
    id = "fails"

    def run(self, strategy, context):
        return SurvivalReport(test_id=self.id, passed=False, metrics={})


class _Boom:
    def tune(self, *a, **k):
        raise RuntimeError("tuner exploded")


def _ds():
    return LabDataset(lake=None, universe=["X.US"], start=date(2024, 1, 1), end=date(2024, 6, 1))


@pytest.fixture
def ledger(tmp_path):
    state = SqliteState(tmp_path / "state.sqlite")
    state.migrate()
    yield TrialLedger(state, tmp_path / "artifacts")
    state.close()


def _runner(tuner, tests=(), ledger=None, **kw):
    return LabRunner(
        tuner=tuner,
        objective=_Objective(),
        suite=SurvivalSuite(list(tests)),
        budget=3,
        ledger=ledger,
        **kw,
    )


def test_result_carries_trial_data_without_a_ledger():
    result = _runner(_Tuner(n=3)).run(BuyAndHold, _ds())
    assert result.run_id.startswith("lab_")
    assert len(result.history) == 3
    assert result.n_trials_run == 3
    assert result.n_trials_class == 3
    assert [t.trial_index for t in result.trials] == [0, 1, 2]
    assert result.trial_matrix is None
    assert result.manifest["seeds"]["tuner"] == 11


def test_run_writes_trials_and_pre_registration(ledger):
    tuner = _Tuner(n=4, ledger=ledger)
    result = _runner(tuner, tests=[_BindRunTest()], ledger=ledger).run(
        BuyAndHold, _ds(), hypothesis="markets rise", premortem="survivorship"
    )
    # The pre-registration row existed before the tuner ran.
    assert [r["hypothesis"] for r in tuner.open_runs_seen] == ["markets rise"]
    run = ledger.run(result.run_id)
    assert run["strategy_class"] == CLASS_PATH
    assert run["hypothesis"] == "markets rise" and run["premortem"] == "survivorship"
    assert run["tuner"] == "_Tuner" and run["objective"] == "fake"
    # buy and hold has nothing to tune: one trial is asked for (REQ-FLOW-HONEST-4)
    assert run["budget"] == 1 and run["seed"] == 11
    assert run["verdict"] == "pass" and run["finished_at"]
    assert run["manifest"]["seeds"]["tuner"] == 11
    assert run["dataset"]["universe"] == ["X.US"]
    assert len(ledger.trials(result.run_id)) == 4


def test_run_writes_a_t_by_n_matrix_when_the_tuner_reports_returns(ledger):
    result = _runner(_Tuner(n=3, with_returns=True), ledger=ledger).run(BuyAndHold, _ds())
    assert ledger.trial_matrix(result.run_id).values.shape == (20, 3)
    assert result.trial_matrix.values.shape == (20, 3)
    assert all(t.n_bars == 20 for t in ledger.trials(result.run_id))


def test_failed_trials_are_stored_as_failed(ledger):
    result = _runner(_Tuner(n=3, fail_last=True), ledger=ledger).run(BuyAndHold, _ds())
    trials = ledger.trials(result.run_id)
    assert trials[2].status == "failed" and math.isnan(trials[2].score)


def test_two_runs_of_one_class_count_2n(ledger):
    _runner(_Tuner(n=5), ledger=ledger).run(BuyAndHold, _ds())
    second = _runner(_Tuner(n=5), ledger=ledger).run(BuyAndHold, _ds())
    assert ledger.n_trials(CLASS_PATH) == 10
    assert second.n_trials_run == 5
    assert second.n_trials_class == 10


def test_bind_run_is_called_before_the_suite_runs(ledger):
    test = _BindRunTest()
    result = _runner(_Tuner(n=2, with_returns=True), [test], ledger=ledger).run(BuyAndHold, _ds())
    assert test.ran_after_bind
    ctx = test.ctx
    assert ctx.run_id == result.run_id
    assert ctx.ledger is ledger
    assert ctx.setup.budget == 1
    assert ctx.n_trials_run == 2 and ctx.n_trials_class == 2
    assert ctx.trial_matrix.values.shape == (20, 2)


def test_verdict_fail_is_recorded(ledger):
    result = _runner(_Tuner(), [_FailingTest()], ledger=ledger).run(BuyAndHold, _ds())
    assert ledger.run(result.run_id)["verdict"] == "fail"


def test_a_crashing_run_is_recorded_as_error(ledger):
    with pytest.raises(RuntimeError, match="exploded"):
        _runner(_Boom(), ledger=ledger).run(BuyAndHold, _ds(), hypothesis="h")
    (run,) = ledger.runs()
    assert run["verdict"] == "error" and run["hypothesis"] == "h"


def test_a_crashing_run_keeps_a_plain_message_and_the_raw_error(ledger):
    with pytest.raises(RuntimeError, match="exploded"):
        _runner(_Boom(), ledger=ledger).run(BuyAndHold, _ds())
    (run,) = ledger.runs()
    assert run["error"] == LAB_RUN_CRASH_MESSAGE
    assert "RuntimeError" not in run["error"]
    assert run["error_detail"] == "RuntimeError: tuner exploded"


def test_the_raw_error_of_a_crashed_run_hides_configured_secrets(ledger):
    class _Leaky:
        def tune(self, *a, **k):
            raise RuntimeError("vendor said no to key hunter2-secret")

    settings = Settings.model_validate({"sources": {"eodhd": {"api_key": "hunter2-secret"}}})
    with pytest.raises(RuntimeError):
        _runner(_Leaky(), ledger=ledger, settings=settings).run(BuyAndHold, _ds())
    (run,) = ledger.runs()
    assert "hunter2-secret" not in run["error_detail"]
    assert "RuntimeError" in run["error_detail"]


def test_a_run_stopped_before_it_finished_says_so_without_a_raw_error(ledger):
    class _Stop(BaseException):
        pass

    class _Stopped:
        def tune(self, *a, **k):
            raise _Stop()

    with pytest.raises(_Stop):
        _runner(_Stopped(), ledger=ledger).run(BuyAndHold, _ds())
    (run,) = ledger.runs()
    assert run["verdict"] == "error"
    assert run["error"] == LAB_RUN_STOPPED_MESSAGE and run["error_detail"] is None


def test_artifact_meta_lands_in_meta_json(ledger, tmp_path):
    result = _runner(_Tuner(n=3), ledger=ledger).run(
        BuyAndHold, _ds(), hypothesis="h1", premortem="p1"
    )
    ArtifactBundle(
        path=tmp_path / "art", class_path=CLASS_PATH, params={}, meta=result.artifact_meta
    ).save()
    meta = json.loads((tmp_path / "art" / "meta.json").read_text())
    assert meta["lab_run_id"] == result.run_id
    assert meta["n_trials_total"] == 3
    assert meta["hypothesis"] == "h1" and meta["premortem"] == "p1"
    assert meta["manifest"]["seeds"]["tuner"] == 11
    assert "config_hash" in meta["manifest"]


def _result(reports):
    from stonks.lab.runner import LabRunResult

    return LabRunResult(
        strategy_cls=BuyAndHold,
        best_params={},
        best_score=0.0,
        strategy=BuyAndHold({"ticker": "X.US"}),
        survival_reports=reports,
        verdict="pass",
    )


def test_artifact_meta_carries_the_signal_ic_estimate():
    ic = SurvivalReport("signal_ic", True, {"ic_estimate": 0.031, "ic_horizon": 5.0}, "")
    meta = _result([SurvivalReport("oos", True, {}, ""), ic]).artifact_meta
    assert meta["ic_estimate"] == pytest.approx(0.031) and meta["ic_horizon"] == 5
    # n/a (small universe) or no signal_ic test: no estimate recorded
    na = SurvivalReport("signal_ic", True, {"n_tickers": 2.0}, "n/a")
    assert "ic_estimate" not in _result([na]).artifact_meta
    assert "ic_estimate" not in _result([]).artifact_meta


def test_plain_tuner_result_still_works(ledger):
    class _Plain:
        def tune(self, strategy_cls, param_space, objective, dataset, budget):
            p = {"ticker": "X.US", "allocation": 0.5}
            return TunerResult(best_params=p, best_score=1.0, history=[(p, 1.0)])

    result = _runner(_Plain(), ledger=ledger).run(BuyAndHold, _ds())
    assert result.n_trials_run == 1
    assert result.manifest["seeds"]["tuner"] is None


class _Labelled(BuyAndHold):
    """A strategy whose labels look five bars ahead (BL-20)."""

    label_horizon_bars = 5


class _ContextSpy:
    id = "spy"

    def __init__(self):
        self.contexts: list = []

    def run(self, strategy, context):
        self.contexts.append(context)
        context.stitched_oos_report = object()  # what walk-forward leaves behind
        return SurvivalReport(test_id=self.id, passed=True, metrics={})


def test_suite_sees_the_dataset_embargoed_for_the_strategy():
    spy = _ContextSpy()
    ds = _ds()
    _runner(_Tuner(n=1), tests=[spy]).run(_Labelled, ds)
    (context,) = spy.contexts
    assert context.embargo_bars == 5
    assert ds.embargo_bars == 0


def test_each_run_gets_a_fresh_dataset_so_nothing_leaks_between_runs():
    spy = _ContextSpy()
    ds = _ds()
    runner = _runner(_Tuner(n=1), tests=[spy])
    runner.run(BuyAndHold, ds)
    runner.run(BuyAndHold, ds)
    first, second = spy.contexts
    assert first is not ds and second is not first
    assert ds.stitched_oos_report is None
    assert second.benchmark == ds.benchmark and second.universe == ds.universe


def test_a_ledger_failure_while_recording_an_error_keeps_the_original_exception(ledger):
    def _broken(run_id, verdict, **_kw):
        raise OSError("disk full")

    ledger.finish_run = _broken
    with pytest.raises(RuntimeError, match="exploded"):
        _runner(_Boom(), ledger=ledger).run(BuyAndHold, _ds())


# ---- RS-39 and RS-40 ----------------------------------------------------------------------


def test_an_empty_suite_is_never_a_pass():
    result = _runner(_Tuner(n=2)).run(BuyAndHold, _ds())
    assert result.survival_reports == []
    assert result.verdict == "fail"


def test_trial_matrix_keeps_the_trial_dates():
    from stonks.core.protocols import TrialOutcome
    from stonks.lab.trials import trials_from_tuning

    idx = pd.date_range("2024-03-01", periods=5, freq="D").values
    late = pd.date_range("2024-03-03", periods=5, freq="D").values
    outcomes = [
        TrialOutcome({"a": 1}, 0.5, returns=np.arange(5.0), index=idx),
        TrialOutcome({"a": 2}, 0.1, returns=np.arange(5.0) + 10, index=late),
    ]
    tuned = _Tuned({"a": 1}, 0.5, [({"a": 1}, 0.5), ({"a": 2}, 0.1)], outcomes)
    _, matrix = trials_from_tuning(tuned)
    assert np.issubdtype(matrix.index.dtype, np.datetime64)
    assert len(matrix.index) == 7  # outer join on dates, not positions
    assert matrix.index[0] == idx[0] and matrix.index[-1] == late[-1]
    assert np.isnan(matrix.values[0, 1])  # trial 2 starts two days later
    assert matrix.values[2, 1] == 10.0


def test_a_family_run_hands_the_suite_the_family_count(ledger):
    """Roadmap 22.9: runs of one research session share a trial family."""
    from stonks.lab.trials import LabRunSpec, TrialRecord

    ledger.record_run(
        LabRunSpec("other:Class", family="rs_x"), [TrialRecord(i, {}, 0.1) for i in range(5)]
    )
    probe = _BindRunTest()
    result = _runner(_Tuner(n=3), tests=[probe], ledger=ledger).run(
        BuyAndHold, _ds(), family="rs_x"
    )
    assert ledger.run(result.run_id)["family"] == "rs_x"
    assert probe.ctx is not None and probe.ctx.n_trials_family == 8
    assert result.n_trials_family == 8


def test_a_run_outside_a_family_counts_no_family(ledger):
    probe = _BindRunTest()
    result = _runner(_Tuner(n=3), tests=[probe], ledger=ledger).run(BuyAndHold, _ds())
    assert ledger.run(result.run_id)["family"] is None
    assert probe.ctx is not None and probe.ctx.n_trials_family == 0


def test_a_run_records_where_its_time_went(ledger):
    """REQ-LEAD-SPEED-6: the parts are stored with the run, before its
    verdict freezes it."""

    class _Slow(_BindRunTest):
        def run(self, strategy, context):
            with timed("scoring"):
                time.sleep(0.05)
            return super().run(strategy, context)

    result = _runner(_Tuner(n=2), [_Slow()], ledger=ledger).run(BuyAndHold, _ds())
    assert result.timing.slowest in {"scoring", "other"}
    assert result.timing.scoring >= 0.04
    assert ledger.run(result.run_id)["manifest"]["timing"] == result.timing.to_dict()


def test_a_crashing_run_keeps_the_time_it_spent(ledger):
    with pytest.raises(RuntimeError, match="exploded"):
        _runner(_Boom(), ledger=ledger).run(BuyAndHold, _ds())
    (run,) = ledger.runs()
    assert run["manifest"]["timing"]["other"] >= 0
