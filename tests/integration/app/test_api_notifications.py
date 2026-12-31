"""Web Push and notification routes: VAPID key, browser subscriptions,
preferences, quiet hours, the user's webhook (write-only) and the in-app
feed. Scoped to the bootstrap admin until S2."""

from __future__ import annotations

import base64
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from stonks.accounts import DEFAULT_OWNER_ID, Role, UserRepository
from stonks.api import create_app
from stonks.app.context import AppContext
from stonks.app.notifications import NotificationsAppService
from stonks.app.services import Services
from stonks.notify.settings import NotifySettings, OutboxSettings, WebPushSettings
from stonks.notify.unsubscribe import UnsubscribeLinks
from stonks.notify.webpush import generate_vapid_keys
from stonks.security import generate_key
from stonks.store.state import SqliteState
from tests.integration.app.test_api import AUTH, LOOPBACK, REMOTE

KEYS = generate_vapid_keys()
ENDPOINT = "https://fcm.googleapis.com/fcm/send/abc123"
P256DH = base64.urlsafe_b64encode(b"\x04" + b"\x01" * 64).rstrip(b"=").decode()
AUTH_KEY = base64.urlsafe_b64encode(b"\x02" * 16).rstrip(b"=").decode()
HOOK = "https://hooks.example.com/services/T000/B000/secretpath"


def _notify_settings(configured: bool = True) -> NotifySettings:
    webpush = (
        WebPushSettings(
            public_key=KEYS.public_key,
            private_key=KEYS.private_key,
            subject="mailto:ops@example.com",
        )
        if configured
        else WebPushSettings(public_key=None, private_key=None, subject=None)
    )
    return NotifySettings(outbox=OutboxSettings(), webpush=webpush)


@pytest.fixture
def services(settings, seeded, fake_source):
    settings.api.allowed_hosts = ["testserver"]
    ctx = AppContext(settings, source_factory=lambda: fake_source)
    svc = Services.create(ctx)
    svc.notifications = NotificationsAppService(ctx, settings=_notify_settings())
    return svc


@pytest.fixture
def client(settings, services):
    with TestClient(create_app(settings, services=services), client=LOOPBACK) as c:
        yield c


def _subscribe(client, endpoint=ENDPOINT):
    return client.post(
        "/api/push/subscriptions",
        json={
            "endpoint": endpoint,
            "keys": {"p256dh": P256DH, "auth": AUTH_KEY},
            "user_agent": "Chrome on Windows",
        },
        headers=AUTH,
    )


def _alert(settings, title: str, user_id: str = DEFAULT_OWNER_ID) -> int:
    with SqliteState(settings.state.path) as state:
        cur = state.execute(
            "INSERT INTO alerts (level, title, message, context_json, created_at, user_id,"
            " category) VALUES ('info', ?, 'msg', '{\"deep_link\": \"/orders\"}',"
            " '2026-09-26T10:00:00+00:00', ?, 'order')",
            [title, user_id],
        )
        return int(cur.lastrowid)


# ---- VAPID key ---------------------------------------------------------------------


def test_vapid_key_is_public_to_token_holders(client):
    resp = client.get("/api/push/vapid-key", headers=AUTH)
    assert resp.status_code == 200
    assert resp.json() == {"public_key": KEYS.public_key}
    assert KEYS.private_key not in resp.text


def test_vapid_key_is_null_when_push_is_not_configured(settings, services):
    services.notifications = NotificationsAppService(
        services.context, settings=_notify_settings(configured=False)
    )
    with TestClient(create_app(settings, services=services), client=LOOPBACK) as c:
        assert c.get("/api/push/vapid-key", headers=AUTH).json() == {"public_key": None}


# ---- subscriptions -------------------------------------------------------------------


def test_register_list_and_remove_a_browser(client):
    resp = _subscribe(client)
    assert resp.status_code == 201, resp.text
    device = resp.json()
    assert device["endpoint_host"] == "fcm.googleapis.com"
    # Endpoints are capability URLs and keys are secrets: never echoed.
    assert ENDPOINT not in resp.text and P256DH not in resp.text and AUTH_KEY not in resp.text

    listed = client.get("/api/push/subscriptions", headers=AUTH)
    assert [d["id"] for d in listed.json()["items"]] == [device["id"]]
    assert ENDPOINT not in listed.text

    removed = client.request(
        "DELETE", "/api/push/subscriptions", json={"endpoint": ENDPOINT}, headers=AUTH
    )
    assert removed.status_code == 204
    assert client.get("/api/push/subscriptions", headers=AUTH).json()["items"] == []
    again = client.request(
        "DELETE", "/api/push/subscriptions", json={"endpoint": ENDPOINT}, headers=AUTH
    )
    assert again.status_code == 404


def test_a_device_is_removed_by_its_id(client, settings):
    device = _subscribe(client).json()
    path = f"/api/push/subscriptions/{device['id']}"
    assert client.delete(path, headers=AUTH).status_code == 204
    assert client.get("/api/push/subscriptions", headers=AUTH).json()["items"] == []
    assert client.delete(path, headers=AUTH).status_code == 404


def test_a_removed_device_can_be_put_back(client, settings):
    """Undo after Remove (REQ-UX-SAFE-9). A device push itself turned off
    stays off."""
    device = _subscribe(client).json()
    path = f"/api/push/subscriptions/{device['id']}"
    assert client.post(f"{path}/restore", headers=AUTH).status_code == 404  # still on
    client.delete(path, headers=AUTH)
    back = client.post(f"{path}/restore", headers=AUTH)
    assert back.status_code == 200 and back.json() == device
    listed = client.get("/api/push/subscriptions", headers=AUTH).json()["items"]
    assert [d["id"] for d in listed] == [device["id"]]
    client.delete(path, headers=AUTH)
    with SqliteState(settings.state.path) as state:
        state.execute("UPDATE push_subscriptions SET revoked_reason = 'gone'")
    assert client.post(f"{path}/restore", headers=AUTH).status_code == 404


def test_another_users_device_reads_as_missing(client, settings):
    device = _subscribe(client).json()
    with SqliteState(settings.state.path) as state:
        other = UserRepository(state).create(display_name="Bob", role=Role.TRADER, actor="t")
        state.execute(
            "UPDATE push_subscriptions SET user_id = ? WHERE id = ?", [other.id, device["id"]]
        )
    resp = client.delete(f"/api/push/subscriptions/{device['id']}", headers=AUTH)
    assert resp.status_code == 404


def test_unknown_push_service_is_refused(client):
    resp = _subscribe(client, endpoint="https://evil.example.com/push")
    assert resp.status_code == 422


def test_push_routes_need_the_token(client, settings, services):
    assert client.get("/api/push/vapid-key").status_code == 401
    assert _subscribe_no_auth(client).status_code == 401
    with TestClient(create_app(settings, services=services), client=REMOTE) as remote:
        assert _subscribe_no_auth(remote).status_code == 401


def _subscribe_no_auth(client):
    return client.post(
        "/api/push/subscriptions",
        json={"endpoint": ENDPOINT, "keys": {"p256dh": P256DH, "auth": AUTH_KEY}},
    )


# ---- this browser's standing: re-subscribe and key rotation (REQ-NOTIF-PUSH-11, -13) ----


def _status(client, endpoint=ENDPOINT):
    return client.post("/api/push/subscriptions/status", json={"endpoint": endpoint}, headers=AUTH)


def test_a_device_the_server_revoked_is_offered_a_resubscribe(client, settings):
    device = _subscribe(client).json()
    live = _status(client)
    assert live.status_code == 200, live.text
    assert live.json() == {"state": "live", "reason": None, "resubscribe": False}
    for reason in ("gone", "failures"):
        with SqliteState(settings.state.path) as state:
            state.execute(
                "UPDATE push_subscriptions SET revoked_at = '2026-12-01T00:00:00+00:00',"
                " revoked_reason = ? WHERE id = ?",
                [reason, device["id"]],
            )
        body = _status(client).json()
        assert body == {"state": "revoked", "reason": reason, "resubscribe": True}
    # One tap re-registers the same browser and it is live again.
    assert _subscribe(client).status_code == 201
    assert _status(client).json()["state"] == "live"


def test_a_device_the_person_turned_off_is_not_offered_anything(client):
    _subscribe(client)
    client.request("DELETE", "/api/push/subscriptions", json={"endpoint": ENDPOINT}, headers=AUTH)
    assert _status(client).json() == {"state": "revoked", "reason": "user", "resubscribe": False}
    unknown = _status(client, "https://fcm.googleapis.com/fcm/send/never-seen")
    assert unknown.json() == {"state": "unknown", "reason": None, "resubscribe": False}


def test_another_users_endpoint_reads_as_unknown(client, settings):
    device = _subscribe(client).json()
    with SqliteState(settings.state.path) as state:
        other = UserRepository(state).create(display_name="Bob", role=Role.TRADER, actor="t")
        state.execute(
            "UPDATE push_subscriptions SET user_id = ? WHERE id = ?", [other.id, device["id"]]
        )
    assert _status(client).json()["state"] == "unknown"


def test_a_subscription_records_the_key_it_was_made_with(client, settings):
    _subscribe(client)
    with SqliteState(settings.state.path) as state:
        [row] = state.sql("SELECT vapid_key FROM push_subscriptions")
    assert row["vapid_key"] == KEYS.public_key


def test_a_new_subscription_retires_the_one_it_replaces(client, settings):
    """After a key change the browser gets a new endpoint; the old row goes."""
    _subscribe(client)
    new = "https://fcm.googleapis.com/fcm/send/after-rotation"
    resp = client.post(
        "/api/push/subscriptions",
        json={
            "endpoint": new,
            "keys": {"p256dh": P256DH, "auth": AUTH_KEY},
            "replaces_endpoint": ENDPOINT,
        },
        headers=AUTH,
    )
    assert resp.status_code == 201, resp.text
    assert len(client.get("/api/push/subscriptions", headers=AUTH).json()["items"]) == 1
    assert _status(client).json() == {
        "state": "revoked",
        "reason": "replaced",
        "resubscribe": False,
    }


# ---- preferences, quiet hours, webhook -------------------------------------------------


def test_telegram_is_offered_only_with_a_bot_token(client, monkeypatch):
    """Without STONKS_TELEGRAM_BOT_TOKEN nothing can reach Telegram, so the
    alert settings do not offer it (docs/without-a-broker.md)."""
    monkeypatch.delenv("STONKS_TELEGRAM_BOT_TOKEN", raising=False)
    body = client.get("/api/notifications/preferences", headers=AUTH).json()
    assert "telegram" not in body["channels"]
    assert "telegram" not in {d["channel"] for d in body["channel_defaults"]}
    monkeypatch.setenv("STONKS_TELEGRAM_BOT_TOKEN", "1:test")
    body = client.get("/api/notifications/preferences", headers=AUTH).json()
    assert "telegram" in body["channels"]


def test_preferences_round_trip(client):
    got = client.get("/api/notifications/preferences", headers=AUTH)
    assert got.status_code == 200
    body = got.json()
    assert "webpush" in body["channels"]
    assert body["webhook"] is None

    updated = client.put(
        "/api/notifications/preferences",
        json={"preferences": [{"category": "signal", "channel": "webpush", "enabled": False}]},
        headers=AUTH,
    )
    assert updated.status_code == 200, updated.text
    prefs = updated.json()["preferences"]
    assert {"category": "signal", "channel": "webpush", "enabled": False, "strategy_id": None} in (
        prefs
    )
    bad = client.put(
        "/api/notifications/preferences",
        json={
            "preferences": [{"category": "signal", "channel": "carrier-pigeon", "enabled": True}]
        },
        headers=AUTH,
    )
    assert bad.status_code == 422


def test_event_alert_switches_round_trip(client):
    body = client.get("/api/notifications/preferences", headers=AUTH).json()
    assert [(e["topic"], e["enabled"]) for e in body["event_alerts"]] == [
        ("earnings", True),
        ("dividends", True),
        ("economic", True),
    ]
    assert all(e["label"] for e in body["event_alerts"])

    updated = client.put(
        "/api/notifications/preferences",
        json={
            "event_alerts": [{"topic": "earnings", "enabled": False}],
            "preferences": [{"category": "price_alert", "channel": "webpush", "enabled": False}],
        },
        headers=AUTH,
    )
    assert updated.status_code == 200, updated.text
    got = updated.json()
    assert {e["topic"]: e["enabled"] for e in got["event_alerts"]}["earnings"] is False
    assert {
        "category": "price_alert",
        "channel": "webpush",
        "enabled": False,
        "strategy_id": None,
    } in (got["preferences"])
    only_switch = client.put(
        "/api/notifications/preferences",
        json={"event_alerts": [{"topic": "earnings", "enabled": True}]},
        headers=AUTH,
    )
    assert only_switch.status_code == 200, only_switch.text
    assert all(e["enabled"] for e in only_switch.json()["event_alerts"])
    bad = client.put(
        "/api/notifications/preferences",
        json={"event_alerts": [{"topic": "gossip", "enabled": False}]},
        headers=AUTH,
    )
    assert bad.status_code == 422


def test_economic_alert_choices_round_trip(client):
    body = client.get("/api/notifications/preferences", headers=AUTH).json()
    econ = body["economic_alerts"]
    # the owner's pf_default is in USD: the United States, high importance only
    assert (econ["countries"], econ["default_countries"], econ["min_importance"]) == (
        ["US"],
        True,
        "high",
    )
    assert {"value": "EU", "label": "Euro area"} in econ["country_options"]
    assert [o["value"] for o in econ["importance_options"]] == ["low", "medium", "high"]

    updated = client.put(
        "/api/notifications/preferences",
        json={"economic_alerts": {"countries": ["us", "DE"], "min_importance": "medium"}},
        headers=AUTH,
    )
    assert updated.status_code == 200, updated.text
    econ = updated.json()["economic_alerts"]
    assert (econ["countries"], econ["default_countries"], econ["min_importance"]) == (
        ["US", "DE"],
        False,
        "medium",
    )
    back = client.put(
        "/api/notifications/preferences",
        json={"economic_alerts": {"default_countries": True}},
        headers=AUTH,
    ).json()["economic_alerts"]
    assert (back["countries"], back["default_countries"], back["min_importance"]) == (
        ["US"],
        True,
        "medium",
    )
    for bad in (
        {"countries": []},
        {"countries": ["NOT-A-CODE"]},
        {"min_importance": "urgent"},
        {"countries": ["US"], "default_countries": True},
    ):
        resp = client.put(
            "/api/notifications/preferences", json={"economic_alerts": bad}, headers=AUTH
        )
        assert resp.status_code == 422, bad


def test_quiet_hours(client):
    resp = client.put(
        "/api/notifications/quiet-hours", json={"start": "22:00", "end": "07:00"}, headers=AUTH
    )
    assert resp.status_code == 200, resp.text
    assert (resp.json()["quiet_start"], resp.json()["quiet_end"]) == ("22:00", "07:00")
    bad = client.put(
        "/api/notifications/quiet-hours", json={"start": "25:00", "end": "07:00"}, headers=AUTH
    )
    assert bad.status_code == 422
    cleared = client.put(
        "/api/notifications/quiet-hours", json={"start": None, "end": None}, headers=AUTH
    )
    assert cleared.json()["quiet_start"] is None


def test_webhook_is_write_only(client, settings):
    resp = client.put("/api/notifications/webhook", json={"url": HOOK}, headers=AUTH)
    assert resp.status_code == 200, resp.text
    assert "secretpath" not in resp.text
    assert resp.json()["webhook"] == "https://hooks.example.com/***"
    got = client.get("/api/notifications/preferences", headers=AUTH)
    assert "secretpath" not in got.text
    with SqliteState(settings.state.path) as state:
        audit = state.sql("SELECT details_json FROM audit_log WHERE action = 'notify.webhook'")
    assert audit and "secretpath" not in str([r[0] for r in audit])
    bad = client.put(
        "/api/notifications/webhook", json={"url": "http://127.0.0.1/hook"}, headers=AUTH
    )
    assert bad.status_code == 422
    assert (
        client.put("/api/notifications/webhook", json={"url": None}, headers=AUTH).json()["webhook"]
        is None
    )


# ---- feed ------------------------------------------------------------------------------


def test_feed_unread_count_and_mark_read(client, settings):
    first = _alert(settings, "filled AAPL")
    second = _alert(settings, "filled MSFT")
    with SqliteState(settings.state.path) as state:
        other = UserRepository(state).create(display_name="Bob", role=Role.TRADER, actor="t")
    theirs = _alert(settings, "bob's order", user_id=other.id)

    feed = client.get("/api/notifications", headers=AUTH)
    assert feed.status_code == 200
    body = feed.json()
    assert [i["id"] for i in body["items"]] == [second, first]
    assert body["unread_count"] == 2
    assert body["items"][0]["deep_link"] == "/orders"

    marked = client.post("/api/notifications/read", json={"ids": [first, theirs]}, headers=AUTH)
    assert marked.status_code == 200
    assert marked.json() == {"updated": 1, "unread_count": 1}
    unread = client.get("/api/notifications", params={"unread_only": True}, headers=AUTH).json()
    assert [i["id"] for i in unread["items"]] == [second]

    all_read = client.post("/api/notifications/read", json={}, headers=AUTH)
    assert all_read.json() == {"updated": 1, "unread_count": 0}
    page = client.get(
        "/api/notifications", params={"before_id": second, "limit": 1}, headers=AUTH
    ).json()
    assert [i["id"] for i in page["items"]] == [first]
    assert client.get("/api/notifications", params={"limit": 0}, headers=AUTH).status_code == 422


def test_feed_rows_about_a_book_carry_its_paper_or_live_stamp(client, settings):
    """REQ-NOTIF-FEED-7 with REQ-NOTIF-ROUTE-11: the router stores the book
    on the feed row and the feed returns it; a row about no book has none."""
    from stonks.notify.events import Audience, Event
    from stonks.notify.router import NotificationRouter

    with SqliteState(settings.state.path) as state:
        router = NotificationRouter(state, {})
        for category, audience in (
            ("order", Audience.owner_of("pf_default")),
            ("system", Audience.users(DEFAULT_OWNER_ID)),
        ):
            router.publish(Event(category=category, title="t", body="b", audience=audience))
    items = client.get("/api/notifications", headers=AUTH).json()["items"]
    stamps = {i["category"]: (i["portfolio_id"], i["live"], i["title"]) for i in items}
    assert stamps == {"order": ("pf_default", False, "t"), "system": (None, None, "t")}


# ---- test notification -----------------------------------------------------------------


def test_send_a_test_notification_to_yourself(client):
    assert _subscribe(client).status_code == 201
    sent = client.post("/api/notifications/test", headers=AUTH)
    assert sent.status_code == 201, sent.text
    body = sent.json()
    assert body["notification_id"] is not None
    assert body["deliveries"] >= 1 and "webpush" in body["channels"]
    feed = client.get("/api/notifications", headers=AUTH).json()
    assert feed["items"][0]["title"] == "Test notification"
    assert feed["items"][0]["id"] == body["notification_id"]


def test_a_second_test_notification_within_a_minute_is_refused(client, settings):
    """BE-40: a looped test call must not send unlimited push, email and
    webhook calls."""
    from stonks.store.state import SqliteState

    assert _subscribe(client).status_code == 201
    assert client.post("/api/notifications/test", headers=AUTH).status_code == 201
    again = client.post("/api/notifications/test", headers=AUTH)
    sent = 1
    if again.status_code == 201:  # the first call was in the minute before
        sent, again = 2, client.post("/api/notifications/test", headers=AUTH)
    assert again.status_code == 429, again.text
    assert again.json()["code"] == "rate_limited"
    assert "Retry-After" in again.headers
    with SqliteState(settings.state.path) as state:
        rows = state.sql(
            "SELECT COUNT(*) AS n FROM notification_outbox WHERE title = 'Test notification'"
        )
    assert rows[0]["n"] == sent


def test_a_test_notification_needs_a_signed_in_person(client, settings, services):
    with TestClient(create_app(settings, services=services), client=REMOTE) as remote:
        assert remote.post("/api/notifications/test").status_code == 401


def test_setting_a_webhook_shows_its_signing_secret_once(client):
    """REQ-NOTIF-MAIL-5: the secret comes back in the answer that made it,
    never again; rotating makes a new one."""
    made = client.put("/api/notifications/webhook", json={"url": HOOK}, headers=AUTH).json()
    secret = made["webhook_signing_secret"]
    assert secret.startswith("whsec_") and made["webhook_signed"] is True
    got = client.get("/api/notifications/preferences", headers=AUTH)
    assert secret not in got.text and got.json()["webhook_signed"] is True
    rotated = client.post("/api/notifications/webhook/secret", headers=AUTH)
    assert rotated.status_code == 200 and rotated.json()["secret"] not in (secret, None)
    client.put("/api/notifications/webhook", json={"url": None}, headers=AUTH)
    assert client.post("/api/notifications/webhook/secret", headers=AUTH).status_code == 422


def test_clearing_the_feed_hides_it(client, settings):
    """REQ-NOTIF-DELIV-9: a person clears their own feed; the rows stay."""
    _alert(settings, "one")
    _alert(settings, "two")
    resp = client.post("/api/notifications/clear", headers=AUTH)
    assert resp.status_code == 200 and resp.json() == {"updated": 2, "unread_count": 0}
    assert client.get("/api/notifications", headers=AUTH).json()["items"] == []
    with SqliteState(settings.state.path) as state:
        assert state.sql("SELECT COUNT(*) FROM alerts WHERE cleared_at IS NOT NULL")[0][0] == 2


def test_daily_summary_round_trip(client):
    """REQ-NOTIF-PREF-11, REQ-NOTIF-PREF-12."""
    assert client.get("/api/notifications/digest").status_code == 401
    client.headers.update(AUTH)
    client.post("/api/notifications/test")
    view = client.get("/api/notifications/digest").json()
    by = {c["category"]: c for c in view["categories"]}
    assert view["send_time"] == "18:00"
    assert by["system"] == {"category": "system", "received_7d": 1, "digest": False}
    body = {"categories": [{"category": "signal", "digest": True}], "send_time": "07:30"}
    saved = client.put("/api/notifications/digest", json=body).json()
    assert saved["send_time"] == "07:30"
    assert [c["category"] for c in saved["categories"] if c["digest"]] == ["signal"]
    assert client.put("/api/notifications/digest", json={"send_time": "7"}).status_code == 422


def _dead(settings) -> int:
    now = datetime.now(UTC).isoformat(timespec="seconds")
    with SqliteState(settings.state.path) as state:
        nid = state.execute(
            "INSERT INTO notification_outbox (user_id, category, level, urgency, title, body,"
            " created_at) VALUES (?, 'order', 'info', 'normal', 'Order rejected', 'b', ?)",
            [DEFAULT_OWNER_ID, now],
        ).lastrowid
        return state.execute(
            "INSERT INTO notification_deliveries (notification_id, user_id, channel, target_id,"
            " status, next_attempt_at, last_error, created_at, updated_at)"
            " VALUES (?, ?, 'webpush', 'old', 'dead', ?, 'HTTP 400 at host', ?, ?)",
            [nid, DEFAULT_OWNER_ID, now, now, now],
        ).lastrowid


def test_failed_deliveries_are_listed_and_sent_again_once_a_minute(client, settings):
    """REQ-NOTIF-OPS-7."""
    client.headers.update(AUTH)
    first, second = _dead(settings), _dead(settings)
    items = client.get("/api/notifications/failed").json()["items"]
    assert {i["id"] for i in items} == {first, second}
    assert "last_error" not in items[0] and items[0]["title"] == "Order rejected"
    # No push device: the answer says what to do, and no turn is used up.
    refused = client.post(f"/api/notifications/failed/{first}/resend")
    assert refused.status_code == 422 and "Push no longer reaches you" in refused.text
    assert _subscribe(client).status_code == 201
    sent = client.post(f"/api/notifications/failed/{first}/resend")
    assert sent.status_code == 201 and sent.json() == {"deliveries": 1}
    again = client.post(f"/api/notifications/failed/{second}/resend")
    assert again.status_code == 429 and 1 <= int(again.headers["Retry-After"]) <= 60
    assert [i["id"] for i in client.get("/api/notifications/failed").json()["items"]] == [second]
    assert client.post("/api/notifications/failed/999999/resend").status_code == 404


def test_your_deliveries_are_listed_with_status_and_reason(client, settings):
    """REQ-NOTIF-DELIV-14: only the caller's rows, no channel error text."""
    assert client.get("/api/notifications/deliveries").status_code == 401
    client.headers.update(AUTH)
    dead = _dead(settings)
    items = client.get("/api/notifications/deliveries").json()["items"]
    assert [(i["id"], i["status"], i["channel"]) for i in items] == [(dead, "dead", "webpush")]
    [item] = items
    assert item["reason"] == "The channel did not take it after every try."
    assert item["ended_at"] is not None and item["sent_at"] is None
    assert "HTTP 400" not in str(item) and "last_error" not in item


def test_one_click_unsubscribe_needs_no_sign_in(settings, services, monkeypatch):
    """REQ-NOTIF-MAIL-3, RFC 8058."""
    monkeypatch.setenv("STONKS_SECRET_KEYS", f"k1:{generate_key()}")
    url = UnsubscribeLinks.from_env("https://testserver").url(DEFAULT_OWNER_ID, ["signal"])
    assert url is not None
    path = url.removeprefix("https://testserver")
    with TestClient(create_app(settings, services=services), client=REMOTE) as remote:
        # Opening the address changes nothing: mail scanners open every link.
        opened = remote.get(path, follow_redirects=False)
        assert opened.status_code == 303
        assert opened.headers["location"] == "/notifications/settings"
        prefs = "SELECT category, enabled FROM notification_prefs WHERE channel = 'email'"
        with SqliteState(settings.state.path) as state:
            assert state.sql(prefs) == []
        posted = remote.post(path, data={"List-Unsubscribe": "One-Click"})
        assert posted.status_code == 204
        with SqliteState(settings.state.path) as state:
            assert [tuple(r) for r in state.sql(prefs)] == [("signal", 0)]
        bad = remote.post("/api/notifications/unsubscribe?token=" + "x" * 40)
        assert bad.status_code == 404


def test_the_unsubscribe_token_is_no_sign_in(client, monkeypatch):
    """The token turns email off and opens nothing else."""
    monkeypatch.setenv("STONKS_SECRET_KEYS", f"k1:{generate_key()}")
    url = UnsubscribeLinks.from_env("https://testserver").url(DEFAULT_OWNER_ID, ["signal"])
    assert url is not None
    token = url.split("token=")[1]
    for path in ("/api/notifications/digest", "/api/notifications/failed"):
        assert client.get(f"{path}?token={token}").status_code == 401
        bearer = {"Authorization": f"Bearer {token}"}
        assert client.get(path, headers=bearer).status_code == 401
