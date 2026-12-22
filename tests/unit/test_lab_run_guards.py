"""Lab run guards on the runner: a crashing survival test (REQ-LAB-RUN-9),
the tuner's note on a sampled grid (REQ-LAB-TUNE-10), a validation window
scored too often (REQ-LAB-DATA-13) and who started a run (REQ-LAB-LEDG-10)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import pytest

from stonks.core.protocols import SurvivalReport
from stonks.lab.dataset import LabDataset
from stonks.lab.runner import LabRunner
from stonks.lab.survival.base import SurvivalSuite
from stonks.lab.trials import TrialLedger
from stonks.store.state import SqliteState
from stonks.strategies.examples.buy_and_hold import BuyAndHold


@dataclass
class _Tuned:
    best_params: dict
    best_score: float
    history: list
    trials: list | None = None


class _Tuner:
    seed = 3

    def __init__(self, note: str | None = None) -> None:
        self.search_note = note

    def tune(self, strategy_cls, param_space, objective, dataset, budget):
        history = [({"ticker": "X.US", "allocation": 0.5}, 0.2)]
        return _Tuned(history[0][0], 0.2, history)


class _Objective:
    name = "fake"
    direction = "maximize"

    def score(self, strategy, dataset):
        return 0.0


class _Passes:
    id = "passes"

    def run(self, strategy, context):
        return SurvivalReport(test_id=self.id, passed=True, metrics={})


class _Crashes:
    id = "crashes"

    def run(self, strategy, context):
        raise RuntimeError("boom")


def _ds(start=date(2024, 1, 1), end=date(2024, 6, 1)):
    return LabDataset(lake=None, universe=["X.US"], start=start, end=end)


@pytest.fixture
def ledger(tmp_path):
    state = SqliteState(tmp_path / "state.sqlite")
    state.migrate()
    yield TrialLedger(state, tmp_path / "artifacts")
    state.close()


def _runner(tests=(), ledger=None, tuner=None, **kw):
    return LabRunner(
        tuner=tuner or _Tuner(),
        objective=_Objective(),
        suite=SurvivalSuite(list(tests)),
        budget=1,
        ledger=ledger,
        **kw,
    )


# ---- REQ-LAB-RUN-9 ---------------------------------------------------------


def test_a_crashing_survival_test_fails_the_run_but_keeps_the_other_reports(ledger):
    result = _runner([_Crashes(), _Passes()], ledger=ledger).run(BuyAndHold, _ds())
    assert result.verdict == "fail"
    crashed, passed = result.survival_reports
    assert crashed.test_id == "crashes" and not crashed.passed
    assert crashed.notes.startswith("error:")
    assert passed.test_id == "passes" and passed.passed
    assert ledger.run(result.run_id)["verdict"] == "fail"


# ---- REQ-LAB-TUNE-10 -------------------------------------------------------


def test_the_tuners_note_on_its_search_rides_on_the_result():
    note = "The grid has 25 settings, more than the budget of 4, so ..."
    result = _runner([_Passes()], tuner=_Tuner(note)).run(BuyAndHold, _ds())
    assert result.search_note == note
    assert result.manifest["search_note"] == note


def test_no_note_when_the_tuner_tried_everything():
    result = _runner([_Passes()]).run(BuyAndHold, _ds())
    assert result.search_note is None
    assert "search_note" not in result.manifest


# ---- REQ-LAB-DATA-13 -------------------------------------------------------


def _limited(n: int):
    from stonks.config import Settings

    return Settings.model_validate({"lab": {"window_reuse_limit": n}})


def _reuse(result):
    issues = result.preflight.issues if result.preflight is not None else []
    return [i for i in issues if i.code == "reused_window"]


def test_the_window_reuse_default_is_ten():
    from stonks.config import Settings

    assert Settings().lab.window_reuse_limit == 10


def test_a_window_scored_past_the_limit_warns(ledger):
    settings = _limited(2)
    runs = [
        _runner([_Passes()], ledger=ledger, settings=settings).run(BuyAndHold, _ds())
        for _ in range(3)
    ]
    assert not _reuse(runs[0]) and not _reuse(runs[1])
    (issue,) = _reuse(runs[2])
    assert issue.severity == "warning"
    assert issue.details["runs"] == 2 and issue.details["limit"] == 2
    assert "2 times" in issue.message
    assert runs[2].manifest["preflight"]["issues"][-1]["code"] == "reused_window"


def test_another_window_or_class_does_not_count(ledger):
    settings = _limited(1)
    _runner([_Passes()], ledger=ledger, settings=settings).run(BuyAndHold, _ds())
    later = _ds(start=date(2024, 1, 1), end=date(2024, 9, 1))
    result = _runner([_Passes()], ledger=ledger, settings=settings).run(BuyAndHold, later)
    assert not _reuse(result)


def test_the_strict_preflight_refuses_a_reused_window(ledger):
    from stonks.lab.preflight import PreflightError

    settings = _limited(1)
    _runner([_Passes()], ledger=ledger, settings=settings).run(BuyAndHold, _ds())
    strict = _runner([_Passes()], ledger=ledger, settings=settings, strict_preflight=True)
    with pytest.raises(PreflightError, match="validation window"):
        strict.run(BuyAndHold, _ds())


def test_a_limit_of_zero_turns_the_warning_off(ledger):
    settings = _limited(0)
    for _ in range(2):
        result = _runner([_Passes()], ledger=ledger, settings=settings).run(BuyAndHold, _ds())
    assert not _reuse(result)


# ---- REQ-LAB-LEDG-10 -------------------------------------------------------


def test_the_ledger_records_who_started_a_run(ledger):
    from stonks.lab.trials import starter

    result = _runner([_Passes()], ledger=ledger, started_by=starter("cli")).run(BuyAndHold, _ds())
    assert ledger.run(result.run_id)["started_by"] == "cli"
    unknown = _runner([_Passes()], ledger=ledger).run(BuyAndHold, _ds())
    assert ledger.run(unknown.run_id)["started_by"] is None


def test_starter_names_the_kind_and_who():
    from stonks.lab.trials import starter

    assert starter("user", "usr_1") == "user:usr_1"
    assert starter("assistant", "rs_9") == "assistant:rs_9"
    assert starter("scheduler") == "scheduler"


def _job(state, job_id, owner=None, worker=None):
    state.execute(
        "INSERT INTO jobs (id, kind, params_json, status, progress, created_at, owner_id,"
        " worker_id) VALUES (?, 'lab_run', '{}', 'running', 0, '2026-01-01T00:00:00', ?, ?)",
        [job_id, owner, worker],
    )
    # the legacy fill names the sole human as owner: undo it for a job nobody owns
    state.execute("UPDATE jobs SET owner_id = ? WHERE id = ?", [owner, job_id])


def test_a_jobs_starter_is_its_owner_then_its_worker_then_the_scheduler(ledger):
    from stonks.app.lab import job_started_by

    state = ledger.state
    _job(state, "j1", owner="usr_1", worker="lw_a")
    _job(state, "j2", worker="lw_a")
    _job(state, "j3")
    assert job_started_by(state, "j1") == "user:usr_1"
    assert job_started_by(state, "j2") == "worker:lw_a"
    assert job_started_by(state, "j3") == "scheduler"
    assert job_started_by(state, "missing") is None
