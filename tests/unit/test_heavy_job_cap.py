"""One person cannot fill the shared queues with data fetches and exports
(REQ-QUAL-RES-14), and deep loops stop at the job's checkpoint
(REQ-QUAL-RES-7)."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from stonks.app.ingest import IngestService, IngestStart
from stonks.app.job_fairness import HeavyJobCap, HeavyQueueFull
from stonks.app.jobs import JobCancelled, JobRunner, JobStore
from stonks.core.cancel import cancellation
from stonks.lab.parallel import run_tasks
from stonks.store.state import SqliteState


@pytest.fixture
def path(tmp_path):
    p = tmp_path / "state.sqlite"
    with SqliteState(p) as s:
        s.migrate()
    return p


def _user(path, role: str = "trader", kind: str = "human") -> str:
    uid = f"u_{uuid.uuid4().hex[:8]}"
    with SqliteState(path) as s:
        s.execute(
            "INSERT INTO users (id, email, display_name, role, kind, created_at)"
            " VALUES (?, ?, ?, ?, ?, '2026-12-13T00:00:00+00:00')",
            [uid, f"{uid}@example.com", uid, role, kind],
        )
    return uid


@pytest.fixture
def runner(path):
    r = JobRunner(JobStore(path), max_workers=1)
    r.register("export", lambda p, c: None, restart="rerun", fair_share=True)
    r.register("ensure", lambda p, c: None, lock="lake_write", restart="wait", fair_share=True)
    r.register("other", lambda p, c: None, restart="wait")
    r.set_submit_gate(
        HeavyJobCap(lambda: SqliteState(path), lambda: r.fair_share_kinds, lambda: 2).check
    )
    r.hold()  # every job stays queued
    yield r
    r.shutdown(wait=True)


def test_a_person_over_the_cap_is_refused_and_others_are_not(runner, path):
    alice, bob = _user(path), _user(path)
    runner.submit("export", {}, owner_id=alice)
    runner.submit("ensure", {}, owner_id=alice)
    with pytest.raises(HeavyQueueFull, match="you already have 2 data or export jobs") as err:
        runner.submit("ensure", {}, owner_id=alice)
    assert err.value.http_status == 429
    runner.submit("other", {}, owner_id=alice)  # only heavy kinds count
    runner.submit("ensure", {}, owner_id=bob)
    assert len(runner.store.list(owner_id=alice).items) == 3  # the refused one left no row


def test_a_finished_or_cancelled_job_frees_its_place(runner, path):
    alice = _user(path)
    first = runner.submit("export", {}, owner_id=alice)
    runner.submit("export", {}, owner_id=alice)
    runner.cancel(first.id)
    runner.submit("export", {}, owner_id=alice)


def test_admins_services_and_ownerless_work_are_exempt(runner, path):
    for owner in (_user(path, role="admin"), _user(path, kind="service"), None):
        for _ in range(4):
            runner.submit("ensure", {}, owner_id=owner)


def test_a_pool_without_its_own_checkpoint_stops_with_the_job():
    def stop() -> None:
        raise JobCancelled("over the limit")

    with cancellation(stop), pytest.raises(JobCancelled):
        run_tasks(lambda _ctx, task: task, [1, 2], max_workers=1)


@pytest.mark.parametrize(
    ("principal_kind", "ingest_kind", "first"),
    [
        ("service", "prices", True),
        ("service", "metadata", True),
        ("service", "fundamentals", False),
        ("human", "prices", False),
        ("human", "metadata", False),
    ],
)
def test_only_the_schedulers_split_and_price_ingests_go_first(principal_kind, ingest_kind, first):
    """The scheduler's own process submits over the API, and the tick waits
    for its splits and prices (REQ-OPS-SCHED-20)."""
    seen: dict = {}
    service = IngestService.__new__(IngestService)
    service.submit = lambda request, **kw: seen.update(kw)  # type: ignore[method-assign]
    service.submit_as(
        IngestStart(kind=ingest_kind, tickers=["AAPL.US"], reason="why"),
        SimpleNamespace(user_id="u", kind=principal_kind, actor="user:u"),  # type: ignore[arg-type]
    )
    assert seen == {"owner_id": "u", "actor": "user:u", "priority": first, "reason": "why"}
