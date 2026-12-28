"""A lab run job reports live, nested progress (docs/design/live-progress.md,
sections 4.1 and 10): the stage tree, a fraction that only grows, the
ledger run linked to its job, and trials readable while it runs."""

from __future__ import annotations

import threading
import time
from datetime import date

import stonks.lab.tuning.base as tuning_base
from stonks.app.lab import LabRunRequest
from stonks.app.lab_trials import lab_run_trials
from stonks.app.strategies import StrategyRef
from stonks.lab.parallel import MAX_WORKERS_ENV

MOMENTUM = "stonks.strategies.examples.momentum:Momentum"
STAGES = ["data", "preflight", "tuning", "fit", "survival", "verdict", "benchmark"]


def _request() -> LabRunRequest:
    return LabRunRequest(
        strategy=StrategyRef(class_path=MOMENTUM),
        universe=["UP.US", "DOWN.US"],
        start=date(2025, 10, 1),
        end=date(2026, 4, 1),
        budget=4,
        survival_tests=["oos", "period_stability"],
    )


def _child(node: dict, key: str) -> dict:
    return next(c for c in node["children"] if c["key"] == key)


def _tree(services, job_id: str) -> dict | None:
    tree = services.jobs.get(job_id).progress_tree
    return None if tree is None else tree.model_dump(mode="json")


def _when_tuned(services, job_id: str, n: int) -> dict | None:
    """The stored tree once ``n`` trials are counted, else None."""
    tree = _tree(services, job_id)
    if tree is None:
        return None
    tuning = next((c for c in tree["root"]["children"] if c["key"] == "tuning"), None)
    return tree if tuning is not None and tuning["done"] == n else None


def _until(predicate, job=None, services=None, timeout: float = 60.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if job is not None:
            now = services.jobs.get(job.id)
            assert not now.is_terminal, f"job ended early: {now.status} {now.error}"
        value = predicate()
        if value:
            return value
        time.sleep(0.05)
    raise AssertionError("timed out")


def test_lab_run_job_reports_its_stages_and_trials_while_it_runs(services, monkeypatch):
    monkeypatch.setenv(MAX_WORKERS_ENV, "1")  # trials in this process, in order
    gate = threading.Event()
    real_run_trial = tuning_base._run_trial

    def held_run_trial(state, task):
        if task[0] == 2 and not gate.is_set():
            gate.wait(60)  # hold trial 3 until the test has looked
        return real_run_trial(state, task)

    monkeypatch.setattr(tuning_base, "_run_trial", held_run_trial)

    fractions: list[float] = []
    stop = threading.Event()

    def sample() -> None:
        while not stop.is_set():
            tree = _tree(services, job.id)
            if tree is not None:
                fractions.append(tree["fraction"])
            time.sleep(0.05)

    job = services.lab.submit_lab_run(_request())
    sampler = threading.Thread(target=sample)
    sampler.start()
    try:
        # while trial 3 is held: two trials counted, two in the ledger
        tree = _until(
            lambda: _when_tuned(services, job.id, 2),
            job,
            services,
        )
        root = tree["root"]
        assert [c["key"] for c in root["children"]] == STAGES  # planned up front
        assert _child(root, "data")["status"] == "done"
        tuning = _child(root, "tuning")
        assert (tuning["status"], tuning["total"], tuning["unit"]) == ("running", 4, "trial")
        assert _child(root, "survival")["status"] == "pending"
        assert [s["key"] for s in tree["active_path"]][:1] == ["tuning"]
        with services.context.state() as state:
            runs = state.sql("SELECT id FROM lab_runs WHERE job_id = ?", [job.id])
            assert len(runs) == 1
            run_id = runs[0]["id"]

            def stored() -> bool:
                # a trial is counted first and stored right after
                count = "SELECT COUNT(*) AS n FROM lab_trials WHERE run_id = ?"
                return state.sql(count, [run_id])[0]["n"] == 2

            assert _until(stored, job, services)
        # the trials so far, as the console reads them
        live = lab_run_trials(services.context, services.jobs.get(job.id))
        assert live.run_id == run_id
        assert len(live.trials) == 2
    finally:
        gate.set()
        done = services.jobs.wait(job.id, timeout=600)
        stop.set()
        sampler.join()

    assert done.status == "succeeded", done.error
    final = _tree(services, job.id)
    assert final is not None
    root = final["root"]
    assert all(_child(root, key)["status"] == "done" for key in STAGES)
    assert _child(root, "tuning")["done"] == 4
    survival = _child(root, "survival")
    assert [c["key"] for c in survival["children"]] == ["oos", "period_stability"]
    assert final["fraction"] == 1.0
    assert fractions, "no progress was stored while the run ran"
    assert fractions == sorted(fractions), "the bar went backwards"
    with services.context.state() as state:
        (run,) = state.sql("SELECT job_id FROM lab_runs WHERE id = ?", [done.result["run_id"]])
    assert run["job_id"] == job.id
