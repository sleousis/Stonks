"""Delivery rules that keep alerts calm and visible: burst summaries
(REQ-NOTIF-ROUTE-12), urgency order (REQ-NOTIF-DELIV-8), channel pacing
(REQ-NOTIF-DELIV-10), expiry after an outage (REQ-NOTIF-DELIV-13), the
person's own delivery list (REQ-NOTIF-DELIV-14), no backlog after a
re-enable (REQ-NOTIF-ROLE-6) and the stalled-delivery alert
(REQ-NOTIF-OPS-3)."""

from __future__ import annotations

from datetime import timedelta

import pytest

from stonks.accounts import Scope, UserRepository
from stonks.config import HealthConfig
from stonks.notify.bridge import OutboxNotifier
from stonks.notify.channels import DeliveryResult
from stonks.notify.events import Audience, Event
from stonks.notify.history import deliveries
from stonks.notify.router import NotificationRouter, iso
from stonks.notify.settings import OutboxSettings
from stonks.notify.worker import BURST_HELD, EXPIRED_NOTE_KEY, DeliveryWorker
from stonks.production.health import _deliveries, check_health, notify_health_change

from .fakes import FakeChannel

SETTINGS = OutboxSettings(max_attempts=3, backoff_base_seconds=30, backoff_max_seconds=600)


@pytest.fixture
def channel():
    return FakeChannel("webhook", default_enabled=True)


@pytest.fixture
def router(state, clock, channel):
    return NotificationRouter(state, {"webhook": channel}, SETTINGS, clock=clock)


@pytest.fixture
def worker(state, clock, channel):
    return DeliveryWorker(state, {"webhook": channel}, SETTINGS, clock=clock)


@pytest.fixture
def alice(users):
    return users["alice"].id


def _event(user_id, n=0, **kw):
    base = {"category": "price_alert", "title": f"Alert {n}", "body": "moved"}
    base.update(kw)
    return Event(audience=Audience.users(user_id), **base)


def _rows(state):
    return [dict(r) for r in state.sql("SELECT * FROM notification_deliveries ORDER BY id")]


# ---- REQ-NOTIF-ROUTE-12 -----------------------------------------------------------------


def test_a_burst_goes_out_as_one_summary_and_every_event_keeps_its_feed_row(
    state, router, worker, channel, alice, clock
):
    for n in range(8):
        router.publish(_event(alice, n))
    stats = worker.run_once()
    assert stats.sent == 5 and stats.held == 3
    assert [m.title for m, _ in channel.sent] == [f"Alert {n}" for n in range(5)]
    held = [r for r in _rows(state) if r["status"] == "deferred"]
    assert len(held) == 3 and {r["last_error"] for r in held} == {BURST_HELD}
    assert {r["next_attempt_at"] for r in held} == {iso(clock() + timedelta(minutes=10))}
    feed = state.sql("SELECT COUNT(*) AS n FROM alerts WHERE user_id = ?", [alice])
    assert feed[0]["n"] == 8

    # More of the same burst wait for the same summary.
    clock.now += timedelta(minutes=2)
    router.publish(_event(alice, 8))
    assert worker.run_once().held == 1
    clock.now += timedelta(minutes=8)
    assert worker.run_once().sent == 4
    summary, _ = channel.sent[-1]
    assert len(channel.sent) == 6
    assert summary.title == "4 more notifications" and summary.digest_count == 4
    assert summary.covers == ("price_alert",)
    assert all(r["status"] == "sent" for r in _rows(state))


def test_a_burst_counts_per_category_and_never_holds_high_urgency(
    state, router, worker, channel, alice, clock
):
    for n in range(5):
        router.publish(_event(alice, n))
    router.publish(_event(alice, 5, category="screen_alert"))
    router.publish(_event(alice, 6, category="system", urgency="high"))
    for n in range(7, 9):
        router.publish(_event(alice, n, category="system", urgency="high"))
    assert worker.run_once().held == 0
    assert len(channel.sent) == 9
    # A burst older than the window is over: the next one goes at once.
    clock.now += timedelta(minutes=11)
    router.publish(_event(alice, 9))
    assert worker.run_once().sent == 1


# ---- REQ-NOTIF-DELIV-8 ------------------------------------------------------------------


def test_high_urgency_is_claimed_and_sent_before_normal_and_low(state, clock, channel, users):
    settings = OutboxSettings(batch_size=2)
    router = NotificationRouter(state, {"webhook": channel}, settings, clock=clock)
    worker = DeliveryWorker(state, {"webhook": channel}, settings, clock=clock)
    alice, bob = users["alice"].id, users["bob"].id
    router.publish(_event(alice, 1, category="event_alert", urgency="low"))
    router.publish(_event(bob, 2, category="price_alert"))
    router.publish(_event(alice, 3, category="system", urgency="high"))
    worker.run_once()
    assert [m.title for m, _ in channel.sent] == ["Alert 3", "Alert 2"]
    worker.run_once()
    assert [m.title for m, _ in channel.sent][-1] == "Alert 1"


# ---- REQ-NOTIF-DELIV-10 (the worker side; the pacer has unit tests) ---------------------


def test_a_paced_send_goes_back_to_the_outbox_with_no_attempt_counted(
    state, router, worker, channel, alice, clock
):
    router.publish(_event(alice))
    channel.outcomes.append(DeliveryResult.later(0.3))
    stats = worker.run_once()
    assert stats.paced == 1 and stats.sent == 0
    [row] = _rows(state)
    assert row["status"] == "pending" and row["attempts"] == 0
    assert row["next_attempt_at"] == iso(clock() + timedelta(seconds=1))
    assert worker.run_once().sent == 0  # not due yet
    clock.now += timedelta(seconds=1)
    assert worker.run_once().sent == 1
    assert _rows(state)[0]["attempts"] == 1


def test_a_pass_from_the_shell_waits_out_the_pace(state, router, worker, channel, alice, clock):
    """Cron runs one pass a minute, so rows the pace put back go in this one."""
    router.publish(_event(alice))
    channel.outcomes += [DeliveryResult.later(0.3), DeliveryResult.later(0.3)]
    waits: list[float] = []

    def sleep(seconds: float) -> None:
        waits.append(seconds)
        clock.now += timedelta(seconds=seconds)

    stats = worker.run_paced(45, sleep=sleep)
    assert (stats.sent, stats.paced) == (1, 0) and waits == [1.0, 1.0]
    # It gives up in time for the next run.
    router.publish(_event(alice, 1))
    channel.outcomes += [DeliveryResult.later(0.3)] * 5
    assert worker.run_paced(2, sleep=sleep).paced == 1 and len(waits) == 4


# ---- REQ-NOTIF-DELIV-13 -----------------------------------------------------------------


def test_after_an_outage_old_rows_expire_at_once_with_one_feed_note_each(
    state, router, channel, alice, users, clock
):
    bob = users["bob"].id
    for n in range(30):
        router.publish(_event(alice, n, dedupe_key=f"k{n}"))
    router.publish(_event(bob, 99))
    router.publish(_event(alice, 100, category="event_alert"))  # 24 h: still worth sending
    clock.now += timedelta(hours=13)  # the worker was down past the 12 h price alert TTL
    small = OutboxSettings(batch_size=5)
    worker = DeliveryWorker(state, {"webhook": channel}, small, clock=clock)
    stats = worker.run_once()
    assert stats.expired == 31
    assert [m.title for m, _ in channel.sent] == ["Alert 100"]
    expired = [r for r in _rows(state) if r["status"] == "expired"]
    assert len(expired) == 31
    notes = state.sql(
        "SELECT user_id, title, message, level, category FROM alerts WHERE dedupe_key = ?"
        " ORDER BY user_id",
        [EXPIRED_NOTE_KEY],
    )
    by_user = {r["user_id"]: dict(r) for r in notes}
    assert set(by_user) == {alice, bob}
    assert by_user[alice]["message"].startswith(
        "30 notifications were not delivered while delivery was down."
    )
    assert by_user[bob]["message"].startswith(
        "1 notification was not delivered while delivery was down."
    )
    assert by_user[alice]["category"] == "system" and by_user[alice]["level"] == "warning"
    # the note is feed only: nothing new goes out for it
    assert not [r for r in _rows(state) if r["status"] == "pending"]

    # More expiries while the note is unread update it, never repeat it.
    router.publish(_event(alice, 200))
    clock.now += timedelta(hours=13)
    worker.run_once()
    notes = state.sql(
        "SELECT message FROM alerts WHERE dedupe_key = ? AND user_id = ?",
        [EXPIRED_NOTE_KEY, alice],
    )
    assert len(notes) == 1 and notes[0]["message"].startswith("31 notifications were")


def test_a_disabled_persons_old_rows_are_cancelled_not_noted(state, router, worker, alice, clock):
    router.publish(_event(alice))
    state.execute("UPDATE users SET status = 'disabled' WHERE id = ?", [alice])
    clock.now += timedelta(hours=13)
    stats = worker.run_once()
    assert stats.expired == 0 and stats.cancelled == 1
    assert not state.sql("SELECT 1 FROM alerts WHERE dedupe_key = ?", [EXPIRED_NOTE_KEY])


# ---- REQ-NOTIF-DELIV-14 -----------------------------------------------------------------


def test_a_person_lists_their_own_deliveries_with_status_and_reason(
    state, router, worker, channel, alice, users, clock
):
    router.publish(_event(alice, 1))
    router.publish(_event(alice, 2))
    router.publish(_event(users["bob"].id, 3))
    channel.outcomes.extend([DeliveryResult.sent(), DeliveryResult.retry("secret host x")])
    worker.run_once()
    mine = deliveries(state, Scope.for_user(users["alice"]), now=clock())
    assert [(d.title, d.status, d.attempts) for d in mine] == [
        ("Alert 2", "failed", 1),
        ("Alert 1", "sent", 1),
    ]
    failed, sent = mine
    assert sent.sent_at == iso(clock()) and sent.ended_at == iso(clock()) and sent.reason is None
    assert failed.ended_at is None and failed.channel == "webhook"
    assert failed.reason == "The channel did not take it yet. It tries again."
    assert "secret" not in str(mine)  # the channel's error stays on the server
    # older than 30 days drops off the list
    clock.now += timedelta(days=31)
    assert deliveries(state, Scope.for_user(users["alice"]), now=clock()) == []


# ---- REQ-NOTIF-ROLE-6 -------------------------------------------------------------------


def test_a_person_who_comes_back_gets_no_backlog(state, router, worker, channel, alice, clock):
    for n in range(3):
        router.publish(_event(alice, n))
    repo = UserRepository(state)
    repo.set_status(alice, "disabled", actor="test")
    assert {r["status"] for r in _rows(state)} == {"cancelled"}
    # A row put back while disabled (a restore, a second process) goes too.
    state.execute("UPDATE notification_deliveries SET status = 'pending'")
    repo.set_status(alice, "active", actor="test")
    assert worker.run_once().total == 0
    assert channel.sent == []
    assert state.sql("SELECT COUNT(*) AS n FROM alerts WHERE user_id = ?", [alice])[0]["n"] == 3
    router.publish(_event(alice, 9))
    assert worker.run_once().sent == 1


# ---- REQ-NOTIF-OPS-3 --------------------------------------------------------------------


def _checks(state, clock):
    return {c.name: c for c in _deliveries(state, HealthConfig(), clock())}


def test_no_delivery_for_30_minutes_while_rows_are_due_alerts_the_admins(
    state, router, worker, channel, alice, users, clock, tmp_path
):
    router.publish(_event(alice, 1))
    worker.run_once()  # one success
    router.publish(_event(alice, 2))
    channel.outcomes.extend([DeliveryResult.retry("503")] * 5)
    worker.run_once()
    clock.now += timedelta(minutes=29)
    assert _checks(state, clock)["notification_stalled"].ok
    clock.now += timedelta(minutes=2)
    stalled = _checks(state, clock)["notification_stalled"]
    assert not stalled.ok and not stalled.warning
    assert stalled.detail == "nothing delivered for 30 min while 1 notification waited"

    # A failing check sends a system alert to every admin through the outbox.
    report = check_health(state, None, [], HealthConfig(), clock())
    assert "notification_stalled" in [c.name for c in report.failures]
    notifier = OutboxNotifier(state.path, {"webhook": channel}, SETTINGS)
    assert notify_health_change(report, notifier, state)
    admin = users["admin"].id
    [row] = state.sql(
        "SELECT category, level, title FROM notification_outbox WHERE user_id = ?", [admin]
    )
    assert row["category"] == "system" and row["level"] == "error"

    # Once something goes out again the check passes.
    channel.outcomes.clear()
    clock.now += timedelta(minutes=5)
    worker.run_once()
    assert _checks(state, clock)["notification_stalled"].ok


def test_quiet_hours_and_an_idle_outbox_are_not_a_stall(state, router, alice, clock):
    assert _checks(state, clock)["notification_stalled"].ok
    router.publish(_event(alice))
    state.execute(
        "UPDATE notification_deliveries SET status = 'deferred', deferred = 1, next_attempt_at = ?",
        [iso(clock() + timedelta(hours=8))],
    )
    clock.now += timedelta(hours=2)
    assert _checks(state, clock)["notification_stalled"].ok
