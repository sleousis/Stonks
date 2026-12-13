"""The backup from before an upgrade stays until the new version passed one
full trading day of health runs (REQ-OPS-DEP-16)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from stonks.autodeploy.contract import HISTORY_FILE, HistoryRecord
from stonks.autodeploy.files import append_line
from stonks.autodeploy.holds import held_backups
from stonks.ops.backup import BackupRef, expired_backups
from stonks.ops.config import BackupRetention
from stonks.ops.upgrade_hold import held_for_upgrades
from stonks.store.state import SqliteState

#: Wednesday. The NYSE session runs 14:30 to 21:00 UTC.
WED = datetime(2026, 12, 9, tzinfo=UTC)


@pytest.fixture
def env(tmp_path: Path) -> SimpleNamespace:
    home = tmp_path / "home"
    home.mkdir()
    path = tmp_path / "state.sqlite"
    with SqliteState(path) as state:
        state.migrate()
    return SimpleNamespace(
        deploy=SimpleNamespace(home=str(home)), state=SimpleNamespace(path=path), home=home
    )


def _upgrade(home: Path, at: datetime, backup: str | None, **fields) -> None:
    values = {"result": "deployed", **fields}
    record = HistoryRecord(
        id=f"dep-{at:%d%H%M}", sha="a" * 40, started_at=at, ended_at=at, backup_id=backup, **values
    )
    append_line(home / HISTORY_FILE, record)


def _health(env, at: datetime, status: str = "succeeded") -> None:
    with SqliteState(env.state.path) as state:
        state.execute(
            "INSERT INTO scheduled_runs (id, job_name, action, run_key, scheduled_for, status,"
            " instance_id, started_at) VALUES (?, 'health', 'health', ?, ?, ?, 'i', ?)",
            [at.isoformat(), at.isoformat(), at.isoformat(), status, at.isoformat()],
        )


def _every_four_hours(env, start: datetime, hours: int) -> None:
    for h in range(0, hours, 4):
        _health(env, start + timedelta(hours=h))


def test_held_until_the_first_health_run_after_a_full_session(env) -> None:
    upgraded = WED + timedelta(hours=16)  # in the middle of Wednesday's session
    _upgrade(env.home, upgraded, "b-1")
    _every_four_hours(env, upgraded, 28)  # up to Thursday 16:00 and 20:00
    assert held_for_upgrades(env, now=WED + timedelta(days=1, hours=21, minutes=30)) == {"b-1"}
    _health(env, WED + timedelta(days=2))  # Friday 00:00, after Thursday's close
    assert held_for_upgrades(env, now=WED + timedelta(days=2, minutes=1)) == set()
    assert held_backups(env.home) == []  # the deployer's prune sees it too


def test_a_failed_health_run_holds_it_for_another_day(env) -> None:
    _upgrade(env.home, WED, "b-1")
    _health(env, WED + timedelta(hours=16), "failed")
    _health(env, WED + timedelta(hours=22))
    assert held_for_upgrades(env, now=WED + timedelta(days=1)) == {"b-1"}
    _health(env, WED + timedelta(days=1, hours=16))
    _health(env, WED + timedelta(days=1, hours=22))
    assert held_for_upgrades(env, now=WED + timedelta(days=1, hours=23)) == set()


def test_a_weekend_is_no_trading_day_and_silence_is_no_proof(env) -> None:
    friday_night = WED + timedelta(days=2, hours=22)
    _upgrade(env.home, friday_night, "b-1")
    _every_four_hours(env, friday_night, 48)
    assert held_for_upgrades(env, now=WED + timedelta(days=5)) == {"b-1"}
    # Monday passes without one health run.
    assert held_for_upgrades(env, now=WED + timedelta(days=7)) == {"b-1"}


def test_only_backups_of_finished_updates_are_held(env) -> None:
    _upgrade(env.home, WED, None)
    _upgrade(env.home, WED, "b-aborted", result="aborted")
    _upgrade(env.home, WED, "b-restored", kind="rollback", result="rolled_back")
    _upgrade(env.home, WED, "b-down", result="failed_down")
    assert held_for_upgrades(env, now=WED) == {"b-down"}
    env.deploy.home = ""
    assert held_for_upgrades(env, now=WED) == set()


def test_an_unreadable_state_db_keeps_every_hold(env) -> None:
    _upgrade(env.home, WED, "b-1")
    with SqliteState(env.state.path) as state:
        state.execute("DROP TABLE scheduled_runs")
    assert held_for_upgrades(env, now=WED + timedelta(days=30)) == {"b-1"}


def test_retention_never_removes_a_held_backup() -> None:
    refs = [BackupRef(id=f"b{n}", created_at=WED - timedelta(days=n)) for n in range(5)]
    policy = BackupRetention(daily=1, weekly=0, monthly=0)
    assert {r.id for r in expired_backups(refs, policy)} == {"b1", "b2", "b3", "b4"}
    assert {r.id for r in expired_backups(refs, policy, held={"b3"})} == {"b1", "b2", "b4"}
