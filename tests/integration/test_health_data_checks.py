"""The data side of the health report: the lake opens (REQ-DATA-STORE-14),
a running backfill moves (REQ-DATA-BF-13), and how old each scheduled data
job's last success is (REQ-DATA-FRESH-9)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from stonks.config import HealthConfig, Settings, StateConfig
from stonks.ingest.backfill.pulse import PulseWriter
from stonks.production.halts import list_halts, run_health
from stonks.production.health import check_health, notify_health_change
from stonks.scheduling.data_jobs import data_job_ages

NOW = datetime(2026, 4, 3, 12, 0, tzinfo=UTC)


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(state=StateConfig(path=tmp_path / "state.sqlite"))


def _checks(report):
    return {c.name: c for c in report.checks}


def _run(state, job: str, status: str, at: datetime) -> None:
    stamp = at.isoformat(timespec="microseconds")
    state.execute(
        "INSERT INTO scheduled_runs (id, job_name, action, run_key, scheduled_for, as_of, status,"
        " catch_up, actor, instance_id, started_at, finished_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, 0, 'service:scheduler', 'i', ?, ?)",
        [f"{job}-{stamp}", job, job, stamp, stamp, at.date().isoformat(), status, stamp, stamp],
    )


# ---- the lake -------------------------------------------------------------------------


def test_a_lake_that_opens_passes(state, lake_trending):
    report = check_health(state, lake_trending, [], HealthConfig(), now=NOW)
    assert _checks(report)["lake_open"].ok


def test_without_a_lake_the_report_says_why_and_runs_every_other_check(state, settings):
    report = check_health(
        state,
        None,
        ["UP.US"],
        HealthConfig(),
        now=NOW,
        settings=settings,
        lake_problem="the lake file lake.duckdb cannot be opened: the file is damaged",
    )
    checks = _checks(report)
    assert not checks["lake_open"].ok and "damaged" in checks["lake_open"].detail
    assert checks["stuck_ticks"].ok
    assert "disk_space" in checks
    assert not any(n.startswith("freshness") for n in checks)


def test_a_lake_that_does_not_open_halts_and_never_clears_a_halt(state, lake_trending):
    """Nobody can say the data is fresh while the lake cannot be read."""
    run_health(state, lake_trending, ["NOPE.US"], HealthConfig(), now=NOW)
    (stale,) = list_halts(state)
    run_health(state, None, ["NOPE.US"], HealthConfig(), now=NOW, lake_problem="damaged")
    assert [h.id for h in list_halts(state)] == [stale.id]
    run_health(state, lake_trending, [], HealthConfig(), now=NOW)
    assert list_halts(state) == []
    run_health(state, None, [], HealthConfig(), now=NOW, lake_problem="damaged")
    (halt,) = list_halts(state)
    assert "lake_open" in halt.reason


# ---- the backfill ---------------------------------------------------------------------


def test_a_backfill_that_stores_nothing_fails_and_alerts_once(state, lake_trending, settings):
    from stonks.notify import Notification, Notifier

    sent: list[Notification] = []

    class Recorder(Notifier):
        def _send(self, notification: Notification) -> None:
            sent.append(notification)

    def check(now: datetime):
        return check_health(
            state, lake_trending, [], settings.production.health, now=now, settings=settings
        )

    assert _checks(check(NOW))["backfill_stalled"].detail == "not running"
    writer = PulseWriter(settings.state.path, clock=lambda: NOW)
    writer.start()
    assert _checks(check(NOW + timedelta(minutes=89)))["backfill_stalled"].ok
    late = check(NOW + timedelta(minutes=95))
    stalled = _checks(late)["backfill_stalled"]
    assert not stalled.ok and not stalled.warning
    assert stalled.detail == "running, but nothing was stored for 95 min (limit 90 min)"

    only = type(late)(checks=[stalled], checked_at=late.checked_at)
    assert notify_health_change(only, Recorder(), state)
    much_later = NOW + timedelta(minutes=200)
    later = _checks(check(much_later))["backfill_stalled"]
    again = type(late)(checks=[later], checked_at=much_later)
    assert not notify_health_change(again, Recorder(), state)
    assert len(sent) == 1

    run_health(
        state, lake_trending, [], settings.production.health, now=much_later, settings=settings
    )
    assert list_halts(state) == []

    writer.end()
    assert _checks(check(NOW + timedelta(days=1)))["backfill_stalled"].ok


def test_waiting_for_the_budget_reset_is_not_a_stall(state, lake_trending, settings):
    writer = PulseWriter(settings.state.path, clock=lambda: NOW)
    writer.start()
    writer.waiting(NOW + timedelta(hours=12))
    report = check_health(
        state,
        lake_trending,
        [],
        settings.production.health,
        now=NOW + timedelta(hours=11),
        settings=settings,
    )
    assert _checks(report)["backfill_stalled"].ok


# ---- the scheduled data jobs ------------------------------------------------------------


def test_each_data_job_shows_the_age_of_its_last_success(state, lake_trending, settings):
    _run(state, "ingest_prices", "succeeded", NOW - timedelta(hours=14))
    _run(state, "ingest_metadata", "succeeded", NOW - timedelta(days=9))
    _run(state, "ingest_borrow", "skipped", NOW - timedelta(hours=1))
    _run(state, "calendars_refresh", "succeeded", NOW - timedelta(days=1))
    _run(state, "calendars_refresh", "failed", NOW - timedelta(hours=2))
    report = check_health(
        state, lake_trending, [], settings.production.health, now=NOW, settings=settings
    )
    checks = _checks(report)
    assert checks["data_job:ingest_prices"].ok
    assert checks["data_job:ingest_prices"].detail == "last success 2026-04-02 22:00 UTC (14h old)"
    old = checks["data_job:ingest_metadata"]
    assert not old.ok and old.warning and "(9d old, max 4d)" in old.detail
    assert checks["data_job:ingest_borrow"].ok
    failed = checks["data_job:calendars_refresh"]
    assert not failed.ok and failed.warning and "the newest run failed" in failed.detail
    assert checks["data_job:universes_refresh"].detail == "not run yet"
    # switched off by default, so nobody waits for it
    assert "data_job:backfill_topup" not in checks
    # warnings only: the watchdog alerts, freshness halts
    assert not [c for c in report.failures if c.name.startswith("data_job")]


def test_data_job_ages_lead_with_prices(state, settings):
    _run(state, "ingest_prices", "succeeded", NOW)
    ages = data_job_ages(state, settings.scheduler)
    assert [a.title for a in ages][:3] == [
        "Prices",
        "Splits, dividends and company details",
        "Universes",
    ]
    assert ages[0].last_success_at == NOW
    assert ages[1].last_success_at is None and ages[1].age(NOW) is None
