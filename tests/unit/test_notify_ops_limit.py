"""Ops alerts are rate limited per channel (REQ-OPS-HLT-15): the same
problem at most once an hour, and a burst of more than 10 in 10 minutes
folded into one summary. The alerts feed still records every one."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from stonks.config import NotifyConfig, OpsAlertLimitConfig
from stonks.notify import Notification, Notifier, build_notifier
from stonks.notify.base import CompositeNotifier
from stonks.notify.ops_limit import OpsAlertLimiter, forget_problem
from stonks.production.health import HealthCheck, HealthReport, notify_health_change
from stonks.store.state import SqliteState

T0 = datetime(2026, 12, 18, 9, 0, tzinfo=UTC)


class Recorder(Notifier):
    rate_limited = True

    def __init__(self, channel: str = "webhook") -> None:
        self.channel = channel
        self.sent: list[Notification] = []

    def _send(self, notification: Notification) -> None:
        self.sent.append(notification)


class Feed(Recorder):
    """Like the alerts table: never limited."""

    rate_limited = False


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def path(tmp_path):
    p = tmp_path / "state.sqlite"
    with SqliteState(p) as s:
        s.migrate()
    return p


def _n(title: str = "scheduled job ingest failed", message: str = "vendor 503") -> Notification:
    return Notification(level="error", title=title, message=message)


def _setup(path, clock, *children):
    limiter = OpsAlertLimiter(path, OpsAlertLimitConfig(), clock=clock)
    return CompositeNotifier(list(children), limiter=limiter)


def test_the_same_problem_alerts_once_an_hour_per_channel(path):
    clock = Clock()
    hook, push, feed = Recorder("webhook"), Recorder("outbox"), Feed("store")
    notifier = _setup(path, clock, hook, push, feed)
    notifier.notify(_n())
    clock.now += timedelta(minutes=30)
    notifier.notify(_n())
    assert len(hook.sent) == len(push.sent) == 1
    assert len(feed.sent) == 2  # the feed keeps every alert
    clock.now += timedelta(minutes=31)
    notifier.notify(_n())
    assert len(hook.sent) == 2


def test_a_different_problem_is_not_held_back(path):
    hook = Recorder()
    notifier = _setup(path, Clock(), hook)
    notifier.notify(_n(message="vendor 503"))
    notifier.notify(_n(message="disk full"))
    assert len(hook.sent) == 2


def test_a_health_problem_that_comes_back_after_the_all_clear_alerts_again(path):
    """The system stops trading on a failed health run. When the checks pass
    and fail the same way half an hour later, trading is stopped again and
    the admin hears it at once, not up to a day later."""
    clock = Clock()
    hook = Recorder()
    notifier = _setup(path, clock, hook)
    with SqliteState(path) as state:

        def run(ok: bool) -> None:
            check = HealthCheck(name="lake", ok=ok, detail="the lake file is locked")
            report = HealthReport(checks=[check], checked_at=clock.now)
            notify_health_change(report, notifier, state)
            clock.now += timedelta(minutes=15)

        for ok in (False, False, True, False, True):
            run(ok)
    titles = [n.title for n in hook.sent]
    assert titles.count("stonks health check failed") == 2
    with SqliteState(path) as state:  # every send still counts towards a burst
        rows = state.sql("SELECT outcome FROM ops_alert_sends WHERE outcome = 'sent'")
    assert len(rows) == len(hook.sent)


def test_forgetting_one_problem_leaves_the_others_held(path):
    hook = Recorder()
    notifier = _setup(path, Clock(), hook)
    notifier.notify(_n("lake locked"))
    notifier.notify(_n("disk full"))
    with SqliteState(path) as state:
        forget_problem(state, "lake locked")
    notifier.notify(_n("lake locked"))
    notifier.notify(_n("disk full"))
    assert [n.title for n in hook.sent] == ["lake locked", "disk full", "lake locked"]


def test_a_burst_is_folded_into_one_summary(path):
    clock = Clock()
    hook = Recorder()
    notifier = _setup(path, clock, hook)
    for i in range(15):
        notifier.notify(_n(title=f"scheduled job job{i} failed"))
        clock.now += timedelta(seconds=20)
    assert len(hook.sent) == 11
    summary = hook.sent[-1]
    assert summary.title == "Many ops alerts at once"
    assert "Health page" in summary.message
    # once the burst is over, alerts flow again
    clock.now += timedelta(minutes=11)
    notifier.notify(_n(title="scheduled job late failed"))
    assert hook.sent[-1].title == "scheduled job late failed"


def test_an_unreadable_store_lets_the_alert_through(tmp_path):
    hook = Recorder()
    limiter = OpsAlertLimiter(tmp_path / "missing" / "state.sqlite", OpsAlertLimitConfig())
    CompositeNotifier([hook], limiter=limiter).notify(_n())
    assert len(hook.sent) == 1


def test_the_built_notifier_limits_its_sending_backends(path):
    notifier = build_notifier(NotifyConfig(backends=["store", "outbox"]), state_path=path)
    assert notifier.limiter is not None

    def counts() -> tuple[int, int]:
        with SqliteState(path) as s:
            feed = len(s.sql("SELECT id FROM alerts"))
            return feed, len(s.sql("SELECT id FROM notification_outbox"))

    feed, outbox = counts()
    for _ in range(3):
        notifier.notify(_n())
    after_feed, after_outbox = counts()
    assert after_outbox == outbox + 1  # one admin, one copy
    assert after_feed >= feed + 3  # the feed has every alert


def test_the_limit_can_be_turned_off(path):
    cfg = NotifyConfig(backends=["outbox"], ops_limit=OpsAlertLimitConfig(enabled=False))
    assert build_notifier(cfg, state_path=path).limiter is None
