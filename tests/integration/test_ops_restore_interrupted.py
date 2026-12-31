"""A restore cut off by a power cut or a killed process (REQ-OPS-BAK-7): the
half restored folder is never taken for the live data, and the next command
either finishes the restore or puts the old data back."""

from __future__ import annotations

import shutil
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import pytest
from typer.testing import CliRunner

from stonks.accounts.erasure import AccountErasure
from stonks.cli import app
from stonks.ops.backup import DataPaths, create_backup
from stonks.ops.disaster import restore_snapshot
from stonks.ops.one_at_a_time import exclusive
from stonks.ops.restore import RestoreError, restore_backup, undo_restore
from stonks.ops.restore_marker import unfinished_restore
from stonks.store.state import SqliteState
from tests.integration.test_ops_backup import _bar_count, _seed
from tests.integration.test_ops_restore_safety import _person, _session

T0 = datetime(2026, 12, 10, 5, 0, tzinfo=UTC)

Restore = Callable[[Path, DataPaths], object]


class PowerCut(BaseException):
    """The process is gone: no handler of the restore gets to run."""


def _cut(*_args: object, **_kwargs: object) -> None:
    raise PowerCut


def _live(tmp_path: Path) -> tuple[DataPaths, Path, str]:
    """Live data, a backup of it, and a person who deleted their account
    after the backup."""
    data = _seed(tmp_path / "data", backend="parquet")
    with SqliteState(data.state) as state:
        gone = _person(state, "gone@example.com")
        _session(state, "open", gone, verified=True)
    backup = create_backup(data, tmp_path / "backups")
    shutil.copytree(data.state.parent, tmp_path / "restic" / "data")
    with SqliteState(data.state) as state:
        AccountErasure(state).erase(gone, actor=f"user:{gone}", by="self")
        state.execute(
            "INSERT INTO tick_runs (id, started_at, status) VALUES ('after', '2026-12-09', 'ok')"
        )
    return data, backup, gone


def _from_backup(tmp_path: Path, data: DataPaths) -> object:
    [backup] = (tmp_path / "backups").glob("stonks-*")
    return restore_backup(backup, data, force=True, now=T0)


def _from_volume(tmp_path: Path, data: DataPaths) -> object:
    return restore_snapshot(tmp_path / "restic", data.state.parent, now=T0)


def _cut_in_the_bars(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("shutil.copytree", _cut)


def _cut_before_it_is_safe(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("stonks.ops.after_restore.end_sessions", _cut)


CUTS = [_cut_in_the_bars, _cut_before_it_is_safe]
WAYS = [_from_backup, _from_volume]


def _interrupt(
    tmp_path: Path,
    data: DataPaths,
    monkeypatch: pytest.MonkeyPatch,
    restore: Restore,
    cut: Callable[[pytest.MonkeyPatch], None],
) -> None:
    with monkeypatch.context() as patched:
        cut(patched)
        with pytest.raises(PowerCut):
            restore(tmp_path, data)


@pytest.mark.parametrize("cut", CUTS)
@pytest.mark.parametrize("restore", WAYS)
def test_an_unsafe_state_is_never_left_as_the_live_one(tmp_path, monkeypatch, restore, cut):
    data, _, _ = _live(tmp_path)
    _interrupt(tmp_path, data, monkeypatch, restore, cut)
    assert not data.state.exists()
    unfinished = unfinished_restore(data.state)
    assert unfinished is not None and data.state in {o for o, _ in unfinished.moved}


@pytest.mark.parametrize("command", [["serve"], ["db", "init"]])
def test_stonks_does_not_start_on_an_unfinished_restore(tmp_path, monkeypatch, command):
    data, _, _ = _live(tmp_path)
    _interrupt(tmp_path, data, monkeypatch, _from_backup, _cut_in_the_bars)
    monkeypatch.setenv("STONKS_DATA_DIR", str(data.state.parent))

    def started(*_: object, **__: object) -> None:
        raise AssertionError("the server started")

    monkeypatch.setattr("uvicorn.Server.run", started)
    result = CliRunner().invoke(app, command)
    text = " ".join(result.output.split())
    assert result.exit_code == 2, text
    assert "undo-restore" in text and "--force" in text
    assert not data.state.exists()


@pytest.mark.parametrize("cut", CUTS)
@pytest.mark.parametrize("restore", WAYS)
def test_the_next_restore_reads_the_deletions_of_the_real_live_data(
    tmp_path, monkeypatch, restore, cut
):
    """The state the second try finds is not the one people used last."""
    data, _, gone = _live(tmp_path)
    _interrupt(tmp_path, data, monkeypatch, restore, cut)
    restore(tmp_path, data)
    with SqliteState(data.state) as state:
        [person] = state.sql("SELECT email, deleted_at FROM users WHERE id = ?", [gone])
        assert person["email"] is None and person["deleted_at"] is not None
        assert not state.sql("SELECT 1 FROM sessions WHERE revoked_at IS NULL")
    assert _bar_count(data.lake) == 35
    assert unfinished_restore(data.state) is None
    folder = data.state.parent
    assert len(list(folder.glob("state.sqlite.pre-restore-*Z"))) == 1
    assert not list(folder.glob("*.restoring*"))


def test_a_restore_without_force_names_the_unfinished_one(tmp_path, monkeypatch):
    data, backup, _ = _live(tmp_path)
    _interrupt(tmp_path, data, monkeypatch, _from_backup, _cut_in_the_bars)
    with pytest.raises(RestoreError, match="undo-restore"):
        restore_backup(backup, data)
    assert unfinished_restore(data.state) is not None


@pytest.mark.parametrize("cut", CUTS)
def test_undo_puts_the_live_data_back(tmp_path, monkeypatch, cut):
    data, _, _ = _live(tmp_path)
    _interrupt(tmp_path, data, monkeypatch, _from_backup, cut)
    monkeypatch.setenv("STONKS_DATA_DIR", str(data.state.parent))
    result = CliRunner().invoke(app, ["backup", "undo-restore", "--reason", "power cut"])
    assert result.exit_code == 0, result.output
    with SqliteState(data.state) as state:
        assert state.count_rows("tick_runs") == 2
        assert state.sql("SELECT 1 FROM audit_log WHERE action = 'backup.restore'")
    assert _bar_count(data.lake) == 35
    assert (data.artifacts / "strat-1" / "meta.json").exists()
    folder = data.state.parent
    assert unfinished_restore(data.state) is None
    assert not list(folder.glob("*.pre-restore-*")) and not list(folder.glob("*.restoring*"))


def test_undo_with_nothing_unfinished_changes_nothing(tmp_path):
    data, _, _ = _live(tmp_path)
    before = sorted(p.name for p in data.state.parent.iterdir())
    with pytest.raises(RestoreError, match="no unfinished restore"):
        undo_restore(data)
    assert sorted(p.name for p in data.state.parent.iterdir()) == before


def test_undo_never_touches_a_restore_that_still_runs(tmp_path, monkeypatch):
    data, _, _ = _live(tmp_path)
    _interrupt(tmp_path, data, monkeypatch, _from_backup, _cut_in_the_bars)
    left = sorted(p.name for p in data.state.parent.iterdir())
    with (
        exclusive(data.state.parent, "restore", "stonks-x"),
        pytest.raises(RestoreError, match="already running"),
    ):
        undo_restore(data)
    assert set(left) <= {p.name for p in data.state.parent.iterdir()}


def test_an_undo_that_cannot_finish_keeps_the_start_blocked(tmp_path, monkeypatch):
    data, _, _ = _live(tmp_path)
    _interrupt(tmp_path, data, monkeypatch, _from_backup, _cut_in_the_bars)
    rename = Path.rename

    def held(self: Path, target: Path) -> Path:
        if self.name.startswith("lake.duckdb.pre-restore"):
            raise PermissionError("in use")
        return rename(self, target)

    with monkeypatch.context() as patched:
        patched.setattr(Path, "rename", held)
        with pytest.raises(RestoreError, match=r"lake\.duckdb"):
            undo_restore(data)
    assert unfinished_restore(data.state) is not None
    undo_restore(data)  # nothing holds the file now
    assert _bar_count(data.lake) == 35
    assert unfinished_restore(data.state) is None


def test_undo_keeps_the_last_writes_of_a_state_db_that_was_never_moved(tmp_path, monkeypatch):
    """Commands besides `serve` can still open that state DB, and what they
    wrote last lies in a WAL file the restore never listed."""
    data, _, _ = _live(tmp_path)
    rename = Path.rename

    def cut_at_the_state(self: Path, target: Path) -> Path:
        if self == data.state:
            raise PowerCut
        return rename(self, target)

    with monkeypatch.context() as patched:
        patched.setattr(Path, "rename", cut_at_the_state)
        with pytest.raises(PowerCut):
            _from_backup(tmp_path, data)
    wal = data.state.with_name(data.state.name + "-wal")
    wal.write_bytes(b"committed, not checkpointed")
    undo_restore(data)
    assert wal.read_bytes() == b"committed, not checkpointed"
    assert _bar_count(data.lake) == 35
    assert unfinished_restore(data.state) is None


def test_a_restore_that_cannot_write_its_marker_changes_nothing(tmp_path, monkeypatch):
    data, _, _ = _live(tmp_path)
    before = sorted(p.name for p in data.state.parent.iterdir() if not p.name.startswith("."))

    def full(_fd: int) -> None:
        raise OSError("disk full")

    monkeypatch.setattr("stonks.ops.restore_marker.os.fsync", full)
    with pytest.raises(RestoreError, match=r"nothing was changed.*disk full"):
        _from_backup(tmp_path, data)
    after = sorted(p.name for p in data.state.parent.iterdir() if not p.name.startswith("."))
    assert after == before


@pytest.mark.parametrize("error", [OSError("disk full"), KeyboardInterrupt()])
def test_a_failed_restore_leaves_no_marker(tmp_path, monkeypatch, error):
    data, _, _ = _live(tmp_path)

    def fail(*_args: object, **_kwargs: object) -> None:
        raise error

    monkeypatch.setattr("shutil.copytree", fail)
    with pytest.raises((RestoreError, KeyboardInterrupt)):
        _from_backup(tmp_path, data)
    assert unfinished_restore(data.state) is None
    with SqliteState(data.state) as state:
        assert state.count_rows("tick_runs") == 2
