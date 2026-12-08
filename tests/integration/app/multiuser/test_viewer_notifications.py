"""A viewer manages their own push devices, Telegram link and quiet hours
(owner decision NOTIF1, REQ-NOTIF-ROLE-2), but not preferences, the
webhook or alert rules, which stay with traders (REQ-NOTIF-ROLE-1)."""

from __future__ import annotations

import base64

ENDPOINT = "https://fcm.googleapis.com/fcm/send/viewer-device"
P256DH = base64.urlsafe_b64encode(b"\x04" + b"\x01" * 64).rstrip(b"=").decode()
AUTH_KEY = base64.urlsafe_b64encode(b"\x02" * 16).rstrip(b"=").decode()


def test_a_viewer_registers_and_removes_their_own_device(client, people):
    vic = people["vic"]["headers"]
    made = client.post(
        "/api/push/subscriptions",
        json={"endpoint": ENDPOINT, "keys": {"p256dh": P256DH, "auth": AUTH_KEY}},
        headers=vic,
    )
    assert made.status_code == 201, made.text
    device = made.json()["id"]
    listed = client.get("/api/push/subscriptions", headers=vic).json()["items"]
    assert [d["id"] for d in listed] == [device]
    assert client.delete(f"/api/push/subscriptions/{device}", headers=vic).status_code == 204


def test_a_viewer_sets_their_own_quiet_hours(client, people):
    vic = people["vic"]["headers"]
    resp = client.put(
        "/api/notifications/quiet-hours", json={"start": "22:00", "end": "07:00"}, headers=vic
    )
    assert resp.status_code == 200, resp.text
    assert (resp.json()["quiet_start"], resp.json()["quiet_end"]) == ("22:00", "07:00")


def test_a_viewer_still_cannot_change_preferences_or_the_webhook(client, people):
    vic = people["vic"]["headers"]
    prefs = client.put(
        "/api/notifications/preferences",
        json={"preferences": [{"category": "signal", "channel": "webpush", "enabled": False}]},
        headers=vic,
    )
    assert prefs.status_code == 403
    hook = client.put(
        "/api/notifications/webhook", json={"url": "https://hooks.example.com/x"}, headers=vic
    )
    assert hook.status_code == 403


def test_a_viewer_clears_their_own_feed(client, people):
    resp = client.post("/api/notifications/clear", headers=people["vic"]["headers"])
    assert resp.status_code == 200 and resp.json()["updated"] == 0
