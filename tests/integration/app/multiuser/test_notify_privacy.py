"""No route lets anyone, an admin included, read another person's feed,
preferences, push devices, deliveries or webhook URL (REQ-NOTIF-ROLE-5).
Admins see totals only (memory: accounts policy)."""

from __future__ import annotations

import re

from fastapi.routing import APIRoute

from stonks.api import routers
from stonks.store.state import SqliteState

NOW = "2026-09-26T00:00:00+00:00"
FEED = "BOBFEEDTITLE"
BODY = "BOBNOTEBODY"
ENDPOINT = "https://fcm.googleapis.com/fcm/send/BOBPUSHENDPOINT"
AGENT = "BOBPHONEAGENT"
HOOK = "https://hooks.example.net/BOBWEBHOOKPATH"
ERROR = "BOBDELIVERYERROR"
MARKERS = [FEED, BODY, "BOBPUSHENDPOINT", AGENT, "hooks.example.net", "BOBWEBHOOKPATH", ERROR]
#: A read that stays open for a minute per call: it carries topics, not rows.
#: test_api_auth.py still walks it for another person's data.
ENDLESS = {"/api/console/events"}


def _seed_bobs_notifications(path, bob_id: str) -> dict[str, str]:
    with SqliteState(path) as state:
        alert = state.execute(
            "INSERT INTO alerts (level, title, message, created_at, user_id, category)"
            " VALUES ('info', ?, ?, ?, ?, 'system')",
            [FEED, BODY, NOW, bob_id],
        ).lastrowid
        note = state.execute(
            "INSERT INTO notification_outbox (user_id, category, level, urgency, title, body,"
            " alert_id, created_at) VALUES (?, 'system', 'info', 'normal', ?, ?, ?, ?)",
            [bob_id, FEED, BODY, alert, NOW],
        ).lastrowid
        state.execute(
            "INSERT INTO push_subscriptions (id, user_id, endpoint, p256dh, auth, user_agent,"
            " created_at) VALUES ('psh_bob', ?, ?, 'k', 'a', ?, ?)",
            [bob_id, ENDPOINT, AGENT, NOW],
        )
        state.execute(
            "INSERT INTO notification_deliveries (notification_id, user_id, channel, target_id,"
            " status, next_attempt_at, last_error, created_at, updated_at)"
            " VALUES (?, ?, 'webpush', 'psh_bob', 'failed', ?, ?, ?, ?)",
            [note, bob_id, NOW, ERROR, NOW, NOW],
        )
        state.execute(
            "INSERT INTO notification_prefs (user_id, category, strategy_id, channel, enabled,"
            " updated_at) VALUES (?, 'signal', 'bah_active', 'email', 1, ?)",
            [bob_id, NOW],
        )
        state.execute(
            "INSERT INTO notification_settings (user_id, quiet_start, quiet_end, webhook_url,"
            " updated_at) VALUES (?, '22:00', '07:00', ?, ?)",
            [bob_id, HOOK, NOW],
        )
    return {
        "user_id": bob_id,
        "device_id": "psh_bob",
        "notification_id": str(note),
        "alert_id": str(alert),
        "id": str(alert),
    }


def _get_routes() -> list[str]:
    mounted = [
        *routers.API_ROUTERS,
        *routers.TOKEN_ROUTERS,
        *routers.STREAM_ROUTERS,
        *routers.PUBLIC_ROUTERS,
    ]
    return sorted(
        {
            r.path
            for router in mounted
            for r in router.routes
            if isinstance(r, APIRoute) and "GET" in r.methods
        }
    )


def test_bob_sees_his_own_notifications(client, settings, people):
    _seed_bobs_notifications(settings.state.path, people["bob"]["id"])
    bob = people["bob"]["headers"]
    assert FEED in client.get("/api/notifications", headers=bob).text
    prefs = client.get("/api/notifications/preferences", headers=bob).json()
    assert prefs["webhook"] == "https://hooks.example.net/***"
    assert "BOBWEBHOOKPATH" not in str(prefs)
    assert AGENT in client.get("/api/push/subscriptions", headers=bob).text


def test_no_route_shows_an_admin_another_persons_notifications(client, settings, people):
    """Ada is an admin with the admin scope. Every GET route, with Bob's
    ids in the path and in ``user_id``, shows none of Bob's feed, devices,
    deliveries, preferences or webhook."""
    settings.api.rate_ceiling_per_minute = 0  # a 429 would hide the routes after it
    ids = _seed_bobs_notifications(settings.state.path, people["bob"]["id"])
    for who in ("ada", "alice", "vic"):
        headers = people[who]["headers"]
        for route in _get_routes():
            if route in ENDLESS:
                continue
            url = re.sub(r"\{(\w+)\}", lambda m: ids.get(m.group(1), "x"), route)
            for params in ({}, {"user_id": ids["user_id"]}):
                resp = client.get(url, params=params, headers=headers)
                assert resp.status_code != 429, (who, route)
                assert resp.status_code < 500 or resp.status_code == 503, (who, route)
                for marker in MARKERS:
                    assert marker not in resp.text, (who, route, params, marker)
        # Their own feed, preferences and devices are their own.
        assert FEED not in client.get("/api/notifications", headers=headers).text
        prefs = client.get("/api/notifications/preferences", headers=headers).json()
        assert prefs["webhook"] is None
