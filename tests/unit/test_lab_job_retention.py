"""Finished lab jobs are kept 180 days, then pruned, and the trial ledger
rows they point to stay forever (REQ-LAB-PERF-6, REQ-LAB-LEDG-9). Other
jobs keep their 30 days (REQ-API-JOBS-13)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from stonks.app.housekeeping import run_api_housekeeping
from stonks.app.jobs import JobExpired, JobStore
from stonks.config import Settings
from stonks.retention import RetentionContext, RetentionSettings, run_retention
from stonks.store.state import SqliteState

NOW = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "state.sqlite"
    with SqliteState(path) as state:
        state.migrate()
    return path


def _ended(store: JobStore, db, kind: str, days_ago: float, *, status="succeeded") -> str:
    job = store.create(kind, {}, owner_id="u1")
    store.finish(job.id, status, result={"verdict": "pass"})
    at = (NOW - timedelta(days=days_ago)).isoformat(timespec="microseconds")
    with SqliteState(db) as s:
        s.execute("UPDATE jobs SET finished_at=?, created_at=? WHERE id=?", [at, at, job.id])
    return job.id


def _ledger_run(db, job_id: str) -> None:
    with SqliteState(db) as s:
        s.execute(
            "INSERT INTO lab_runs (id, strategy_class, started_at, finished_at, verdict, job_id)"
            " VALUES (?, 'm:C', ?, ?, 'pass', ?)",
            ["lab_1", "2026-01-01T00:00:00+00:00", "2026-01-01T01:00:00+00:00", job_id],
        )
        s.execute(
            "INSERT INTO lab_trials (run_id, trial_index, params_json, score, status)"
            " VALUES ('lab_1', 0, '{}', 1.0, 'ok')"
        )


def _retention(db, *, dry_run=False, **settings):
    with SqliteState(db) as state:
        ctx = RetentionContext(
            settings=RetentionSettings(**settings), now=NOW, state=state, dry_run=dry_run
        )
        report = run_retention(ctx, stores=("state",))
    return next(o for o in report.outcomes if o.rule == "lab_jobs")


def test_the_default_keeps_lab_jobs_180_days():
    assert RetentionSettings().lab_job_days == 180


def test_lab_jobs_past_the_limit_go_and_younger_ones_stay(db):
    store = JobStore(db)
    old = _ended(store, db, "lab_run", 200)
    young = _ended(store, db, "lab_sweep", 100)
    running = store.create("lab_run", {})
    other = _ended(store, db, "ingest", 300)  # not a lab job: housekeeping's
    outcome = _retention(db)
    assert outcome.status == "done" and outcome.counts == {"pruned": 1}
    with pytest.raises(JobExpired):
        store.get(old)
    assert store.get(young).status == "succeeded"
    assert store.get(running.id).status == "queued"
    assert store.get(other).status == "succeeded"


def test_a_dry_run_only_counts(db):
    store = JobStore(db)
    old = _ended(store, db, "lab_run", 200)
    assert _retention(db, dry_run=True).counts == {"pruned": 1}
    assert store.get(old).status == "succeeded"


def test_the_ledger_rows_of_a_pruned_job_stay(db):
    store = JobStore(db)
    old = _ended(store, db, "lab_run", 400)
    _ledger_run(db, old)
    _retention(db)
    with SqliteState(db) as s:
        assert s.sql("SELECT COUNT(*) FROM lab_runs")[0][0] == 1
        assert s.sql("SELECT COUNT(*) FROM lab_trials")[0][0] == 1


def test_housekeeping_keeps_lab_jobs_past_30_days_and_prunes_the_rest(db):
    store = JobStore(db)
    lab = _ended(store, db, "lab_run", 60)
    ingest = _ended(store, db, "ingest", 60)
    base = Settings()
    settings = base.model_copy(
        update={
            "state": base.state.model_copy(update={"path": db}),
            "registry": base.registry.model_copy(update={"artifacts_dir": db.parent / "art"}),
        }
    )
    counts = run_api_housekeeping(settings, clock=lambda: NOW, notify_settings=SimpleNamespace())
    assert counts["jobs_pruned"] == 1
    assert store.get(lab).status == "succeeded"
    with pytest.raises(JobExpired):
        store.get(ingest)
