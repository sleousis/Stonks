"""Operational health checks (roadmap 2.5b)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from stonks.config import HealthConfig
from stonks.notify import Notification, Notifier
from stonks.production.health import check_health, notify_unhealthy
from stonks.store.state import SqliteState

# lake_trending's last bar is 2026-04-01 (a Wednesday).
NOW = datetime(2026, 4, 3, 12, 0, tzinfo=UTC)
UNIVERSE = ["UP.US", "FLAT.US"]


class Recorder(Notifier):
    def __init__(self) -> None:
        self.sent: list[Notification] = []

    def _send(self, notification: Notification) -> None:
        self.sent.append(notification)


def _by_name(report):
    return {c.name: c for c in report.checks}


def test_all_healthy(state, lake_trending):
    report = check_health(state, lake_trending, UNIVERSE, HealthConfig(), now=NOW)
    assert report.healthy, report.failures
    names = _by_name(report)
    assert names["freshness:UP.US"].ok
    assert names["stuck_ticks"].ok
    assert names["stuck_ingest_runs"].ok
    assert names["ingest_failures"].ok


def test_stale_bars_are_unhealthy(state, lake_trending):
    later = NOW + timedelta(days=10)
    report = check_health(state, lake_trending, UNIVERSE, HealthConfig(), now=later)
    assert not report.healthy
    check = _by_name(report)["freshness:UP.US"]
    assert not check.ok
    assert "2026-04-01" in check.detail


def test_ticker_without_bars_is_unhealthy(state, lake_trending):
    report = check_health(state, lake_trending, ["NOPE.US"], HealthConfig(), now=NOW)
    check = _by_name(report)["freshness:NOPE.US"]
    assert not check.ok
    assert "no daily bars" in check.detail


def test_freshness_threshold_is_configurable(state, lake_trending):
    """REQ-DATA-FRESH-4: the limit is missed sessions of the exchange. By
    Thursday noon a week on, Good Friday aside, three US sessions are late."""
    later = datetime(2026, 4, 9, 12, 0, tzinfo=UTC)
    allowed = HealthConfig(max_missed_sessions=3)
    report = check_health(state, lake_trending, UNIVERSE, allowed, now=later)
    assert _by_name(report)["freshness:UP.US"].ok
    strict = HealthConfig(max_missed_sessions=2)
    check = _by_name(check_health(state, lake_trending, UNIVERSE, strict, now=later))
    assert not check["freshness:UP.US"].ok
    assert "3 sessions missed" in check["freshness:UP.US"].detail


def test_a_missed_weekday_fails_before_four_days_are_up(state, lake_trending):
    """REQ-DATA-FRESH-4: the last bar is Wednesday 1 April. Thursday traded
    and never arrived, so it fails on Saturday, not on Monday the sixth."""
    ok = datetime(2026, 4, 3, 12, 0, tzinfo=UTC)
    late = datetime(2026, 4, 4, 12, 0, tzinfo=UTC)
    before = check_health(state, lake_trending, UNIVERSE, HealthConfig(), now=ok)
    assert _by_name(before)["freshness:UP.US"].ok
    after = check_health(state, lake_trending, UNIVERSE, HealthConfig(), now=late)
    assert not _by_name(after)["freshness:UP.US"].ok


def test_an_exchange_without_a_calendar_keeps_the_calendar_day_limit(state, lake_trending):
    lake_trending.sql(
        "INSERT INTO bars SELECT * REPLACE ('UP.NOWHERE' AS ticker) FROM bars WHERE ticker = 'UP.US'"
    )
    strict = HealthConfig(max_bar_age_days=1)
    check = _by_name(check_health(state, lake_trending, ["UP.NOWHERE"], strict, now=NOW))
    assert not check["freshness:UP.NOWHERE"].ok
    assert "2d old, max 1d" in check["freshness:UP.NOWHERE"].detail


def test_tick_stuck_in_running_is_unhealthy(state, lake_trending):
    old = (NOW - timedelta(minutes=90)).isoformat(timespec="seconds")
    recent = (NOW - timedelta(minutes=5)).isoformat(timespec="seconds")
    state.execute(
        "INSERT INTO tick_runs (id, started_at, status) VALUES ('t_old', ?, 'running')", [old]
    )
    state.execute(
        "INSERT INTO tick_runs (id, started_at, status) VALUES ('t_new', ?, 'running')", [recent]
    )
    report = check_health(state, lake_trending, UNIVERSE, HealthConfig(), now=NOW)
    check = _by_name(report)["stuck_ticks"]
    assert not check.ok
    assert "t_old" in check.detail
    assert "t_new" not in check.detail


def test_ingest_run_stuck_in_running_is_unhealthy(state, lake_trending):
    run_id = lake_trending.open_ingest_run("eodhd", "prices")
    lake_trending.sql(
        "UPDATE ingest_runs SET started_at = ?, heartbeat_at = ? WHERE id = ?",
        [NOW - timedelta(hours=5), NOW - timedelta(hours=5), run_id],
    )
    report = check_health(state, lake_trending, UNIVERSE, HealthConfig(), now=NOW)
    check = _by_name(report)["stuck_ingest_runs"]
    assert not check.ok
    assert str(run_id) in check.detail


def test_recent_ingest_failure_is_unhealthy_old_one_is_not(state, lake_trending):
    recent = lake_trending.open_ingest_run("eodhd", "prices")
    lake_trending.close_ingest_run(recent, 0, 2, "error", "boom")
    lake_trending.sql(
        "UPDATE ingest_runs SET started_at = ? WHERE id = ?", [NOW - timedelta(hours=2), recent]
    )
    old = lake_trending.open_ingest_run("eodhd", "prices")
    lake_trending.close_ingest_run(old, 0, 2, "error", "old boom")
    lake_trending.sql(
        "UPDATE ingest_runs SET started_at = ? WHERE id = ?", [NOW - timedelta(days=3), old]
    )
    report = check_health(state, lake_trending, UNIVERSE, HealthConfig(), now=NOW)
    check = _by_name(report)["ingest_failures"]
    assert not check.ok
    assert f"#{recent}" in check.detail
    assert f"#{old}" not in check.detail


def test_crashing_check_is_reported_unhealthy_not_raised(tmp_path, lake_trending):
    unmigrated = SqliteState(tmp_path / "empty.sqlite")
    try:
        report = check_health(unmigrated, lake_trending, UNIVERSE, HealthConfig(), now=NOW)
    finally:
        unmigrated.close()
    check = _by_name(report)["stuck_ticks"]
    assert not check.ok
    assert "error" in check.detail


def test_notify_unhealthy_sends_error_with_failures(state, lake_trending):
    later = NOW + timedelta(days=10)
    report = check_health(state, lake_trending, UNIVERSE, HealthConfig(), now=later)
    rec = Recorder()
    notify_unhealthy(report, rec)
    [n] = rec.sent
    assert n.level == "error"
    assert "freshness:UP.US" in n.fields["failed_checks"]


def test_notify_unhealthy_is_silent_when_healthy(state, lake_trending):
    report = check_health(state, lake_trending, UNIVERSE, HealthConfig(), now=NOW)
    rec = Recorder()
    notify_unhealthy(report, rec)
    assert rec.sent == []


def test_health_with_halts_opens_the_operational_halt_and_reports_it(state, lake_trending):
    from stonks.production.halts import active_halts, run_health

    later = NOW + timedelta(days=10)
    report = run_health(state, lake_trending, UNIVERSE, HealthConfig(), now=later)
    names = _by_name(report)
    assert not names["freshness:UP.US"].ok
    assert not names["risk_halts"].ok and "operational" in names["risk_halts"].detail
    [halt] = active_halts(state, later.date())
    assert (halt.kind, halt.scope) == ("operational", "global")

    healthy = run_health(state, lake_trending, UNIVERSE, HealthConfig(), now=NOW)
    assert healthy.healthy, healthy.failures
    assert _by_name(healthy)["risk_halts"].ok


@pytest.mark.parametrize(
    ("last_bar", "ok"),
    [
        # Friday 11/27 (early close) ingested: Monday morning is 3 days on
        ("2026-11-27", True),
        # Friday's ingest failed: Wednesday's bar is 5 days old on Monday
        ("2026-11-25", False),
    ],
)
def test_freshness_across_the_thanksgiving_weekend(state, tmp_path, last_bar, ok):
    """Thanksgiving Thursday is closed, so it is never missed. A
    Monday check passes on Friday's bar and fails when Friday is missing."""
    import pandas as pd

    from stonks.store.lake import DuckDBLake

    lake = DuckDBLake(tmp_path / "holiday.duckdb")
    lake.migrate()
    days = [d.date() for d in pd.bdate_range("2026-11-16", last_bar) if d.day != 26]
    lake.upsert_prices(
        pd.DataFrame(
            {
                "ticker": "AAPL.US",
                "date": days,
                "open": 1.0,
                "high": 1.0,
                "low": 1.0,
                "close": 1.0,
                "adj_close": 1.0,
                "volume": 10,
            }
        )
    )
    monday = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)
    config = HealthConfig()
    try:
        report = check_health(state, lake, ["AAPL.US"], config, now=monday)
    finally:
        lake.close()
    assert _by_name(report)["freshness:AAPL.US"].ok is ok


def test_offsite_backup_check_only_when_turned_on(state, lake_trending, tmp_path):
    """REQ-OPS-BAK-13: an off-machine copy older than 48 hours fails health,
    and never opens the operational halt."""
    import json

    from stonks.config import Settings
    from stonks.ops.config import OffsiteConfig
    from stonks.production.halts import OPERATIONAL_CHECKS

    settings = Settings()
    settings.backup = settings.backup.model_copy(update={"dir": tmp_path / "backups"})
    off = check_health(state, lake_trending, UNIVERSE, HealthConfig(), now=NOW, settings=settings)
    assert "offsite_backup" not in _by_name(off)

    settings.backup = settings.backup.model_copy(
        update={"offsite": OffsiteConfig(enabled=True, store="folder", path=tmp_path / "b")}
    )
    status = tmp_path / "backups" / "offsite" / "status.json"
    status.parent.mkdir(parents=True)
    newest = (NOW - timedelta(hours=50)).isoformat()
    status.write_text(json.dumps({"newest_id": "stonks-x", "newest_created_at": newest}))
    report = check_health(
        state, lake_trending, UNIVERSE, HealthConfig(), now=NOW, settings=settings
    )
    check = _by_name(report)["offsite_backup"]
    assert not check.ok and "50.0h old" in check.detail
    assert "offsite_backup" not in OPERATIONAL_CHECKS


# ---- free disk space (REQ-OPS-HLT-9) ------------------------------------------------


def _disk(monkeypatch, *, total: int, free: int) -> list:
    from stonks.ops import disk

    seen: list = []

    def fake(path):
        seen.append(path)
        return disk.DiskSpace(total=total, free=free)

    monkeypatch.setattr(disk, "disk_space", fake)
    return seen


def test_plenty_of_free_disk_space_is_healthy(state, lake_trending, monkeypatch):
    seen = _disk(monkeypatch, total=1000 * 10**9, free=400 * 10**9)
    report = check_health(state, lake_trending, UNIVERSE, HealthConfig(), now=NOW)
    check = _by_name(report)["disk_space"]
    assert check.ok, check.detail
    assert "400.0 GB free" in check.detail
    assert seen and str(seen[0]) == str(lake_trending.path.parent)


def test_under_15_percent_free_fails_the_report(state, lake_trending, monkeypatch):
    # 140 GB free is plenty of gigabytes, but only 14% of a 1 TB disk.
    _disk(monkeypatch, total=1000 * 10**9, free=140 * 10**9)
    report = check_health(state, lake_trending, UNIVERSE, HealthConfig(), now=NOW)
    check = _by_name(report)["disk_space"]
    assert not check.ok and not report.healthy
    assert "140.0 GB free of 1.0 TB (14%)" in check.detail
    assert "at least 15% and 20.0 GB" in check.detail


def test_under_20_gb_free_fails_the_report(state, lake_trending, monkeypatch):
    # 19 GB is 19% of a 100 GB disk: the percentage passes, the floor does not.
    _disk(monkeypatch, total=100 * 10**9, free=19 * 10**9)
    report = check_health(state, lake_trending, UNIVERSE, HealthConfig(), now=NOW)
    assert not _by_name(report)["disk_space"].ok


def test_disk_space_limits_are_configurable(state, lake_trending, monkeypatch):
    _disk(monkeypatch, total=100 * 10**9, free=19 * 10**9)
    config = HealthConfig(min_free_disk_pct=10, min_free_disk_gb=5)
    report = check_health(state, lake_trending, UNIVERSE, config, now=NOW)
    assert _by_name(report)["disk_space"].ok


def test_disk_space_never_opens_the_trading_halt():
    from stonks.production.halts import OPERATIONAL_CHECKS

    # A full disk fails the writes themselves; buys are not stopped for it.
    assert "disk_space" not in OPERATIONAL_CHECKS


def test_a_fresh_install_shows_no_data_yet_and_opens_no_halt(state, lake):
    """REQ-OPS-HLT-17: an empty lake and no trading run ever is not a wall
    of red: each ticker says "no data yet" with the next step, as a warning,
    and the operational halt stays shut."""
    from stonks.production.halts import list_halts, run_health

    report = run_health(state, lake, ["AAPL.US", "MSFT.US"], HealthConfig(), now=NOW)
    fresh = _by_name(report)["freshness:AAPL.US"]
    assert not fresh.ok and fresh.warning
    assert fresh.detail.startswith("no data yet")
    assert "first data update" in fresh.detail
    assert report.healthy, report.failures
    assert list_halts(state) == []


def test_missing_bars_after_a_trading_run_still_fail(state, lake):
    """Once a trading run happened, an empty lake is lost data, not a fresh install."""
    state.execute(
        "INSERT INTO tick_runs (id, started_at, status) VALUES ('t1', ?, 'ok')",
        [(NOW - timedelta(days=1)).isoformat()],
    )
    report = check_health(state, lake, ["AAPL.US"], HealthConfig(), now=NOW)
    check = _by_name(report)["freshness:AAPL.US"]
    assert not check.ok and not check.warning
    assert check.detail == "no daily bars"
