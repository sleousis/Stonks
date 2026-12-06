"""A lab run waiting on its data job shows that job's progress under its
"Fetching missing data" step (docs/design/live-progress.md, 4.1)."""

from __future__ import annotations

from types import SimpleNamespace

from stonks.app.jobs import JobProgress
from stonks.app.lab import mirror_job_progress
from stonks.core.progress import ProgressTracker, plan, step, tracking


def _ensure_job_tree() -> JobProgress:
    child = ProgressTracker(label="lab_ensure")
    child.start()
    with tracking(child):
        plan([("coverage", "Checking coverage", 1), ("fetch", "Fetching", 8)])
        with step("coverage", "Checking coverage"):
            pass
        fetching = step("fetch", "Fetching", total=10, unit="ticker").__enter__()
        fetching.advance(4)
        fetching.detail("AAPL.US")
        return JobProgress.model_validate(child.snapshot())


def _node(doc: dict, *keys: str) -> dict:
    node = doc["root"]
    for key in keys:
        node = next(c for c in node["children"] if c["key"] == key)
    return node


def test_the_data_jobs_tree_is_mirrored_under_the_ensure_step():
    parent = ProgressTracker(label="lab_run")
    parent.start()
    job = SimpleNamespace(progress_tree=_ensure_job_tree())
    with tracking(parent), step("ensure", "Fetching missing data") as ensure:
        mirror_job_progress(ensure, job, "Data job j1")
        mirror_job_progress(ensure, job, "Data job j1")  # each second: idempotent
        doc = parent.snapshot()
    task = _node(doc, "ensure", "task-0")
    assert task["label"] == "Data job j1"
    fetch = _node(doc, "ensure", "task-0", "fetch")
    assert (fetch["done"], fetch["total"], fetch["detail"]) == (4, 10, "AAPL.US")
    assert _node(doc, "ensure", "task-0", "coverage")["status"] == "done"


def test_a_job_without_a_tree_is_skipped():
    parent = ProgressTracker()
    parent.start()
    with tracking(parent), step("ensure", "Fetching missing data") as ensure:
        mirror_job_progress(ensure, SimpleNamespace(progress_tree=None), "Data job j1")
        assert _node(parent.snapshot(), "ensure")["children"] == []
