"""Edge cases of the nested progress model (docs/design/live-progress.md)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

from stonks.core.clock import FakeClock
from stonks.core.progress import (
    LABEL_MAX,
    MAX_DEPTH,
    MAX_DOCUMENT_BYTES,
    NOOP,
    ProgressTracker,
    WorkerMessage,
    WorkerReporter,
    bound,
    current,
    fit_document,
    freeze_snapshot,
    parse_document,
    plural,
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
    t = ProgressTracker(clock=clock, label="Job")
    t.start()
    return t


def _child(doc: dict, *keys: str) -> dict:
    node = doc["root"]
    for key in keys:
        node = next(c for c in node["children"] if c["key"] == key)
    return node


# ---- words -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("unit", "n", "expected"),
    [
        ("day", 2, "days"),
        ("entry", 3, "entries"),
        ("key", 2, "keys"),
        ("box", 2, "boxes"),
        ("batch", 2, "batches"),
        ("class", 2, "classes"),
        ("trial", 1, "trial"),
        ("", 5, ""),
    ],
)
def test_plural(unit, n, expected):
    assert plural(unit, n) == expected


def test_long_labels_and_details_are_cut(tracker):
    s = tracker.root.child("a", "x" * 200, detail="y" * 500)
    assert len(s.label) == LABEL_MAX
    assert s.label.endswith("…")
    doc = tracker.snapshot()
    assert _child(doc, "a")["detail"].endswith("…")


# ---- handles ---------------------------------------------------------------


def test_handle_reads_and_updates_every_field(tracker):
    with tracker.root.child("load", "Loading", total=4, unit="ticker") as s:
        assert (s.key, s.label, s.status, s.done, s.total) == ("load", "Loading", "running", 0, 4)
        s.advance(2)
        s.update(done=3, total=5, unit="file", label="Reading", detail="AAPL.US")
        assert (s.done, s.total, s.label) == (3, 5, "Reading")
        s.detail(None)
    node = _child(tracker.snapshot(), "load")
    assert node["unit"] == "file"
    assert node["detail"] is None
    assert node["status"] == "running"


def test_skip_fail_and_child_status_finish_steps(tracker):
    root = tracker.root
    root.plan([("a", "A"), ("b", "B", 2.0)])
    # Planning again relabels a pending step and keeps a running one.
    root.child("b", "B")
    root.plan([("a", "Again"), ("b", "Not this")])
    root.child_status("a", "skipped")
    root.child_status("later", "skipped")  # unknown: created, then finished
    s = root.child("c", "C")
    s.fail()
    t = root.child("d", "D")
    t.skip()
    doc = tracker.snapshot()
    assert _child(doc, "a")["label"] == "Again"
    assert _child(doc, "a")["status"] == "skipped"
    assert _child(doc, "b")["label"] == "B"
    assert _child(doc, "later")["status"] == "skipped"
    assert _child(doc, "c")["status"] == "failed"
    assert _child(doc, "d")["status"] == "skipped"


def test_reopening_a_step_relabels_it_and_resets_its_count(tracker):
    s = tracker.root.child("fold", "Fold", total=3)
    s.advance(3)
    s.finish()
    again = tracker.root.child("fold", "Fold again", total=2, weight=3.0)
    assert again.done == 0
    node = _child(tracker.snapshot(), "fold")
    assert node["label"] == "Fold again"
    assert node["weight"] == 3.0
    assert node["finished_at"] is None


def test_an_unknown_status_is_refused(tracker):
    s = tracker.root.child("a", "A")
    with pytest.raises(ValueError, match="unknown step status"):
        s.finish("bogus")  # type: ignore[arg-type]


def test_a_finished_step_can_run_again(tracker):
    s = tracker.root.child("a", "A")
    s.finish()
    s.finish("running")
    node = _child(tracker.snapshot(), "a")
    assert node["status"] == "running"
    assert node["finished_at"] is None


def test_steps_deeper_than_the_cap_fold_into_the_detail(tracker):
    handle = tracker.root
    for depth in range(MAX_DEPTH):
        handle = handle.child(f"d{depth}", f"Depth {depth}")
    folded = handle.child("deep", "Deep", total=3, unit="item")
    assert (folded.key, folded.label, folded.done, folded.total) == ("Deep", "Deep", 0, 3)
    folded.advance()
    folded.update(done=2, total=4, unit="row", label="Deeper")
    folded.detail("ignored")
    folded.plan([("x", "X")])
    folded.child_status("x", "skipped")
    inner = folded.child("inner", "Inner", total=1)
    inner.finish()
    folded.finish()
    node = tracker.snapshot()["root"]
    for _ in range(MAX_DEPTH):
        node = node["children"][0]
    assert node["children"] == []
    assert node["detail"] == "Inner: 0 of 1"


def test_a_folded_step_without_a_total_shows_its_label(tracker):
    handle = tracker.root
    for depth in range(MAX_DEPTH):
        handle = handle.child(f"d{depth}", f"Depth {depth}")
    with tracking(tracker), bound(handle), step("deep", "Just a label"):
        pass
    node = tracker.snapshot()["root"]
    for _ in range(MAX_DEPTH):
        node = node["children"][0]
    assert node["detail"] == "Just a label"


def test_the_noop_handle_ignores_everything():
    assert NOOP.active is False
    assert (NOOP.key, NOOP.label, NOOP.status, NOOP.done, NOOP.total) == (
        "",
        "",
        "pending",
        0,
        None,
    )
    NOOP.advance()
    NOOP.update(done=1)
    NOOP.detail("x")
    NOOP.plan([("a", "A")])
    assert NOOP.child("a", "A") is NOOP
    NOOP.child_status("a", "skipped")
    NOOP.finish()
    NOOP.apply(WorkerMessage(0, (), "running"))


def test_bound_makes_a_handle_current_and_restores_it(tracker):
    s = tracker.root.child("a", "A")
    assert current() is NOOP
    with bound(s) as value:
        assert value is s
        assert current() is s
    assert current() is NOOP


def test_step_with_an_explicit_tracker_opens_under_its_root(tracker, clock):
    other = ProgressTracker(clock=clock)
    other.start()
    with tracking(other), step("x", "X", tracker=tracker) as s:
        assert s.tracker is tracker
    assert _child(tracker.snapshot(), "x")["status"] == "done"


# ---- tracker state ---------------------------------------------------------


def test_start_beat_and_floor(clock):
    t = ProgressTracker(clock=clock)
    assert t.started is False
    t.start("Renamed")
    clock.advance(timedelta(seconds=5))
    t.beat()
    doc = t.snapshot()
    assert doc["root"]["label"] == "Renamed"
    assert doc["alive_at"] == (T0 + timedelta(seconds=5)).isoformat()
    t.floor("not a number", "Working")  # type: ignore[arg-type]
    assert t.snapshot()["fraction"] == 0.0
    t.floor(2.0)
    assert t.snapshot()["fraction"] == 1.0


@pytest.mark.parametrize(
    ("outcome", "running_to", "pending_to"),
    [
        ("succeeded", "done", "skipped"),
        ("failed", "failed", "pending"),
        ("cancelled", "cancelled", "pending"),
    ],
)
def test_freeze_closes_the_tree(tracker, outcome, running_to, pending_to):
    tracker.root.plan([("later", "Later")])
    tracker.root.child("now", "Now")
    tracker.freeze(outcome)
    doc = tracker.snapshot()
    assert _child(doc, "now")["status"] == running_to
    assert _child(doc, "later")["status"] == pending_to
    assert doc["root"]["status"] == running_to
    assert doc["active_path"] == []


def test_freeze_of_a_job_that_never_started(clock):
    t = ProgressTracker(clock=clock)
    t.freeze("failed")
    root = t.snapshot()["root"]
    assert root["status"] == "failed"
    assert root["started_at"] == T0.isoformat()


# ---- worker messages -------------------------------------------------------


def test_apply_takes_one_message_an_encoded_tuple_or_a_batch(tracker):
    tracker.apply([])
    tracker.apply(WorkerMessage(0, (), "running", label="First"))
    tracker.apply(WorkerMessage(1, ("fit",), "done", 1, 1, "Fit", "step").encode())  # type: ignore[arg-type]
    tracker.apply(
        [
            WorkerMessage(2, (), "weird", 1, 2, None, "day", "x").encode(),  # type: ignore[arg-type]
            WorkerMessage(0, (), "done"),
        ]
    )
    doc = tracker.snapshot()
    assert _child(doc, "task-0")["label"] == "First"
    assert _child(doc, "task-0")["status"] == "done"
    assert _child(doc, "task-1")["label"] == "Task 2"
    assert _child(doc, "task-1", "fit")["status"] == "done"
    task2 = _child(doc, "task-2")
    assert task2["status"] == "running"
    assert task2["detail"] == "x"
    assert WorkerMessage.decode(WorkerMessage(3, (), "done")) == WorkerMessage(3, (), "done")


def test_apply_folds_a_path_deeper_than_the_cap(tracker):
    path = tuple(f"p{i}" for i in range(MAX_DEPTH + 2))
    tracker.apply(WorkerMessage(0, path, "running", 2, 5, "Deep", "row"))
    tracker.apply(WorkerMessage(1, path, "running", label=None))
    node = _child(tracker.snapshot(), "task-0")
    while node["children"]:
        node = node["children"][0]
    assert node["detail"] == "Deep: 2 of 5 rows"


def test_apply_under_an_inactive_handle_lands_on_the_root(tracker):
    tracker.apply(WorkerMessage(0, (), "running"), at=NOOP)
    assert _child(tracker.snapshot(), "task-0")["status"] == "running"


def test_a_worker_reporter_sends_only_task_content(clock):
    sent: list[list[WorkerMessage]] = []
    rep = WorkerReporter(sent.append, clock=clock, min_interval=10.0)
    with tracking(rep):
        with step("other", "Not a task"):
            pass
        with step("task-x", "Bad index"):
            pass
        with step("task-0", "Quiet task"):
            pass
        with step("task-1", "Busy task", total=2) as task:
            task.advance()
            with step("load", "Loading"):
                pass
            rep.flush()
            task.advance()
    keys = [(m.task_index, m.path, m.op) for batch in sent for m in batch]
    assert all(i == 1 for i, _, _ in keys)
    assert (1, ("load",), "done") in keys
    assert (1, (), "done") in keys


def test_a_worker_reporter_swallows_send_errors(clock):
    def boom(_batch):
        raise RuntimeError("queue closed")

    rep = WorkerReporter(boom, clock=clock)
    with tracking(rep), step("task-0", "Task", total=1) as t:
        t.advance()
    assert rep.version > 0


def test_a_worker_reporter_waits_for_its_interval(clock):
    sent: list[list[WorkerMessage]] = []
    rep = WorkerReporter(sent.append, clock=clock, min_interval=10.0)
    task = rep.root.child("task-0", "Task", total=5)
    task.advance()
    first = len(sent)
    task.advance()
    assert len(sent) == first  # not due yet
    clock.advance(timedelta(seconds=11))
    task.advance()
    assert len(sent) == first + 1


# ---- documents -------------------------------------------------------------


def _doc_node(
    key: str, status: str, *, detail: str = "", label: str = "", children=None, finished=""
) -> dict:
    return {
        "key": key,
        "label": label or key,
        "status": status,
        "detail": detail,
        "finished_at": finished or None,
        "hidden_done": 0,
        "children": children or [],
    }


def test_fit_document_keeps_small_documents_whole():
    doc = {"root": _doc_node("job", "running")}
    assert fit_document(doc) is doc


def test_fit_document_drops_idle_subtrees():
    big = "x" * 4000
    idle = [
        _doc_node(
            f"idle{i}",
            "pending",
            detail=big,
            children=[_doc_node(f"g{i}-{j}", "done", detail=big) for j in range(2)],
        )
        for i in range(12)
    ]
    running = _doc_node("run", "running", children=[_doc_node("in", "pending", detail=big)])
    doc = {"root": _doc_node("job", "running", children=[*idle, running])}
    out = fit_document(doc)
    assert len(json.dumps(out).encode()) <= MAX_DOCUMENT_BYTES
    first = out["root"]["children"][0]
    assert first["children"] == []
    assert first["hidden_done"] == 2
    assert first["detail"] is None


def test_fit_document_keeps_the_active_path_then_gives_up():
    big = "x" * 20000
    deep = _doc_node(
        "run",
        "running",
        children=[
            _doc_node("busy", "running", detail=big * 2),
            _doc_node("old", "done", label=big),
            _doc_node("next", "pending", label=big),
        ],
    )
    doc = {"root": _doc_node("job", "running", children=[deep])}
    out = fit_document(doc)
    assert len(json.dumps(out).encode()) <= MAX_DOCUMENT_BYTES
    run = out["root"]["children"][0]
    assert [c["key"] for c in run["children"]] == ["busy"]
    assert run["hidden_done"] == 1

    huge = {"root": _doc_node("job", "running", detail="y" * (MAX_DOCUMENT_BYTES + 10))}
    huge["root"]["children"] = [_doc_node("a", "running")]
    assert fit_document(huge)["root"]["children"] == []


def test_freeze_snapshot_closes_a_stored_document():
    doc = {
        "root": {
            "status": "running",
            "fraction": 0.5,
            "children": [
                {"status": "pending", "fraction": 0.0, "children": []},
                {"status": "running", "fraction": 0.4, "children": []},
            ],
        },
        "fraction": 0.5,
        "eta_seconds": 30.0,
        "eta_basis": "rough",
        "active_path": [{"key": "x"}],
    }
    out = freeze_snapshot(doc, "succeeded", now=T0)
    assert doc["root"]["status"] == "running"  # the input stays as it was
    assert out["root"]["status"] == "done"
    assert out["root"]["fraction"] == 1.0
    assert [c["status"] for c in out["root"]["children"]] == ["skipped", "done"]
    assert out["eta_seconds"] is None and out["active_path"] == []

    failed = freeze_snapshot(doc, "failed")
    assert [c["status"] for c in failed["root"]["children"]] == ["pending", "failed"]
    assert freeze_snapshot({"root": None}, "failed")["eta_basis"] is None


def test_progress_sentence_edges():
    assert progress_sentence(None) is None
    assert progress_sentence({"root": {"detail": None}}) is None
    assert progress_sentence({"root": {"detail": "Queued"}}) == "Queued"
    doc = {
        "root": {},
        "active_path": [
            {"key": "tuning", "label": "Tuning", "total": 20, "done": 6, "unit": "trial"},
            {"key": "trial-7", "label": "Trial 7", "total": None, "detail": "AAPL.US"},
            {"key": "load", "label": "Loading", "total": 3, "done": 3},
        ],
    }
    assert progress_sentence(doc) == "Tuning: 6 of 20 trials, AAPL.US, Loading, 3 of 3 steps"
    assert progress_sentence({"root": {}, "active_path": [{"key": "solo"}]}) == "solo"


@pytest.mark.parametrize("raw", [None, "", "not json", "[1]", '{"root": 1}'])
def test_parse_document_refuses_what_is_not_a_document(raw):
    assert parse_document(raw) is None


def test_parse_document_reads_a_stored_document(tracker):
    raw = json.dumps(tracker.snapshot())
    assert parse_document(raw)["root"]["label"] == "Job"


# ---- rendering -------------------------------------------------------------


def test_a_zero_total_reads_as_nothing_done(tracker):
    tracker.root.child("empty", "Empty", total=0)
    tracker.root.child("parent", "Parent", total=0).child("kid", "Kid")
    doc = tracker.snapshot()
    assert _child(doc, "empty")["fraction"] == 0.0
    assert _child(doc, "parent")["fraction"] == 0.0


def test_the_overall_eta_waits_for_a_young_indeterminate_step(tracker, clock):
    for i in range(2):
        s = tracker.root.child(f"s{i}", f"S{i}")
        clock.advance(timedelta(seconds=100))
        s.finish()
    tracker.root.child("s2", "S2")
    clock.advance(timedelta(seconds=10))
    doc = tracker.snapshot()
    assert doc["eta_seconds"] is None
    clock.advance(timedelta(seconds=200))
    doc = tracker.snapshot()
    assert doc["eta_basis"] in (None, "rough")
