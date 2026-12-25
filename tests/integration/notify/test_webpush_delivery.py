"""Router -> outbox -> worker -> the real WebPushChannel (real encryption and
VAPID signing), with a fake HTTP session standing in for the push service."""

from __future__ import annotations

import base64
from datetime import timedelta

import pytest
import requests
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from stonks.notify import service
from stonks.notify.events import Audience, Event
from stonks.notify.router import NotificationRouter
from stonks.notify.settings import NotifySettings, OutboxSettings, WebPushSettings
from stonks.notify.webpush import WebPushChannel, generate_vapid_keys
from stonks.notify.worker import DeliveryWorker

ENDPOINT = "https://fcm.googleapis.com/fcm/send/SECRET-DEVICE"


class _Resp:
    def __init__(self, status: int) -> None:
        self.status_code = status
        self.reason = "X"
        self.headers: dict = {}
        self.text = f"see {ENDPOINT}"


class Session:
    def __init__(self) -> None:
        #: The next answers. ``None``: the push service can't be reached.
        self.statuses: list[int | None] = []
        self.posts: list[str] = []

    def post(self, url, timeout=None, data=None, headers=None):
        self.posts.append(url)
        status = self.statuses.pop(0) if self.statuses else 201
        if status is None:
            raise requests.ConnectionError("name resolution failed")
        return _Resp(status)


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


@pytest.fixture
def session():
    return Session()


@pytest.fixture
def setup(state, clock, alice_scope, session):
    keys = generate_vapid_keys()
    settings = NotifySettings(
        outbox=OutboxSettings(max_attempts=10, push_failure_limit=3, backoff_base_seconds=1),
        webpush=WebPushSettings(
            public_key=keys.public_key,
            private_key=keys.private_key,
            subject="mailto:ops@example.com",
        ),
    )
    channel = WebPushChannel.from_settings(settings)
    assert channel is not None
    channel._session = session
    pub = ec.generate_private_key(ec.SECP256R1()).public_key()
    device = service.register_push_subscription(
        state,
        alice_scope,
        endpoint=ENDPOINT,
        p256dh=_b64(pub.public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)),
        auth=_b64(b"k" * 16),
    )
    channels = {"webpush": channel}
    router = NotificationRouter(state, channels, settings.outbox, clock=clock)
    worker = DeliveryWorker(state, channels, settings.outbox, clock=clock)
    return router, worker, device


def _publish(router, user_id):
    router.publish(
        Event(category="order", title="Filled", body="x", audience=Audience.users(user_id))
    )


def test_delivers_and_records_success(state, setup, session, users):
    router, worker, device = setup
    _publish(router, users["alice"].id)
    assert worker.run_once().sent == 1
    assert session.posts == [ENDPOINT]
    [row] = state.sql("SELECT last_success_at, failure_count FROM push_subscriptions")
    assert row["last_success_at"] and row["failure_count"] == 0


@pytest.mark.parametrize("status", [404, 410])
def test_gone_revokes_the_device(state, setup, session, users, alice_scope, status):
    router, worker, _ = setup
    session.statuses = [status]
    _publish(router, users["alice"].id)
    assert worker.run_once().dead == 1
    assert service.list_push_subscriptions(state, alice_scope) == []
    [row] = state.sql("SELECT revoked_reason FROM push_subscriptions")
    assert row["revoked_reason"] == "gone"
    [d] = state.sql("SELECT last_error FROM notification_deliveries")
    assert "SECRET-DEVICE" not in d["last_error"]
    # Nothing more is queued for a revoked device.
    _publish(router, users["alice"].id)
    assert state.sql("SELECT COUNT(*) FROM notification_deliveries")[0][0] == 1


def _refusals(state):
    [row] = state.sql("SELECT failure_count, revoked_at, revoked_reason FROM push_subscriptions")
    return row


def test_refusals_over_a_day_disable_the_device_and_tell_the_user(
    state, setup, session, users, alice_scope, clock
):
    router, worker, _ = setup
    alice = users["alice"].id
    for _ in range(3):
        session.statuses = [403]
        _publish(router, alice)
        assert worker.run_once().dead == 1
        clock.now += timedelta(hours=13)
    assert service.list_push_subscriptions(state, alice_scope) == []
    row = _refusals(state)
    assert row["revoked_reason"] == "failures" and row["failure_count"] == 3
    feed = service.list_notifications(state, alice_scope)
    assert any("stopped" in n.title for n in feed)


def test_an_outage_never_counts_against_the_device(
    state, setup, session, users, alice_scope, clock
):
    """Five notifications wait through an outage. Every one fails to reach the
    push service, again and again, and the device stays."""
    router, worker, _ = setup
    for _ in range(5):
        _publish(router, users["alice"].id)
    for status in (None, 503, 500, 429, None, 502):
        session.statuses = [status] * 5
        assert worker.run_once().retried == 5
        clock.now += timedelta(hours=2)
    row = _refusals(state)
    assert row["failure_count"] == 0 and row["revoked_at"] is None
    assert len(service.list_push_subscriptions(state, alice_scope)) == 1


def test_one_pass_counts_once_however_many_notifications_it_refuses(
    state, setup, session, users, clock
):
    router, worker, _ = setup
    clock.now += timedelta(days=3)
    for _ in range(5):
        _publish(router, users["alice"].id)
    session.statuses = [400] * 5
    assert worker.run_once().dead == 5
    row = _refusals(state)
    assert row["failure_count"] == 1 and row["revoked_at"] is None


def test_a_short_burst_of_refusals_leaves_the_device_on(state, setup, session, users, clock):
    router, worker, _ = setup
    for _ in range(6):
        session.statuses = [403]
        _publish(router, users["alice"].id)
        worker.run_once()
        clock.now += timedelta(minutes=5)
    row = _refusals(state)
    assert row["failure_count"] == 6 and row["revoked_at"] is None
    # Still refused a day later: now it goes.
    clock.now += timedelta(days=1)
    session.statuses = [403]
    _publish(router, users["alice"].id)
    worker.run_once()
    assert _refusals(state)["revoked_reason"] == "failures"


def test_turning_push_on_again_starts_a_clean_count(
    state, setup, session, users, alice_scope, clock
):
    router, worker, _ = setup
    session.statuses = [403]
    _publish(router, users["alice"].id)
    worker.run_once()
    [row] = state.sql("SELECT p256dh, auth FROM push_subscriptions")
    service.register_push_subscription(
        state, alice_scope, endpoint=ENDPOINT, p256dh=row["p256dh"], auth=row["auth"]
    )
    [row] = state.sql(
        "SELECT failure_count, first_failure_at, last_failure_at FROM push_subscriptions"
    )
    assert tuple(row) == (0, None, None)


def test_a_queued_delivery_never_follows_a_device_to_another_user(
    state, setup, session, users, bob_scope, alice_scope
):
    router, worker, _ = setup
    _publish(router, users["alice"].id)  # queued for Alice's device
    # Bob signs in on the same browser: the subscription moves to him.
    [row] = state.sql("SELECT p256dh, auth FROM push_subscriptions")
    service.register_push_subscription(
        state, bob_scope, endpoint=ENDPOINT, p256dh=row["p256dh"], auth=row["auth"]
    )
    assert worker.run_once().cancelled == 1
    assert session.posts == []


def test_a_success_resets_the_failure_count(state, setup, session, users, clock):
    router, worker, _ = setup
    for status in (403, 403, 201, 403):
        session.statuses = [status]
        _publish(router, users["alice"].id)
        worker.run_once()
        clock.now += timedelta(hours=20)
    row = _refusals(state)
    # The streak starts again after the delivery that worked.
    assert row["failure_count"] == 1 and row["revoked_at"] is None
    assert state.sql("SELECT first_failure_at = last_failure_at FROM push_subscriptions")[0][0] == 1


def test_a_device_on_an_old_key_is_skipped_until_it_moves(state, setup, session, users):
    """REQ-NOTIF-PUSH-13: after a key change the push service would refuse the
    old subscription, so nothing is queued for it (and it is not disabled)."""
    router, worker, device = setup
    state.execute("UPDATE push_subscriptions SET vapid_key = 'an-older-key'")
    _publish(router, users["alice"].id)
    assert (
        state.sql("SELECT COUNT(*) FROM notification_deliveries WHERE channel = 'webpush'")[0][0]
        == 0
    )
    # A device from before keys were recorded is still tried.
    state.execute("UPDATE push_subscriptions SET vapid_key = NULL")
    _publish(router, users["alice"].id)
    assert worker.run_once().sent == 1
