"""A remote lab worker's heartbeat carries the job's progress tree
(docs/design/live-progress.md, section 3)."""

from __future__ import annotations

from stonks.accounts import Role
from stonks.app.lab_workers import WorkerHeartbeat, WorkerHello
from stonks.core.progress import ProgressTracker, step
from stonks.lab.offload.queue import LabQueue
from tests.integration.auth.helpers import add_user, session_principal


def test_the_heartbeat_stores_the_workers_tree(services, settings):
    admin = session_principal(
        add_user(settings.state.path, "ada@example.com", Role.ADMIN), Role.ADMIN
    )
    services.lab_workers.register(admin, WorkerHello(worker_id="w1", host="h", pid=1, cpus=2))
    job = services.runner.store.create("lab_run", {}, executor="worker")
    assert LabQueue(settings.state.path).claim_next("w1", ["lab_run"]) == job.id
    tracker = ProgressTracker()
    tracker.start("Lab run")
    with step("tuning", "Tuning", total=4, unit="trial", tracker=tracker) as s:
        s.advance()
        tree = tracker.snapshot()
    beat = WorkerHeartbeat.model_validate(
        {"worker_id": "w1", "progress": 0.3, "message": "m", "progress_tree": tree}
    )
    reply = services.lab_workers.heartbeat(admin, job.id, beat)
    assert reply.running is True
    stored = services.jobs.get(job.id)
    assert stored.progress_tree is not None
    assert stored.progress_tree.root.detail == "on worker w1"
    assert [c.key for c in stored.progress_tree.root.children] == ["tuning"]
