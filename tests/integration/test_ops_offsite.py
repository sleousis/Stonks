"""Off-machine backups: encrypted copies in an object store, the health
check and the restore drill (REQ-OPS-BAK-13, REQ-OPS-BAK-17,
REQ-QUAL-PORT-5). The ``folder`` store stands in for the bucket; the
``s3`` store has its own test against moto."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from stonks.ops import disk
from stonks.ops.backup import BackupError, DataPaths, run_configured_backup, verify_backup
from stonks.ops.backup import configured_target as settings_target
from stonks.ops.config import BackupRetention, OffsiteConfig
from stonks.ops.offsite.service import (
    OffsiteError,
    drill_due,
    offsite_dir,
    offsite_health,
    offsite_target,
    push_offsite,
    read_drills,
    read_status,
    run_local_restore_drill,
    run_restore_drill,
)
from stonks.ops.offsite.store import ObjectStoreError, open_store, store_names
from stonks.ops.offsite.target import SUFFIX, OffsiteTarget, backup_time
from stonks.security.crypto import generate_key
from stonks.security.file_crypto import BACKUP_KEYS_ENV
from tests.integration.test_ops_backup import _seed

T0 = datetime(2026, 12, 6, 5, 0, tzinfo=UTC)


def _settings(tmp_path: Path, monkeypatch, **offsite):
    from stonks.config import load_settings

    data = tmp_path / "data"
    _seed(data)
    monkeypatch.setenv("STONKS_DATA_DIR", str(data))
    monkeypatch.chdir(tmp_path)
    settings = load_settings(None)
    cfg = OffsiteConfig(
        enabled=True, store="folder", path=tmp_path / "bucket", prefix="stonks/", **offsite
    )
    settings.backup = settings.backup.model_copy(update={"offsite": cfg})
    open_store(cfg, {}).setup()
    return settings


@pytest.fixture
def env():
    return {BACKUP_KEYS_ENV: f"b1:{generate_key()}"}


def test_both_store_kinds_are_registered():
    assert {"folder", "s3"} <= set(store_names())


def test_unknown_store_kind():
    with pytest.raises(ObjectStoreError, match="unknown off-site store"):
        open_store(OffsiteConfig(store="nope"), {})


def test_enabled_config_needs_its_store_settings():
    with pytest.raises(ValueError, match="bucket"):
        OffsiteConfig(enabled=True, store="s3")
    with pytest.raises(ValueError, match="path"):
        OffsiteConfig(enabled=True, store="folder")
    with pytest.raises(ValueError, match="stale_hours"):
        OffsiteConfig(enabled=True, store="folder", path=Path("x"), stale_hours=12)


def test_defaults_state_the_recovery_targets():
    cfg = OffsiteConfig()
    assert (cfg.enabled, cfg.rpo_hours, cfg.rto_hours, cfg.stale_hours) == (False, 24, 4, 48)


def test_push_sends_an_encrypted_copy_and_fetch_brings_it_back(tmp_path, monkeypatch, env):
    settings = _settings(tmp_path, monkeypatch)
    local = run_configured_backup(settings, now=T0)

    result = push_offsite(settings, environ=env, now=T0)
    assert result.uploaded and result.backup_id == local.ref.id

    [obj] = list((tmp_path / "bucket" / "stonks").iterdir())
    assert obj.name == f"{local.ref.id}{SUFFIX}"
    blob = obj.read_bytes()
    assert blob.startswith(b"SOBK1\n")
    assert b"SQLite format 3" not in blob and b"manifest" not in blob

    target = offsite_target(settings, env)
    [ref] = target.list()
    assert ref.id == local.ref.id and ref.created_at == T0
    back = target.fetch(ref.id, tmp_path / "fetched")
    assert verify_backup(back).ok

    # a second push of the same backup uploads nothing
    again = push_offsite(settings, environ=env, now=T0 + timedelta(hours=1))
    assert not again.uploaded


def test_push_records_the_newest_copy_and_health_reads_it(tmp_path, monkeypatch, env):
    settings = _settings(tmp_path, monkeypatch)
    before = offsite_health(settings, now=T0)
    assert not before.ok and "no off-machine backup yet" in before.detail

    run_configured_backup(settings, now=T0)
    push_offsite(settings, environ=env, now=T0)
    status = read_status(settings)
    assert status.newest_time == T0 and status.last_error is None

    fresh = offsite_health(settings, now=T0 + timedelta(hours=30))
    assert fresh.ok and fresh.age_hours == pytest.approx(30)
    stale = offsite_health(settings, now=T0 + timedelta(hours=49))
    assert not stale.ok and "49.0h old" in stale.detail


def test_health_is_ok_while_offsite_is_off(tmp_path, monkeypatch):
    settings = _settings(tmp_path, monkeypatch)
    settings.backup = settings.backup.model_copy(update={"offsite": OffsiteConfig()})
    assert offsite_health(settings).ok


def test_push_failure_keeps_local_backups_and_is_recorded(tmp_path, monkeypatch):
    settings = _settings(tmp_path, monkeypatch)
    run_configured_backup(settings, now=T0)
    with pytest.raises(OffsiteError, match=BACKUP_KEYS_ENV):
        push_offsite(settings, environ={}, now=T0)
    status = read_status(settings)
    assert BACKUP_KEYS_ENV in (status.last_error or "")
    assert status.last_attempt_at == T0.isoformat()
    assert BACKUP_KEYS_ENV in offsite_health(settings, now=T0).detail
    assert any(p.name.startswith("stonks-") for p in (tmp_path / "data" / "backups").iterdir())


def test_push_with_no_local_backup_fails(tmp_path, monkeypatch, env):
    settings = _settings(tmp_path, monkeypatch)
    with pytest.raises(OffsiteError, match="no local backup"):
        push_offsite(settings, environ=env, now=T0)


def test_push_refuses_a_damaged_local_backup(tmp_path, monkeypatch, env):
    settings = _settings(tmp_path, monkeypatch)
    local = run_configured_backup(settings, now=T0)
    (tmp_path / "data" / "backups" / local.ref.id / "state" / "state.sqlite").write_bytes(b"x")
    with pytest.raises(OffsiteError, match="failed verification"):
        push_offsite(settings, environ=env, now=T0)
    assert open_store(settings.backup.offsite, {}).list("") == []


def test_bucket_retention_prunes_old_copies(tmp_path, monkeypatch, env):
    settings = _settings(
        tmp_path, monkeypatch, retention=BackupRetention(daily=2, weekly=0, monthly=0)
    )
    for day in range(4):
        at = T0 + timedelta(days=day)
        run_configured_backup(settings, now=at, prune=False)
        push_offsite(settings, environ=env, now=at)
    ids = [r.id for r in offsite_target(settings, env).list()]
    assert ids == ["stonks-20261209T050000Z", "stonks-20261208T050000Z"]


def test_object_without_the_key_cannot_be_opened(tmp_path, monkeypatch, env):
    settings = _settings(tmp_path, monkeypatch)
    local = run_configured_backup(settings, now=T0)
    push_offsite(settings, environ=env, now=T0)
    other = {BACKUP_KEYS_ENV: f"b2:{generate_key()}"}
    with pytest.raises(BackupError, match="not in"):
        offsite_target(settings, other).fetch(local.ref.id, tmp_path / "x")


def test_restore_drill_restores_and_records_against_rto_and_rpo(tmp_path, monkeypatch, env):
    settings = _settings(tmp_path, monkeypatch)
    run_configured_backup(settings, now=T0)
    push_offsite(settings, environ=env, now=T0)
    assert drill_due(settings, now=T0)

    ticks = iter(float(i) for i in range(100))
    result = run_restore_drill(
        settings, environ=env, now=T0 + timedelta(hours=6), clock=lambda: next(ticks)
    )
    assert result.ok, result.problems
    assert set(result.steps) == {"download", "verify", "restore", "check"}
    assert result.within_rto and result.rto_hours == 4
    assert result.backup_age_hours == pytest.approx(6) and result.rpo_hours == 24

    [logged] = read_drills(settings)
    assert logged["ok"] and logged["within_rto"] and logged["backup_id"] == result.backup_id
    assert read_status(settings).last_drill_ok is True
    assert not drill_due(settings, now=T0 + timedelta(days=10))
    assert drill_due(settings, now=T0 + timedelta(days=31))
    # the scratch folder is gone, the live data untouched
    assert list((offsite_dir(settings) / "work").iterdir()) == []


def test_restore_drill_over_the_rto_fails(tmp_path, monkeypatch, env):
    settings = _settings(tmp_path, monkeypatch, rto_hours=1)
    run_configured_backup(settings, now=T0)
    push_offsite(settings, environ=env, now=T0)
    ticks = iter([0.0] + [7200.0] * 50)
    result = run_restore_drill(settings, environ=env, now=T0, clock=lambda: next(ticks))
    assert not result.ok and not result.within_rto
    assert any("longer than the RTO" in p for p in result.problems)


def test_restore_drill_with_an_empty_bucket_is_recorded_as_failed(tmp_path, monkeypatch, env):
    settings = _settings(tmp_path, monkeypatch)
    result = run_restore_drill(settings, environ=env, now=T0)
    assert not result.ok and "no backup" in result.problems[0]
    assert (
        json.loads((offsite_dir(settings) / "drills.jsonl").read_text().splitlines()[0])["ok"]
        is False
    )


def test_restore_drill_keep_leaves_the_restored_data(tmp_path, monkeypatch, env):
    settings = _settings(tmp_path, monkeypatch)
    run_configured_backup(settings, now=T0)
    push_offsite(settings, environ=env, now=T0)
    result = run_restore_drill(settings, environ=env, now=T0, workdir=tmp_path / "drill", keep=True)
    assert result.ok and result.data_dir is not None
    restored = DataPaths.under(result.data_dir)
    assert restored.lake.is_file() and restored.state.is_file()


# ---- the work folder (REQ-OPS-BAK-29) ----------------------------------------------


def _work(settings) -> Path:
    return offsite_dir(settings) / "work"


def _spy_on_uploads(monkeypatch) -> list[Path]:
    from stonks.ops.offsite.stores.folder import FolderObjectStore

    sources: list[Path] = []
    upload = FolderObjectStore.upload

    def spy(self, key, source):
        sources.append(Path(source))
        upload(self, key, source)

    monkeypatch.setattr(FolderObjectStore, "upload", spy)
    return sources


def test_a_push_seals_on_the_backup_disk_not_in_the_system_temp_folder(tmp_path, monkeypatch, env):
    settings = _settings(tmp_path, monkeypatch)
    run_configured_backup(settings, now=T0)
    sources = _spy_on_uploads(monkeypatch)
    push_offsite(settings, environ=env, now=T0)
    [sealed] = sources
    assert sealed.is_relative_to(_work(settings))
    assert list(_work(settings).iterdir()) == []  # nothing stays


def test_the_work_folder_can_be_on_another_disk(tmp_path, monkeypatch, env):
    settings = _settings(tmp_path, monkeypatch, work_dir=tmp_path / "big-disk")
    run_configured_backup(settings, now=T0)
    sources = _spy_on_uploads(monkeypatch)
    push_offsite(settings, environ=env, now=T0)
    assert sources[0].is_relative_to(tmp_path / "big-disk")
    assert not _work(settings).exists()


def _full_disk(monkeypatch, free: int) -> None:
    monkeypatch.setattr(disk, "disk_space", lambda path: disk.DiskSpace(total=10**12, free=free))


def test_a_push_the_work_disk_cannot_hold_is_refused_before_anything_is_written(
    tmp_path, monkeypatch, env
):
    settings = _settings(tmp_path, monkeypatch)
    ref = run_configured_backup(settings, now=T0).ref
    sources = _spy_on_uploads(monkeypatch)
    _full_disk(monkeypatch, 1000)
    with pytest.raises(OffsiteError, match="not enough free space") as caught:
        push_offsite(settings, environ=env, now=T0)
    assert "work_dir" in str(caught.value)
    assert sources == [] and list(_work(settings).iterdir()) == []
    assert "not enough free space" in (read_status(settings).last_error or "")
    assert verify_backup(settings_target(settings).fetch(ref.id)).ok


def test_a_work_folder_that_cannot_be_made_is_a_recorded_failure(tmp_path, monkeypatch, env):
    (tmp_path / "a-file").write_text("")
    settings = _settings(tmp_path, monkeypatch, work_dir=tmp_path / "a-file" / "work")
    run_configured_backup(settings, now=T0)
    with pytest.raises(OffsiteError, match="no work folder"):
        push_offsite(settings, environ=env, now=T0)
    assert "no work folder" in (read_status(settings).last_error or "")
    result = run_local_restore_drill(settings, now=T0)
    assert not result.ok and "no work folder" in result.problems[0]


def test_a_push_removes_what_a_cut_off_push_left_behind(tmp_path, monkeypatch, env):
    settings = _settings(tmp_path, monkeypatch)
    run_configured_backup(settings, now=T0)
    temp = tmp_path / "systemp"
    monkeypatch.setattr("tempfile.tempdir", str(temp))
    now = datetime.now(UTC).timestamp()

    def folder(root: Path, name: str, hours: float) -> Path:
        path = root / name
        path.mkdir(parents=True)
        (path / "half.tar.sbk").write_bytes(b"x")
        for item in (path / "half.tar.sbk", path):
            os.utime(item, (now - hours * 3600,) * 2)
        return path

    old = [
        folder(_work(settings), "stonks-offsite-aa", 30),
        folder(_work(settings), "stonks-dr-bb", 30),
        folder(temp, "stonks-offsite-cc", 30),  # where older versions sealed
    ]
    stay = [
        folder(_work(settings), "stonks-offsite-dd", 2),  # may be another push at work
        folder(_work(settings), "stonks-kept-ee", 900),  # somebody asked for it
        folder(_work(settings), "stonks-drill-a1b2c3d4", 900),  # kept by an older version
        folder(temp, "stonks-other-ff", 900),
        folder(temp, "stonks-drill-gg", 900),
    ]
    push_offsite(settings, environ=env, now=T0)
    assert [p.exists() for p in old] == [False] * 3
    assert [p.exists() for p in stay] == [True] * 5


def test_drill_room_beside_the_backups(tmp_path, monkeypatch, env):
    settings = _settings(tmp_path, monkeypatch)
    run_configured_backup(settings, now=T0)
    push_offsite(settings, environ=env, now=T0)
    kept = run_restore_drill(settings, environ=env, now=T0, keep=True)
    assert kept.ok, kept.problems
    assert Path(kept.data_dir or "").is_relative_to(_work(settings))
    assert "stonks-kept-" in (kept.data_dir or "")

    _full_disk(monkeypatch, 1000)
    for run in (
        lambda: run_restore_drill(settings, environ=env, now=T0),
        lambda: run_local_restore_drill(settings, now=T0),
    ):
        result = run()
        assert not result.ok
        assert any("not enough free space" in p for p in result.problems), result.problems


def test_any_failure_of_a_push_is_written_down(tmp_path, monkeypatch, env):
    settings = _settings(tmp_path, monkeypatch)
    run_configured_backup(settings, now=T0)
    target = offsite_target(settings, env)

    def broken():
        raise ValueError("an error nobody foresaw")

    monkeypatch.setattr(target, "list", broken)
    with pytest.raises(OffsiteError, match="nobody foresaw"):
        push_offsite(settings, target=target, now=T0)
    assert "nobody foresaw" in (read_status(settings).last_error or "")


def test_backup_time_reads_the_id():
    assert backup_time("stonks-20261206T050000Z-2") == T0
    with pytest.raises(BackupError):
        backup_time("nope")


def test_target_ignores_foreign_objects(tmp_path):
    from stonks.ops.offsite.stores.folder import FolderObjectStore

    store = FolderObjectStore(tmp_path)
    (tmp_path / "p").mkdir()
    (tmp_path / "p" / "notes.txt").write_text("x")
    (tmp_path / "p" / f"evil{SUFFIX}").write_text("x")
    assert OffsiteTarget(store, prefix="p/").list() == []


def test_cli_push_list_status_fetch_drill(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from stonks.ops.commands import app

    data = tmp_path / "data"
    _seed(data)
    bucket = tmp_path / "bucket"
    (tmp_path / "config").mkdir()
    toml = tmp_path / "config" / "local.toml"
    toml.write_text(
        f'[backup.offsite]\nenabled = true\nstore = "folder"\npath = "{bucket.as_posix()}"\n'
    )
    monkeypatch.setenv("STONKS_DATA_DIR", str(data))
    monkeypatch.setenv(BACKUP_KEYS_ENV, f"b1:{generate_key()}")
    monkeypatch.chdir(tmp_path)
    run = lambda *a: CliRunner().invoke(app, [*a, "--config", str(toml)])  # noqa: E731

    assert "STONKS_BACKUP_KEYS=b1:" in CliRunner().invoke(app, ["offsite", "keygen"]).output
    r = run("offsite", "status")
    assert r.exit_code == 1 and "no off-machine backup yet" in r.output
    assert run("backup").exit_code == 0
    r = run("offsite", "push")
    assert r.exit_code == 1 and "offsite setup" in r.output, r.output
    assert not bucket.exists()
    r = run("offsite", "setup")
    assert r.exit_code == 0 and "is ready (0 backups in it)" in r.output, r.output
    r = run("offsite", "push")
    assert r.exit_code == 0 and "sent folder" in r.output, r.output
    r = run("offsite", "list")
    assert r.exit_code == 0 and "stonks-" in r.output
    r = run("offsite", "fetch", "--to", str(tmp_path / "fetched"))
    assert r.exit_code == 0 and "fetched and verified" in r.output, r.output
    r = run("offsite", "drill")
    assert r.exit_code == 0 and "restore drill passed" in r.output, r.output
    r = run("offsite", "status")
    assert r.exit_code == 0 and "drill" in r.output and "passed" in r.output


def test_an_unlocked_bucket_copy_is_a_health_warning(tmp_path, monkeypatch):
    """REQ-OPS-BAK-15: without ``lock_days`` the copy in the bucket can be
    deleted with the app's key. Health warns, it never fails or halts."""
    from stonks.production.health import offsite_immutable_check

    settings = _settings(tmp_path, monkeypatch)
    check = offsite_immutable_check(settings)
    assert not check.ok and check.warning and "lock_days" in check.detail


def test_a_locked_bucket_copy_passes_the_check(tmp_path, monkeypatch):
    from stonks.production.health import offsite_immutable_check

    settings = _settings(tmp_path, monkeypatch)
    cfg = OffsiteConfig(enabled=True, store="s3", bucket="some-bucket", lock_days=60)
    settings.backup = settings.backup.model_copy(update={"offsite": cfg})
    check = offsite_immutable_check(settings)
    assert check.ok and "60 days" in check.detail
