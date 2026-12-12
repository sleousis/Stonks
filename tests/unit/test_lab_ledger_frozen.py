"""REQ-LAB-LEDG-9 (P2): after the verdict, a lab run and its trials are
never edited or deleted. A database trigger refuses it, whoever asks."""

from __future__ import annotations

import sqlite3

import pytest

from stonks.lab.trials import LabRunSpec, TrialLedger, TrialRecord
from stonks.store.state import SqliteState


@pytest.fixture
def ledger(tmp_path):
    state = SqliteState(tmp_path / "state.sqlite")
    state.migrate()
    yield TrialLedger(state, tmp_path / "artifacts")
    state.close()


def _run(ledger: TrialLedger, *, verdict: str | None) -> str:
    run_id = ledger.start_run(LabRunSpec(strategy_class="m:C", budget=2))
    ledger.record_trials(
        run_id,
        [
            TrialRecord(trial_index=0, params={"a": 1}, score=0.5),
            TrialRecord(trial_index=1, params={"a": 2}, score=0.7),
        ],
    )
    if verdict is not None:
        ledger.finish_run(run_id, verdict)  # type: ignore[arg-type]
    return run_id


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE lab_runs SET verdict = 'pass' WHERE id = ?",
        "UPDATE lab_runs SET hypothesis = 'rewritten' WHERE id = ?",
        "DELETE FROM lab_runs WHERE id = ?",
        "UPDATE lab_trials SET score = 9.9 WHERE run_id = ?",
        "DELETE FROM lab_trials WHERE run_id = ?",
    ],
)
def test_a_finished_run_and_its_trials_are_frozen(ledger, sql):
    run_id = _run(ledger, verdict="fail")
    with pytest.raises(sqlite3.IntegrityError, match="append-only after the verdict"):
        ledger.state.execute(sql, [run_id])
    run = ledger.run(run_id)
    assert run is not None and run["verdict"] == "fail"
    assert [t.score for t in ledger.trials(run_id)] == [0.5, 0.7]


def test_a_second_verdict_is_refused(ledger):
    run_id = _run(ledger, verdict="pass")
    with pytest.raises(sqlite3.IntegrityError):
        ledger.finish_run(run_id, "error", error="late")
    run = ledger.run(run_id)
    assert run is not None and run["verdict"] == "pass"


def test_an_open_run_still_takes_its_writes(ledger):
    """Before the verdict the runner replaces trials, stores seeds and
    beats its heartbeat, and the reaper may close it."""
    run_id = _run(ledger, verdict=None)
    ledger.replace_trials(run_id, [TrialRecord(trial_index=0, params={"a": 3}, score=0.1)])
    ledger.update_seeds(run_id, {"tuner": 7})
    ledger.touch(run_id)
    ledger.finish_run(run_id, "pass")
    run = ledger.run(run_id)
    assert run is not None and run["verdict"] == "pass"
    assert run["manifest"]["seeds"] == {"tuner": 7}
    assert [t.score for t in ledger.trials(run_id)] == [0.1]


def test_the_heartbeat_of_a_finished_run_writes_nothing(ledger):
    run_id = _run(ledger, verdict="fail")
    ledger.touch(run_id)  # guarded by verdict IS NULL, so no row matches
