"""lab.parallel.run_tasks reports live progress into the ambient tracker
(docs/design/live-progress.md, section 3): one counted step, finished
tasks counted out of order, worker steps grafted under ``task-{i}``."""

from __future__ import annotations

import random
import threading
import time

import numpy as np
import pytest

from stonks.core.progress import ProgressTracker, current, step, tracking
from stonks.lab.parallel import run_tasks

# ---- task functions (module level so worker processes can import them) ----


def _square(state, task):
    return task * task


def _seeded(state, task):
    return random.random(), float(np.random.rand())


def _slow_first(state, task):
    """Task 0 waits for a marker file the test writes once it saw the
    others counted; the rest finish at once."""
    if task == 0:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if state.exists():
                break
            time.sleep(0.02)
    return task


def _with_inner_steps(state, task):
    with step("fold", "Folds", total=3, unit="fold") as folds:
        for _ in range(3):
            folds.advance()
    current().detail(f"ticker {task}")
    return task


def _boom(state, task):
    raise RuntimeError("bad task")


def _node(tree: dict, *keys: str) -> dict:
    node = tree["root"]
    for key in keys:
        node = next(c for c in node["children"] if c["key"] == key)
    return node


def test_without_a_tracker_nothing_changes():
    assert run_tasks(_square, [1, 2, 3], max_workers=1) == [1, 4, 9]


def test_serial_run_opens_one_counted_step_and_advances_per_task():
    tracker = ProgressTracker()
    seen: list[int] = []

    def on_result(i, r):
        seen.append(_node(tracker.snapshot(), "permutations")["done"])

    with tracking(tracker):
        out = run_tasks(
            _square,
            [1, 2, 3],
            max_workers=1,
            label="Permutations",
            unit="permutation",
            on_result=on_result,
        )
    assert out == [1, 4, 9]
    node = _node(tracker.snapshot(), "permutations")
    assert node["label"] == "Permutations"
    assert node["unit"] == "permutation"
    assert node["total"] == 3
    assert node["done"] == 3
    assert node["status"] == "done"
    assert seen == [1, 2, 3]  # counted right after each task


def test_serial_tasks_run_inside_their_own_step(monkeypatch):
    # Keep finished tasks' inner steps so the test can see where they landed.
    monkeypatch.setattr("stonks.core.progress.COLLAPSE_DEPTH", 99)
    tracker = ProgressTracker()
    with tracking(tracker):
        run_tasks(_with_inner_steps, [7], max_workers=1, label="Trials", unit="trial")
    task = _node(tracker.snapshot(), "trials", "task-0")
    assert task["label"] == "Trial 1"
    assert task["detail"] == "ticker 7"
    assert _node(tracker.snapshot(), "trials", "task-0", "fold")["done"] == 3


def test_task_labels_name_each_running_task():
    tracker = ProgressTracker()
    with tracking(tracker):
        run_tasks(_square, [1], max_workers=1, unit="trial", task_label=lambda i: f"Trial {i + 8}")
    assert _node(tracker.snapshot(), "trials", "task-0")["label"] == "Trial 8"


def test_count_into_an_open_step_instead_of_a_new_one():
    tracker = ProgressTracker()
    with tracking(tracker), step("tuning", "Tuning", total=5, unit="trial") as tuning:
        run_tasks(_square, [1, 2], max_workers=1, unit="trial", count_into=tuning)
        assert tuning.done == 2
    tree = tracker.snapshot()
    assert [c["key"] for c in _node(tree, "tuning")["children"]] == ["task-0", "task-1"]


def test_pool_counts_finished_tasks_out_of_order(tmp_path):
    marker = tmp_path / "go"
    tracker = ProgressTracker()
    counted = threading.Event()

    def watch():
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            node = _node_or_none(tracker.snapshot(), "tasks")
            if node is not None and node["done"] >= 3:
                counted.set()
                break
            time.sleep(0.02)
        marker.write_text("go")

    watcher = threading.Thread(target=watch)
    with tracking(tracker):
        watcher.start()
        out = run_tasks(_slow_first, [0, 1, 2, 3], payload=marker, max_workers=2)
    watcher.join()
    assert out == [0, 1, 2, 3]
    assert counted.is_set(), "tasks 1 to 3 were not counted while task 0 ran"
    assert _node(tracker.snapshot(), "tasks")["done"] == 4


def _node_or_none(tree: dict, key: str) -> dict | None:
    return next((c for c in tree["root"]["children"] if c["key"] == key), None)


def test_pool_grafts_worker_steps_under_each_task():
    tracker = ProgressTracker()
    with tracking(tracker):
        out = run_tasks(_with_inner_steps, [5, 6], max_workers=2, label="Folds", unit="split")
    assert out == [5, 6]
    tree = tracker.snapshot()
    parent = _node(tree, "splits")
    assert parent["done"] == 2
    # finished tasks keep their final state, details included
    tasks = {c["key"]: c for c in parent["children"]}
    assert tasks["task-0"]["status"] == "done"
    assert tasks["task-0"]["detail"] == "ticker 5"
    assert _node(tree, "splits", "task-1", "fold")["done"] == 3


def test_a_failing_pool_task_marks_its_step_failed():
    tracker = ProgressTracker()
    with tracking(tracker), pytest.raises(RuntimeError, match="bad task"):
        run_tasks(_boom, [1, 2], max_workers=2)
    node = _node(tracker.snapshot(), "tasks")
    assert node["status"] == "failed"


@pytest.mark.parametrize("workers", [1, 2])
def test_progress_never_changes_seeds_or_results(workers):
    plain = run_tasks(_seeded, list(range(5)), max_workers=workers, root_seed=11)
    with tracking(ProgressTracker()):
        tracked = run_tasks(_seeded, list(range(5)), max_workers=workers, root_seed=11)
    assert tracked == plain
