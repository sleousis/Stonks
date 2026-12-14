"""Delivery rules: expiry by category TTL on every channel (REQ-NOTIF-DELIV-7),
no amounts in what channels send (REQ-NOTIF-TRADE-7, REQ-QUAL-PRIV-9) and the
delivery state the health report shows (REQ-NOTIF-OPS-2)."""

from __future__ import annotations

import sqlite3
from datetime import timedelta

import pytest

from stonks.config import HealthConfig
from stonks.notify.channels import DeliveryResult
from stonks.notify.events import TTL_SECONDS, Audience, Event
from stonks.notify.heartbeat import BEAT_SECONDS, Heartbeat, read_delivery_status
from stonks.notify.prefs import PreferenceStore
from stonks.notify.router import NotificationRouter, iso
from stonks.notify.settings import OutboxSettings
from stonks.notify.worker import DeliveryWorker
from stonks.production.health import _deliveries

from .fakes import FakeChannel

SETTINGS = OutboxSettings(max_attempts=9, backoff_base_seconds=30, backoff_max_seconds=3600)


@pytest.fixture(params=["email", "webhook", "telegram"])
def channel(request):
    return FakeChannel(request.param, default_enabled=True)


@pytest.fixture
def alice(users):
    return users["alice"].id


@pytest.fixture
def router(state, clock, channel):
    return NotificationRouter(state, {channel.name: channel}, SETTINGS, clock=clock)


@pytest.fixture
def worker(state, clock, channel):
    return DeliveryWorker(state, {channel.name: channel}, SETTINGS, clock=clock)


def _event(user_id, **kw):
    base = {"category": "signal", "title": "Buy UP.US", "body": "At the next open"}
    return Event(audience=Audience.users(user_id), **(base | kw))


def _statuses(state):
    return [r["status"] for r in state.sql("SELECT status FROM notification_deliveries")]


# ---- REQ-NOTIF-DELIV-7 ---------------------------------------------------------------


def test_a_delivery_past_its_ttl_expires_on_every_channel(
    state, router, worker, channel, alice, clock
):
    router.publish(_event(alice))
    router.publish(_event(alice, category="order", title="Orders wait"))
    clock.now += timedelta(seconds=TTL_SECONDS["signal"])
    stats = worker.run_once()
    assert (stats.expired, stats.sent) == (1, 1)  # an order is worth 24 h
    assert [m.title for m, _ in channel.sent] == ["Orders wait"]
    assert _statuses(state) == ["expired", "sent"]
    assert worker.run_once().total == 0


def test_a_delivery_just_inside_its_ttl_goes_out_with_the_time_left(
    router, worker, channel, alice, clock
):
    router.publish(_event(alice))
    clock.now += timedelta(seconds=TTL_SECONDS["signal"] - 60)
    assert worker.run_once().sent == 1
    assert channel.sent[0][0].ttl_seconds == 60


def test_a_failing_delivery_stops_retrying_once_it_is_too_old(
    state, router, worker, channel, alice, clock
):
    router.publish(_event(alice))
    channel.outcomes.append(DeliveryResult.retry("503"))
    assert worker.run_once().retried == 1
    clock.now += timedelta(hours=13)
    assert worker.run_once().expired == 1
    assert len(channel.sent) == 1 and _statuses(state) == ["expired"]


def test_a_row_held_by_quiet_hours_expires_instead_of_joining_the_digest(
    state, router, worker, channel, alice, clock
):
    PreferenceStore(state).set_quiet_hours(alice, "08:00", "23:59", now=clock())
    router.publish(_event(alice))
    router.publish(_event(alice, category="order", title="Orders wait"))
    assert worker.run_once().deferred == 2
    clock.now += timedelta(hours=13)
    stats = worker.run_once()
    assert (stats.expired, stats.sent) == (1, 1)
    assert [m.title for m, _ in channel.sent] == ["Orders wait"]  # one left: no digest


# ---- REQ-NOTIF-TRADE-7, REQ-QUAL-PRIV-9 --------------------------------------------------


def test_no_amount_leaves_the_server_and_the_feed_keeps_it(state, router, worker, channel, alice):
    router.publish(
        _event(
            alice,
            category="risk",
            title="Trading stopped: day loss",
            body="Day loss 3.10% from 10123.00 reached the 3.00% limit. Lost $313.81.",
        )
    )
    worker.run_once()
    [(message, _)] = channel.sent
    assert "10123" not in message.body and "313" not in message.body
    assert "3.10%" in message.body and "3.00%" in message.body
    [row] = state.sql("SELECT message FROM alerts WHERE user_id = ?", [alice])
    assert "10123.00" in row["message"]


def test_market_prices_and_system_numbers_stay(router, worker, channel, alice):
    router.publish(_event(alice, category="price_alert", body="was 99.50, then 101.25"))
    router.publish(_event(alice, category="system", body="Changed max_day_loss from 0.03 to 0.05"))
    worker.run_once()
    assert [m.body for m, _ in channel.sent] == [
        "was 99.50, then 101.25",
        "Changed max_day_loss from 0.03 to 0.05",
    ]


# ---- REQ-NOTIF-OPS-2 --------------------------------------------------------------------


def _checks(state, clock):
    return {c.name: c for c in _deliveries(state, HealthConfig(), clock())}


def test_the_health_report_tells_what_waits_what_died_and_who_delivers(
    state, router, worker, channel, alice, clock
):
    quiet = _checks(state, clock)
    assert all(c.ok for c in quiet.values())
    assert quiet["notification_worker"].detail == "no delivery worker has run here yet"

    router.publish(_event(alice))
    clock.now += timedelta(minutes=6)
    stuck = _checks(state, clock)
    assert not stuck["notification_backlog"].ok and not stuck["notification_backlog"].warning
    assert stuck["notification_backlog"].detail == "1 notification(s) waiting over 5 min"
    assert not stuck["notification_worker"].ok and not stuck["notification_worker"].warning

    Heartbeat(state).beat(clock())
    channel.outcomes.append(DeliveryResult.dead("refused"))
    assert worker.run_once().dead == 1
    after = _checks(state, clock)
    assert after["notification_backlog"].ok and after["notification_worker"].ok
    assert not after["notification_dead"].ok and after["notification_dead"].warning
    assert after["notification_dead"].detail == f"given up in the last 24 h: {channel.name} 1"

    clock.now += timedelta(hours=25)
    later = _checks(state, clock)
    assert later["notification_dead"].ok
    # a stopped worker with nothing to send is only a warning
    assert not later["notification_worker"].ok and later["notification_worker"].warning


def test_a_retry_or_quiet_hours_row_waits_only_once_it_is_due(
    state, router, worker, channel, alice, clock
):
    router.publish(_event(alice))
    channel.outcomes.append(DeliveryResult.retry("503", 1800))
    worker.run_once()
    clock.now += timedelta(minutes=20)
    assert read_delivery_status(state, now=clock(), waiting_minutes=5).waiting == 0
    clock.now += timedelta(minutes=20)
    assert read_delivery_status(state, now=clock(), waiting_minutes=5).waiting == 1


def test_the_heartbeat_is_one_row_written_at_most_every_half_minute(state, clock):
    beat = Heartbeat(state)
    beat.beat(clock())
    first = clock()
    clock.now += timedelta(seconds=BEAT_SECONDS - 1)
    beat.beat(clock())
    [row] = state.sql("SELECT * FROM notification_heartbeat")
    assert row["last_pass_at"] == iso(first)
    clock.now += timedelta(seconds=1)
    beat.beat(clock())
    [row] = state.sql("SELECT * FROM notification_heartbeat")
    assert row["last_pass_at"] == iso(clock())


def test_a_heartbeat_that_cannot_be_written_never_raises(clock):
    class _Broken:
        def execute(self, *_a):
            raise sqlite3.OperationalError("locked")

    Heartbeat(_Broken()).beat(clock())  # type: ignore[arg-type]
