"""Daily summary per category (REQ-NOTIF-PREF-12): held notifications go out
as one message at the person's local time, in place of single deliveries."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from stonks.accounts import AccountsError
from stonks.notify import digest
from stonks.notify.events import Audience, Event
from stonks.notify.prefs import Preference, PreferenceStore
from stonks.notify.router import NotificationRouter
from stonks.notify.settings import OutboxSettings

from .conftest import NOW
from .fakes import FakeChannel, FakePush, add_device


@pytest.fixture
def channels():
    return {"webpush": FakePush(), "email": FakeChannel("email", fallback=True)}


@pytest.fixture
def router(state, clock, channels):
    return NotificationRouter(state, channels, OutboxSettings(), clock=clock)


@pytest.fixture
def alice(state, users, alice_scope):
    uid = users["alice"].id
    add_device(state, uid, "psh_1")
    state.execute("UPDATE users SET timezone = 'Europe/Berlin' WHERE id = ?", [uid])
    digest.update_digest(state, alice_scope, categories={"signal": True}, send_at="18:00")
    return uid


def _publish(router, uid, title="Buy AAPL", **kw):
    base = {"category": "signal", "title": title, "body": "b", "audience": Audience.users(uid)}
    return router.publish(Event(**{**base, **kw}))


def _deliveries(state):
    return [
        dict(r)
        for r in state.sql(
            "SELECT d.channel, d.target_id, o.title, o.body, o.category, o.urgency, o.alert_id"
            " FROM notification_deliveries d JOIN notification_outbox o"
            " ON o.id = d.notification_id ORDER BY d.id"
        )
    ]


def test_held_notifications_become_one_summary_at_the_local_time(
    state, router, channels, alice, clock
):
    for title in ("Buy AAPL", "Sell MSFT", "Buy NVDA"):
        _publish(router, alice, title)
    assert _deliveries(state) == []
    # The inbox still has each one.
    assert state.sql("SELECT COUNT(*) FROM alerts WHERE user_id = ?", [alice])[0][0] == 3

    # 17:59 in Berlin (UTC+1 in January): not yet.
    clock.now = datetime(2026, 1, 5, 16, 59, tzinfo=UTC)
    assert digest.run_digests(router, now=clock.now).sent == 0
    clock.now = datetime(2026, 1, 5, 17, 5, tzinfo=UTC)
    stats = digest.run_digests(router, now=clock.now)
    assert (stats.sent, stats.notifications) == (1, 3)
    (row,) = _deliveries(state)
    assert row["channel"] == "webpush" and row["category"] == "signal"
    assert row["title"] == "Daily summary: 3 signals"
    assert row["body"] == "Buy AAPL; Sell MSFT; Buy NVDA"
    # No second feed row for what the inbox already lists.
    assert row["alert_id"] is None
    assert state.sql("SELECT COUNT(*) FROM alerts WHERE user_id = ?", [alice])[0][0] == 3
    # A rerun sends nothing twice.
    assert digest.run_digests(router, now=clock.now).sent == 0


def test_what_arrives_after_todays_time_waits_for_tomorrow(state, router, alice, clock):
    clock.now = datetime(2026, 1, 5, 17, 30, tzinfo=UTC)  # 18:30 in Berlin
    _publish(router, alice)
    clock.now += timedelta(minutes=15)
    assert digest.run_digests(router, now=clock.now).sent == 0
    clock.now = datetime(2026, 1, 6, 17, 0, tzinfo=UTC)
    assert digest.run_digests(router, now=clock.now).sent == 1
    assert _deliveries(state)[0]["title"] == "Daily summary: 1 signal"


def test_urgent_and_other_categories_still_come_at_once(state, router, alice):
    _publish(router, alice, "Broker drift", urgency="high")
    _publish(router, alice, "Screen hit", category="screen_alert")
    assert [d["title"] for d in _deliveries(state)] == ["Broker drift", "Screen hit"]


def test_turning_it_off_still_sends_what_was_held(state, router, alice, alice_scope, clock):
    _publish(router, alice)
    digest.update_digest(state, alice_scope, categories={"signal": False})
    _publish(router, alice, "Single again")
    assert [d["title"] for d in _deliveries(state)] == ["Single again"]
    clock.now += timedelta(days=1)
    assert digest.run_digests(router, now=clock.now).sent == 1


def test_the_summary_follows_the_channel_switches(state, router, alice, clock):
    PreferenceStore(state).set(alice, [Preference("signal", "email", True)], now=NOW)
    _publish(router, alice)
    PreferenceStore(state).set(alice, [Preference("signal", "webpush", False)], now=NOW)
    clock.now += timedelta(days=1)
    digest.run_digests(router, now=clock.now)
    assert [d["channel"] for d in _deliveries(state)] == ["email"]


def test_a_long_summary_names_three_and_counts_the_rest(state, router, alice, clock):
    for i in range(6):
        _publish(router, alice, f"Buy T{i}")
    clock.now += timedelta(days=1)
    digest.run_digests(router, now=clock.now)
    assert _deliveries(state)[0]["body"] == "Buy T0; Buy T1; Buy T2 and 3 more"


def test_a_disabled_person_gets_no_summary(state, router, alice, clock):
    _publish(router, alice)
    state.execute("UPDATE users SET status = 'disabled' WHERE id = ?", [alice])
    clock.now += timedelta(days=1)
    assert digest.run_digests(router, now=clock.now).sent == 0
    assert _deliveries(state) == []


def test_settings_show_counts_of_the_last_seven_days(
    state, router, alice, alice_scope, bob_scope, clock
):
    clock.now = datetime.now(UTC) - timedelta(days=8)
    _publish(router, alice, "Too old")
    clock.now = datetime.now(UTC) - timedelta(days=6)
    _publish(router, alice, "One")
    _publish(router, alice, "Two")
    _publish(router, alice, "Hit", category="screen_alert")
    state.execute("UPDATE alerts SET cleared_at = created_at WHERE title = 'Two'")
    view = digest.digest_settings(state, alice_scope)
    assert view.send_at == "18:00" and view.timezone == "Europe/Berlin"
    by = {c.category: c for c in view.categories}
    assert (by["signal"].received_7d, by["signal"].digest) == (2, True)
    assert (by["screen_alert"].received_7d, by["screen_alert"].digest) == (1, False)
    assert by["risk"].received_7d == 0
    # Another person sees only their own.
    other = digest.digest_settings(state, bob_scope)
    assert all(c.received_7d == 0 and not c.digest for c in other.categories)


def test_bad_input_is_refused(state, alice, alice_scope):
    with pytest.raises(AccountsError):
        digest.update_digest(state, alice_scope, send_at="25:00")
    with pytest.raises(AccountsError):
        digest.update_digest(state, alice_scope, categories={"nope": True})
