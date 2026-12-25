"""The app side of platform alerts: warnings from the monitor reach the
admins once per episode, a clear is told only after a sent warning,
criticals are left to the status page, and nothing goes out mid-deploy."""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta

import pytest

from stonks.config import Settings
from stonks.notify.router import NotificationRouter
from stonks.platform_alerts.job import run_job
from stonks.platform_alerts.service import (
    MonitorUnavailable,
    backup_event,
    fetch_alerts,
    parse_alerts,
    run_pass,
)
from stonks.platform_alerts.settings import PlatformAlertsSettings
from stonks.platform_monitor.alerts import Flag
from stonks.platform_monitor.collector import Collector
from stonks.platform_monitor.server import MonitorServer
from stonks.platform_monitor.settings import MonitorSettings

NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
TOKEN = "monitor-token-" + "y" * 20


def _row(key, level="warning", since="2026-12-08T11:00:00+00:00", **kw):
    return {
        "key": key,
        "kind": key.split(":")[0],
        "level": level,
        "title": "The server is low on memory",
        "body": "Little memory has been free.",
        "since": since,
    } | kw


def _alerts(active=(), cleared=(), updating=False):
    return parse_alerts({"updating": updating, "active": list(active), "cleared": list(cleared)})


# ---- parsing -----------------------------------------------------------------------------


def test_an_answer_without_an_alert_list_is_refused():
    with pytest.raises(MonitorUnavailable):
        parse_alerts({"components": {}})


def test_unreadable_rows_are_dropped():
    alerts = _alerts([_row("host_ram_low"), {"key": "x"}, "junk"])
    assert [a.key for a in alerts.active] == ["host_ram_low"]


# ---- one pass -----------------------------------------------------------------------------


def test_warnings_go_to_admins_and_criticals_do_not():
    sent = []
    result = run_pass(
        _alerts([_row("host_ram_low"), _row("disk_full:c", level="critical")]),
        sent.append,
        lambda key: False,
    )
    assert [e.dedupe_key for e in sent] == ["platform:host_ram_low:2026-12-08T11:00:00+00:00"]
    event = sent[0]
    assert event.audience.kind == "admins"
    assert event.level == "warning"
    assert event.category == "system"
    assert event.deep_link == "/health"
    assert result.warnings == 1 and result.criticals == 1


def test_a_warning_says_nothing_was_stopped_and_links_its_runbook():
    """REQ-OPS-HLT-12: what broke, what was done, the runbook."""
    sent = []
    run_pass(_alerts([_row("disk_low:c"), _row("gpu_hot")]), sent.append, lambda key: False)
    disk, gpu = sent
    assert "Nothing was stopped." in disk.body
    assert "docs/runbooks/disk-full.md" in disk.body
    assert "docs/runbooks/health-check-failed.md" in gpu.body


def test_nothing_is_sent_while_the_deployer_updates():
    sent = []
    result = run_pass(
        _alerts([_row("host_ram_low")], [_row("disk_low:c", cleared_at="x")], updating=True),
        sent.append,
        lambda key: True,
        backup=backup_event(NOW - timedelta(hours=40), NOW, 26),
    )
    assert sent == []
    assert result.status == "updating"


def test_a_clear_is_told_only_when_the_warning_went_out():
    sent = []
    told = {"platform:disk_low:c:2026-12-08T11:00:00+00:00"}
    run_pass(
        _alerts(
            cleared=[
                _row("disk_low:c", cleared_at="2026-12-08T11:30:00+00:00"),
                _row("vram_high", cleared_at="2026-12-08T11:30:00+00:00"),
                _row("disk_full:c", level="critical", cleared_at="2026-12-08T11:30:00+00:00"),
            ]
        ),
        sent.append,
        told.__contains__,
    )
    assert [e.dedupe_key for e in sent] == ["platform:disk_low:c:2026-12-08T11:00:00+00:00:cleared"]
    assert sent[0].level == "info"
    assert sent[0].title.startswith("Back to normal")


def test_a_failed_send_never_raises():
    def boom(event):
        raise RuntimeError("smtp down")

    result = run_pass(_alerts([_row("host_ram_low")]), boom, lambda key: False)
    assert result.sent == []


def test_a_stale_backup_is_a_warning_once_per_backup():
    newest = NOW - timedelta(hours=30)
    event = backup_event(newest, NOW, 26)
    assert event is not None and event.level == "warning"
    assert event.dedupe_key == f"platform:backup_late:{newest.isoformat()}"
    assert backup_event(NOW - timedelta(hours=2), NOW, 26) is None
    assert backup_event(None, NOW, 26) is None


# ---- the job -------------------------------------------------------------------------------


def _settings(tmp_path, **alerts):
    settings = Settings()
    settings.state.path = tmp_path / "state.sqlite"
    settings.platform_alerts = PlatformAlertsSettings(**alerts)
    settings.backup.dir = tmp_path / "backups"
    return settings


def test_the_job_skips_without_a_token_or_when_off(tmp_path):
    settings = _settings(tmp_path)
    assert run_job(settings, NOW, environ={}) == ("skipped", {"reason": "no_monitor_token"})
    off = _settings(tmp_path, enabled=False)
    assert run_job(off, NOW, environ={"STONKS_MONITOR_TOKEN": TOKEN})[1] == {"reason": "off"}


def test_the_job_skips_when_the_monitor_is_silent(tmp_path):
    def silent(cfg, token):
        raise MonitorUnavailable("the monitor did not answer (ConnectError)")

    status, detail = run_job(
        _settings(tmp_path), NOW, fetch=silent, environ={"STONKS_MONITOR_TOKEN": TOKEN}
    )
    assert (status, detail) == ("skipped", {"reason": "monitor_unavailable"})


def test_the_job_tells_each_admin_once_then_the_clear(tmp_path, state):
    state.execute(
        "INSERT INTO users (id, email, display_name, role, kind, created_at)"
        " VALUES ('u_admin', 'a@example.com', 'A', 'admin', 'human', ?)",
        [NOW.isoformat()],
    )
    state.execute(
        "INSERT INTO users (id, email, display_name, role, kind, created_at)"
        " VALUES ('u_trader', 't@example.com', 'T', 'trader', 'human', ?)",
        [NOW.isoformat()],
    )
    settings = _settings(tmp_path)
    settings.state.path = state._path
    router = NotificationRouter(state, {})
    env = {"STONKS_MONITOR_TOKEN": TOKEN}
    answer = {"body": _alerts([_row("host_ram_low")])}

    def fetch(cfg, token):
        assert token == TOKEN
        return answer["body"]

    for _ in range(3):  # every 5 minutes, the same episode
        status, detail = run_job(settings, NOW, fetch=fetch, environ=env, publish=router.publish)
        assert status == "succeeded"
    admins = {r["id"] for r in state.sql("SELECT id FROM users WHERE role = 'admin'")}
    assert "u_admin" in admins
    rows = state.sql("SELECT user_id, title, level FROM notification_outbox ORDER BY id")
    # one warning per admin, none to the trader, never repeated
    assert sorted(r["user_id"] for r in rows) == sorted(admins)
    assert {r["level"] for r in rows} == {"warning"}

    answer["body"] = _alerts(cleared=[_row("host_ram_low", cleared_at="2026-12-08T11:40:00+00:00")])
    run_job(settings, NOW, fetch=fetch, environ=env, publish=router.publish)
    run_job(settings, NOW, fetch=fetch, environ=env, publish=router.publish)
    rows = state.sql("SELECT level FROM notification_outbox WHERE user_id = 'u_admin' ORDER BY id")
    assert [r["level"] for r in rows] == ["warning", "info"]


# ---- the contract with the real monitor -----------------------------------------------------


def test_the_app_reads_the_real_monitors_alerts_route(tmp_path):
    settings = MonitorSettings(home=tmp_path / "home", gpu="off")
    collector = Collector(settings, [])
    collector.alerts.update([Flag("host_ram_low"), Flag("disk_full", "c")], NOW.timestamp())
    collector.alerts.update([Flag("disk_full", "c")], NOW.timestamp() + 60)
    server = MonitorServer(("127.0.0.1", 0), collector, TOKEN, None)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}"
        alerts = fetch_alerts(PlatformAlertsSettings(monitor_url=url), TOKEN)
        assert [(a.key, a.level) for a in alerts.active] == [("disk_full:c", "critical")]
        assert [(a.key, a.level) for a in alerts.cleared] == [("host_ram_low", "warning")]
        assert alerts.cleared[0].cleared_at is not None
        with pytest.raises(MonitorUnavailable) as refused:
            fetch_alerts(PlatformAlertsSettings(monitor_url=url), "wrong-token-" + "z" * 20)
        assert "401" in str(refused.value) and "z" * 20 not in str(refused.value)
    finally:
        server.shutdown()
        server.server_close()
        collector.stop()
