"""The nested progress model (docs/design/live-progress.md, section 2)."""

from __future__ import annotations

import json
import threading
from datetime import UTC, datetime, timedelta

import pytest

from stonks.core.clock import FakeClock
from stonks.core.progress import (
    MAX_DOCUMENT_BYTES,
    ProgressTracker,
    WorkerMessage,
    WorkerReporter,
    current,
    freeze_snapshot,
    plan,
    progress_sentence,
    step,
    tracking,
)

T0 = datetime(2026, 12, 6, 9, 0, tzinfo=UTC)


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock(T0)


@pytest.fixture
def tracker(clock) -> ProgressTracker:
    t = ProgressTracker(clock=clock, label="Lab run")
    t.start()
    return t


def _child(doc: dict, *keys: str) -> dict:
    node = doc["root"]
    for key in keys:
        node = next(c for c in node["children"] if c["key"] == key)
    return node


class _Stop(BaseException):
    """Stands in for JobCancelled: a BaseException, not an Exception."""


# ---- no tracker ------------------------------------------------------------


def test_step_without_a_tracker_is_a_no_op():
    with step("tuning", "Tuning", total=3, unit="trial") as s:
        s.advance()
        s.detail("AAPL.US")
        current().detail("x")
        plan([("a", "A", 1)])
    assert current().active is False


# ---- roll-up ---------------------------------------------------------------


def test_root_alone_is_zero_then_the_legacy_floor(tracker):
    assert tracker.snapshot()["fraction"] == 0.0
    tracker.floor(0.4, "halfway there")
    doc = tracker.snapshot()
    assert doc["fraction"] == pytest.approx(0.4)
    assert doc["root"]["detail"] == "halfway there"
    assert progress_sentence(doc) == "halfway there"


def test_weighted_planned_children(tracker):
    with tracking(tracker):
        plan([("data", "Loading data", 2), ("tuning", "Tuning", 6), ("survival", "Survival", 2)])
        with step("data", "Loading data"):
            pass
        doc = tracker.snapshot()
        assert doc["fraction"] == pytest.approx(0.2)
        assert _child(doc, "tuning")["status"] == "pending"
        with step("tuning", "Tuning", total=4, unit="trial") as tuning:
            tuning.advance(2)
            doc = tracker.snapshot()
            assert _child(doc, "tuning")["fraction"] == pytest.approx(0.5)
            assert doc["fraction"] == pytest.approx(0.2 + 0.6 * 0.5)


def test_counted_parent_takes_partial_units_from_running_children(tracker):
    with tracking(tracker), step("tuning", "Tuning", total=4, unit="trial") as tuning:
        tuning.advance()
        with step("trial-1", "Trial 2", total=5, unit="fold") as trial:
            trial.advance(2)
            doc = tracker.snapshot()
    node = _child(doc, "tuning")
    assert node["fraction"] == pytest.approx((1 + 0.4) / 4)
    assert [s["key"] for s in doc["active_path"]] == ["tuning", "trial-1"]
    assert progress_sentence(doc) == "Tuning: 1 of 4 trials, 2 of 5 folds"


def test_leaf_is_capped_until_it_finishes(tracker):
    with tracking(tracker), step("fetch", "Fetching", total=3, unit="ticker") as s:
        s.advance(3)
        assert _child(tracker.snapshot(), "fetch")["fraction"] == pytest.approx(0.99)
    assert _child(tracker.snapshot(), "fetch")["fraction"] == 1.0


def test_indeterminate_leaf_is_zero_while_running(tracker):
    with tracking(tracker), step("data", "Loading data"):
        assert _child(tracker.snapshot(), "data")["fraction"] == 0.0


def test_floor_never_pulls_the_bar_back(tracker):
    with tracking(tracker):
        plan([("a", "A", 1), ("b", "B", 1)])
        with step("a", "A"):
            pass
        tracker.floor(0.1)
        assert tracker.snapshot()["fraction"] == pytest.approx(0.5)
        tracker.floor(0.8)
        assert tracker.snapshot()["fraction"] == pytest.approx(0.8)


def test_skip_counts_as_done(tracker):
    with tracking(tracker):
        plan([("a", "A", 1), ("b", "B", 1)])
        current().child_status("b", "skipped")
        assert tracker.snapshot()["fraction"] == pytest.approx(0.5)


def test_a_failing_step_is_failed_and_reraises(tracker):
    with tracking(tracker), pytest.raises(ValueError), step("fit", "Fitting"):
        raise ValueError("boom")
    assert _child(tracker.snapshot(), "fit")["status"] == "failed"


def test_a_cancelled_step_is_cancelled(tracker):
    with tracking(tracker), pytest.raises(_Stop), step("tuning", "Tuning"):
        raise _Stop()
    assert _child(tracker.snapshot(), "tuning")["status"] == "cancelled"


def test_steps_restarting_a_key_reuse_the_node(tracker):
    with tracking(tracker):
        for _ in range(3):
            with step("fold", "Fold", total=2) as s:
                s.advance()
    root = tracker.snapshot()["root"]
    assert [c["key"] for c in root["children"]] == ["fold"]


# ---- timestamps and ETA ----------------------------------------------------


def test_step_eta_needs_two_units_and_twenty_seconds(tracker, clock):
    with tracking(tracker), step("tuning", "Tuning", total=10, unit="trial") as s:
        clock.advance(timedelta(seconds=10))
        s.advance(2)
        assert _child(tracker.snapshot(), "tuning")["eta_seconds"] is None
        clock.advance(timedelta(seconds=10))
        node = _child(tracker.snapshot(), "tuning")
        # 20 s for 2 units, 8 left
        assert node["eta_seconds"] == pytest.approx(80.0)


def test_overall_eta_is_rough_after_a_minute(tracker, clock):
    with tracking(tracker):
        plan([("a", "A", 1), ("b", "B", 1), ("c", "C", 2)])
        with step("a", "A"):
            clock.advance(timedelta(seconds=30))
        doc = tracker.snapshot()
        assert doc["eta_seconds"] is None  # under 60 s
        with step("b", "B"):
            clock.advance(timedelta(seconds=30))
            doc = tracker.snapshot()
    # f = 0.25 after 60 s: 60 * 0.75 / 0.25
    assert doc["eta_basis"] == "rough"
    assert doc["eta_seconds"] == pytest.approx(180.0)


def test_last_stage_uses_its_step_eta(tracker, clock):
    with tracking(tracker):
        plan([("a", "A", 1), ("b", "B", 1)])
        with step("a", "A"):
            clock.advance(timedelta(seconds=60))
        with step("b", "B", total=4, unit="x") as b:
            clock.advance(timedelta(seconds=20))
            b.advance(2)
            doc = tracker.snapshot()
    assert doc["eta_basis"] == "step"
    assert doc["eta_seconds"] == pytest.approx(20.0)


def test_no_eta_before_start(clock):
    t = ProgressTracker(clock=clock)
    doc = t.snapshot()
    assert doc["root"]["status"] == "pending"
    assert doc["eta_seconds"] is None


def test_updated_at_moves_with_any_descendant(tracker, clock):
    with tracking(tracker), step("a", "A", total=5) as a:
        clock.advance(timedelta(seconds=7))
        a.advance()
        doc = tracker.snapshot()
    assert doc["updated_at"] == (T0 + timedelta(seconds=7)).isoformat()
    assert doc["root"]["updated_at"] == doc["updated_at"]


def test_beat_sets_alive_without_moving_updated(tracker, clock):
    before = tracker.snapshot()["updated_at"]
    version = tracker.version
    clock.advance(timedelta(seconds=15))
    tracker.beat()
    doc = tracker.snapshot()
    assert doc["updated_at"] == before
    assert doc["alive_at"] == (T0 + timedelta(seconds=15)).isoformat()
    assert tracker.version == version


def test_version_moves_on_every_change(tracker):
    v0 = tracker.version
    with tracking(tracker), step("a", "A", total=3) as a:
        v1 = tracker.version
        a.advance()
        assert tracker.version > v1 > v0


# ---- size ------------------------------------------------------------------


def test_many_finished_children_are_pruned_into_hidden_done(tracker):
    with tracking(tracker), step("dates", "Scoring", total=500, unit="date") as s:
        for i in range(500):
            with step(f"task-{i}", f"Date {i}", detail="x" * 50):
                pass
            s.advance()
        doc = tracker.snapshot()
    node = _child(doc, "dates")
    assert len(node["children"]) <= 12
    assert node["hidden_done"] + len(node["children"]) == 500
    assert len(json.dumps(doc)) < MAX_DOCUMENT_BYTES


def test_pruning_keeps_running_and_failed_children(tracker):
    with tracking(tracker), step("p", "Parent") as parent:
        for i in range(30):
            status = "failed" if i == 2 else "done"
            parent.child(f"c{i}", f"C {i}").finish(status)
        keep = parent.child("live", "Live")
        doc = tracker.snapshot()
        keys = [c["key"] for c in _child(doc, "p")["children"]]
        keep.finish()
    assert "c2" in keys and "live" in keys and "c29" in keys


def test_hidden_children_keep_their_weight(tracker):
    with tracking(tracker), step("p", "Parent") as parent:
        for i in range(20):
            parent.child(f"c{i}", f"C {i}", weight=1).finish()
        parent.plan([(f"todo{i}", "Todo", 1) for i in range(20)])
        assert _child(tracker.snapshot(), "p")["fraction"] == pytest.approx(0.5)


def test_labels_and_details_are_cut(tracker):
    with tracking(tracker), step("a", "L" * 200, detail="D" * 300):
        node = _child(tracker.snapshot(), "a")
    assert len(node["label"]) == 80 and node["label"].endswith("…")
    assert len(node["detail"]) == 120


def test_depth_beyond_six_folds_into_the_ancestor_detail(tracker):
    with (
        tracking(tracker),
        step("d1", "1"),
        step("d2", "2"),
        step("d3", "3"),
        step("d4", "4"),
        step("d5", "5"),
        step("d6", "6"),
        step("d7", "Deep", total=4, unit="day") as deep,
    ):
        deep.advance()
        doc = tracker.snapshot()
    d6 = _child(doc, "d1", "d2", "d3", "d4", "d5", "d6")
    assert d6["children"] == []
    assert d6["detail"] == "Deep: 1 of 4 days"


def test_huge_documents_are_trimmed_under_the_cap(tracker):
    with tracking(tracker):
        for i in range(60):
            with step(f"s{i}", "S" * 80) as s:
                for j in range(11):
                    s.child(f"c{j}", "C" * 80, detail="D" * 120).finish("failed")
    doc = tracker.snapshot()
    assert len(json.dumps(doc).encode()) <= MAX_DOCUMENT_BYTES


# ---- freeze ----------------------------------------------------------------


def _running_tree(tracker):
    with tracking(tracker):
        plan([("a", "A", 1), ("b", "B", 1), ("c", "C", 1)])
        with step("a", "A"):
            pass
        b = current().child("b", "B", total=4)
        b.child("x", "X")
    return tracker


def test_freeze_succeeded(tracker, clock):
    _running_tree(tracker)
    clock.advance(timedelta(seconds=5))
    tracker.freeze("succeeded")
    doc = tracker.snapshot()
    assert doc["root"]["status"] == "done"
    assert _child(doc, "b")["status"] == "done"
    assert _child(doc, "b", "x")["status"] == "done"
    assert _child(doc, "c")["status"] == "skipped"
    assert doc["fraction"] == 1.0
    assert doc["eta_seconds"] is None and doc["active_path"] == []
    assert doc["root"]["finished_at"] == (T0 + timedelta(seconds=5)).isoformat()


def test_freeze_failed_and_cancelled(clock):
    for status, expect in (("failed", "failed"), ("cancelled", "cancelled")):
        t = ProgressTracker(clock=clock)
        t.start()
        _running_tree(t)
        t.freeze(status)
        doc = t.snapshot()
        assert _child(doc, "b")["status"] == expect
        assert _child(doc, "b", "x")["status"] == expect
        assert _child(doc, "c")["status"] == "pending"
        assert _child(doc, "a")["status"] == "done"
        assert doc["root"]["status"] == expect


def test_freeze_snapshot_normalizes_a_stored_document(tracker):
    _running_tree(tracker)
    doc = tracker.snapshot()
    frozen = freeze_snapshot(doc, "failed", now=T0)
    assert _child(frozen, "b")["status"] == "failed"
    assert frozen["root"]["status"] == "failed"
    assert frozen["eta_seconds"] is None and frozen["active_path"] == []
    assert _child(doc, "b")["status"] == "running"  # input untouched


# ---- threads ---------------------------------------------------------------


def test_advance_from_many_threads(tracker):
    with tracking(tracker), step("t", "T", total=8000) as s:

        def work() -> None:
            for _ in range(1000):
                s.advance()

        threads = [threading.Thread(target=work) for _ in range(8)]
        for th in threads:
            th.start()
        for th in threads:
            th.join()
        assert _child(tracker.snapshot(), "t")["done"] == 8000


# ---- worker messages -------------------------------------------------------


def test_worker_message_round_trips():
    msg = WorkerMessage(3, ("fold-1",), "running", 2, 5, "Fold 2", "day", "2020", 1.5)
    assert WorkerMessage.decode(msg.encode()) == msg


def test_apply_grafts_under_task_nodes(tracker):
    with tracking(tracker), step("tuning", "Tuning", total=4, unit="trial") as tuning:
        tracker.apply(
            [
                WorkerMessage(2, (), "running", 0, 3, "Trial 3", "fold"),
                WorkerMessage(2, ("fold-0",), "running", 10, 100, "Fold 1", "day"),
            ],
            at=tuning,
        )
        doc = tracker.snapshot()
        trial = _child(doc, "tuning", "task-2")
        assert trial["label"] == "Trial 3" and trial["total"] == 3
        assert _child(doc, "tuning", "task-2", "fold-0")["done"] == 10
        # out of order: the final state of a fold that was never seen running
        tuning.apply(WorkerMessage(1, (), "done", 3, 3, "Trial 2", "fold"))
        doc = tracker.snapshot()
        assert _child(doc, "tuning", "task-1")["status"] == "done"


def test_worker_reporter_coalesces_and_sends_the_final_state(clock):
    sent: list[list[WorkerMessage]] = []
    reporter = WorkerReporter(sent.append, clock=clock, min_interval=0.25)
    with tracking(reporter), step("task-4", "Trial 5", total=100, unit="day") as task:
        for _ in range(100):
            task.advance()  # no time passes: coalesced
        assert sum(len(batch) for batch in sent) <= 1
    flat = [m for batch in sent for m in batch]
    last = flat[-1]
    assert (last.task_index, last.path, last.op, last.done) == (4, (), "done", 100)


def test_worker_reporter_skips_bare_tasks(clock):
    sent: list[list[WorkerMessage]] = []
    reporter = WorkerReporter(sent.append, clock=clock)
    with tracking(reporter):
        for i in range(50):
            with step(f"task-{i}", f"Date {i}"):
                pass
    assert [m for batch in sent for m in batch] == []


def test_worker_reporter_sends_children_with_their_task(clock):
    sent: list[list[WorkerMessage]] = []
    reporter = WorkerReporter(sent.append, clock=clock)
    with (
        tracking(reporter),
        step("task-0", "Trial 1"),
        step("fold-0", "Fold 1", total=2, unit="day") as fold,
    ):
        fold.advance()
    flat = [m for batch in sent for m in batch]
    paths = {(m.task_index, m.path) for m in flat}
    assert (0, ()) in paths and (0, ("fold-0",)) in paths
    assert flat[-1].path == () and flat[-1].op == "done"


def test_reporter_messages_rebuild_the_tree_in_the_parent(tracker, clock):
    sent: list[list[WorkerMessage]] = []
    reporter = WorkerReporter(sent.append, clock=clock, min_interval=0.0)
    with tracking(reporter), step("task-1", "Trial 2", total=2, unit="fold") as t:
        with step("fold-0", "Fold 1"):
            pass
        t.advance()
        with tracking(tracker), step("tuning", "Tuning", total=3) as tuning:
            for batch in sent:
                tuning.apply(batch)
            doc = tracker.snapshot()
    trial = _child(doc, "tuning", "task-1")
    assert trial["done"] == 1 and trial["status"] == "running"
    assert _child(doc, "tuning", "task-1", "fold-0")["status"] == "done"


# ---- finished sub-steps collapse ---------------------------------------------


def test_a_finished_trial_drops_its_inner_steps(tracker):
    """A trial (depth 2) that finished keeps its own line and timing, but
    its Loading data / Simulating / Computing metrics children go, so a
    finished run's tree stays short. Top-level stages keep their children."""
    with tracking(tracker), step("tuning", "Tuning", total=2, unit="trial") as tuning:
        with step("trial-0", "Trial 1"):
            with step("load", "Loading data"):
                pass
            with step("sim", "Simulating", total=10, unit="day") as sim:
                sim.advance(10)
                doc = tracker.snapshot()
                assert [c["key"] for c in _child(doc, "tuning", "trial-0")["children"]] == [
                    "load",
                    "sim",
                ]
        tuning.advance()
    doc = tracker.snapshot()
    trial = _child(doc, "tuning", "trial-0")
    assert trial["status"] == "done"
    assert trial["children"] == []
    assert [c["key"] for c in _child(doc, "tuning")["children"]] == ["trial-0"]
    assert doc["fraction"] > 0


def test_a_failed_trial_keeps_its_inner_steps(tracker):
    with (
        tracking(tracker),
        step("tuning", "Tuning", total=1, unit="trial"),
        pytest.raises(ValueError),
        step("trial-0", "Trial 1"),
    ):
        with step("load", "Loading data"):
            pass
        raise ValueError("boom")
    trial = _child(tracker.snapshot(), "tuning", "trial-0")
    assert trial["status"] == "failed"
    assert [c["key"] for c in trial["children"]] == ["load"]


def test_the_bar_never_goes_back_when_a_step_runs_again(tracker):
    """REQ-LAB-PROG-3: a test that backtests several periods opens the same
    steps once per period. The bar waits where it was, it never drops."""
    seen: list[float] = []
    for _ in range(3):
        plan_ = [("load", "Loading data", 1), ("simulate", "Simulating", 8)]
        with tracking(tracker):
            plan(plan_)
            for key, _label, _weight in plan_:
                with step(key, total=4, unit="day") as running:
                    for _ in range(4):
                        running.advance()
                        seen.append(tracker.snapshot()["fraction"])
    assert seen == sorted(seen)
    assert seen[-1] == pytest.approx(0.99)


def test_the_bar_never_goes_back_when_a_later_plan_adds_work(tracker):
    with tracking(tracker):
        with step("one"):
            pass
        before = tracker.snapshot()["fraction"]
        plan([("two", "Two", 9)])
        assert tracker.snapshot()["fraction"] == before
