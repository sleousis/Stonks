"""At send time the worker cancels what may no longer go out
(REQ-NOTIF-DELIV-11, REQ-NOTIF-SEC-3, REQ-ACCT-ID-15, REQ-QUAL-XA-4): a row
whose recipient was disabled, whose channel the person turned off for that
category after publish, or whose push device or Telegram link is gone ends
``cancelled``, never ``dead``, and nothing is sent."""

from __future__ import annotations

from datetime import UTC, datetime

from stonks.notify.events import Audience, Event
from stonks.notify.prefs import Preference, PreferenceStore
from stonks.notify.router import NotificationRouter
from stonks.notify.settings import OutboxSettings
from stonks.notify.worker import DeliveryWorker
from stonks.telegram.channel import TelegramChannel
from stonks.telegram.fake import FakeTelegramApi

from .fakes import FakeChannel, FakePush, add_device

SETTINGS = OutboxSettings(max_attempts=3, backoff_base_seconds=30, backoff_max_seconds=600)


def _publish(router, user_id, **kw):
    base = {"category": "order", "title": "Order filled", "body": "1 order filled"}
    base.update(kw)
    return router.publish(Event(audience=Audience.users(user_id), **base))


def _rows(state):
    return [dict(r) for r in state.sql("SELECT * FROM notification_deliveries ORDER BY id")]


def _link(state, user_id: str, chat_id: str = "chat-1") -> None:
    state.execute(
        "INSERT INTO telegram_links (chat_id, user_id, username, linked_at)"
        " VALUES (?, ?, 'alice', '2026-01-01T00:00:00+00:00')",
        [chat_id, user_id],
    )


def _channels():
    push = FakePush()
    email = FakeChannel("email", default_enabled=True)
    telegram = TelegramChannel(FakeTelegramApi())
    telegram.default_enabled = True  # type: ignore[misc]
    return {"webpush": push, "email": email, "telegram": telegram}


def test_a_disabled_recipient_gets_nothing_on_any_channel(state, clock, users):
    alice = users["alice"].id
    add_device(state, alice, "psh_1")
    _link(state, alice)
    channels = _channels()
    router = NotificationRouter(state, channels, SETTINGS, clock=clock)
    worker = DeliveryWorker(state, channels, SETTINGS, clock=clock)
    _publish(router, alice)
    assert {r["channel"] for r in _rows(state)} == {"webpush", "email", "telegram"}

    state.execute("UPDATE users SET status = 'disabled' WHERE id = ?", [alice])
    stats = worker.run_once()

    assert stats.cancelled == 3 and stats.sent == 0 and stats.dead == 0
    assert channels["webpush"].sent == [] and channels["email"].sent == []
    assert channels["telegram"]._api.sent == []
    rows = _rows(state)
    assert {r["status"] for r in rows} == {"cancelled"}
    assert all(r["last_error"] == "recipient disabled" for r in rows)
    assert all(r["claimed_by"] is None for r in rows)
    assert worker.run_once().total == 0  # never picked up again


def test_a_deleted_recipient_is_cancelled_too(state, clock, users):
    alice = users["alice"].id
    hook = FakeChannel("email", default_enabled=True)
    router = NotificationRouter(state, {"email": hook}, SETTINGS, clock=clock)
    worker = DeliveryWorker(state, {"email": hook}, SETTINGS, clock=clock)
    _publish(router, alice)
    state.execute("UPDATE users SET deleted_at = '2026-01-05T00:00:00+00:00' WHERE id = ?", [alice])
    assert worker.run_once().cancelled == 1
    assert hook.sent == []


def test_quiet_hours_do_not_hold_a_disabled_users_rows(state, clock, users):
    alice = users["alice"].id
    add_device(state, alice, "psh_1")
    push = FakePush()
    router = NotificationRouter(state, {"webpush": push}, SETTINGS, clock=clock)
    worker = DeliveryWorker(state, {"webpush": push}, SETTINGS, clock=clock)
    state.execute("UPDATE users SET timezone = 'UTC' WHERE id = ?", [alice])
    PreferenceStore(state).set_quiet_hours(
        alice, "00:00", "23:59", now=datetime(2026, 1, 1, tzinfo=UTC)
    )
    _publish(router, alice)
    state.execute("UPDATE users SET status = 'disabled' WHERE id = ?", [alice])
    stats = worker.run_once()
    assert stats.cancelled == 1 and stats.deferred == 0
    assert _rows(state)[0]["status"] == "cancelled"


def test_a_channel_turned_off_after_publish_is_cancelled(state, clock, users):
    alice = users["alice"].id
    add_device(state, alice, "psh_1")
    hook = FakeChannel("email", default_enabled=True)
    push = FakePush()
    channels = {"webpush": push, "email": hook}
    router = NotificationRouter(state, channels, SETTINGS, clock=clock)
    worker = DeliveryWorker(state, channels, SETTINGS, clock=clock)
    _publish(router, alice)
    PreferenceStore(state).set(alice, [Preference("order", "email", False)], now=clock())

    stats = worker.run_once()

    assert stats.cancelled == 1 and stats.sent == 1
    assert hook.sent == [] and len(push.sent) == 1
    by_channel = {r["channel"]: r for r in _rows(state)}
    assert by_channel["email"]["status"] == "cancelled"
    assert by_channel["email"]["last_error"] == "channel turned off"
    assert by_channel["webpush"]["status"] == "sent"


def test_turning_off_another_category_cancels_nothing(state, clock, users):
    alice = users["alice"].id
    hook = FakeChannel("email", default_enabled=True)
    router = NotificationRouter(state, {"email": hook}, SETTINGS, clock=clock)
    worker = DeliveryWorker(state, {"email": hook}, SETTINGS, clock=clock)
    _publish(router, alice)
    PreferenceStore(state).set(alice, [Preference("signal", "email", False)], now=clock())
    assert worker.run_once().sent == 1


def test_a_revoked_push_device_is_cancelled_not_dead(state, clock, users):
    alice = users["alice"].id
    add_device(state, alice, "psh_1")
    push = FakePush()
    router = NotificationRouter(state, {"webpush": push}, SETTINGS, clock=clock)
    worker = DeliveryWorker(state, {"webpush": push}, SETTINGS, clock=clock)
    _publish(router, alice)
    state.execute("UPDATE push_subscriptions SET revoked_at = 'x'")
    stats = worker.run_once()
    assert stats.cancelled == 1 and stats.dead == 0
    [row] = _rows(state)
    assert row["status"] == "cancelled" and row["last_error"] == "target removed"


def test_a_gone_telegram_link_is_cancelled_not_dead(state, clock, users):
    alice = users["alice"].id
    _link(state, alice)
    api = FakeTelegramApi()
    telegram = TelegramChannel(api)
    telegram.default_enabled = True  # type: ignore[misc]
    router = NotificationRouter(state, {"telegram": telegram}, SETTINGS, clock=clock)
    worker = DeliveryWorker(state, {"telegram": telegram}, SETTINGS, clock=clock)
    _publish(router, alice)
    state.execute("DELETE FROM telegram_links")
    assert worker.run_once().cancelled == 1
    assert api.sent == []
    assert _rows(state)[0]["status"] == "cancelled"


def test_a_disable_between_claim_and_send_still_cancels(state, clock, users):
    """The recipient check runs again right before the send, after the
    lease is renewed, so a disable during a slow batch still stops it."""
    alice = users["alice"].id
    bob = users["bob"].id
    first = FakeChannel("email", default_enabled=True)
    router = NotificationRouter(state, {"email": first}, SETTINGS, clock=clock)
    _publish(router, bob)
    _publish(router, alice)

    class DisablingChannel(FakeChannel):
        def send(self, message, target):
            if message.user_id == bob:
                state.execute("UPDATE users SET status = 'disabled' WHERE id = ?", [alice])
            return super().send(message, target)

    hook = DisablingChannel("email", default_enabled=True)
    worker = DeliveryWorker(state, {"email": hook}, SETTINGS, clock=clock)
    stats = worker.run_once()
    assert stats.sent == 1 and stats.cancelled == 1
    assert [m.user_id for m, _ in hook.sent] == [bob]
