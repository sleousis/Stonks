"""Backup health on every install: the age of the newest verified local
backup on the Health page (REQ-OPS-BAK-23), and the monthly restore drill
from a local backup when there is no bucket (REQ-OPS-BAK-12)."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

from stonks.config import HealthConfig
from stonks.ops.audit import audit_backup, state_at
from stonks.ops.backup import DataPaths, configured_target, run_configured_backup
from stonks.ops.backup_health import local_backup_health
from stonks.ops.offsite.service import (
    drill_due,
    offsite_dir,
    read_drills,
    run_local_restore_drill,
)
from stonks.production.halts import OPERATIONAL_CHECKS
from stonks.production.health import check_health
from stonks.store.state import SqliteState
from tests.integration.test_ops_backup import _seed

T0 = datetime(2026, 12, 6, 5, 0, tzinfo=UTC)


def _settings(tmp_path: Path, monkeypatch):
    from stonks.config import load_settings

    data = tmp_path / "data"
    _seed(data)
    monkeypatch.setenv("STONKS_DATA_DIR", str(data))
    monkeypatch.chdir(tmp_path)
    return load_settings(None)


# ---- local backup age (REQ-OPS-BAK-23) -----------------------------------------------


def test_no_local_backup_yet_is_a_warning_until_an_attempt_fails(tmp_path, monkeypatch):
    """A new install has no backup until its first night: worth showing,
    never unhealthy. A failed first attempt is a failure."""
    settings = _settings(tmp_path, monkeypatch)
    result = local_backup_health(settings, now=T0)
    assert not result.ok and result.warning and result.age_hours is None
    assert "no local backup yet" in result.detail

    audit_backup(
        state_at(settings.state.path),
        actor="service:scheduler",
        action="backup.create",
        backup_id=None,
        outcome="failed",
        details={"error": "disk full"},
    )
    with SqliteState(settings.state.path) as state:
        failed = local_backup_health(settings, now=T0, state=state)
    assert not failed.ok and not failed.warning and "disk full" in failed.detail


def test_the_newest_verified_backup_ages_into_a_failure(tmp_path, monkeypatch):
    settings = _settings(tmp_path, monkeypatch)
    ref = run_configured_backup(settings, now=T0).ref
    late = settings.status_board.backup_late_hours

    fresh = local_backup_health(settings, now=T0 + timedelta(hours=10))
    assert fresh.ok and fresh.age_hours == 10
    assert f"newest verified local backup {ref.id} is 10.0h old" in fresh.detail

    missed = local_backup_health(settings, now=T0 + timedelta(hours=late + 1))
    assert not missed.ok and f"fails after {late:g}h" in missed.detail


def test_a_failed_attempt_after_the_newest_backup_fails_at_once(tmp_path, monkeypatch):
    settings = _settings(tmp_path, monkeypatch)
    run_configured_backup(settings)
    opener = state_at(settings.state.path)
    audit_backup(
        opener,
        actor="service:scheduler",
        action="backup.create",
        backup_id=None,
        outcome="failed",
        details={"error": "disk full"},
    )
    with SqliteState(settings.state.path) as state:
        result = local_backup_health(settings, now=datetime.now(UTC), state=state)
        assert not result.ok and "Last attempt failed: disk full" in result.detail

        audit_backup(
            opener,
            actor="service:scheduler",
            action="backup.create",
            backup_id="x",
            outcome="succeeded",
        )
        assert local_backup_health(settings, now=datetime.now(UTC), state=state).ok


def test_health_shows_the_local_backup_and_never_halts_on_it(tmp_path, monkeypatch, lake_trending):
    settings = _settings(tmp_path, monkeypatch)
    run_configured_backup(settings, now=T0)
    with SqliteState(settings.state.path) as state:
        report = check_health(
            state, lake_trending, [], HealthConfig(), now=T0 + timedelta(hours=2), settings=settings
        )
    [check] = [c for c in report.checks if c.name == "local_backup"]
    assert check.ok and "2.0h old" in check.detail
    assert not any(check.name.startswith(p) for p in OPERATIONAL_CHECKS)


# ---- restore drill without a bucket (REQ-OPS-BAK-12) ---------------------------------


def test_the_local_drill_restores_into_scratch_checks_and_cleans_up(tmp_path, monkeypatch):
    settings = _settings(tmp_path, monkeypatch)
    ref = run_configured_backup(settings, now=T0).ref
    live = DataPaths.from_settings(settings)
    before = live.state.stat().st_mtime_ns

    result = run_local_restore_drill(settings, now=T0 + timedelta(hours=3), workdir=tmp_path / "w")

    assert result.ok, result.problems
    assert result.source == "local" and result.backup_id == ref.id
    assert set(result.steps) == {"download", "verify", "restore", "check"}
    assert list((tmp_path / "w").iterdir()) == []  # scratch copy deleted
    assert configured_target(settings).fetch(ref.id).is_dir()  # the backup is untouched
    assert live.state.stat().st_mtime_ns == before
    [logged] = read_drills(settings)
    assert logged["ok"] and logged["source"] == "local"
    assert not drill_due(settings, now=T0 + timedelta(days=10))


def test_the_local_drill_fails_when_the_state_db_is_short_of_rows(tmp_path, monkeypatch):
    settings = _settings(tmp_path, monkeypatch)
    ref = run_configured_backup(settings, now=T0).ref
    folder = configured_target(settings).fetch(ref.id)
    # The manifest promises rows the restored state DB will not hold.
    import json

    manifest = json.loads((folder / "manifest.json").read_text())
    manifest["state"]["row_counts"]["users"] = 999
    (folder / "manifest.json").write_text(json.dumps(manifest))
    monkeypatch.setattr(
        "stonks.ops.offsite.service.verify_backup",
        lambda _p: SimpleNamespace(ok=True, problems=[]),
    )

    result = run_local_restore_drill(settings, now=T0, workdir=tmp_path / "w")

    assert not result.ok and any("users" in p and "999" in p for p in result.problems)
    assert list((tmp_path / "w").iterdir()) == []


def test_the_local_drill_with_no_backup_is_recorded_as_failed(tmp_path, monkeypatch):
    settings = _settings(tmp_path, monkeypatch)
    result = run_local_restore_drill(settings, now=T0)
    assert not result.ok and "no backup" in result.problems[0]
    assert (offsite_dir(settings) / "drills.jsonl").is_file()


def test_the_drill_job_runs_on_an_install_without_a_bucket(tmp_path, monkeypatch):
    from stonks.app.schedule import _OFFSITE_ACTIONS
    from stonks.scheduling.local import restore_drill_action

    settings = _settings(tmp_path, monkeypatch)
    assert not settings.backup.offsite.enabled
    assert "restore_drill" not in _OFFSITE_ACTIONS
    run_configured_backup(settings, now=T0)

    ctx = cast(Any, SimpleNamespace(settings=settings, now=T0 + timedelta(hours=1)))
    outcome = restore_drill_action(ctx)
    assert outcome.status == "succeeded", outcome.detail
    assert outcome.detail["source"] == "local"
    # monthly: the next weekly fire skips
    again = restore_drill_action(
        cast(Any, SimpleNamespace(settings=settings, now=T0 + timedelta(days=7)))
    )
    assert again.status == "skipped" and again.detail["reason"] == "not_due"


def test_state_db_rows_survive_the_drill(tmp_path, monkeypatch):
    """The drill never writes to the live state DB."""
    settings = _settings(tmp_path, monkeypatch)
    run_configured_backup(settings, now=T0)
    con = sqlite3.connect(settings.state.path)
    before = con.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0]
    con.close()
    run_local_restore_drill(settings, now=T0)
    con = sqlite3.connect(settings.state.path)
    after = con.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0]
    con.close()
    assert after == before


def test_a_missed_backup_alerts_the_admins_once_while_its_age_grows(
    tmp_path, monkeypatch, lake_trending
):
    from stonks.notify import Notification, Notifier
    from stonks.production.health import notify_health_change

    class Recorder(Notifier):
        def __init__(self) -> None:
            self.sent: list[Notification] = []

        def _send(self, notification: Notification) -> None:
            self.sent.append(notification)

    settings = _settings(tmp_path, monkeypatch)
    run_configured_backup(settings, now=T0)
    late = settings.status_board.backup_late_hours
    notifier = Recorder()
    with SqliteState(settings.state.path) as state:
        for hours in (late + 1, late + 2, late + 5):
            report = check_health(
                state,
                lake_trending,
                [],
                HealthConfig(),
                now=T0 + timedelta(hours=hours),
                settings=settings,
            )
            notify_health_change(report, notifier, state)
    sent = [n for n in notifier.sent if "local_backup" in n.message]
    assert len(sent) == 1
