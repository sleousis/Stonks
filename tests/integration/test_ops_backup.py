"""Backups, verification and restore of lake + state + artifacts
(roadmap 12.4)."""

from __future__ import annotations

import contextlib
import json
import sqlite3
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pandas as pd
import pytest

from stonks.core.interval import Interval
from stonks.ops.backup import (
    BackupError,
    DataPaths,
    LocalFilesystemTarget,
    create_backup,
    run_backup,
    verify_backup,
)
from stonks.ops.config import BackupRetention
from stonks.ops.restore import RestoreError, restore_backup
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState


def _bars(ticker, n=30, start="2024-12-01"):
    days = pd.date_range(start, periods=n, freq="D")
    return pd.DataFrame(
        {
            "ticker": ticker,
            "timestamp": days,
            "open": 10.0,
            "high": 11.0,
            "low": 9.0,
            "close": [10.0 + i * 0.1 for i in range(n)],
            "adj_close": 10.0,
            "volume": 100,
        }
    )


def _seed(root: Path, *, backend="duckdb") -> DataPaths:
    paths = DataPaths(
        lake=root / "lake.duckdb", state=root / "state.sqlite", artifacts=root / "artifacts"
    )
    with DuckDBLake(paths.lake, bar_backend=backend) as lake:
        lake.migrate()
        lake.upsert_bars(_bars("AAA.US"), Interval.DAY_1)
        lake.upsert_bars(_bars("BBB.US", n=5), Interval.DAY_1)
        lake.open_ingest_run("fake", "prices")
    with SqliteState(paths.state) as state:
        state.migrate()
        state.execute(
            "INSERT INTO tick_runs (id, started_at, status) VALUES (?, ?, ?)",
            ["tick-1", "2026-01-01T00:00:00", "ok"],
        )
    (paths.artifacts / "strat-1" / "reports").mkdir(parents=True)
    (paths.artifacts / "strat-1" / "meta.json").write_text('{"id": "strat-1"}')
    (paths.artifacts / "strat-1" / "reports" / "oos.json").write_text("{}")
    return paths


def _fresh(root: Path) -> DataPaths:
    return DataPaths(
        lake=root / "lake.duckdb", state=root / "state.sqlite", artifacts=root / "artifacts"
    )


def _bar_count(lake_path: Path) -> int:
    with DuckDBLake(lake_path, read_only=True) as lake:
        return int(lake.sql("SELECT COUNT(*) AS n FROM bars").iloc[0, 0])


@pytest.mark.parametrize("backend", ["duckdb", "parquet"])
def test_backup_verify_restore_round_trip(tmp_path, backend):
    src = _seed(tmp_path / "data", backend=backend)
    backup = create_backup(src, tmp_path / "backups")

    manifest = json.loads((backup / "manifest.json").read_text())
    assert manifest["lake"]["bar_backend"] == backend
    if backend == "duckdb":
        assert manifest["lake"]["row_counts"]["bars"] == 35
    else:
        assert manifest["lake"]["bars"]["files"] > 0
    assert manifest["lake"]["schema_versions"][-1] >= 13
    assert manifest["state"]["row_counts"]["tick_runs"] == 1
    assert any(f["path"] == "artifacts/strat-1/meta.json" for f in manifest["files"])
    assert all(len(f["sha256"]) == 64 for f in manifest["files"])
    assert "git_sha" in manifest
    assert verify_backup(backup).ok

    dst = _fresh(tmp_path / "restored")
    result = restore_backup(backup, dst)
    assert result.moved_aside == []
    assert _bar_count(dst.lake) == 35
    with DuckDBLake(dst.lake) as lake:
        assert lake.bar_backend == backend
        # The ingest_runs sequence survives: no id collision on the next run.
        assert lake.open_ingest_run("fake", "prices") == 2
    with SqliteState(dst.state) as state:
        assert state.count_rows("tick_runs") == 1
    assert (dst.artifacts / "strat-1" / "reports" / "oos.json").exists()


def test_backup_of_a_live_lake_uses_its_connection(tmp_path):
    src = _seed(tmp_path / "data")
    with DuckDBLake(src.lake) as live:
        # Another handle on the same file in this process conflicts, so the
        # backup must go through the open lake.
        with pytest.raises(BackupError, match="in use"):
            create_backup(src, tmp_path / "b1")
        backup = create_backup(src, tmp_path / "b2", lake=live)
        live.upsert_bars(_bars("CCC.US", n=3), Interval.DAY_1)
    assert verify_backup(backup).ok
    dst = _fresh(tmp_path / "restored")
    restore_backup(backup, dst)
    assert _bar_count(dst.lake) == 35


def test_duckdb_snapshot_is_transactionally_consistent_under_writes(tmp_path):
    src = _seed(tmp_path / "data")
    with DuckDBLake(src.lake) as live:
        live.con.execute("CREATE TABLE pairs (k INTEGER)")
        stop = threading.Event()

        def writer():
            cur = live.con.cursor()
            k = 0
            while not stop.is_set():
                cur.execute("BEGIN")
                cur.execute("INSERT INTO pairs VALUES (?), (?)", [k, k])
                cur.execute("COMMIT")
                k += 1

        t = threading.Thread(target=writer)
        t.start()
        try:
            backups = [create_backup(src, tmp_path / f"b{i}", lake=live) for i in range(3)]
        finally:
            stop.set()
            t.join()
    for backup in backups:
        with DuckDBLake(backup / "lake" / "lake.duckdb", read_only=True) as copy:
            n = int(copy.sql("SELECT COUNT(*) FROM pairs").iloc[0, 0])
        assert n % 2 == 0


def test_sqlite_snapshot_is_consistent_under_writes(tmp_path):
    src = _seed(tmp_path / "data")
    stop = threading.Event()

    def writer():
        con = sqlite3.connect(src.state, isolation_level=None)
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("CREATE TABLE IF NOT EXISTS pairs (k INTEGER)")
        k = 0
        while not stop.is_set():
            con.execute("BEGIN IMMEDIATE")
            con.execute("INSERT INTO pairs VALUES (?)", [k])
            con.execute("INSERT INTO pairs VALUES (?)", [k])
            con.execute("COMMIT")
            k += 1
        con.close()

    # sqlite3's context manager commits but does not close (TT-14).
    with contextlib.closing(sqlite3.connect(src.state)) as con, con:
        con.execute("CREATE TABLE IF NOT EXISTS pairs (k INTEGER)")
    t = threading.Thread(target=writer)
    t.start()
    try:
        backups = [create_backup(src, tmp_path / f"b{i}") for i in range(3)]
    finally:
        stop.set()
        t.join()
    for backup in backups:
        assert verify_backup(backup).ok
        con = sqlite3.connect(backup / "state" / "state.sqlite")
        n = con.execute("SELECT COUNT(*) FROM pairs").fetchone()[0]
        con.close()
        assert n % 2 == 0


def test_parquet_bars_copied_whole_while_a_writer_rewrites(tmp_path):
    src = _seed(tmp_path / "data", backend="parquet")
    with DuckDBLake(src.lake) as live:
        stop = threading.Event()
        errors: list[BaseException] = []

        def writer():
            i = 0
            try:
                while not stop.is_set():
                    frame = _bars("AAA.US", n=800, start="2023-01-01")
                    frame["close"] = 10.0 + i
                    live.bar_store.upsert(frame.assign(interval="1d"))
                    i += 1
            except BaseException as exc:  # pragma: no cover - surfaced below
                errors.append(exc)

        t = threading.Thread(target=writer)
        t.start()
        try:
            backup = create_backup(src, tmp_path / "b", lake=live)
        finally:
            stop.set()
            t.join()
        assert not errors
    assert verify_backup(backup).ok
    # Every copied partition is a complete file with one close value
    # across the whole multi-year series.
    dst = _fresh(tmp_path / "restored")
    restore_backup(backup, dst)
    with DuckDBLake(dst.lake, read_only=True) as lake:
        closes = lake.sql(
            "SELECT DISTINCT close FROM bars WHERE ticker = 'AAA.US' "
            "AND timestamp >= '2023-01-01' AND timestamp < '2024-12-01'"
        )
    assert len(closes) <= 1


def test_verify_flags_corruption_and_missing_files(tmp_path):
    src = _seed(tmp_path / "data")
    backup = create_backup(src, tmp_path / "backups")
    meta = backup / "artifacts" / "strat-1" / "meta.json"
    meta.write_text('{"id": "tampered"}')
    (backup / "artifacts" / "strat-1" / "reports" / "oos.json").unlink()
    report = verify_backup(backup)
    assert not report.ok
    text = "\n".join(report.problems)
    assert "artifacts/strat-1/meta.json" in text
    assert "missing" in text


def test_verify_rechecks_row_counts(tmp_path):
    src = _seed(tmp_path / "data")
    backup = create_backup(src, tmp_path / "backups")
    manifest_path = backup / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["state"]["row_counts"]["tick_runs"] = 7
    manifest_path.write_text(json.dumps(manifest))
    report = verify_backup(backup)
    assert not report.ok
    assert any("tick_runs" in p for p in report.problems)


def test_restore_refuses_a_non_empty_target(tmp_path):
    src = _seed(tmp_path / "data")
    backup = create_backup(src, tmp_path / "backups")
    target = _seed(tmp_path / "target")
    with DuckDBLake(target.lake) as lake:
        lake.upsert_bars(_bars("ZZZ.US", n=2), Interval.DAY_1)
    before = _bar_count(target.lake)

    with pytest.raises(RestoreError, match="not empty"):
        restore_backup(backup, target)
    assert _bar_count(target.lake) == before  # untouched


def test_restore_force_moves_existing_data_aside(tmp_path):
    src = _seed(tmp_path / "data")
    backup = create_backup(src, tmp_path / "backups")
    target = _seed(tmp_path / "target")
    with DuckDBLake(target.lake) as lake:
        lake.upsert_bars(_bars("ZZZ.US", n=2), Interval.DAY_1)

    result = restore_backup(backup, target, force=True)
    assert _bar_count(target.lake) == 35
    assert result.moved_aside
    aside_lake = next(p for p in result.moved_aside if p.name.startswith("lake.duckdb"))
    assert _bar_count(aside_lake) == 37  # the replaced data is kept, not deleted


def test_force_restore_keeps_wal_files_paired_with_their_database(tmp_path):
    src = _seed(tmp_path / "data")
    backup = create_backup(src, tmp_path / "backups")
    target = _seed(tmp_path / "target")
    (target.state.parent / "state.sqlite-wal").write_bytes(b"wal")
    (target.lake.parent / "lake.duckdb.wal").write_bytes(b"wal")
    result = restore_backup(backup, target, force=True)
    names = {p.name for p in result.moved_aside}
    [state_aside] = [n for n in names if n.startswith("state.sqlite.pre") and n.endswith("Z")]
    [lake_aside] = [n for n in names if n.startswith("lake.duckdb.pre") and n.endswith("Z")]
    # SQLite finds a WAL at "<db>-wal", DuckDB at "<db>.wal".
    assert f"{state_aside}-wal" in names
    assert f"{lake_aside}.wal" in names
    assert not (target.state.parent / "state.sqlite-wal").exists()


def test_force_restore_rolls_back_when_moving_aside_fails(tmp_path, monkeypatch):
    src = _seed(tmp_path / "data")
    backup = create_backup(src, tmp_path / "backups")
    target = _seed(tmp_path / "target")
    with DuckDBLake(target.lake) as lake:
        lake.upsert_bars(_bars("ZZZ.US", n=2), Interval.DAY_1)
    real_rename = Path.rename

    def rename(self, dst):
        if self.name == "state.sqlite":  # e.g. held open by a running process
            raise PermissionError("in use")
        return real_rename(self, dst)

    monkeypatch.setattr(Path, "rename", rename)
    with pytest.raises(RestoreError, match="in use"):
        restore_backup(backup, target, force=True)
    monkeypatch.setattr(Path, "rename", real_rename)
    assert _bar_count(target.lake) == 37
    # Data not yet moved aside when the failure hit is left alone.
    with SqliteState(target.state) as state:
        assert state.count_rows("tick_runs") == 1
    assert (target.artifacts / "strat-1" / "meta.json").exists()
    assert not list(target.lake.parent.glob("*.pre-restore-*"))


def test_force_restore_rolls_back_when_copying_fails(tmp_path, monkeypatch):
    import stonks.ops.restore as restore_module

    src = _seed(tmp_path / "data", backend="parquet")
    backup = create_backup(src, tmp_path / "backups")
    target = _seed(tmp_path / "target")
    with DuckDBLake(target.lake) as lake:
        lake.upsert_bars(_bars("ZZZ.US", n=2), Interval.DAY_1)

    def boom(src_dir, dst_dir):
        raise OSError("disk full")

    monkeypatch.setattr(restore_module, "_place_tree", boom)
    with pytest.raises(RestoreError, match="disk full"):
        restore_backup(backup, target, force=True)
    assert _bar_count(target.lake) == 37
    assert (target.artifacts / "strat-1" / "meta.json").exists()
    assert not list(target.lake.parent.glob("*.pre-restore-*"))
    assert not list(target.lake.parent.glob("*.restoring"))


def test_artifact_json_torn_during_copy_is_recopied(tmp_path):
    from stonks.ops.backup import _settle_json

    src = tmp_path / "src"
    dst = tmp_path / "dst"
    (src / "s1").mkdir(parents=True)
    (dst / "s1").mkdir(parents=True)
    (src / "s1" / "meta.json").write_text('{"status": "active"}')
    (dst / "s1" / "meta.json").write_text('{"status": "ac')  # torn mid-write
    assert _settle_json(src, dst) == []
    assert json.loads((dst / "s1" / "meta.json").read_text()) == {"status": "active"}
    (src / "s1" / "meta.json").write_text("not json")
    (dst / "s1" / "meta.json").write_text("not json")
    assert _settle_json(src, dst, attempts=2, delay=0) == ["s1/meta.json"]


def test_unreadable_artifact_json_is_recorded_not_fatal(tmp_path):
    src = _seed(tmp_path / "data")
    (src.artifacts / "strat-1" / "params.json").write_text("{broken")
    backup = create_backup(src, tmp_path / "backups")
    manifest = json.loads((backup / "manifest.json").read_text())
    assert manifest["artifacts"]["unreadable_json"] == ["strat-1/params.json"]


def test_restore_refuses_a_corrupt_backup(tmp_path):
    src = _seed(tmp_path / "data")
    backup = create_backup(src, tmp_path / "backups")
    with open(backup / "lake" / "lake.duckdb", "r+b") as fh:
        fh.seek(5000)
        fh.write(b"\x00garbage\x00")
    dst = _fresh(tmp_path / "restored")
    with pytest.raises(RestoreError, match="verification"):
        restore_backup(backup, dst)
    assert not dst.lake.exists()


def test_restore_refuses_backup_from_newer_schema(tmp_path):
    src = _seed(tmp_path / "data")
    backup = create_backup(src, tmp_path / "backups")
    with DuckDBLake(backup / "lake" / "lake.duckdb") as lake:
        lake.con.execute("INSERT INTO schema_migrations (version, applied_at) VALUES (999, now())")
    _refresh_manifest(backup)
    dst = _fresh(tmp_path / "restored")
    with pytest.raises(RestoreError, match="newer"):
        restore_backup(backup, dst)
    assert not dst.lake.exists()


def test_restore_runs_migrations_on_an_older_backup(tmp_path):
    src = _seed(tmp_path / "data")
    backup = create_backup(src, tmp_path / "backups")
    # Pretend the backup predates migration 013.
    lake_file = backup / "lake" / "lake.duckdb"
    with DuckDBLake(lake_file) as lake:
        lake.con.execute("DELETE FROM schema_migrations WHERE version = 13")
        lake.con.execute("DROP TABLE quarantined_bars")
        lake.con.execute("DROP SEQUENCE quarantined_bars_id_seq")
        lake.con.execute("ALTER TABLE ingest_runs DROP COLUMN quality_json")
    _refresh_manifest(backup)
    dst = _fresh(tmp_path / "restored")
    result = restore_backup(backup, dst)
    assert 13 in result.lake_migrations_applied
    with DuckDBLake(dst.lake, read_only=True) as lake:
        assert "quarantined_bars" in lake.tables()


def test_backup_skips_missing_components(tmp_path):
    root = tmp_path / "data"
    paths = _fresh(root)
    with SqliteState(paths.state) as state:
        state.migrate()
    backup = create_backup(paths, tmp_path / "backups")
    manifest = json.loads((backup / "manifest.json").read_text())
    assert manifest["lake"] is None
    assert manifest["artifacts"] is None
    assert verify_backup(backup).ok


def test_run_backup_puts_on_target_and_prunes(tmp_path):
    src = _seed(tmp_path / "data")
    target = LocalFilesystemTarget(tmp_path / "backups")
    start = datetime(2026, 9, 1, 3, tzinfo=UTC)
    for day in range(4):
        run_backup(
            src,
            target,
            BackupRetention(daily=2, weekly=0, monthly=0),
            now=start + timedelta(days=day),
        )
    refs = target.list()
    assert len(refs) == 2
    assert refs[0].created_at > refs[1].created_at
    # Unfinished staging folders are neither listed nor pruned away.
    (tmp_path / "backups" / "stonks-x.partial").mkdir()
    assert len(target.list()) == 2
    fetched = target.fetch(refs[0].id)
    assert verify_backup(fetched).ok


def _refresh_manifest(backup: Path) -> None:
    """Recompute checksums and counts after a test edits a backup file."""
    from stonks.ops.backup import _file_entries, _lake_facts

    manifest_path = backup / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["files"] = _file_entries(backup)
    manifest["lake"] = _lake_facts(backup / "lake" / "lake.duckdb")
    manifest_path.write_text(json.dumps(manifest))


def test_run_backup_refuses_a_backup_without_the_stores_and_keeps_the_old_ones(tmp_path):
    """A scheduled backup pointed at the wrong folder (no state DB, no lake)
    must not count as a backup: stored, it would push the good ones out of
    the retention buckets day after day until none is left."""
    src = _seed(tmp_path / "data")
    target = LocalFilesystemTarget(tmp_path / "backups")
    retention = BackupRetention(daily=1, weekly=0, monthly=0)
    start = datetime(2026, 9, 1, 3, tzinfo=UTC)
    good = run_backup(src, target, retention, now=start).ref
    wrong = _fresh(tmp_path / "empty")
    with pytest.raises(BackupError, match="state DB"):
        run_backup(wrong, target, retention, now=start + timedelta(days=1))
    assert [r.id for r in target.list()] == [good.id]
    # The refused one is renamed ``.deleting`` and removed in the background.
    names = [p.name for p in (tmp_path / "backups").iterdir()]
    assert [n for n in names if not n.endswith(".deleting")] == [good.id]


def test_backup_folders_and_files_are_owner_only(tmp_path, monkeypatch):
    """A backup holds every secret the state DB seals and every user row:
    folders 0700 and files 0600 where the OS has POSIX modes (review wave 2).
    On Windows ``os.chmod`` only toggles read-only, so the calls are checked."""
    import os
    import stat

    from stonks.ops import backup as backup_mod

    calls: dict[Path, int] = {}
    real_chmod = os.chmod

    def spy(path, mode, *args, **kwargs):
        calls[Path(path)] = mode
        return real_chmod(path, mode, *args, **kwargs)

    monkeypatch.setattr(backup_mod.os, "chmod", spy)
    src = _seed(tmp_path / "data")
    root = tmp_path / "backups"
    backup = create_backup(src, root)

    files = [p for p in backup.rglob("*") if p.is_file()]
    folders = [backup, *(p for p in backup.rglob("*") if p.is_dir())]
    assert files and len(folders) > 1
    staged = {p.name for p in calls}
    for f in files:
        assert f.name in staged
    assert calls[root] == 0o700
    assert all(mode in (0o600, 0o700) for mode in calls.values())
    if os.name == "posix":
        assert stat.S_IMODE(root.stat().st_mode) == 0o700
        for d in folders:
            assert stat.S_IMODE(d.stat().st_mode) == 0o700, d
        for f in files:
            assert stat.S_IMODE(f.stat().st_mode) == 0o600, f


# ---- bounded time on big Parquet stores (P49: the 2026-12-07 ten-hour backup) ----


def _bar_files(backup: Path) -> list[str]:
    root = backup / "lake" / "bars"
    return sorted(
        p.relative_to(root).as_posix()
        for p in root.rglob("*.parquet")
        if not p.relative_to(root).as_posix().startswith("interval=_/")
    )


def _walk(node: dict) -> list[dict]:
    return [node, *(n for c in node["children"] for n in _walk(c))]


def test_parquet_bars_are_indexed_by_size_never_hashed_or_read(tmp_path, monkeypatch):
    """Millions of hard-linked bar files: the manifest records them in a
    compressed size index, and neither the backup nor its verify hashes or
    opens one (the old manifest hashed every file, then verify hashed them
    all again, then counted every bar through every Parquet footer)."""
    from stonks.ops import backup as backup_mod

    src = _seed(tmp_path / "data", backend="parquet")
    hashed: list[str] = []
    real_sha = backup_mod._sha256

    def spy(path):
        hashed.append(Path(path).as_posix())
        return real_sha(path)

    monkeypatch.setattr(backup_mod, "_sha256", spy)
    backup = create_backup(src, tmp_path / "backups")
    assert verify_backup(backup).ok
    assert not [p for p in hashed if "/lake/bars/" in p]

    manifest = json.loads((backup / "manifest.json").read_text())
    assert not [f for f in manifest["files"] if f["path"].startswith("lake/bars/")]
    bars = manifest["lake"]["bars"]
    on_disk = [p for p in (backup / "lake" / "bars").rglob("*") if p.is_file()]
    assert bars["files"] == len(on_disk)
    assert bars["bytes"] == sum(p.stat().st_size for p in on_disk)
    assert any(f["path"] == bars["index"] for f in manifest["files"])
    assert "bars" not in manifest["lake"]["row_counts"]
    assert _bar_files(backup)


def test_verify_flags_a_missing_resized_or_extra_bar_file(tmp_path):
    src = _seed(tmp_path / "data", backend="parquet")
    backup = create_backup(src, tmp_path / "backups")
    root = backup / "lake" / "bars"
    first, second = _bar_files(backup)[:2]
    (root / first).unlink()
    target = root / second
    data = target.read_bytes()
    target.unlink()  # a hard link: never write through it into the source
    target.write_bytes(data + b"x")
    stray = root / "interval=1d" / "ticker=ZZZ.US" / "year=2024" / "part-0.parquet"
    stray.parent.mkdir(parents=True)
    stray.write_bytes(b"x")
    report = verify_backup(backup)
    assert not report.ok
    text = "\n".join(report.problems)
    assert f"lake/bars/{first}: missing" in text
    assert f"lake/bars/{second}: size" in text
    assert "lake/bars/interval=1d/ticker=ZZZ.US/year=2024/part-0.parquet: not in" in text


def test_a_cancelled_backup_stops_at_once_and_leaves_no_backup(tmp_path):
    """A cancel lands inside the per-series link loop, not after it: the
    job stops, nothing is stored, and the half-made folder is out of the
    way (renamed to ``.deleting``, swept by the next run)."""

    class Stop(BaseException):
        pass

    src = _seed(tmp_path / "data", backend="parquet")
    calls = {"n": 0}

    def cancel():
        calls["n"] += 1
        if calls["n"] > 3:
            raise Stop

    target = LocalFilesystemTarget(tmp_path / "backups")
    with pytest.raises(Stop):
        run_backup(src, target, None, cancel=cancel)
    assert target.list() == []
    names = [p.name for p in (tmp_path / "backups").iterdir()]
    assert not [n for n in names if n.endswith(".partial")]

    run_backup(src, target, None)
    names = [p.name for p in (tmp_path / "backups").iterdir()]
    assert len(names) == 1 and not names[0].endswith((".partial", ".deleting"))


def test_verify_can_be_cancelled(tmp_path):
    class Stop(BaseException):
        pass

    src = _seed(tmp_path / "data", backend="parquet")
    backup = create_backup(src, tmp_path / "backups")

    def cancel():
        raise Stop

    with pytest.raises(Stop):
        verify_backup(backup, cancel=cancel)


def test_backup_reports_progress_per_stage(tmp_path):
    from stonks.core.progress import ProgressTracker, tracking

    src = _seed(tmp_path / "data", backend="parquet")
    tracker = ProgressTracker()
    with tracking(tracker):
        run_backup(src, LocalFilesystemTarget(tmp_path / "backups"), None)
    nodes = {n["key"]: n for n in _walk(tracker.snapshot()["root"])}
    for key in ("state", "lake", "bars", "manifest", "verify"):
        assert key in nodes, sorted(nodes)
    assert nodes["bars"]["done"] == nodes["bars"]["total"] > 0


def test_pruning_sweeps_leftover_deleting_folders(tmp_path):
    src = _seed(tmp_path / "data", backend="parquet")
    target = LocalFilesystemTarget(tmp_path / "backups")
    leftover = tmp_path / "backups" / "stonks-20260101T000000Z.deleting" / "lake"
    leftover.mkdir(parents=True)
    (leftover / "x").write_bytes(b"x")
    start = datetime(2026, 9, 1, 3, tzinfo=UTC)
    for day in range(2):
        run_backup(
            src,
            target,
            BackupRetention(daily=1, weekly=0, monthly=0),
            now=start + timedelta(days=day),
        )
    names = sorted(p.name for p in (tmp_path / "backups").iterdir())
    assert names == [target.list()[0].id]


def test_parquet_backup_from_before_the_index_still_verifies(tmp_path):
    """Backups made before the bar index list every bar file with a
    SHA-256 and count bars by rows; verify keeps checking them that way."""
    from stonks.ops.backup import _file_entries, _lake_facts

    src = _seed(tmp_path / "data", backend="parquet")
    backup = create_backup(src, tmp_path / "backups")
    manifest_path = backup / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    (backup / manifest["lake"]["bars"]["index"]).unlink()
    manifest["files"] = _file_entries(backup, skip_bars=False)
    manifest["lake"] = _lake_facts(backup / "lake" / "lake.duckdb", count_bars=True)
    manifest_path.write_text(json.dumps(manifest))
    assert manifest["lake"]["row_counts"]["bars"] == 35
    assert verify_backup(backup).ok
    (backup / "lake" / "bars" / _bar_files(backup)[0]).unlink()
    assert not verify_backup(backup).ok


# ---- free space before a backup (REQ-OPS-BAK-21) ------------------------------------


def _free(monkeypatch, free: int) -> None:
    from stonks.ops import disk

    monkeypatch.setattr(
        disk, "disk_space", lambda path: disk.DiskSpace(total=10 * 10**12, free=free)
    )


def test_backup_space_needed_counts_the_stores(tmp_path):
    from stonks.ops.backup import backup_space_needed

    src = _seed(tmp_path / "data")
    stores = (
        src.state.stat().st_size
        + src.lake.stat().st_size
        + sum(p.stat().st_size for p in src.artifacts.rglob("*") if p.is_file())
    )
    assert backup_space_needed(src, tmp_path / "backups", margin_pct=0) == stores
    assert backup_space_needed(src, tmp_path / "backups", margin_pct=10) == int(stores * 1.1)


def test_a_backup_too_big_for_its_disk_fails_first_and_keeps_the_old_ones(tmp_path, monkeypatch):
    src = _seed(tmp_path / "data")
    target = LocalFilesystemTarget(tmp_path / "backups")
    retention = BackupRetention(daily=1, weekly=0, monthly=0)
    start = datetime(2026, 9, 1, 3, tzinfo=UTC)
    good = run_backup(src, target, retention, now=start).ref
    _free(monkeypatch, 1000)
    with pytest.raises(BackupError) as caught:
        run_backup(src, target, retention, now=start + timedelta(days=1))
    message = str(caught.value)
    assert message.startswith("not enough free space for a backup")
    assert "needs about" in message and "1.0 KB free" in message
    assert "older backups were kept" in message
    # Nothing was started: no new folder, and the old backup is untouched.
    assert [p.name for p in (tmp_path / "backups").iterdir()] == [good.id]
    assert verify_backup(target.fetch(good.id)).ok


def test_a_backup_that_fits_goes_ahead(tmp_path, monkeypatch):
    src = _seed(tmp_path / "data")
    _free(monkeypatch, 10**9)
    ref = run_backup(src, LocalFilesystemTarget(tmp_path / "backups"), None).ref
    assert ref.id.startswith("stonks-")


def test_a_backup_from_before_an_upgrade_outlives_the_retention(tmp_path, monkeypatch):
    """REQ-OPS-DEP-16: the scheduled backup, `backup prune` and `backup list`
    all respect the hold until the new version passed a trading day."""
    from typer.testing import CliRunner

    from stonks.autodeploy.contract import HISTORY_FILE, HistoryRecord
    from stonks.autodeploy.files import append_line
    from stonks.autodeploy.holds import lift_hold
    from stonks.config import load_settings
    from stonks.ops.backup import configured_target, run_configured_backup
    from stonks.ops.commands import app as backup_app

    _seed(tmp_path / "data")
    home = tmp_path / "home"
    monkeypatch.setenv("STONKS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("STONKS_DEPLOY_HOME", str(home))
    settings = load_settings()
    settings.backup.retention = BackupRetention(daily=1, weekly=0, monthly=0)
    start = datetime.now(UTC) - timedelta(hours=3)
    before = run_configured_backup(settings, now=start).ref.id
    append_line(
        home / HISTORY_FILE,
        HistoryRecord(
            id="dep-1",
            sha="a" * 40,
            started_at=start,
            ended_at=datetime.now(UTC),
            result="deployed",
            backup_id=before,
        ),
    )
    second = run_configured_backup(settings, now=start + timedelta(minutes=1))
    assert second.pruned == []
    listed = CliRunner().invoke(backup_app, ["list"])
    assert listed.exit_code == 0, listed.output
    [line] = [x for x in listed.output.splitlines() if x.startswith(before)]
    assert "from before an upgrade" in line
    assert listed.output.count("from before an upgrade") == 1

    lift_hold(home, before, start.date())
    third = run_configured_backup(settings, now=start + timedelta(minutes=2))
    assert before in third.pruned
    assert before not in {r.id for r in configured_target(settings).list()}
