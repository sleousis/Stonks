"""A restore refuses to run while the intraday engine runs, and a backup
carries the engine's state and the option tables (REQ-ADV-PROC-11)."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from stonks.engine.control import EngineControl
from stonks.engine.history import EngineHistory
from stonks.engine.settings import EngineSettings, control_dir_for
from stonks.ops.backup import create_backup
from stonks.ops.restore import (
    ENGINE_TABLES,
    OPTION_TABLES,
    RestoreError,
    engine_running,
    restore_backup,
)
from stonks.store.state import SqliteState
from tests.integration.test_ops_backup import _fresh, _seed


def _live_settings(root) -> SimpleNamespace:
    return SimpleNamespace(
        engine=EngineSettings(), state=SimpleNamespace(path=root / "state.sqlite")
    )


def _seed_engine(paths) -> None:
    with SqliteState(paths.state) as state:
        state.execute(
            "INSERT INTO engine_runs (id, session_date, mode, status, started_at)"
            " VALUES ('eng_1', '2026-12-10', 'live', 'stopped', '2026-12-10T14:30:00+00:00')"
        )
        EngineHistory(state).record("start", actor="service:engine", reason="test", run_id="eng_1")


def test_a_restore_is_refused_while_the_live_engine_runs(tmp_path) -> None:
    src = _seed(tmp_path / "data")
    backup = create_backup(src, tmp_path / "backups")
    live = _live_settings(tmp_path / "live")
    control = EngineControl(control_dir_for(live.engine, live.state.path))
    lock = control.acquire()
    try:
        assert engine_running(live, _fresh(tmp_path / "restored"))
        with pytest.raises(RestoreError, match="intraday engine runs"):
            restore_backup(backup, _fresh(tmp_path / "restored"), settings=live)
    finally:
        lock.release()
    # nothing was placed while it was refused
    assert not (tmp_path / "restored").exists()


def test_a_restore_is_refused_while_an_engine_runs_on_the_target(tmp_path) -> None:
    src = _seed(tmp_path / "data")
    backup = create_backup(src, tmp_path / "backups")
    target = _fresh(tmp_path / "target")
    lock = EngineControl(target.state.parent / "engine").acquire()
    try:
        with pytest.raises(RestoreError, match="Stop it first"):
            restore_backup(backup, target)
    finally:
        lock.release()


def test_a_stopped_engine_does_not_block_a_restore(tmp_path) -> None:
    src = _seed(tmp_path / "data")
    backup = create_backup(src, tmp_path / "backups")
    live = _live_settings(tmp_path / "live")
    assert engine_running(live, _fresh(tmp_path / "restored")) == []
    restore_backup(backup, _fresh(tmp_path / "restored"))


def test_a_backup_carries_the_engine_state_and_the_option_tables(tmp_path) -> None:
    src = _seed(tmp_path / "data")
    _seed_engine(src)
    backup = create_backup(src, tmp_path / "backups")
    manifest = json.loads((backup / "manifest.json").read_text())
    state_counts = manifest["state"]["row_counts"]
    lake_counts = manifest["lake"]["row_counts"]
    for table in ENGINE_TABLES:
        assert table in state_counts, table
    for table in OPTION_TABLES["state"]:
        assert table in state_counts, table
    for table in OPTION_TABLES["lake"]:
        assert table in lake_counts, table
    assert state_counts["engine_runs"] == 1
    assert state_counts["engine_events"] == 1

    dst = _fresh(tmp_path / "restored")
    restore_backup(backup, dst)
    with SqliteState(dst.state) as state:
        assert [r["id"] for r in state.sql("SELECT id FROM engine_runs")] == ["eng_1"]
        assert [e.kind for e in EngineHistory(state).list()] == ["start"]
