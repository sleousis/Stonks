"""Files in the deploy home: atomic JSON, the journal, history, inbox,
pause and locks, and a delete that never follows a link (REQ-OPS-CD-25,
CD-26, CD-31, CD-32, CD-34, CD-37)."""

from __future__ import annotations

import json
import os
import sys
from datetime import timedelta
from pathlib import Path

import pytest

from stonks.autodeploy.contract import HistoryRecord
from stonks.autodeploy.control import (
    DeployLock,
    Inbox,
    InstanceBusy,
    InstanceLock,
    LockBusy,
    PauseSwitch,
    new_command,
)
from stonks.autodeploy.files import (
    UnsafeDelete,
    append_line,
    links_in_home,
    read_lines,
    remove_tree,
    write_json,
)
from stonks.autodeploy.history import History
from stonks.autodeploy.journal import Journal

from .fakes import T0, FakeProbe


def test_write_json_replaces_atomically(tmp_path: Path) -> None:
    """REQ-OPS-CD-37: plain files, written by rename."""
    target = tmp_path / "state.json"
    write_json(target, {"a": 1})
    write_json(target, {"a": 2})
    assert target.read_text(encoding="utf-8").strip().endswith("}")
    assert [p.name for p in tmp_path.iterdir()] == ["state.json"]


def test_read_lines_skips_a_torn_last_line(tmp_path: Path) -> None:
    """REQ-OPS-CD-25: a crash mid-append loses at most that line."""
    path = tmp_path / "history.jsonl"
    record = HistoryRecord(id="1", sha="s", started_at=T0, ended_at=T0, result="deployed")
    append_line(path, record)
    with path.open("a", encoding="utf-8") as handle:
        handle.write('{"id": "2", "sha"')
    assert [r.id for r in read_lines(path, HistoryRecord)] == ["1"]


def test_history_newest_first(tmp_path: Path) -> None:
    """REQ-OPS-CD-25."""
    history = History(tmp_path)
    for i in range(3):
        history.append(
            HistoryRecord(id=str(i), sha="s", started_at=T0, ended_at=T0, result="deployed")
        )
    assert [r.id for r in history.recent(2)] == ["2", "1"]
    assert history.has("s", "deployed") and not history.has("s", "aborted")


def test_journal_open_deploy_and_finish(tmp_path: Path) -> None:
    """REQ-OPS-CD-34."""
    journal = Journal(tmp_path)
    assert journal.open_deploy() is None
    journal.write("d1", "plan", "start", T0, sha="abc")
    journal.write("d1", "swap", "start", T0)
    journal.write("d1", "swap", "end", T0, backup_id="b1")
    open_run = journal.open_deploy()
    assert open_run is not None and open_run.deploy_id == "d1"
    assert open_run.data == {"sha": "abc", "backup_id": "b1"}
    assert open_run.ended("swap") and not open_run.reached("gate")
    journal.finish("d1", T0, "deployed")
    assert journal.open_deploy() is None


def test_remove_tree_refuses_outside_its_root(tmp_path: Path) -> None:
    """REQ-OPS-CD-14: pruning deletes only inside the deploy home."""
    root = tmp_path / "releases"
    root.mkdir()
    outside = tmp_path / "data"
    outside.mkdir()
    with pytest.raises(UnsafeDelete):
        remove_tree(outside, root)
    with pytest.raises(UnsafeDelete):
        remove_tree(root, root)


@pytest.mark.skipif(sys.platform != "win32", reason="junctions are a Windows feature")
def test_remove_tree_never_follows_a_junction(tmp_path: Path) -> None:
    """REQ-OPS-CD-37: a junction inside a release is removed, its target kept."""
    import _winapi

    root = tmp_path / "releases"
    release = root / "abc"
    release.mkdir(parents=True)
    live = tmp_path / "live-data"
    live.mkdir()
    (live / "lake.duckdb").write_text("precious", encoding="utf-8")
    _winapi.CreateJunction(str(live), str(release / "link"))
    remove_tree(release, root)
    assert not release.exists()
    assert (live / "lake.duckdb").read_text(encoding="utf-8") == "precious"
    with pytest.raises(UnsafeDelete):
        target = root / "j"
        _winapi.CreateJunction(str(live), str(target))
        remove_tree(target, root)
    os.rmdir(root / "j")


def _link(target: Path, link: Path) -> None:
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        os.symlink(target, link, target_is_directory=True)


def test_links_in_home_names_links_at_the_top_and_one_level_down(tmp_path: Path) -> None:
    """REQ-OPS-CD-37: the home, its pointers, history and folders are plain."""
    home = tmp_path / "home"
    (home / "releases" / "abc" / ".venv").mkdir(parents=True)
    (home / "control" / "inbox").mkdir(parents=True)
    write_json(home / "current.json", {"sha": "abc"})
    (home / "history.jsonl").write_text("", encoding="utf-8")
    assert links_in_home(home) == []
    other = tmp_path / "other"
    other.mkdir()
    _link(other, home / "outbox")
    _link(other, home / "releases" / "def")
    # Deeper inside a release is the release's own business (a venv may
    # hold links); only the home's own layout is checked.
    _link(other, home / "releases" / "abc" / ".venv" / "lib64")
    assert sorted(p.name for p in links_in_home(home)) == ["def", "outbox"]


def test_a_home_that_is_itself_a_link_is_named(tmp_path: Path) -> None:
    real = tmp_path / "real"
    real.mkdir()
    _link(real, tmp_path / "home")
    assert links_in_home(tmp_path / "home") == [tmp_path / "home"]


def test_inbox_runs_in_arrival_order_and_keeps_outcomes(tmp_path: Path) -> None:
    """REQ-OPS-CD-26: two admins at once, in order, each outcome kept."""
    inbox = Inbox(tmp_path)
    second = new_command("deploy_now", "bo", "fix", T0 + timedelta(seconds=5))
    first = new_command("pause", "ana", "demo", T0)
    inbox.submit(second)
    inbox.submit(first)
    (tmp_path / "control" / "inbox" / "junk.json").write_text("{not json", encoding="utf-8")
    assert [c.actor for c in inbox.pending()] == ["ana", "bo"]
    inbox.complete(first, "done", "paused", T0)
    assert [c.actor for c in inbox.pending()] == ["bo"]
    assert inbox.outcome(first.id).outcome == "done"
    assert (tmp_path / "control" / "done" / "unreadable-junk.json").exists()


def test_pause_survives_a_new_reader(tmp_path: Path) -> None:
    """REQ-OPS-CD-31."""
    PauseSwitch(tmp_path).pause("ana", "demo", T0)
    info = PauseSwitch(tmp_path).get()
    assert info is not None and info.by == "ana"
    PauseSwitch(tmp_path).resume()
    assert PauseSwitch(tmp_path).get() is None


def test_deploy_lock_busy_stale_and_resume(tmp_path: Path) -> None:
    """REQ-OPS-CD-32: a live holder blocks. A dead one with a deploy still open
    in the journal is taken over after 2 h, or at once by the deployer that
    resumes that deploy."""
    probe = FakeProbe(alive={4242})
    lock = DeployLock(tmp_path, probe, timedelta(hours=2))
    held = {"pid": 4242, "deploy_id": "d1", "started_at": T0.isoformat(), "step": "gate"}
    write_json(tmp_path / "deploy.lock", held)
    Journal(tmp_path).write("d1", "gate", "start", T0)
    with pytest.raises(LockBusy):
        lock.acquire("d2", T0 + timedelta(hours=3))
    probe.alive.clear()
    with pytest.raises(LockBusy):
        lock.acquire("d2", T0 + timedelta(minutes=30))
    assert lock.acquire("d1", T0 + timedelta(minutes=30), resume_id="d1")
    lock.release()
    assert lock.holder() is None
    assert lock.acquire("d3", T0) is None
    lock.release()
    write_json(tmp_path / "deploy.lock", held)
    note = lock.acquire("d4", T0 + timedelta(hours=2, seconds=1))
    assert note and "pid 4242 is gone" in note


def test_a_dead_holder_with_nothing_open_is_taken_over_at_once(tmp_path: Path) -> None:
    """REQ-OPS-CD-32: a retry of the previous release writes no journal, so
    after a reboot nobody would resume it."""
    probe = FakeProbe(alive={4242}, started={4242: 1000.0})
    lock = DeployLock(tmp_path, probe, timedelta(hours=2))
    held = {
        "pid": 4242,
        "pid_started": 1000.0,
        "deploy_id": "d1-retry1",
        "started_at": T0.isoformat(),
    }
    write_json(tmp_path / "deploy.lock", held)
    soon = T0 + timedelta(minutes=1)
    with pytest.raises(LockBusy):
        lock.acquire("d2", soon)
    probe.started[4242] = 2000.0  # another process has the pid now
    note = lock.acquire("d2", soon)
    assert note and "pid 4242 is gone" in note


def test_a_dead_restore_keeps_the_lock_for_a_while(tmp_path: Path) -> None:
    """A restore cut off half way may still be copying files: nothing is
    deployed over it at once."""
    here, later = FakeProbe(), FakeProbe()
    lock = DeployLock(tmp_path, here, timedelta(hours=2))
    lock.acquire("rst-1", T0, keep_if_dead=True)
    data = json.loads((tmp_path / "deploy.lock").read_text(encoding="utf-8"))
    write_json(tmp_path / "deploy.lock", {**data, "pid": 4242})
    other = DeployLock(tmp_path, later, timedelta(hours=2))
    with pytest.raises(LockBusy):
        other.acquire("d2", T0 + timedelta(minutes=30))
    assert other.acquire("d2", T0 + timedelta(hours=3))


def test_instance_lock_one_deployer(tmp_path: Path) -> None:
    """REQ-OPS-CD-32."""
    probe = FakeProbe(alive={4242})
    write_json(tmp_path / "deployer.pid", {"pid": 4242})
    with pytest.raises(InstanceBusy):
        InstanceLock(tmp_path, probe).acquire()
    probe.alive.clear()
    lock = InstanceLock(tmp_path, probe)
    lock.acquire()
    lock.release()
    assert not (tmp_path / "deployer.pid").exists()


def test_a_reused_pid_does_not_hold_the_locks(tmp_path: Path) -> None:
    """Review finding 11: Windows hands a dead deployer's pid to another
    process; its start time tells them apart."""
    probe = FakeProbe(alive={4242}, started={4242: 2000.0})
    write_json(tmp_path / "deployer.pid", {"pid": 4242, "pid_started": 1000.0})
    lock = InstanceLock(tmp_path, probe)
    assert lock.running_pid() is None
    lock.acquire()  # taken over: 4242 is another process now
    lock.release()
    write_json(
        tmp_path / "deploy.lock",
        {"pid": 4242, "pid_started": 1000.0, "deploy_id": "d1", "started_at": T0.isoformat()},
    )
    later = T0 + timedelta(hours=3)  # a live pid would hold it however old
    assert DeployLock(tmp_path, probe).acquire("d2", later) is not None
    write_json(
        tmp_path / "deployer.pid", {"pid": 4242, "pid_started": 2000.0}
    )  # the same process: busy
    with pytest.raises(InstanceBusy):
        InstanceLock(tmp_path, probe).acquire()


def test_run_exits_4_when_another_deployer_runs(tmp_path: Path, monkeypatch) -> None:
    from stonks.autodeploy import cli

    class Busy:
        def __init__(self, parts) -> None:
            pass

        def run_forever(self) -> int:
            raise InstanceBusy("another deployer runs (pid 1)")

    monkeypatch.setattr(cli, "load_settings", lambda home: object())
    monkeypatch.setattr("stonks.autodeploy.agent.Agent", Busy)
    monkeypatch.setattr("stonks.autodeploy.agent.build_parts", lambda home, s: None)
    assert cli.main(["--home", str(tmp_path), "run"]) == cli.INSTANCE_BUSY_EXIT_CODE == 4
