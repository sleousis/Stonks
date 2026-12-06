"""A lab job's trials while it runs: ``lab_runs.job_id`` and the trials read
(docs/design/live-progress.md, section 5)."""

from __future__ import annotations

import pytest

from stonks.lab.trials import LabRunSpec, TrialLedger, TrialRecord
from stonks.store.state import SqliteState


@pytest.fixture
def ledger(tmp_path):
    state = SqliteState(tmp_path / "state.sqlite")
    state.migrate()
    yield TrialLedger(state, tmp_path / "artifacts")
    state.close()


def test_start_run_stores_the_job_id(ledger):
    run_id = ledger.start_run(LabRunSpec(strategy_class="m", budget=4, job_id="job_1"))
    assert ledger.run(run_id)["job_id"] == "job_1"
    assert ledger.run_id_for_job("job_1") == run_id
    assert ledger.run_id_for_job("job_2") is None


def test_a_run_without_a_job_has_none(ledger):
    run_id = ledger.start_run(LabRunSpec(strategy_class="m"))
    assert ledger.run(run_id)["job_id"] is None


def test_the_latest_run_of_a_job_wins(ledger):
    ledger.start_run(LabRunSpec(strategy_class="m", job_id="job_1"), run_id="lab_a")
    ledger.start_run(LabRunSpec(strategy_class="m", job_id="job_1"), run_id="lab_b")
    assert ledger.run_id_for_job("job_1") == "lab_b"


def test_trials_in_finish_order(ledger):
    run_id = ledger.start_run(LabRunSpec(strategy_class="m", job_id="job_1"))
    ledger.record_trials(run_id, [TrialRecord(2, {"x": 2}, 0.5)])
    ledger.record_trials(run_id, [TrialRecord(0, {"x": 0}, 0.1)])
    order = ledger.finish_order(run_id)
    assert order == {2: 1, 0: 2}


def test_the_trials_read_knows_every_lab_run_kind():
    from stonks.app.lab import LAB_RUN_JOB
    from stonks.app.lab_trials import LAB_RUN_KINDS
    from stonks.app.studio import STUDIO_LAB_RUN_JOB

    assert {LAB_RUN_JOB, STUDIO_LAB_RUN_JOB} == LAB_RUN_KINDS
