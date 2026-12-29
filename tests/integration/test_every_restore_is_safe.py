"""Every way to put an older state DB back makes it safe to start on: the
backup restore, the disaster restore, the deployer's state snapshot
(``stonks-deploy rollback --restore state-...``) and the step the server
scripts run (``python -m stonks.ops.secure_restored``)."""

from __future__ import annotations

import runpy
import shutil
import sqlite3
import sys
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path

import pytest

from stonks.accounts.erasure import AccountErasure
from stonks.autodeploy.contract import RESTORE_PHRASE
from stonks.autodeploy.rollback import restore_and_roll_back
from stonks.autodeploy.snapshot import take_state_snapshot
from stonks.autodeploy.system import RunResult
from stonks.ops.backup import DataPaths, create_backup
from stonks.ops.disaster import restore_snapshot
from stonks.ops.restore import restore_backup
from stonks.production.halts import list_halts
from stonks.store.state import SqliteState
from tests.integration.test_ops_backup import _seed
from tests.integration.test_ops_restore_safety import T0, _book, _iso, _person, _session
from tests.unit.autodeploy.harness import OLD, Harness, make_harness

#: Changes the live data after the copy was taken, then puts the copy back.
Restore = Callable[[Path, DataPaths, Callable[[], None]], None]


def _run_script(args: list[str], *, cwd: object = None, env: object = None) -> RunResult:
    """Run ``python -P <file> ...`` in this process, where the test's guards
    hold."""
    assert args[1] == "-P"
    before = sys.argv
    sys.argv = args[2:]
    try:
        runpy.run_path(args[2], run_name="__main__")
    except SystemExit as exc:
        return RunResult(int(exc.code or 0))
    except Exception as exc:
        return RunResult(1, "", str(exc))
    finally:
        sys.argv = before
    return RunResult(0)


def _failed_down(tmp_path: Path, data: DataPaths) -> tuple[Harness, str]:
    """A deployer whose new release is down, with its state snapshot."""
    h = make_harness(tmp_path)
    snap = take_state_snapshot(data.state, h.home / "snapshots", "dep-1", h.clock.now())
    h.app.up = False
    return h, snap.id


def _roll_back(h: Harness, snap: str, data: DataPaths):
    current = h.swapper.pointers.current()
    assert current is not None and current.sha == OLD
    return restore_and_roll_back(
        shell=h.shell,
        swapper=h.swapper,
        gate=h.pipeline.gate,
        previous=current,
        backup_id=snap,
        phrase=RESTORE_PHRASE,
        data_dir=data.state.parent,
        env={},
        deploy_id="rst-1",
    )


def _deployer(tmp_path: Path, data: DataPaths, later: Callable[[], None]) -> None:
    h, snap = _failed_down(tmp_path, data)
    h.shell.on(lambda args: args[1:2] == ["-P"], _run_script)
    later()
    result = _roll_back(h, snap, data)
    assert result.ok, result.reason
    assert h.app.up


def _backup(tmp_path: Path, data: DataPaths, later: Callable[[], None]) -> None:
    backup = create_backup(data, tmp_path / "backups")
    later()
    restore_backup(backup, data, force=True)


def _disaster(tmp_path: Path, data: DataPaths, later: Callable[[], None]) -> None:
    shutil.copytree(data.state.parent, tmp_path / "restic" / "data")
    later()
    restore_snapshot(tmp_path / "restic", data.state.parent)


def _server_script(tmp_path: Path, data: DataPaths, later: Callable[[], None]) -> None:
    """``snapshot_restore`` in deploy/scripts/lib.sh: the unpacked copy is
    made safe beside the live data, then swapped in."""
    unpacked = data.state.parent / ".restore" / "unpacking" / "state.sqlite"
    unpacked.parent.mkdir(parents=True)
    shutil.copyfile(data.state, unpacked)
    # The snapshot is the whole folder, with the files people exported.
    with SqliteState(data.state) as state:
        people = {r["email"]: r["id"] for r in state.sql("SELECT id, email FROM users")}
    exports = unpacked.parent / "exports"
    gone, kept = (exports / people[f"{name}@example.com"] for name in ("gone", "kept"))
    for folder in (gone, kept):
        folder.mkdir(parents=True)
        (folder / "export.zip").write_bytes(b"zip")
    later()
    import stonks.ops.secure_restored as step

    code = step.main(
        ["--state", str(unpacked), "--replaced", str(data.state)]
        + ["--data-dir", str(unpacked.parent), "--backup-id", "pre-v1"]
    )
    assert code == 0
    assert not gone.exists() and (kept / "export.zip").exists()
    assert not unpacked.with_name("state.sqlite-wal").exists()
    shutil.move(unpacked, data.state)


@pytest.mark.parametrize("restore", [_backup, _disaster, _deployer, _server_script])
def test_what_a_restore_puts_back_is_safe_to_start_on(tmp_path: Path, restore: Restore) -> None:
    data = _seed(tmp_path / "data")
    with SqliteState(data.state) as state:
        gone = _person(state, "gone@example.com")
        kept = _person(state, "kept@example.com")
        _session(state, "s-kept", kept, verified=True)
        book = _book(state, kept, "Live", stage="live_small")
        state.execute(
            "INSERT INTO api_tokens (id, user_id, name, token_hash, scopes, created_at)"
            " VALUES ('tok', ?, 'laptop', 'h', '[]', ?)",
            [kept, _iso(T0)],
        )

    def later() -> None:
        at = _iso(T0 + timedelta(hours=1))
        with SqliteState(data.state) as state:
            state.execute("UPDATE sessions SET revoked_at = ?", [at])
            state.execute("UPDATE api_tokens SET revoked_at = ?", [at])
            AccountErasure(state).erase(gone, actor=f"user:{gone}", by="self")

    restore(tmp_path, data, later)

    with SqliteState(data.state) as state:
        assert not state.sql("SELECT 1 FROM sessions WHERE revoked_at IS NULL")
        assert not state.sql("SELECT 1 FROM api_tokens WHERE revoked_at IS NULL")
        [person] = state.sql("SELECT email, deleted_at FROM users WHERE id = ?", [gone])
        assert person["email"] is None and person["deleted_at"] is not None
        halts = {(h.kind, h.portfolio_id, h.halt) for h in list_halts(state)}
    assert ("broker_drift", book, "all") in halts
    assert any(kind == "operational" for kind, _, _ in halts)


def test_a_snapshot_that_cannot_be_made_safe_is_not_put_back(tmp_path: Path) -> None:
    """The previous release cannot run the step: the data stays as it was,
    nothing starts, and the reason is said."""
    data = _seed(tmp_path / "data")
    h, snap = _failed_down(tmp_path, data)
    with SqliteState(data.state) as state:
        _person(state, "newer@example.com")
    h.shell.on(lambda args: args[1:2] == ["-P"], RunResult(1, "", "No module named stonks.ops"))

    result = _roll_back(h, snap, data)

    assert not result.ok and "No module named stonks.ops" in (result.reason or "")
    assert not h.app.up
    con = sqlite3.connect(data.state)
    assert con.execute("SELECT COUNT(*) FROM users WHERE email LIKE 'newer@%'").fetchone()[0] == 1
    con.close()
    names = {p.name for p in data.state.parent.iterdir()}
    assert not any("restoring" in n or "pre-restore" in n for n in names)
