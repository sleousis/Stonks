"""What is left of a stopped lab job, and a finished one put on trial later.

REQ-LAB-STATE-2: a stopped run answers with its stages and trials, never a
verdict. REQ-LAB-SWEEP-7: a cancelled sweep keeps the rows that finished and
marks the rest cancelled. REQ-LAB-XAREA-7: a passing run goes on trial with
no second run. REQ-LAB-LEDG-8: counts beside the figures. REQ-LAB-XAREA-5:
the lab waits for the lake writer.
"""

from __future__ import annotations

import json
import threading
import time
from datetime import date
from pathlib import Path

import pytest

import stonks.app.lab as lab_module
import stonks.app.sweep as sweep_module
import stonks.lab.tuning.base as tuning_base
from stonks.app.housekeeping import run_api_housekeeping
from stonks.app.lab import LabRunRequest
from stonks.app.strategies import StrategyRef
from stonks.app.sweep import SweepRequest
from stonks.core.protocols import SurvivalReport
from stonks.lab.parallel import MAX_WORKERS_ENV
from stonks.lab.trials import TrialLedger
from stonks.registry.store import FITTED_SUBDIR
from tests.integration.app.conftest import AUTH

MOMENTUM = "stonks.strategies.examples.momentum:Momentum"
WHY = {"hypothesis": "Winners keep winning for months", "premortem": "Chop"}


class _Test:
    def __init__(self, test_id: str, passed: bool) -> None:
        self.id = test_id
        self.passed = passed

    def run(self, strategy, context) -> SurvivalReport:
        return SurvivalReport(test_id=self.id, passed=self.passed, metrics={})


@pytest.fixture
def verdict(monkeypatch):
    """Make every robustness test pass, or fail, without running it."""

    def use(passed: bool) -> None:
        monkeypatch.setattr(
            lab_module, "build_survival_test", lambda name, options=None, **_: _Test(name, passed)
        )

    return use


def _request(**extra) -> LabRunRequest:
    base = {
        "strategy": StrategyRef(class_path=MOMENTUM),
        "universe": ["UP.US", "DOWN.US"],
        "start": date(2025, 10, 1),
        "end": date(2026, 4, 1),
        "budget": 2,
        "survival_tests": ["oos"],
    }
    return LabRunRequest(**{**base, **WHY, **extra})


def _ledger(services, state) -> TrialLedger:
    return TrialLedger(state, services.context.settings.registry.artifacts_dir)


def _strategies(services) -> int:
    with services.context.state() as state:
        return int(state.sql("SELECT COUNT(*) FROM strategies")[0][0])


@pytest.fixture
def held_trial(monkeypatch):
    """Trials run here, in order, and the third waits for the gate."""
    monkeypatch.setenv(MAX_WORKERS_ENV, "1")
    gate, reached = threading.Event(), threading.Event()
    real = tuning_base._run_trial

    def held(state, task):
        if task[0] == 2:
            reached.set()
            gate.wait(60)
        return real(state, task)

    monkeypatch.setattr(tuning_base, "_run_trial", held)
    yield gate, reached
    gate.set()


# ---- a stopped run (REQ-LAB-STATE-2) ---------------------------------------


def test_a_cancelled_run_answers_with_its_stages_and_trials(services, client, held_trial):
    gate, reached = held_trial
    job = services.lab.submit_lab_run(_request(budget=4))
    url = f"/api/lab/runs/{job.id}/partial"
    try:
        assert reached.wait(60)
        assert client.get(url, headers=AUTH).status_code == 409  # still running
        services.jobs.cancel(job.id)
    finally:
        gate.set()
    assert services.jobs.wait(job.id, timeout=120).status == "cancelled"
    reply = client.get(url, headers=AUTH)
    assert reply.status_code == 200, reply.text
    body = reply.json()
    assert body["status"] == "cancelled"
    assert body["has_verdict"] is False
    assert body["reason"] is None
    assert "verdict" not in body
    states = {s["key"]: s["state"] for s in body["stages"]}
    assert states["data"] == "done"
    assert states["tuning"] == "stopped"
    assert states["survival"] == states["verdict"] == "not_reached"
    assert body["n_trials_run"] == len(body["trials"]["trials"]) >= 2
    assert body["n_trials_class"] >= body["n_trials_run"]
    # the shared ledger says stopped too, not error
    run = client.get(f"/api/lab/ledger/{body['run_id']}", headers=AUTH)
    assert run.status_code == 200, run.text
    assert run.json()["robustness"] == "stopped"


def test_a_finished_run_has_no_partial_result(services, client, verdict):
    verdict(True)
    job = services.lab.submit_lab_run(_request())
    assert services.jobs.wait(job.id, timeout=120).status == "succeeded"
    assert client.get(f"/api/lab/runs/{job.id}/partial", headers=AUTH).status_code == 409


def test_a_run_judged_before_it_failed_says_so(services, client, verdict, monkeypatch):
    """Saving the strategy failed after the pass: the ledger has a verdict."""
    verdict(True)

    def broken(*_args, **_kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(lab_module.StrategyRegistry, "register", broken)
    job = services.lab.submit_lab_run(_request(register_if_passes=True))
    assert services.jobs.wait(job.id, timeout=120).status == "failed"
    body = client.get(f"/api/lab/runs/{job.id}/partial", headers=AUTH).json()
    assert body["has_verdict"] is True
    assert "nothing was registered" in body["reason"]


# ---- a stopped sweep (REQ-LAB-SWEEP-7) -------------------------------------


def test_a_cancelled_sweep_keeps_its_finished_rows(services, client, monkeypatch):
    monkeypatch.setenv(MAX_WORKERS_ENV, "1")
    reached, gate = threading.Event(), threading.Event()
    real = sweep_module.run_tasks

    def held(*args, **kwargs):
        on_result = kwargs["on_result"]

        def tell(*result):
            on_result(*result)
            reached.set()
            gate.wait(60)

        return real(*args, **{**kwargs, "on_result": tell})

    monkeypatch.setattr(sweep_module, "run_tasks", held)
    request = SweepRequest(
        universe=["UP.US", "DOWN.US"],
        start=date(2025, 10, 1),
        end=date(2026, 4, 1),
        budget=1,
        survival_tests=["oos"],
        strategies=["buy_and_hold", "momentum"],
        **WHY,
    )
    job = services.lab.submit_sweep(request)
    url = f"/api/lab/sweeps/{job.id}/result"
    try:
        assert reached.wait(120)
        assert client.get(url, headers=AUTH).status_code == 409
        services.jobs.cancel(job.id)
    finally:
        gate.set()
    assert services.jobs.wait(job.id, timeout=120).status == "cancelled"
    body = client.get(url, headers=AUTH).json()
    assert body["stopped"] is True
    verdicts = [r["verdict"] for r in body["rows"]]
    assert len(verdicts) == 3  # buy and hold per ticker, momentum on the basket
    finished = [r for r in body["rows"] if r["verdict"] != "cancelled"]
    assert finished and body["cancelled"] == len(verdicts) - len(finished) > 0
    with services.context.state() as state:
        known = {r["id"] for r in state.sql("SELECT id FROM lab_runs")}
    for row in finished:
        assert row["run_id"] in known
        assert row["n_trials_class"] >= row["n_trials"] >= 1


# ---- on trial with no second run (REQ-LAB-XAREA-7) -------------------------


def _finished(services, **extra):
    job = services.lab.submit_lab_run(_request(**extra))
    done = services.jobs.wait(job.id, timeout=120)
    assert done.status == "succeeded", done.error
    return job


def test_a_passing_run_goes_on_trial_once(services, client, verdict):
    verdict(True)
    job = _finished(services)
    result = client.get(f"/api/lab/runs/{job.id}/result", headers=AUTH).json()
    assert result["registered_strategy_id"] is None
    assert result["fitted_sha256"]
    with services.context.state() as state:
        runs = int(state.sql("SELECT COUNT(*) FROM lab_runs")[0][0])
    before = _strategies(services)

    first = client.post(f"/api/lab/runs/{job.id}/register", headers=AUTH)
    assert first.status_code == 200, first.text
    sid = first.json()["registered_strategy_id"]
    again = client.post(f"/api/lab/runs/{job.id}/register", headers=AUTH)
    assert again.json()["registered_strategy_id"] == sid
    assert _strategies(services) == before + 1
    with services.context.state() as state:
        assert int(state.sql("SELECT COUNT(*) FROM lab_runs")[0][0]) == runs  # no new run

    detail = client.get(f"/api/strategies/{sid}", headers=AUTH).json()
    assert detail["status"] == "shadow"
    assert detail["n_trials"] == result["n_trials_class"]
    change = services.strategies.history(sid)[0]
    assert result["run_id"] in change.reason and change.actor == "lab"
    # the fitted strategy loads from the registry with the run's settings
    with services.context.registry() as registry:
        loaded = registry.load(sid)
    assert {k: loaded.params[k] for k in result["best_params"]} == result["best_params"]
    # opening the result again shows it, and the kept copy is gone
    shown = client.get(f"/api/lab/runs/{job.id}/result", headers=AUTH).json()
    assert shown["registered_strategy_id"] == sid and shown["fitted_sha256"] is None
    artifacts = services.context.settings.registry.artifacts_dir
    assert not (artifacts / FITTED_SUBDIR / result["run_id"]).exists()
    # REQ-LEAD-LIB-8: it keeps the test's daily returns, as a run that
    # registers at its end does, so a list can fold it
    with services.context.state() as state:
        (row,) = state.sql("SELECT artifact_path FROM strategies WHERE id = ?", [sid])
    meta = json.loads((Path(artifacts) / row["artifact_path"] / "meta.json").read_text())
    assert meta["test_returns"]["days"]


def test_a_failing_run_cannot_go_on_trial(services, client, verdict):
    verdict(False)
    job = _finished(services)
    before = _strategies(services)
    refused = client.post(f"/api/lab/runs/{job.id}/register", headers=AUTH)
    assert refused.status_code == 409
    assert "did not survive" in refused.json()["detail"]
    assert _strategies(services) == before


def test_a_run_without_a_hypothesis_needs_a_new_run(services, client, verdict):
    """P1: the reason is written before the run, never after a pass."""
    verdict(True)
    job = _finished(services, hypothesis=None, premortem=None)
    assert (
        client.get(f"/api/lab/runs/{job.id}/result", headers=AUTH).json()["fitted_sha256"] is None
    )
    refused = client.post(f"/api/lab/runs/{job.id}/register", headers=AUTH)
    assert refused.status_code == 409
    assert "hypothesis" in refused.json()["detail"]


def test_changed_files_are_not_put_on_trial(services, client, verdict):
    verdict(True)
    job = _finished(services)
    run_id = client.get(f"/api/lab/runs/{job.id}/result", headers=AUTH).json()["run_id"]
    folder = services.context.settings.registry.artifacts_dir / FITTED_SUBDIR / run_id
    (folder / "params.json").write_text("{}")
    before = _strategies(services)
    refused = client.post(f"/api/lab/runs/{job.id}/register", headers=AUTH)
    assert refused.status_code == 409
    assert "changed" in refused.json()["detail"]
    assert _strategies(services) == before


def test_housekeeping_removes_a_kept_strategy_with_its_job(services, verdict):
    verdict(True)
    job = _finished(services)
    settings = services.context.settings
    folder = settings.registry.artifacts_dir / FITTED_SUBDIR
    assert len(list(folder.iterdir())) == 1
    assert run_api_housekeeping(settings)["lab_strategies_pruned"] == 0  # the job is there
    with services.context.state() as state:
        state.execute("DELETE FROM jobs WHERE id = ?", [job.id])
    assert run_api_housekeeping(settings)["lab_strategies_pruned"] == 1
    assert list(folder.iterdir()) == []


# ---- counts beside the figures (REQ-LAB-LEDG-8) ----------------------------


def test_the_ledger_list_and_the_leaderboard_carry_the_count(services, client, verdict):
    verdict(True)
    _finished(services)
    _finished(services, register_if_passes=True)
    with services.context.state() as state:
        expected = _ledger(services, state).n_trials(MOMENTUM)
    items = client.get("/api/lab/ledger", headers=AUTH).json()["items"]
    assert {r["n_trials_class"] for r in items if r["strategy_class"] == MOMENTUM} == {expected}
    board = client.get("/api/strategies/leaderboard", headers=AUTH).json()
    # the seeded strategies never went through the lab: their count is 0
    assert [r["n_trials"] for r in board["rows"] if r["class_path"] == MOMENTUM] == [expected]


# ---- one writer at a time (REQ-LAB-XAREA-5) --------------------------------


def test_the_weekly_verify_never_takes_the_writer_lane(services):
    runner = services.runner
    assert runner._handlers["lab_verify"].lock is None
    assert runner._handlers["lab_ensure"].lock == "lake_write"


def test_runs_that_wait_for_data_leave_the_workers_to_others(services, verdict):
    """Two runs behind a long write are as many as there are workers."""
    verdict(True)
    assert services.context.settings.api.max_concurrent_jobs == 2
    services.runner.register("short_work", lambda params, ctx: "done", cancellable=True)
    holding, release = threading.Event(), threading.Event()

    def batch() -> None:
        holding.set()
        release.wait(120)

    writer = threading.Thread(target=lambda: services.runner.run_in_lane("lake_write", batch))
    writer.start()
    try:
        assert holding.wait(30)
        runs = [services.lab.submit_lab_run(_request(ensure_data=True)) for _ in range(2)]
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if all(services.jobs.get(r.id).status == "running" for r in runs):
                break
            time.sleep(0.05)
        other = services.jobs.submit("short_work", {})
        assert services.jobs.wait(other.id, timeout=20).status == "succeeded"
        assert [services.jobs.get(r.id).status for r in runs] == ["running", "running"]
        # a cancel still reaches a run that only waits
        services.jobs.cancel(runs[1].id)
        assert services.jobs.wait(runs[1].id, timeout=20).status == "cancelled"
    finally:
        release.set()
        writer.join(60)
    assert services.jobs.wait(runs[0].id, timeout=120).status == "succeeded"


def test_the_lab_waits_for_the_backfills_write_batch_and_then_finishes(services, verdict):
    """The backfill holds the ``lake_write`` lane per batch (``run_in_lane``).
    A lab run that needs data waits behind it, then goes on."""
    verdict(True)
    holding, release = threading.Event(), threading.Event()

    def batch() -> None:
        holding.set()
        release.wait(60)

    writer = threading.Thread(target=lambda: services.runner.run_in_lane("lake_write", batch))
    writer.start()
    try:
        assert holding.wait(30)
        job = services.lab.submit_lab_run(_request(ensure_data=True))
        deadline = time.monotonic() + 60
        detail = None
        while time.monotonic() < deadline and detail != "Waiting for the data writer":
            tree = services.jobs.get(job.id).progress_tree
            nodes = tree.root.children if tree else []
            detail = next((n.detail for n in nodes if n.key == "ensure"), None)
            time.sleep(0.05)
        assert detail == "Waiting for the data writer"
        waiting = services.jobs.get(job.id)
        assert waiting.status == "running"
    finally:
        release.set()
        writer.join(60)
    done = services.jobs.wait(job.id, timeout=120)
    assert done.status == "succeeded", done.error
