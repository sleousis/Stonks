"""The lab fairness cap (REQ-LAB-PAR-5), the stalled job alert
(REQ-LAB-RUN-13) and the periodic strategy review (REQ-STRAT-MON-4)."""

from __future__ import annotations

import threading
import time
import uuid
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta

import pytest

from stonks.app.jobs import JobRunner, JobStore
from stonks.app.lab_fairness import LabFairness, LabQueueFull
from stonks.app.lab_stalls import send_stall_alerts
from stonks.lab.governance import LabFairnessSettings
from stonks.lab.offload.queue import LabQueue
from stonks.registry.reviews import record_review, review_states, send_review_alerts
from stonks.store.state import SqliteState

NOW = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)


def _path_of(state: SqliteState):  # the file the fixture opened
    return state._path


def _user(state: SqliteState, role: str = "trader", kind: str = "human") -> str:
    uid = f"u_{uuid.uuid4().hex[:8]}"
    state.execute(
        "INSERT INTO users (id, email, display_name, role, kind, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        [uid, f"{uid}@example.com", uid, role, kind, NOW.isoformat()],
    )
    return uid


def _job(state: SqliteState, owner: str | None, status: str, kind: str = "lab_run") -> str:
    jid = uuid.uuid4().hex
    state.execute(
        "INSERT INTO jobs (id, kind, params_json, status, progress, created_at, owner_id)"
        " VALUES (?, ?, '{}', ?, 0, ?, ?)",
        [jid, kind, status, NOW.isoformat(), owner],
    )
    return jid


def _store(tmp_path) -> JobStore:
    path = tmp_path / "state.sqlite"
    with SqliteState(path) as s:
        s.migrate()
    return JobStore(path)


@pytest.fixture
def fairness(state: SqliteState) -> LabFairness:
    @contextmanager
    def factory():
        yield state

    return LabFairness(factory, lambda: LabFairnessSettings(max_running=2, max_queued=3))


# ---- REQ-LAB-PAR-5: the fairness cap ----------------------------------------------------


def test_the_default_cap_is_2_running_and_10_queued():
    cfg = LabFairnessSettings()
    assert (cfg.max_running, cfg.max_queued) == (2, 10)


def test_a_person_over_the_cap_is_refused_in_words(state, fairness):
    alice = _user(state)
    for status in ("running", "running", "queued", "queued"):
        _job(state, alice, status)
    fairness.check_submit(alice)  # 4 of 5
    _job(state, alice, "queued")
    with pytest.raises(LabQueueFull, match="you already have 5 lab jobs waiting or running"):
        fairness.check_submit(alice)
    # finished jobs and other kinds do not count
    bob = _user(state)
    for _ in range(6):
        _job(state, bob, "succeeded")
        _job(state, bob, "queued", kind="signal_ic")
    fairness.check_submit(bob)


def test_admins_service_accounts_and_ownerless_work_are_exempt(state, fairness):
    ada = _user(state, role="admin")
    bot = _user(state, kind="service")
    for who in (ada, bot):
        for _ in range(8):
            _job(state, who, "running")
        fairness.check_submit(who)
        assert fairness.may_start("lab_run", who)
    fairness.check_submit(None)
    assert fairness.may_start("lab_run", None)


def test_a_third_lab_job_waits_to_start(state, fairness):
    alice = _user(state)
    _job(state, alice, "running")
    assert fairness.may_start("lab_run", alice)
    _job(state, alice, "running", kind="backtest")
    assert not fairness.may_start("lab_run", alice)
    assert fairness.may_start("tick", alice)  # not lab work


def test_the_runner_holds_a_job_back_until_the_gate_opens(tmp_path):
    """The start gate keeps a job queued and frees the worker; the job
    runs once the gate opens, and ``wait`` follows it through."""
    store = _store(tmp_path)
    runner = JobRunner(store, max_workers=1, retry_delays=())
    runner.gate_retry_seconds = 0.05
    open_gate = threading.Event()
    runner.set_start_gate(lambda kind, owner: open_gate.is_set())
    runner.register("work", lambda params, ctx: {"ok": True})
    other = []
    runner.register("other", lambda params, ctx: other.append(1))
    try:
        job = runner.submit("work", {})
        time.sleep(0.2)
        assert store.get(job.id).status == "queued"
        assert runner.is_tracked(job.id)
        # the held job does not block the pool
        second = runner.submit("other", {})
        runner.set_start_gate(lambda kind, owner: kind == "other" or open_gate.is_set())
        assert runner.wait(second.id, timeout=5).status == "succeeded"
        open_gate.set()
        assert runner.wait(job.id, timeout=5).status == "succeeded"
    finally:
        runner.shutdown()


def test_a_held_job_can_still_be_cancelled(tmp_path):
    store = _store(tmp_path)
    runner = JobRunner(store, max_workers=1, retry_delays=())
    runner.gate_retry_seconds = 0.05
    runner.set_start_gate(lambda kind, owner: False)
    ran = []
    runner.register("work", lambda params, ctx: ran.append(1))
    try:
        job = runner.submit("work", {})
        time.sleep(0.1)
        assert runner.cancel(job.id).status == "cancelled"
        # the gate still holds, yet the cancelled job stops being retried
        time.sleep(0.3)
        assert not runner.is_tracked(job.id)
        assert store.get(job.id).status == "cancelled"
        assert not ran
    finally:
        runner.shutdown()


def test_the_offload_worker_skips_a_person_at_the_cap(state, tmp_path):
    alice, bob = _user(state), _user(state)
    _job(state, alice, "running")
    _job(state, alice, "running")
    state.execute("UPDATE jobs SET executor = 'local'")
    first = _job(state, alice, "queued")
    second = _job(state, bob, "queued")
    state.execute("UPDATE jobs SET executor = 'worker' WHERE id IN (?, ?)", [first, second])
    queue = LabQueue(_path_of(state))
    assert queue.claim_next("w1", ["lab_run"], max_running_per_owner=2) == second
    assert queue.claim_next("w1", ["lab_run"], max_running_per_owner=2) is None
    assert queue.claim_next("w1", ["lab_run"]) == first  # no cap: as before


# ---- REQ-LAB-RUN-13: the stalled job alert ------------------------------------------------


def test_a_stalled_lab_job_alerts_its_owner_and_the_admins_once(state):
    alice = _user(state)
    jid = _job(state, alice, "running")
    old = (NOW - timedelta(minutes=45)).isoformat()
    # The message first: changing it stamps progress_at (migration 066).
    state.execute(
        "UPDATE jobs SET progress_message = ? WHERE id = ?", ["Tuning: trial 3 of 20", jid]
    )
    state.execute("UPDATE jobs SET started_at = ?, progress_at = ? WHERE id = ?", [old, old, jid])
    fresh = _job(state, alice, "running")
    state.execute("UPDATE jobs SET started_at = ? WHERE id = ?", [NOW.isoformat(), fresh])
    sent: list = []
    assert send_stall_alerts(_path_of(state), minutes=30, now=NOW, publish=sent.append) == 1
    assert [e.audience.kind for e in sent] == ["users", "admins"]
    assert sent[0].audience.user_ids == (alice,)
    assert {e.dedupe_key for e in sent} == {f"lab_stall:{jid}"}
    assert "Nothing has moved for 45 min" in sent[0].body
    assert "Tuning: trial 3 of 20" in sent[0].body
    assert sent[0].deep_link.startswith("/ops/jobs?job=")


def test_no_alert_while_every_lab_job_moves(state):
    _job(state, _user(state), "queued")
    sent: list = []
    assert send_stall_alerts(_path_of(state), minutes=30, now=NOW, publish=sent.append) == 0
    assert sent == []


def test_the_stall_alert_reaches_the_admins_once_through_the_router(state, tmp_path):
    """Two runs of the check send nothing new: the dedupe key holds."""
    from stonks.notify.router import NotificationRouter

    _user(state, role="admin")
    jid = _job(state, None, "running")
    old = (NOW - timedelta(minutes=40)).isoformat()
    state.execute("UPDATE jobs SET started_at = ?, progress_at = ? WHERE id = ?", [old, old, jid])
    router = NotificationRouter(state, channels={})
    key = [f"lab_stall:{jid}"]
    count = "SELECT COUNT(*) FROM notification_outbox WHERE dedupe_key = ?"
    send_stall_alerts(_path_of(state), minutes=30, now=NOW, publish=router.publish)
    first = state.sql(count, key)[0][0]
    assert first >= 1  # each admin once
    send_stall_alerts(_path_of(state), minutes=30, now=NOW, publish=router.publish)
    assert state.sql(count, key)[0][0] == first


# ---- REQ-STRAT-MON-4: the periodic review --------------------------------------------------


def _strategy(state: SqliteState, sid: str, status: str, approved: datetime | None) -> None:
    state.execute(
        "INSERT INTO strategies (id, class_path, params_json, status, created_at, updated_at)"
        " VALUES (?, 'x:Y', '{}', ?, ?, ?)",
        [sid, status, NOW.isoformat(), NOW.isoformat()],
    )
    if approved is not None:
        state.execute(
            "INSERT INTO status_changes (strategy_id, kind, from_status, to_status, actor,"
            " reason, created_at) VALUES (?, 'status', 'shadow', 'active', 'user:a', 'go', ?)",
            [sid, approved.isoformat()],
        )


def test_the_next_review_is_90_days_after_approval_or_the_last_review(state):
    _strategy(state, "s_old", "active", NOW - timedelta(days=100))
    _strategy(state, "s_new", "active", NOW - timedelta(days=10))
    _strategy(state, "s_retired", "retired", NOW - timedelta(days=400))
    states = {s.strategy_id: s for s in review_states(state, NOW.date(), 90)}
    assert set(states) == {"s_old", "s_new"}
    assert states["s_old"].due
    assert states["s_old"].next_review_on == (NOW - timedelta(days=10)).date()
    assert not states["s_new"].due
    record_review(state, "s_old", actor="user:ada", notes="fine", now=NOW)
    again = review_states(state, NOW.date(), 90, strategy_ids=["s_old", "s_retired"])
    by_id = {s.strategy_id: s for s in again}
    assert by_id["s_old"].next_review_on == date(2027, 3, 6)
    assert not by_id["s_old"].due
    assert by_id["s_old"].last_reviewed_by == "user:ada"
    assert by_id["s_retired"].next_review_on is None


def test_a_due_review_alerts_the_admins_once_per_due_date(state):
    _strategy(state, "s_due", "active", NOW - timedelta(days=95))
    sent: list = []
    assert send_review_alerts(state, NOW.date(), 90, publish=sent.append) == ["s_due"]
    event = sent[0]
    assert event.audience.kind == "admins"
    assert event.title == "Strategy review due"
    assert event.dedupe_key.startswith("strategy_review:s_due:")
    assert event.deep_link == "/strategies/s_due"


def test_reviews_are_append_only(state):
    _strategy(state, "s1", "active", NOW)
    record_review(state, "s1", actor="user:ada", now=NOW)
    with pytest.raises(Exception, match="append-only"):
        state.execute("UPDATE strategy_reviews SET notes = 'x'")
    with pytest.raises(Exception, match="append-only"):
        state.execute("DELETE FROM strategy_reviews")
