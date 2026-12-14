"""Mute a strategy for a day (REQ-NOTIF-TG-11) and send a dead delivery
again (REQ-NOTIF-OPS-7)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from stonks.accounts import AccountsError, NotFound
from stonks.notify import resend
from stonks.notify.channels import DeliveryResult
from stonks.notify.events import Audience, Event
from stonks.notify.mutes import MuteStore
from stonks.notify.prefs import PreferenceStore
from stonks.notify.router import NotificationRouter
from stonks.notify.settings import OutboxSettings
from stonks.notify.worker import DeliveryWorker

from .fakes import FakeChannel, FakePush, add_device


@pytest.fixture
def channels():
    return {"webpush": FakePush(), "email": FakeChannel("email")}


@pytest.fixture
def router(state, clock, channels):
    return NotificationRouter(state, channels, OutboxSettings(), clock=clock)


@pytest.fixture
def alice(state, users):
    add_device(state, users["alice"].id, "psh_1")
    return users["alice"].id


def _event(uid, **kw):
    base = {
        "category": "signal",
        "title": "Buy AAPL",
        "body": "Decided on 2026-01-05.",
        "audience": Audience.users(uid),
        "strategy_id": "momentum",
        "deep_link": "/strategies/momentum",
    }
    return Event(**{**base, **kw})


def _count(state):
    return state.sql("SELECT COUNT(*) FROM notification_deliveries")[0][0]


def test_a_muted_strategy_only_reaches_the_inbox_for_a_day(state, router, alice, clock):
    MuteStore(state).mute(alice, "momentum", until=clock.now + timedelta(days=1), now=clock.now)
    assert router.publish(_event(alice)).deliveries == 0
    assert state.sql("SELECT COUNT(*) FROM alerts WHERE user_id = ?", [alice])[0][0] == 1
    # Another strategy, and an urgent alert about this one, still come.
    assert router.publish(_event(alice, strategy_id="value")).deliveries == 1
    assert router.publish(_event(alice, urgency="high")).deliveries == 1
    clock.now += timedelta(days=1, seconds=1)
    assert router.publish(_event(alice)).deliveries == 1


def test_unmute_ends_it(state, router, alice, clock):
    store = MuteStore(state)
    store.mute(alice, "momentum", until=clock.now + timedelta(days=1), now=clock.now)
    store.unmute(alice, "momentum")
    assert router.publish(_event(alice)).deliveries == 1


def _kill(state, router, channels, clock, uid) -> int:
    channels["webpush"].outcomes.append(DeliveryResult.dead("HTTP 400"))
    router.publish(_event(uid))
    DeliveryWorker(state, channels, OutboxSettings(), clock=clock).run_once()
    return state.sql("SELECT id FROM notification_deliveries WHERE status = 'dead'")[-1]["id"]


def test_a_dead_delivery_is_listed_and_sent_again(
    state, router, channels, alice, alice_scope, clock
):
    dead = _kill(state, router, channels, clock, alice)
    (item,) = resend.failed_deliveries(state, alice_scope, now=clock.now)
    assert (item.id, item.channel, item.category) == (dead, "webpush", "signal")
    assert item.title.endswith("Buy AAPL")
    clock.now += timedelta(days=29)
    assert resend.resend(state, alice_scope, dead, channels, now=clock.now) == 1
    worker = DeliveryWorker(state, channels, OutboxSettings(), clock=clock)
    assert worker.run_once().sent == 1
    assert channels["webpush"].sent[-1][0].title == item.title
    # Opening it still marks the first feed row, and no second row was made.
    assert channels["webpush"].sent[-1][0].alert_id is not None
    assert state.sql("SELECT COUNT(*) FROM alerts WHERE user_id = ?", [alice])[0][0] == 1
    assert resend.failed_deliveries(state, alice_scope, now=clock.now) == []


def test_a_resend_hides_amounts_once_the_person_hides_them(
    state, router, channels, alice, alice_scope, clock
):
    dead = _kill(state, router, channels, clock, alice)
    state.execute("UPDATE notification_outbox SET body = 'Worth 12,345.67 now.'")
    PreferenceStore(state).set_hide_amounts(alice, True, now=clock.now)
    resend.resend(state, alice_scope, dead, channels, now=clock.now)
    body = state.sql("SELECT body FROM notification_outbox ORDER BY id DESC LIMIT 1")[0][0]
    assert "12,345" not in body


def test_after_thirty_days_it_is_gone(state, router, channels, alice, alice_scope, clock):
    dead = _kill(state, router, channels, clock, alice)
    later = clock.now + timedelta(days=31)
    assert resend.failed_deliveries(state, alice_scope, now=later) == []
    with pytest.raises(NotFound):
        resend.resend(state, alice_scope, dead, channels, now=later)


def test_one_resend_a_minute(state, router, channels, alice, alice_scope, clock):
    first = _kill(state, router, channels, clock, alice)
    second = _kill(state, router, channels, clock, alice)
    resend.resend(state, alice_scope, first, channels, now=clock.now)
    with pytest.raises(resend.TooSoon) as err:
        resend.resend(state, alice_scope, second, channels, now=clock.now + timedelta(seconds=20))
    assert err.value.retry_after == 40
    # A refused one stays in the list and goes out a minute later.
    assert resend.resend(
        state, alice_scope, second, channels, now=clock.now + timedelta(seconds=60)
    )


def test_another_persons_delivery_reads_as_missing(
    state, router, channels, alice, bob_scope, clock
):
    dead = _kill(state, router, channels, clock, alice)
    assert resend.failed_deliveries(state, bob_scope, now=clock.now) == []
    with pytest.raises(NotFound):
        resend.resend(state, bob_scope, dead, channels, now=clock.now)


def test_a_channel_with_no_target_left_says_so_and_costs_no_try(
    state, router, channels, alice, alice_scope, clock
):
    dead = _kill(state, router, channels, clock, alice)
    state.execute("UPDATE push_subscriptions SET revoked_at = ?", [clock.now.isoformat()])
    with pytest.raises(AccountsError, match="Push"):
        resend.resend(state, alice_scope, dead, channels, now=clock.now)
    add_device(state, alice, "psh_2")
    # The new device gets it: the old one is gone for good.
    assert resend.resend(state, alice_scope, dead, channels, now=clock.now) == 1


def test_mute_times_compare_in_utc(state, alice):
    now = datetime(2026, 1, 5, 12, tzinfo=UTC)
    store = MuteStore(state)
    store.mute(alice, "momentum", until=now + timedelta(days=1), now=now)
    assert store.muted_until(alice, "momentum", now=now) == now + timedelta(days=1)
    assert store.muted_until(alice, "momentum", now=now + timedelta(days=2)) is None
    assert store.muted_until(alice, None, now=now) is None
