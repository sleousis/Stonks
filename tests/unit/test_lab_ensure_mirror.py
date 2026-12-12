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


# ---- REQ-DATA-ENS-8: the report in plain words before the run uses the data ----------


def _report(**kw):
    from datetime import date

    from stonks.ingest.ensure import EnsureReport

    base = {
        "interval": "1d",
        "start": date(2020, 1, 1),
        "end": date(2025, 1, 1),
        "source": "eodhd",
        "tickers_requested": 10,
        "tickers_up_to_date": 6,
        "tickers_fetched": 3,
        "tickers_failed": 1,
    }
    return EnsureReport(**{**base, **kw})


def test_the_ensure_sentence_counts_fetched_skipped_clipped_and_failed():
    from datetime import date

    from stonks.ingest.ensure import ensure_sentence

    assert ensure_sentence(_report()) == (
        "Fetched 3 of 10 tickers. 6 were already up to date. 1 failed."
    )
    clipped = ensure_sentence(_report(clipped_start=date(2024, 1, 2)))
    assert clipped.endswith(
        "The data plan starts history on 2024-01-02, so earlier dates were left out."
    )
    assert ensure_sentence(_report(tickers_fetched=0, tickers_up_to_date=10, tickers_failed=0)) == (
        "All 10 tickers were already up to date."
    )


def test_the_ensure_step_ends_with_the_report_sentence():
    from stonks.app.lab import show_ensure_report

    parent = ProgressTracker(label="lab_run")
    parent.start()
    job = SimpleNamespace(result=_report().model_dump(mode="json"))
    with tracking(parent), step("ensure", "Fetching missing data") as ensure:
        show_ensure_report(ensure, job)
        doc = parent.snapshot()
    assert _node(doc, "ensure")["detail"] == (
        "Fetched 3 of 10 tickers. 6 were already up to date. 1 failed."
    )


def test_an_unreadable_report_leaves_the_step_as_it_was():
    from stonks.app.lab import show_ensure_report

    parent = ProgressTracker()
    parent.start()
    with tracking(parent), step("ensure", "Fetching missing data", detail="Data job j1") as ensure:
        show_ensure_report(ensure, SimpleNamespace(result={"nope": 1}))
        assert _node(parent.snapshot(), "ensure")["detail"] == "Data job j1"
