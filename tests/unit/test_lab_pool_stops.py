"""The lab's worker pool ends when it should: a cancel reaches the tasks under
way, a worker the system ended does not lose the run, no worker outlives the
process that started it, and a live run keeps its data."""

from __future__ import annotations

import multiprocessing
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from stonks.core.cancel import Cancelled, cancellation, checkpoint
from stonks.core.protocols import SurvivalReport
from stonks.core.resources import WORKERS_LOST_MESSAGE, WorkersLost
from stonks.lab import parallel
from stonks.lab.parallel import run_tasks
from stonks.lab.survival.base import SurvivalSuite

# ---- task functions (module level so worker processes can import them) ----


def _bars(folder: Path, task: int) -> int:
    """Like a backtest: many short steps, each with a checkpoint."""
    if task == 0:
        return task
    (folder / f"started-{task}").touch()
    for _ in range(600):
        checkpoint()
        time.sleep(0.05)
    return task


def _deaf(folder: Path, task: int) -> int:
    """A long call that never looks at a checkpoint."""
    if task > 0:
        (folder / f"started-{task}").touch()
        time.sleep(60)
    return task


def _whole(folder: Path, task: int) -> int:
    (folder / f"started-{task}").touch()
    time.sleep(0.2 if task == 0 else 1.5)
    return task


def _dies_once(folder: Path, task: int) -> int:
    (folder / f"run-{task}-{time.monotonic_ns()}").touch()
    marker = folder / "died"
    if task == 2 and not marker.exists():
        time.sleep(1.0)  # the others finish first
        marker.touch()
        os._exit(9)
    return task * 10


def _always_dies(folder: Path, task: int) -> int:
    if task == 1:
        time.sleep(0.5)
        os._exit(9)
    return task


def _no_setup(payload: str) -> None:
    raise ValueError(payload)


def _identity(state: object, task: int) -> int:
    return task


# ---- a cancel ----------------------------------------------------------------


def _stop_after_start(folder: Path, stop: BaseException):
    def check() -> None:
        if len(list(folder.glob("started-*"))) >= 2:
            raise stop

    return check


def test_a_cancel_reaches_the_tasks_under_way(tmp_path):
    began = time.monotonic()
    with pytest.raises(Cancelled), cancellation(_stop_after_start(tmp_path, Cancelled("stop"))):
        run_tasks(_bars, list(range(1, 7)), payload=tmp_path, max_workers=2)
    assert time.monotonic() - began < 25  # one task alone takes 30 s
    assert len(list(tmp_path.glob("started-*"))) <= 3, "a queued task still started"


def test_a_worker_that_never_looks_is_ended_after_a_short_grace(tmp_path, monkeypatch):
    monkeypatch.setattr(parallel, "_STOP_GRACE_SECONDS", 0.5)
    seen: list[int] = []
    began = time.monotonic()
    with pytest.raises(Cancelled):
        run_tasks(
            _deaf,
            [0, 1, 2, 3],
            payload=tmp_path,
            max_workers=2,
            checkpoint=_stop_after_start(tmp_path, Cancelled("stop")),
            on_result=lambda i, _: seen.append(i),
        )
    assert time.monotonic() - began < 40
    assert seen == [0]  # what finished before the cancel is kept
    assert not multiprocessing.active_children()


class _Parked(BaseException):
    """Like the job runner's park for a restart: no cancel."""


def test_a_park_lets_the_tasks_under_way_finish_and_keeps_them(tmp_path):
    seen: list[int] = []
    with pytest.raises(_Parked):
        run_tasks(
            _whole,
            list(range(12)),
            payload=tmp_path,
            max_workers=2,
            checkpoint=_stop_after_start(tmp_path, _Parked()),
            on_result=lambda i, _: seen.append(i),
        )
    started = sorted(int(p.name.split("-")[1]) for p in tmp_path.glob("started-*"))
    assert sorted(seen) == started
    assert len(started) < 12


def test_a_cancel_while_a_park_waits_wins(tmp_path):
    parked = False

    def check() -> None:
        nonlocal parked
        if parked:
            raise Cancelled("now")
        if len(list(tmp_path.glob("started-*"))) >= 2:
            parked = True
            raise _Parked

    began = time.monotonic()
    with pytest.raises(Cancelled):
        run_tasks(_bars, [1, 2, 3], payload=tmp_path, max_workers=2, checkpoint=check)
    assert time.monotonic() - began < 25


# ---- a lost worker -------------------------------------------------------------


def test_a_lost_worker_costs_only_the_unfinished_tasks(tmp_path):
    seen: list[int] = []
    out = run_tasks(
        _dies_once,
        list(range(5)),
        payload=tmp_path,
        max_workers=2,
        on_result=lambda i, _: seen.append(i),
    )
    assert out == [0, 10, 20, 30, 40]
    assert seen == [0, 1, 2, 3, 4]
    assert len(list(tmp_path.glob("run-0-*"))) == 1, "a finished task ran again"


def test_workers_lost_twice_is_a_shortage_and_keeps_what_finished(tmp_path):
    seen: list[int] = []
    with pytest.raises(WorkersLost):
        run_tasks(
            _always_dies,
            [0, 1],
            payload=tmp_path,
            max_workers=2,
            on_result=lambda i, _: seen.append(i),
        )
    assert seen == [0]


def test_a_setup_that_raises_is_its_own_error():
    with pytest.raises(ValueError, match="no such file"):
        run_tasks(_identity, [1, 2, 3], setup=_no_setup, payload="no such file", max_workers=2)


class _Short:
    id = "mcpt"

    def run(self, strategy, context):
        raise WorkersLost("twice")


def test_a_test_without_memory_did_not_run_and_does_not_pass():
    [report] = SurvivalSuite([_Short()]).run(object(), None)
    assert isinstance(report, SurvivalReport)
    assert report.passed is False and report.not_run is True
    assert report.notes.startswith("not run:") and "failed" not in report.notes


def test_the_message_for_a_run_short_of_memory_blames_no_strategy():
    assert "says nothing about the strategy" in WORKERS_LOST_MESSAGE


# ---- orphans ---------------------------------------------------------------------

_PARENT = """
import sys
from pathlib import Path
from tests.unit import test_lab_pool_stops as t
from stonks.lab.isolated import run_isolated
from stonks.lab.parallel import run_tasks
if __name__ == "__main__":
    folder = Path(sys.argv[2])
    if sys.argv[1] == "pool":
        run_tasks(t._report_pid, [1, 2], payload=folder, max_workers=2)
    else:
        run_isolated(t._report_pid, [1, 2], payload=folder, timeout=600, max_workers=2)
"""


def _report_pid(folder: Path, task: int) -> None:
    (folder / f"pid-{os.getpid()}").touch()
    time.sleep(120)


def _alive(pid: int) -> bool:
    import psutil

    return psutil.pid_exists(pid) and psutil.Process(pid).status() != psutil.STATUS_ZOMBIE


@pytest.mark.parametrize("how", ["pool", "isolated"])
def test_no_worker_outlives_a_parent_that_was_killed(tmp_path, how):
    script = tmp_path / "parent.py"
    script.write_text(_PARENT, encoding="utf-8")
    root = Path(__file__).resolve().parents[2]
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(root), str(root / "src")])}
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    parent = subprocess.Popen(
        [sys.executable, str(script), how, str(tmp_path)], env=env, cwd=root, creationflags=flags
    )
    try:
        deadline = time.monotonic() + 90
        while len(list(tmp_path.glob("pid-*"))) < 2 and time.monotonic() < deadline:
            assert parent.poll() is None, "the parent ended early"
            time.sleep(0.1)
        pids = [int(p.name.split("-")[1]) for p in tmp_path.glob("pid-*")]
        assert len(pids) == 2
    finally:
        parent.kill()
        parent.wait(timeout=30)
    deadline = time.monotonic() + 15
    while any(_alive(p) for p in pids) and time.monotonic() < deadline:
        time.sleep(0.1)
    left = [p for p in pids if _alive(p)]
    for pid in left:  # never leave one behind on the machine that runs the tests
        import psutil

        psutil.Process(pid).kill()
    assert left == []
