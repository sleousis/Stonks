"""The state snapshot a deploy takes when its release changes only the state
DB (REQ-OPS-CD-18): seconds, where a full backup of a big Parquet lake takes
hours. Taken while the app is stopped, restored only by the owner."""

from __future__ import annotations

import os
import sqlite3
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from stonks.autodeploy.contract import Migrations
from stonks.autodeploy.holds import held_backups, lift_hold
from stonks.autodeploy.snapshot import (
    SnapshotFailed,
    backup_scope,
    prune_snapshots,
    restore_state_snapshot,
    take_state_snapshot,
)

NOW = datetime(2026, 12, 8, 9, 0, tzinfo=UTC)


def _db(path: Path, rows: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("CREATE TABLE IF NOT EXISTS t (n INTEGER)")
    con.executemany("INSERT INTO t VALUES (?)", [(i,) for i in range(rows)])
    con.commit()
    con.close()


def _count(path: Path) -> int:
    con = sqlite3.connect(path)
    try:
        return con.execute("SELECT COUNT(*) FROM t").fetchone()[0]
    finally:
        con.close()


def test_scope_follows_the_migrations_the_release_adds() -> None:
    old = Migrations(state=["076_a", "077_b"], lake=["029_c"])
    same = Migrations(state=["076_a", "077_b"], lake=["029_c"])
    state_only = Migrations(state=["076_a", "077_b", "078_d"], lake=["029_c"])
    lake_too = Migrations(state=["076_a", "077_b"], lake=["029_c", "030_e"])
    assert backup_scope(same, old) == "none"
    assert backup_scope(state_only, old) == "state"
    assert backup_scope(lake_too, old) == "full"
    # Unknown stores: the full backup.
    assert backup_scope(state_only, None) == "full"
    # Bare numbers the stores record compare with file stems.
    stored = Migrations(state=["76", "77"], lake=["29"])
    assert backup_scope(state_only, stored) == "state"


def test_snapshot_copies_the_state_with_its_wal_and_restore_puts_it_back(tmp_path: Path) -> None:
    data = tmp_path / "data"
    state = data / "state.sqlite"
    _db(state, 5)
    snap = take_state_snapshot(state, tmp_path / "home" / "snapshots", "dep_1", NOW)
    assert snap.id == "state-dep_1"
    copy = tmp_path / "home" / "snapshots" / snap.id / "state.sqlite"
    assert _count(copy) == 5
    assert not copy.with_name("state.sqlite-wal").exists()

    _db(state, 3)  # the new release wrote more
    assert _count(state) == 8
    # A log an earlier try left behind never meets the new copy.
    state.with_name("state.sqlite.restoring-wal").write_bytes(b"old log")
    seen: list[tuple[int, int]] = []

    def secure(copy: Path) -> None:
        seen.append((_count(copy), _count(state)))
        _db(copy, 1)

    aside = restore_state_snapshot(
        tmp_path / "home" / "snapshots", snap.id, state, NOW, secure=secure
    )
    assert seen == [(5, 8)], "the copy is made safe while the newer data is still in place"
    assert _count(state) == 6
    assert not list(data.glob("*.restoring*"))
    # The data the restore replaced is moved aside, never deleted.
    assert aside and all(p.exists() for p in aside)
    assert _count(next(p for p in aside if p.name.endswith("Z"))) == 8


def test_a_copy_that_is_not_safe_never_replaces_the_state(tmp_path: Path) -> None:
    state = tmp_path / "data" / "state.sqlite"
    _db(state, 5)
    snap = take_state_snapshot(state, tmp_path / "snaps", "dep_1", NOW)
    _db(state, 3)

    def refuse(copy: Path) -> None:
        raise SnapshotFailed("no")

    with pytest.raises(SnapshotFailed):
        restore_state_snapshot(tmp_path / "snaps", snap.id, state, NOW, secure=refuse)
    assert _count(state) == 8
    assert [p.name for p in state.parent.iterdir()] == ["state.sqlite"]


def test_snapshot_refuses_a_missing_or_broken_state(tmp_path: Path) -> None:
    with pytest.raises(SnapshotFailed):
        take_state_snapshot(tmp_path / "nope.sqlite", tmp_path / "snaps", "d", NOW)
    bad = tmp_path / "bad.sqlite"
    bad.write_bytes(b"not a database at all" * 100)
    with pytest.raises(SnapshotFailed):
        take_state_snapshot(bad, tmp_path / "snaps", "d2", NOW)
    assert not any((tmp_path / "snaps").glob("state-d2*"))
    with pytest.raises(SnapshotFailed):
        restore_state_snapshot(
            tmp_path / "snaps", "state-unknown", bad, NOW, secure=lambda copy: None
        )


def test_prune_keeps_the_newest(tmp_path: Path) -> None:
    state = tmp_path / "state.sqlite"
    _db(state, 1)
    root = tmp_path / "snaps"
    for i in range(4):
        take_state_snapshot(state, root, f"d{i}", NOW.replace(minute=i))
    gone = prune_snapshots(root, keep=2, protect={"state-d0"})
    assert sorted(p.name for p in root.iterdir()) == ["state-d0", "state-d2", "state-d3"]
    assert gone == ["state-d1"]


def test_an_upgrade_pauses_backs_up_then_starts_the_new_version(tmp_path: Path) -> None:
    """REQ-OPS-DEP-16: the drain (it parks the backfill), then the verified
    backup, then the exit and the new version, in that order. Only the links
    the backup starts from are made before it, while the app works."""
    from stonks.autodeploy.pipeline import DeployRequest, Done

    from .harness import NEW, make_harness

    h = make_harness(tmp_path)
    h.builder.migrations[NEW] = Migrations(state=["001_init"], lake=["001_init", "002_more"])
    done = h.pipeline.deploy(DeployRequest(sha=NEW))
    assert isinstance(done, Done) and done.record.result == "deployed"
    steps = [e.split()[0] for e in h.app.events if not e.startswith("banner")]
    assert steps == ["prepare", "drain", "backup", "exit", "start", "release"]
    assert [b.backup_id for b in held_backups(h.home)] == [done.record.backup_id]


def test_the_snapshot_from_before_an_upgrade_outlives_the_prune(tmp_path: Path) -> None:
    """REQ-OPS-DEP-16: many quick upgrades never push out a snapshot whose
    version has not passed a trading day; a lifted one goes as usual."""
    from stonks.autodeploy.pipeline import DeployRequest, Done

    from .harness import NEW, NEWER, NEWEST, make_harness

    h = make_harness(tmp_path, keep_releases=1)
    (tmp_path / "data").mkdir()
    con = sqlite3.connect(tmp_path / "data" / "state.sqlite")
    con.execute("CREATE TABLE t (x)")
    con.close()
    root = h.home / "snapshots"
    ids = []
    state = ["001_init"]
    for number, sha in enumerate((NEW, NEWER), start=2):
        state = [*state, f"{number:03d}_more"]
        h.builder.migrations[sha] = Migrations(state=list(state), lake=["001_init"])
        done = h.pipeline.deploy(DeployRequest(sha=sha))
        assert isinstance(done, Done) and done.record.result == "deployed"
        ids.append(done.record.backup_id)
        stamp = number
        os.utime(root / str(ids[-1]), (stamp, stamp))
    for n in (10, 11):  # newer snapshots fill the places the prune keeps
        take_state_snapshot(tmp_path / "data" / "state.sqlite", root, f"x{n}", NOW)
        os.utime(root / f"state-x{n}", (n, n))
    lift_hold(h.home, str(ids[0]), date(2026, 12, 9))
    h.builder.migrations[NEWEST] = Migrations(state=[*state, "009_more"], lake=["001_init"])
    assert isinstance(h.pipeline.deploy(DeployRequest(sha=NEWEST)), Done)
    assert not (root / str(ids[0])).exists()
    assert (root / str(ids[1])).exists()
