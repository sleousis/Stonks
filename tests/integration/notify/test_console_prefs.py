"""The console's notification comforts: feed filters by category
(REQ-NOTIF-FEED-6), the urgent flag the live region reads (REQ-NOTIF-FEED-8),
feed speed at 100 000 rows (REQ-NOTIF-FEED-12), muting one strategy
(REQ-NOTIF-PREF-2), pausing (REQ-NOTIF-PREF-10), the first-time setup card
(REQ-NOTIF-PREF-13) and the last delivery per channel (REQ-NOTIF-OPS-4)."""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta

import pytest

from stonks.accounts import AccountsError, NotFound
from stonks.notify import pause, service
from stonks.notify.channels import DeliveryResult
from stonks.notify.events import Audience, Event
from stonks.notify.prefs import Preference, PreferenceStore
from stonks.notify.router import NotificationRouter
from stonks.notify.settings import OutboxSettings
from stonks.notify.worker import DeliveryWorker

from .conftest import NOW
from .fakes import FakeChannel, FakePush, add_device


@pytest.fixture
def channels():
    return {"webpush": FakePush(), "email": FakeChannel("email")}


@pytest.fixture
def router(state, clock, channels):
    return NotificationRouter(state, channels, OutboxSettings(), clock=clock)


def _event(uid, **kw):
    base = {
        "category": "signal",
        "title": "Buy AAPL",
        "body": "Decided today.",
        "audience": Audience.users(uid),
    }
    return Event(**{**base, **kw})


def _strategy(state, sid="momentum"):
    state.execute(
        "INSERT INTO strategies (id, class_path, params_json, status, created_at, updated_at)"
        " VALUES (?, 'm:C', '{}', 'active', '2026-01-01', '2026-01-01')",
        [sid],
    )


# ---- feed filters (REQ-NOTIF-FEED-6) ------------------------------------------------


def test_the_feed_filters_by_category_and_keeps_the_whole_unread_count(
    state, users, router, alice_scope
):
    uid = users["alice"].id
    for cat in ("signal", "order", "fill", "risk", "system", "price_alert"):
        router.publish(_event(uid, category=cat, title=f"t {cat}"))
    orders = service.list_notifications(state, alice_scope, categories=["order", "fill"])
    assert sorted(n.category for n in orders) == ["fill", "order"]
    assert len(service.list_notifications(state, alice_scope)) == 6
    assert service.unread_count(state, alice_scope) == 6
    # Combines with unread only and paging.
    service.mark_read(state, alice_scope, [orders[0].id])
    unread = service.list_notifications(
        state, alice_scope, categories=["order", "fill"], unread_only=True
    )
    assert [n.id for n in unread] == [orders[1].id]
    with pytest.raises(AccountsError, match="unknown category"):
        service.list_notifications(state, alice_scope, categories=["nope"])


# ---- urgent flag (REQ-NOTIF-FEED-8) ----------------------------------------------------


def test_feed_rows_say_whether_they_are_urgent(state, users, router, alice_scope):
    uid = users["alice"].id
    router.publish(_event(uid, category="system", title="calm"))
    router.publish(_event(uid, category="system", title="loud", urgency="high"))
    state.execute(
        "INSERT INTO alerts (level, title, message, created_at, user_id, category)"
        " VALUES ('error', 'old', 'm', '2026-01-01', ?, 'system')",
        [uid],
    )
    rows = {n.title: n.urgent for n in service.list_notifications(state, alice_scope)}
    assert rows == {"calm": False, "loud": True, "old": True}


# ---- speed (REQ-NOTIF-FEED-12) -------------------------------------------------------


def test_a_feed_page_and_the_unread_count_stay_fast_at_100k_rows(state, users, alice_scope):
    uid = users["alice"].id
    cats = ("signal", "order", "risk", "system", "price_alert", "fill")
    rows = [
        (
            "info",
            f"t{i}",
            "m",
            "2026-01-01T00:00:00+00:00",
            uid,
            cats[i % len(cats)] if i % 1000 else "screen_alert",
            None if i % 3 else "2026-01-02T00:00:00+00:00",
        )
        for i in range(100_000)
    ]
    with state.transaction():
        state.con.executemany(
            "INSERT INTO alerts (level, title, message, created_at, user_id, category, read_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            rows,
        )

    def timed(fn):
        start = time.perf_counter()
        fn()
        return time.perf_counter() - start

    checks = {
        "page": lambda: service.list_notifications(state, alice_scope, limit=50),
        "unread page": lambda: service.list_notifications(
            state, alice_scope, limit=50, unread_only=True
        ),
        "rare category": lambda: service.list_notifications(
            state, alice_scope, limit=50, categories=["screen_alert"]
        ),
        "unread count": lambda: service.unread_count(state, alice_scope),
    }
    for name, fn in checks.items():
        best = min(timed(fn) for _ in range(3))
        assert best < 0.2, f"{name} took {best * 1000:.0f} ms"


# ---- mute one strategy (REQ-NOTIF-PREF-2) ----------------------------------------------


def test_a_strategy_is_muted_until_unmuted(state, users, router, clock, alice_scope):
    _strategy(state)
    uid = users["alice"].id
    add_device(state, uid, "psh_1")
    prefs = service.set_strategy_mute(state, alice_scope, "momentum", muted=True)
    assert [sid for sid, _ in prefs.muted_strategies] == ["momentum"]
    assert router.publish(_event(uid, strategy_id="momentum")).deliveries == 0
    # Years later it is still muted: only unmuting ends it.
    clock.now += timedelta(days=3650)
    assert router.publish(_event(uid, strategy_id="momentum")).deliveries == 0
    prefs = service.set_strategy_mute(state, alice_scope, "momentum", muted=False)
    assert prefs.muted_strategies == ()
    assert router.publish(_event(uid, strategy_id="momentum")).deliveries == 1
    actions = [r["action"] for r in state.sql("SELECT action FROM audit_log ORDER BY id")]
    assert "notify.strategy.mute" in actions and "notify.strategy.unmute" in actions


def test_muting_an_unknown_strategy_is_not_found(state, alice_scope):
    with pytest.raises(NotFound):
        service.set_strategy_mute(state, alice_scope, "ghost", muted=True)


# ---- pause (REQ-NOTIF-PREF-10) --------------------------------------------------------


def test_pause_ends_follow_the_choice():
    assert pause.pause_end("1h", NOW) == NOW + timedelta(hours=1)
    assert pause.pause_end("8h", NOW) == NOW + timedelta(hours=8)
    # Monday 10:00 in New York: the next open is Tuesday 09:30 New York.
    assert pause.pause_end("next_open", NOW) == datetime(2026, 1, 6, 14, 30, tzinfo=UTC)
    # Friday evening: Monday's open.
    friday = datetime(2026, 1, 9, 23, 0, tzinfo=UTC)
    assert pause.pause_end("next_open", friday) == datetime(2026, 1, 12, 14, 30, tzinfo=UTC)
    assert pause.pause_end("until_resumed", NOW) == pause.FOREVER
    with pytest.raises(ValueError, match="unknown pause"):
        pause.pause_end("forever", NOW)


def test_next_open_falls_back_to_a_day_when_the_calendar_fails():
    assert pause.next_open_after_today(NOW, "NOPE") == NOW + timedelta(hours=24)


def test_a_pause_sends_only_to_the_inbox_and_high_urgency_still_goes(state, users, router, clock):
    uid = users["alice"].id
    add_device(state, uid, "psh_1")
    PreferenceStore(state).set_pause(uid, clock.now + timedelta(hours=1), now=clock.now)
    assert router.publish(_event(uid, title="a")).deliveries == 0
    assert router.publish(_event(uid, title="b", urgency="high")).deliveries == 1
    assert state.sql("SELECT COUNT(*) FROM alerts WHERE user_id = ?", [uid])[0][0] == 2
    clock.now += timedelta(hours=1, seconds=1)
    assert router.publish(_event(uid, title="c")).deliveries == 1


def test_pause_and_resume_through_the_service(state, alice_scope):
    prefs = service.set_pause(state, alice_scope, "until_resumed")
    assert prefs.paused_until is not None and prefs.paused_until.startswith("9999-12-31")
    prefs = service.set_pause(state, alice_scope, "1h")
    until = datetime.fromisoformat(prefs.paused_until or "")
    assert timedelta(minutes=59) < until - datetime.now(UTC) <= timedelta(hours=1)
    assert service.set_pause(state, alice_scope, None).paused_until is None
    with pytest.raises(AccountsError, match="unknown pause"):
        service.set_pause(state, alice_scope, "forever")
    actions = [r["action"] for r in state.sql("SELECT action FROM audit_log ORDER BY id")]
    assert actions.count("notify.pause") == 2 and actions.count("notify.resume") == 1


def test_an_ended_pause_reads_as_not_paused(state, users, alice_scope):
    uid = users["alice"].id
    past = datetime.now(UTC) - timedelta(minutes=1)
    PreferenceStore(state).set_pause(uid, past, now=past - timedelta(hours=1))
    assert service.get_preferences(state, alice_scope).paused_until is None


# ---- first-time setup card (REQ-NOTIF-PREF-13) ---------------------------------------


def test_the_setup_card_shows_until_a_channel_is_set(state, users, alice_scope, bob_scope):
    assert service.get_preferences(state, alice_scope).show_setup is True
    add_device(state, users["alice"].id, "psh_1")
    assert service.get_preferences(state, alice_scope).show_setup is False
    # Telegram, an email switch or a webhook each count too.
    state.execute(
        "INSERT INTO telegram_links (chat_id, user_id, linked_at) VALUES ('c1', ?, 'x')",
        [users["bob"].id],
    )
    assert service.get_preferences(state, bob_scope).show_setup is False


def test_an_email_switch_counts_as_a_channel(state, users, alice_scope):
    service.update_preferences(state, alice_scope, [Preference("signal", "email", True)])
    assert service.get_preferences(state, alice_scope).show_setup is False


def test_skipping_the_setup_card_is_for_good(state, alice_scope):
    assert service.dismiss_setup(state, alice_scope).show_setup is False
    assert service.get_preferences(state, alice_scope).show_setup is False


# ---- last delivery per channel (REQ-NOTIF-OPS-4) ---------------------------------------


def test_channel_health_gives_the_last_sent_and_failed_with_a_plain_reason(
    state, users, router, channels, clock, alice_scope
):
    uid = users["alice"].id
    add_device(state, uid, "psh_1")
    service.update_preferences(state, alice_scope, [Preference("signal", "email", True)])
    router.publish(_event(uid, title="one"))
    channels["email"].outcomes.append(DeliveryResult.dead("SMTP auth failed: 535 secret-ish"))
    DeliveryWorker(state, channels, OutboxSettings(), clock=clock).run_once()
    health = {h.channel: h for h in service.channel_health(state, alice_scope)}
    assert set(health) == {"email", "webpush"}
    assert health["webpush"].last_sent_at is not None
    assert health["webpush"].last_failed_at is None and health["webpush"].last_failed_reason is None
    assert health["email"].last_sent_at is None and health["email"].last_failed_at is not None
    assert health["email"].last_failed_reason == "The service refused the message."
    assert "535" not in (health["email"].last_failed_reason or "")


def test_channel_health_is_only_the_callers(state, users, router, clock, channels, bob_scope):
    add_device(state, users["alice"].id, "psh_1")
    router.publish(_event(users["alice"].id))
    DeliveryWorker(state, channels, OutboxSettings(), clock=clock).run_once()
    assert service.channel_health(state, bob_scope) == []


@pytest.mark.parametrize(
    ("raw", "plain"),
    [
        ("channel 'email' is not configured", "This server is not set up to send this way."),
        ("HTTP 410 Gone", "The device or chat no longer accepts messages."),
        ("HTTP 429", "The service asked Stonks to slow down."),
        ("ConnectTimeout: timed out", "Stonks could not reach the service."),
        ("HTTP 503", "The service had a problem on its side."),
        ("weird", "The service did not accept the message."),
        (None, "The service did not accept the message."),
    ],
)
def test_plain_reasons(raw, plain):
    assert service.plain_reason(raw) == plain
