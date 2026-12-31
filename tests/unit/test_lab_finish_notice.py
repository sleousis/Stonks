"""A long job tells its owner when it ends
(REQ-LAB-PROG-11, REQ-LAB-PROG-14): one notice with the verdict in words and a link, only
past the set time, never for a cancel or a job nobody owns."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from stonks.app.jobs import Job, JobRunner, JobStore
from stonks.app.lab_jobs import JobFinishNotices, finish_event
from stonks.store.state import SqliteState

T0 = datetime(2026, 12, 15, 9, 0, tzinfo=UTC)


def _job(kind="lab_run", *, minutes=5.0, status="succeeded", result=None, owner="u1", error=None):
    return Job(
        id="job_1",
        kind=kind,
        params={},
        status=status,
        progress=1.0,
        result=result,
        error=error,
        created_at=T0,
        started_at=T0,
        finished_at=T0 + timedelta(minutes=minutes),
        owner_id=owner,
    )


def test_a_passing_run_says_it_survived_and_links_to_the_run():
    event = finish_event(_job(result={"verdict": "pass"}), threshold_seconds=120)
    assert event is not None
    assert event.title == "Your lab run has finished"
    assert "survived" in event.body and "did not" not in event.body
    assert event.deep_link == "/lab?job=job_1"
    assert event.dedupe_key == "lab_finished:job_1"
    assert event.audience.user_ids == ("u1",)


def test_a_failing_run_says_it_did_not_survive():
    event = finish_event(_job(result={"verdict": "fail"}), threshold_seconds=120)
    assert event is not None and "did not survive" in event.body


@pytest.mark.parametrize("verdict", ["pass", "fail"])
def test_a_run_with_too_few_trades_claims_no_verdict(verdict):
    """The result page says there is too little to judge (REQ-FLOW-HONEST-10),
    so the notice must not say the strategy survived or failed."""
    result = {"verdict": verdict, "summary": {"judged": False}}
    event = finish_event(_job("studio_lab_run", result=result), threshold_seconds=120)
    assert event is not None
    assert "too few trades" in event.body and "survive" not in event.body


def test_a_sweep_counts_the_strategies_that_survived():
    result = {"passed": 2, "failed": 3, "errors": 1, "rows": []}
    event = finish_event(_job("lab_sweep", result=result), threshold_seconds=120)
    assert event is not None
    assert event.title == "Your sweep has finished"
    assert "2 of 6" in event.body
    assert event.deep_link == "/lab?job=job_1"


def test_a_verify_says_how_many_results_moved():
    moved = finish_event(
        _job("lab_verify", result={"checked": 4, "moved": ["a"], "reports": []}),
        threshold_seconds=120,
    )
    held = finish_event(
        _job("lab_verify", result={"checked": 4, "moved": [], "reports": []}),
        threshold_seconds=120,
    )
    assert moved is not None and "1 of 4" in moved.body
    assert held is not None and "still hold" in held.body
    assert moved.deep_link == "/ops/jobs?job=job_1"


def test_a_failed_job_says_so_in_its_plain_words():
    event = finish_event(
        _job(status="failed", error="No prices for these tickers."), threshold_seconds=120
    )
    assert event is not None
    assert event.title == "Your lab run stopped"
    assert "No prices for these tickers." in event.body
    assert event.level == "warning"


@pytest.mark.parametrize(
    "job",
    [
        _job(minutes=1.0, result={"verdict": "pass"}),  # short: the person is still watching
        _job(status="cancelled"),  # the person stopped it
        _job(owner=None, result={"verdict": "pass"}),  # the scheduler's weekly verify
        _job("lab_ensure", result={}),  # not a kind that tells
    ],
)
def test_no_notice_for_short_cancelled_ownerless_or_other_jobs(job):
    assert finish_event(job, threshold_seconds=120) is None


@pytest.mark.parametrize(
    ("kind", "result", "title", "words", "link"),
    [
        ("backtest", {}, "Your backtest has finished", "does not show", "/lab?job=job_1"),
        ("signal_ic", {}, "Your signal check has finished", "ready", "/lab?job=job_1"),
        (
            "assistant_research",
            None,
            "Your research session has finished",
            "ready",
            "/ops/jobs?job=job_1",
        ),
        (
            "ingest",
            {"tickers_ok": 7, "tickers_failed": 3},
            "Your data update has finished",
            "3 of 10 tickers could not be updated.",
            "/ops/jobs?job=job_1",
        ),
        (
            "ingest",
            {"tickers_ok": 7, "tickers_failed": 0},
            "Your data update has finished",
            "The result is ready.",
            "/ops/jobs?job=job_1",
        ),
    ],
)
def test_other_long_jobs_tell_too(kind, result, title, words, link):
    event = finish_event(_job(kind, result=result), threshold_seconds=120)
    assert event is not None
    assert event.title == title and words in event.body and event.deep_link == link


@pytest.mark.parametrize(
    ("kind", "result"),
    [
        ("assistant_research", {"status": "failed", "stop_reason": "model error: down"}),
        ("model_retrain", {"candidates": 0, "failed": 2, "skipped": 0}),
        ("ranking_model_train", {"versions": [], "untrained": 1}),
        ("ideas_recheck", {"checked": [], "moved": [], "failed": ["value"]}),
        ("calendars_refresh", {"calendars_ok": 3, "calendars_failed": 1}),
        ("backfill_topup", {"units_done": 9, "units_failed": 1}),
    ],
)
def test_a_job_whose_work_failed_inside_never_reads_as_a_good_result(kind, result):
    event = finish_event(_job(kind, result=result), threshold_seconds=120)
    assert event is not None
    assert "Not all of it worked" in event.body and "model error" not in event.body


@pytest.mark.parametrize(
    ("kind", "result"),
    [
        # a research session that used up its trials stopped as planned
        ("assistant_research", {"status": "stopped", "stop_reason": "all trials used"}),
        ("model_retrain", {"candidates": 1, "failed": 0, "skipped": 0}),
        ("lab_verify", {"checked": 0, "moved": [], "reports": []}),
    ],
)
def test_a_job_with_nothing_to_judge_only_says_it_is_ready(kind, result):
    event = finish_event(_job(kind, result=result), threshold_seconds=120)
    assert event is not None and event.body == "The result is ready."


def test_a_failed_backtest_tells_why():
    job = _job("backtest", status="failed", error="No prices for UP.US.")
    event = finish_event(job, threshold_seconds=120)
    assert event is not None
    assert (event.title, event.body) == ("Your backtest stopped", "No prices for UP.US.")


def test_zero_minutes_turns_the_notice_off():
    assert finish_event(_job(result={"verdict": "pass"}), threshold_seconds=0) is None


def test_the_runner_tells_the_owner_once_when_a_long_job_ends(tmp_path):
    path = tmp_path / "state.sqlite"
    with SqliteState(path) as s:
        s.migrate()
    store = JobStore(path)
    runner = JobRunner(store, max_workers=1)
    sent: list = []
    notices = JobFinishNotices(store, threshold_seconds=lambda: 0.0001, publish=sent.append)
    runner.add_finish_listener(notices)
    runner.register("lab_run", lambda p, c: {"verdict": "pass"}, cancellable=True, restart="wait")
    try:
        job = runner.submit("lab_run", {}, owner_id="u1")
        runner.wait(job.id, timeout=5)
    finally:
        runner.shutdown(wait=True)
    assert [e.dedupe_key for e in sent] == [f"lab_finished:{job.id}"]


def test_a_broken_publisher_never_fails_the_job(tmp_path):
    path = tmp_path / "state.sqlite"
    with SqliteState(path) as s:
        s.migrate()
    store = JobStore(path)
    runner = JobRunner(store, max_workers=1)

    def boom(event):
        raise RuntimeError("push service down")

    runner.add_finish_listener(
        JobFinishNotices(store, threshold_seconds=lambda: 0.0001, publish=boom)
    )
    runner.register("lab_run", lambda p, c: {"verdict": "pass"}, cancellable=True, restart="wait")
    try:
        job = runner.submit("lab_run", {}, owner_id="u1")
        assert runner.wait(job.id, timeout=5).status == "succeeded"
    finally:
        runner.shutdown(wait=True)


def test_a_worker_job_finished_through_the_store_tells_too(tmp_path):
    """A remote lab worker's result lands through the server's store."""
    path = tmp_path / "state.sqlite"
    with SqliteState(path) as s:
        s.migrate()
    store = JobStore(path)
    runner = JobRunner(store, max_workers=1)
    sent: list = []
    runner.add_finish_listener(
        JobFinishNotices(store, threshold_seconds=lambda: 0.0001, publish=sent.append)
    )
    try:
        job = store.create("lab_sweep", {}, owner_id="u1", executor="worker")
        with SqliteState(path) as s:
            s.execute(
                "UPDATE jobs SET status='running', started_at=? WHERE id=?",
                [(T0).isoformat(), job.id],
            )
        store.finish(job.id, "succeeded", result={"passed": 1, "failed": 0, "errors": 0})
        store.finish(job.id, "succeeded", result={"passed": 1, "failed": 0, "errors": 0})
    finally:
        runner.shutdown(wait=True)
    assert len(sent) == 1
