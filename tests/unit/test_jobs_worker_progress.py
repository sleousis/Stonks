"""A lab worker's progress tree: stored from its heartbeat, cleared when the
job goes back to the queue (docs/design/live-progress.md, section 3)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import httpx2
import pytest

from stonks.app.jobs import JobContext, JobStore
from stonks.core.progress import ProgressTracker, step
from stonks.lab.offload.api_client import LabWorkerApiClient
from stonks.lab.offload.queue import LabQueue
from stonks.store.state import SqliteState


@pytest.fixture
def path(tmp_path):
    p = tmp_path / "state.sqlite"
    with SqliteState(p) as s:
        s.migrate()
    return p


def _tree(label: str = "Tuning") -> str:
    tracker = ProgressTracker()
    tracker.start("Lab run")
    with step("tuning", label, total=4, unit="trial", tracker=tracker) as s:
        s.advance()
        return json.dumps(tracker.snapshot())


def _claimed(path) -> tuple[JobStore, LabQueue, str]:
    store = JobStore(path)
    queue = LabQueue(path)
    job = store.create("lab_run", {}, executor="worker")
    assert queue.claim_next("w1", ["lab_run"]) == job.id
    return store, queue, job.id


def test_worker_progress_stores_the_tree_with_the_server_heartbeat(path):
    store, _, job_id = _claimed(path)
    now = datetime.now(UTC)
    queue = LabQueue(path, clock=lambda: now)
    assert queue.worker_progress(job_id, "w1", 0.3, "Tuning: trial 2 of 4", _tree()) is True
    job = store.get(job_id)
    assert job.progress_tree is not None
    assert [s.key for s in job.steps] == ["tuning"]
    # alive_at is the server's clock, not the worker's
    assert job.alive_at == now


def test_worker_progress_without_a_tree_keeps_the_stored_one(path):
    store, queue, job_id = _claimed(path)
    queue.worker_progress(job_id, "w1", 0.3, "x", _tree())
    queue.worker_progress(job_id, "w1", 0.4, "y")
    job = store.get(job_id)
    assert job.progress == pytest.approx(0.4)
    assert job.progress_tree is not None


def test_worker_progress_ignores_an_unreadable_tree(path):
    store, queue, job_id = _claimed(path)
    queue.worker_progress(job_id, "w1", 0.3, "x", "{not json")
    assert store.get(job_id).progress_tree is None


def test_release_and_requeue_clear_the_tree(path):
    store, queue, job_id = _claimed(path)
    queue.worker_progress(job_id, "w1", 0.3, "x", _tree())
    assert queue.release(job_id, "w1")
    released = store.get(job_id)
    assert released.status == "queued"
    assert released.progress_tree is None and released.steps == []
    assert queue.claim_next("w1", ["lab_run"]) == job_id
    queue.worker_progress(job_id, "w1", 0.3, "x", _tree())
    store.finish(job_id, "cancelled")
    assert queue.requeue(job_id, "w1")
    assert store.get(job_id).progress_tree is None


def test_a_completed_worker_job_never_shows_running_steps(path):
    store, queue, job_id = _claimed(path)
    queue.worker_progress(job_id, "w1", 0.3, "x", _tree())
    store.finish(job_id, "succeeded", result={})
    job = store.get(job_id)
    assert job.progress_tree is not None
    assert job.progress_tree.root.children[0].status == "done"
    assert job.steps == []


def test_the_api_client_sends_the_tree_in_the_heartbeat():
    seen: list[dict] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(json.loads(request.content))
        return httpx2.Response(200, json={"running": True, "cancel_requested": False})

    http = httpx2.Client(base_url="http://127.0.0.1:8000", transport=httpx2.MockTransport(handler))
    client = LabWorkerApiClient("http://127.0.0.1:8000", token="t", http=http)
    tree = json.loads(_tree())
    client.heartbeat("job_1", "w1", progress=0.2, message="m", progress_tree=tree)
    client.heartbeat("job_1", "w1", progress=0.2, message="m")
    assert seen[0]["progress_tree"]["root"]["label"] == "Lab run"
    assert "progress_tree" not in seen[1]


def test_the_remote_heartbeat_sends_the_jobs_tree(path):
    from stonks.lab.offload.remote_worker import _RemoteHeartbeat

    class _Client:
        def __init__(self) -> None:
            self.calls: list[dict] = []

        def heartbeat(self, job_id, worker_id, **kw):
            self.calls.append(kw)
            return {"running": True, "cancel_requested": False}

    class _Worker:
        worker_id = "w1"
        client = _Client()

    store = JobStore(path)
    job = store.create("lab_run", {})
    assert store.claim(job.id)
    beat = _RemoteHeartbeat(_Worker(), job.id, 60)  # type: ignore[arg-type]
    beat.beat()
    assert _Worker.client.calls[-1]["progress_tree"] is None
    ctx = JobContext(job_id=job.id, _store=store)
    ctx.tracker.start("Lab run")
    beat.attach(ctx, store)
    with ctx.step("tuning", "Tuning", total=3, unit="trial"):
        beat.beat()
    sent = _Worker.client.calls[-1]["progress_tree"]
    assert sent["active_path"][0]["key"] == "tuning"


def test_alive_at_of_a_worker_tree_moves_with_each_heartbeat(path):
    store, _, job_id = _claimed(path)
    t0 = datetime.now(UTC)
    clock = {"now": t0}
    queue = LabQueue(path, clock=lambda: clock["now"])
    queue.worker_progress(job_id, "w1", 0.3, "x", _tree())
    clock["now"] = t0 + timedelta(seconds=15)
    queue.worker_progress(job_id, "w1", 0.3, "x", _tree())
    assert store.get(job_id).alive_at == t0 + timedelta(seconds=15)
