"""Scheduler heartbeat, missed fires, sign-in rates and vendor budget on the
health report (REQ-OPS-HLT-10, REQ-OPS-HLT-14, REQ-OPS-DEP-20, REQ-QUAL-OBS-6)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from stonks.config import HealthConfig
from stonks.ingest.backfill.settings import BackfillSettings
from stonks.production.health import check_health
from stonks.production.ops_checks import (
    access_rates_check,
    missed_fires_check,
    outside_watch_check,
    scheduler_heartbeat_check,
    vendor_budget_check,
)
from stonks.scheduling.config import SchedulerConfig

NOW = datetime(2026, 12, 10, 15, 0, tzinfo=UTC)


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat(timespec="microseconds")


def _instance(state, *, heartbeat: datetime, stopped: datetime | None = None, id_="i1") -> None:
    state.execute(
        "INSERT INTO scheduler_instances (id, host, pid, started_at, heartbeat_at, stopped_at)"
        " VALUES (?, 'pc', 1, ?, ?, ?)",
        [id_, _iso(heartbeat - timedelta(hours=1)), _iso(heartbeat), stopped and _iso(stopped)],
    )


def _run(state, job, *, due: datetime, started: datetime, status="succeeded", key=None):
    state.execute(
        "INSERT INTO scheduled_runs (id, job_name, action, run_key, scheduled_for, status,"
        " instance_id, started_at) VALUES (?, ?, 'tick', ?, ?, ?, 'i1', ?)",
        [
            f"r_{job}_{key or due.isoformat()}",
            job,
            key or due.isoformat(),
            _iso(due),
            status,
            _iso(started),
        ],
    )


# ---- REQ-OPS-HLT-14: the scheduler heartbeat -----------------------------------------


def test_no_scheduler_ever_ran_is_not_a_failure(state):
    check = scheduler_heartbeat_check(state, HealthConfig(), NOW)
    assert check.ok and "no scheduler" in check.detail


def test_a_fresh_heartbeat_passes(state):
    _instance(state, heartbeat=NOW - timedelta(minutes=2))
    check = scheduler_heartbeat_check(state, HealthConfig(), NOW)
    assert check.ok and check.name == "scheduler_heartbeat"


def test_a_heartbeat_older_than_five_minutes_fails(state):
    _instance(state, heartbeat=NOW - timedelta(minutes=7))
    check = scheduler_heartbeat_check(state, HealthConfig(), NOW)
    assert not check.ok and not check.warning
    assert "7 minutes" in check.detail
    # The age moves on every run: the alert compares a fixed key.
    assert check.alert_key == "no heartbeat"


def test_a_stopped_scheduler_fails(state):
    _instance(state, heartbeat=NOW - timedelta(hours=1), stopped=NOW - timedelta(hours=1))
    check = scheduler_heartbeat_check(state, HealthConfig(), NOW)
    assert not check.ok and "stopped" in check.detail


def test_a_run_left_running_never_hides_a_dead_scheduler(state):
    # The heartbeat is written from its own thread while a job runs, so an
    # old one means the process died, whatever its last run still says.
    _instance(state, heartbeat=NOW - timedelta(minutes=40))
    _run(
        state,
        "tick",
        due=NOW - timedelta(minutes=41),
        started=NOW - timedelta(minutes=41),
        status="running",
    )
    check = scheduler_heartbeat_check(state, HealthConfig(), NOW)
    assert not check.ok and check.alert_key == "no heartbeat"


def test_the_limit_is_configurable(state):
    _instance(state, heartbeat=NOW - timedelta(minutes=7))
    check = scheduler_heartbeat_check(state, HealthConfig(scheduler_heartbeat_minutes=10), NOW)
    assert check.ok


def test_a_turned_off_scheduler_is_not_checked(state, lake):
    _instance(state, heartbeat=NOW - timedelta(hours=3))
    settings = _settings(scheduler_enabled=False)
    report = check_health(state, lake, [], HealthConfig(), now=NOW, settings=settings)
    assert "scheduler_heartbeat" not in {c.name for c in report.checks}


def test_check_health_fails_on_a_silent_scheduler(state, lake):
    _instance(state, heartbeat=NOW - timedelta(minutes=30))
    report = check_health(state, lake, [], HealthConfig(), now=NOW)
    assert "scheduler_heartbeat" in {c.name for c in report.failures}


# ---- REQ-OPS-DEP-20: a fire the machine slept through --------------------------------


def test_on_time_fires_pass(state):
    _run(state, "tick", due=NOW - timedelta(hours=2), started=NOW - timedelta(hours=2, seconds=-5))
    check = missed_fires_check(state, HealthConfig(), NOW)
    assert check.ok and check.warning is False


def test_a_late_fire_warns(state):
    _run(state, "tick", due=NOW - timedelta(hours=5), started=NOW - timedelta(hours=2))
    check = missed_fires_check(state, HealthConfig(), NOW)
    assert not check.ok and check.warning
    assert "tick" in check.detail and "3h" in check.detail and "slept" in check.detail


def test_an_old_late_fire_is_forgotten(state):
    _run(state, "tick", due=NOW - timedelta(days=3), started=NOW - timedelta(days=2))
    assert missed_fires_check(state, HealthConfig(), NOW).ok


# ---- REQ-QUAL-OBS-6: sign-up and failed sign-in rates --------------------------------


def _user(state, uid, *, origin, created):
    state.execute(
        "INSERT INTO users (id, display_name, role, created_at, origin) VALUES (?, ?, 'viewer', ?, ?)",
        [uid, uid, _iso(created), origin],
    )


def _attempt(state, *, success, created):
    state.execute(
        "INSERT INTO login_attempts (email, ip, stage, success, created_at)"
        " VALUES ('a@b.c', '1.2.3.4', 'password', ?, ?)",
        [success, _iso(created)],
    )


def test_rates_count_the_last_day(state):
    _user(state, "usr_1", origin="self", created=NOW - timedelta(hours=2))
    _user(state, "usr_2", origin="self", created=NOW - timedelta(days=2))
    _user(state, "usr_3", origin="admin", created=NOW - timedelta(hours=1))
    for _ in range(3):
        _attempt(state, success=0, created=NOW - timedelta(hours=1))
    _attempt(state, success=1, created=NOW - timedelta(hours=1))
    _attempt(state, success=0, created=NOW - timedelta(days=3))
    check = access_rates_check(state, HealthConfig(), NOW)
    assert check.ok and check.name == "access_rates"
    assert check.detail == "1 sign-up and 3 failed sign-ins in the last 24 hours"


def test_many_failed_sign_ins_warn(state):
    for _ in range(6):
        _attempt(state, success=0, created=NOW - timedelta(hours=1))
    check = access_rates_check(state, HealthConfig(failed_signin_warn_per_day=5), NOW)
    assert not check.ok and check.warning
    assert "6 failed sign-ins" in check.detail


# ---- REQ-OPS-HLT-10: someone outside watches -----------------------------------------


def test_an_install_nobody_watches_from_outside_warns(state):
    _instance(state, heartbeat=NOW - timedelta(minutes=1))
    check = outside_watch_check(state, SchedulerConfig(), {})
    assert not check.ok and check.warning and check.name == "outside_watch"
    assert "HC_PING_SCHEDULER" in check.detail


def test_a_watched_install_passes_without_showing_the_address(state):
    _instance(state, heartbeat=NOW - timedelta(minutes=1))
    url = "https://hc-ping.example/secret"
    check = outside_watch_check(state, SchedulerConfig(), {"HC_PING_SCHEDULER": url})
    assert check.ok and url not in check.detail


def test_a_place_where_no_scheduler_ran_needs_no_watch(state):
    assert outside_watch_check(state, SchedulerConfig(), {}).ok


# ---- REQ-QUAL-OBS-6: vendor budget left ----------------------------------------------


def _settings(*, scheduler_enabled=True, budget=1000):
    return SimpleNamespace(
        scheduler=SimpleNamespace(enabled=scheduler_enabled),
        ingest=SimpleNamespace(backfill=BackfillSettings(daily_budget=budget)),
        backup=SimpleNamespace(offsite=SimpleNamespace(enabled=False)),
    )


def test_vendor_budget_left_today(state):
    state.execute(
        "INSERT INTO backfill_calls (day, calls, vendor_used, vendor_limit) VALUES (?, 300, 400, 900)",
        [NOW.date().isoformat()],
    )
    check = vendor_budget_check(state, _settings(budget=1000), NOW)
    assert check.ok and check.name == "vendor_budget"
    assert check.detail == "500 of 900 vendor calls left today"


def test_vendor_budget_with_no_calls_today(state):
    check = vendor_budget_check(state, _settings(budget=1000), NOW)
    assert check.ok and check.detail == "1000 of 1000 vendor calls left today"


def test_a_used_up_budget_warns(state):
    state.execute(
        "INSERT INTO backfill_calls (day, calls) VALUES (?, 1000)", [NOW.date().isoformat()]
    )
    check = vendor_budget_check(state, _settings(budget=1000), NOW)
    assert not check.ok and check.warning
    assert check.detail.startswith("0 of 1000")
