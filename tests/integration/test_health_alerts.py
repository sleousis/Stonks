"""Health alerts send on a change, not on every run: a new or changed set
of failing checks alerts, the same set reminds at most once a day, and a
clear sends one "recovered" message (REQ-OPS-HLT-16, REQ-OPS-HLT-21)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from stonks.notify import Notification, Notifier
from stonks.production.health import HealthCheck, HealthReport, notify_health_change

T0 = datetime(2026, 12, 8, 0, 0, tzinfo=UTC)


class Recorder(Notifier):
    def __init__(self) -> None:
        self.sent: list[Notification] = []

    def _send(self, notification: Notification) -> None:
        self.sent.append(notification)


def _report(at: datetime, *failing: tuple[str, str]) -> HealthReport:
    checks = [HealthCheck("stuck_ticks", True, "none")]
    checks += [HealthCheck(name, False, detail) for name, detail in failing]
    return HealthReport(checks=checks, checked_at=at)


def test_first_failure_alerts_and_the_same_failure_stays_quiet(state):
    rec = Recorder()
    stale = ("freshness:AAPL.US", "latest bar 2026-12-01")
    assert notify_health_change(_report(T0, stale), rec, state)
    for hours in (4, 8, 12, 16, 20):
        assert not notify_health_change(_report(T0 + timedelta(hours=hours), stale), rec, state)
    [n] = rec.sent
    assert n.level == "error" and n.title == "stonks health check failed"
    assert n.fields["failed_checks"] == ["freshness:AAPL.US"]


def test_the_same_failure_reminds_once_a_day(state):
    rec = Recorder()
    stale = ("freshness:AAPL.US", "latest bar 2026-12-01")
    notify_health_change(_report(T0, stale), rec, state)
    assert notify_health_change(_report(T0 + timedelta(hours=24), stale), rec, state)
    assert not notify_health_change(_report(T0 + timedelta(hours=28), stale), rec, state)
    assert len(rec.sent) == 2
    assert rec.sent[1].fields["reminder"] is True


def test_a_changed_failure_alerts_again(state):
    rec = Recorder()
    notify_health_change(_report(T0, ("a", "x")), rec, state)
    assert notify_health_change(_report(T0 + timedelta(hours=4), ("a", "y")), rec, state)
    assert notify_health_change(
        _report(T0 + timedelta(hours=8), ("a", "y"), ("b", "z")), rec, state
    )
    assert len(rec.sent) == 3


def test_recovery_sends_one_info_message(state):
    rec = Recorder()
    notify_health_change(_report(T0, ("a", "x")), rec, state)
    assert notify_health_change(_report(T0 + timedelta(hours=4)), rec, state)
    assert not notify_health_change(_report(T0 + timedelta(hours=8)), rec, state)
    assert [n.level for n in rec.sent] == ["error", "info"]
    assert rec.sent[1].title == "stonks health check recovered"
    # a new failure after the recovery alerts at once
    assert notify_health_change(_report(T0 + timedelta(hours=9), ("a", "x")), rec, state)


def test_healthy_from_the_start_sends_nothing(state):
    rec = Recorder()
    assert not notify_health_change(_report(T0), rec, state)
    assert rec.sent == []


def test_a_warning_never_alerts(state):
    rec = Recorder()
    report = HealthReport(
        checks=[HealthCheck("signup_email", False, "no smtp", warning=True)], checked_at=T0
    )
    assert report.healthy and report.failures == []
    assert not notify_health_change(report, rec, state)
    assert rec.sent == []


def test_without_a_state_db_every_failure_alerts():
    rec = Recorder()
    notify_health_change(_report(T0, ("a", "x")), rec, None)
    notify_health_change(_report(T0 + timedelta(hours=4), ("a", "x")), rec, None)
    assert len(rec.sent) == 2


def test_the_alert_names_what_was_done_and_links_each_runbook(state):
    """REQ-OPS-HLT-12: what broke, what the system did, the runbook."""
    rec = Recorder()
    report = _report(
        T0,
        ("freshness:AAPL.US", "latest bar 2026-12-01"),
        ("disk_space", "3 GB free"),
    )
    assert notify_health_change(report, rec, state)
    [n] = rec.sent
    assert "freshness:AAPL.US: latest bar 2026-12-01" in n.message
    assert "Trading is stopped for everyone until the checks pass" in n.message
    assert "docs/runbooks/data-stale.md" in n.message
    assert "docs/runbooks/disk-full.md" in n.message
    assert n.fields["runbooks"] == ["docs/runbooks/data-stale.md", "docs/runbooks/disk-full.md"]
    assert n.fields["trading_stopped"] is True


def test_an_alert_that_stops_nothing_says_trading_goes_on(state):
    rec = Recorder()
    assert notify_health_change(_report(T0, ("notification_backlog", "3 waiting")), rec, state)
    [n] = rec.sent
    assert "Trading goes on" in n.message
    # a check without its own runbook gets the general one
    assert "docs/runbooks/health-check-failed.md" in n.message


def test_every_runbook_an_alert_names_exists():
    from pathlib import Path

    from stonks.platform_alerts import service as platform
    from stonks.production.health import RUNBOOKS, runbook_for

    root = Path(__file__).resolve().parents[2]
    named = {*RUNBOOKS.values(), runbook_for("anything_else")}
    named |= {*platform.RUNBOOKS.values(), platform.runbook_for("anything_else")}
    for path in named:
        assert (root / path).is_file(), path
