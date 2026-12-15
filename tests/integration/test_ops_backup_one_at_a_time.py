"""One backup or restore at a time (REQ-OPS-BAK-22) and the copy times in
the manifest (REQ-OPS-BAK-24)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from stonks.ops import backup as backup_module
from stonks.ops.backup import (
    BackupBusyError,
    BackupError,
    DataPaths,
    LocalFilesystemTarget,
    copy_gap,
    create_backup,
    read_manifest,
    run_backup,
)
from stonks.ops.one_at_a_time import OPS_RUNNING, exclusive, running_operation
from stonks.ops.restore import (
    COPY_GAP_WARN_SECONDS,
    RestoreBusyError,
    RestoreError,
    restore_backup,
)
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState

NOON = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)


def _seed(root: Path) -> DataPaths:
    paths = DataPaths.under(root)
    with DuckDBLake(paths.lake) as lake:
        lake.migrate()
    with SqliteState(paths.state) as state:
        state.migrate()
    return paths


# ---- one at a time ---------------------------------------------------------------


def test_a_second_backup_is_refused_with_the_id_of_the_running_one(tmp_path):
    src = _seed(tmp_path / "data")
    root = tmp_path / "backups"
    with (
        exclusive(root, "backup", "stonks-20261215T120000Z", now=NOON),
        pytest.raises(BackupBusyError) as info,
    ):
        run_backup(src, LocalFilesystemTarget(root), None)
    assert "stonks-20261215T120000Z" in str(info.value)
    assert "a backup is already running" in str(info.value)
    assert isinstance(info.value, BackupError)
    assert info.value.running.kind == "backup"
    # Nothing was made, and the next one goes ahead.
    assert LocalFilesystemTarget(root).list() == []
    assert run_backup(src, LocalFilesystemTarget(root), None).ref.id


def test_a_restore_is_refused_while_a_backup_runs(tmp_path):
    src = _seed(tmp_path / "data")
    root = tmp_path / "backups"
    done = run_backup(src, LocalFilesystemTarget(root), None).ref.id
    with (
        exclusive(root, "backup", "stonks-20261215T130000Z"),
        pytest.raises(RestoreBusyError) as info,
    ):
        restore_backup(root / done, DataPaths.under(tmp_path / "restored"))
    assert isinstance(info.value, RestoreError)
    assert "stonks-20261215T130000Z" in str(info.value)
    assert not (tmp_path / "restored" / "lake.duckdb").exists()


def test_a_backup_is_refused_while_a_restore_runs(tmp_path):
    src = _seed(tmp_path / "data")
    root = tmp_path / "backups"
    with (
        exclusive(root, "restore", "stonks-20261201T000000Z"),
        pytest.raises(BackupBusyError, match="a restore is already running"),
    ):
        run_backup(src, LocalFilesystemTarget(root), None)


def test_the_lock_is_let_go_after_a_failure_and_the_note_removed(tmp_path):
    root = tmp_path / "backups"

    class Boom(Exception):
        pass

    with pytest.raises(Boom), exclusive(root, "backup", "one"):
        assert running_operation(root) is not None
        raise Boom
    assert not (root / OPS_RUNNING).exists()
    with exclusive(root, "backup", "two"):
        assert running_operation(root).id == "two"


def test_a_folder_that_takes_no_lock_file_still_restores(tmp_path, monkeypatch):
    from stonks.ops import one_at_a_time

    def refuse(self):
        raise PermissionError("read only")

    monkeypatch.setattr(one_at_a_time.FileLock, "acquire", refuse)
    ran = []
    with exclusive(tmp_path, "restore", "x"):
        ran.append(True)
    assert ran == [True]


# ---- copy times ------------------------------------------------------------------


def test_the_manifest_records_when_each_store_was_copied(tmp_path):
    src = _seed(tmp_path / "data")
    before = datetime.now(UTC)
    backup = create_backup(src, tmp_path / "backups")
    after = datetime.now(UTC)
    copied = read_manifest(backup)["copied_at"]
    state = datetime.fromisoformat(copied["state"])
    lake = datetime.fromisoformat(copied["lake"])
    assert before <= state <= lake <= after
    assert copy_gap(read_manifest(backup)) < COPY_GAP_WARN_SECONDS


def test_a_missing_store_has_no_copy_time(tmp_path):
    root = tmp_path / "data"
    paths = DataPaths.under(root)
    with SqliteState(paths.state) as state:
        state.migrate()
    backup = create_backup(paths, tmp_path / "backups")
    manifest = read_manifest(backup)
    assert manifest["copied_at"]["lake"] is None
    assert copy_gap(manifest) is None


def _clock(monkeypatch, *moments: datetime) -> None:
    times = iter(moments)
    monkeypatch.setattr(backup_module, "_clock_now", lambda: next(times))


def test_a_restore_warns_when_the_stores_were_copied_far_apart(tmp_path, monkeypatch):
    src = _seed(tmp_path / "data")
    _clock(monkeypatch, NOON, NOON + timedelta(minutes=12))
    backup = create_backup(src, tmp_path / "backups")
    assert copy_gap(read_manifest(backup)) == 12 * 60

    result = restore_backup(backup, DataPaths.under(tmp_path / "restored"))
    [warning] = result.warnings
    assert "12 minutes apart" in warning
    assert "bars" in warning


def test_a_restore_gives_no_warning_within_five_minutes(tmp_path, monkeypatch):
    src = _seed(tmp_path / "data")
    _clock(monkeypatch, NOON, NOON + timedelta(minutes=5))
    backup = create_backup(src, tmp_path / "backups")
    assert restore_backup(backup, DataPaths.under(tmp_path / "restored")).warnings == []


def test_an_older_backup_without_copy_times_restores_without_a_warning(tmp_path):
    src = _seed(tmp_path / "data")
    backup = create_backup(src, tmp_path / "backups")
    manifest_path = backup / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    del manifest["copied_at"]
    manifest_path.write_text(json.dumps(manifest))
    assert restore_backup(backup, DataPaths.under(tmp_path / "restored")).warnings == []
