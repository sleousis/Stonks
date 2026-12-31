"""The owner's notification decisions on the feed and the webhook:

- a person clears their own feed; the rows stay for the audit trail
  (REQ-NOTIF-DELIV-9);
- outbox, delivery and feed rows older than 180 days are pruned, dead
  deliveries kept 30 days for diagnosis (REQ-NOTIF-DELIV-9);
- setting a webhook makes a signing secret, shown once (REQ-NOTIF-MAIL-5).
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from stonks.accounts import AccountsError
from stonks.notify import service
from stonks.notify.events import Audience, Event
from stonks.notify.retention import prune_notifications
from stonks.notify.router import NotificationRouter, iso
from stonks.notify.settings import OutboxSettings

from .conftest import NOW, Clock
from .fakes import FakeChannel

WEBHOOK = "https://hooks.example.com/T0/B0/SECRETPATH"


@pytest.fixture(autouse=True)
def _public_dns(monkeypatch):
    monkeypatch.setattr(service, "_host_is_public", lambda host: True)


def _publish(state, user_id: str, clock: Clock, title: str = "Hello", *, channels=None) -> int:
    router = NotificationRouter(state, channels or {}, OutboxSettings(), clock=clock)
    [nid] = router.publish(
        Event(category="system", title=title, body="b", audience=Audience.users(user_id))
    ).notification_ids
    return nid


# ---- clear feed -----------------------------------------------------------------------


def test_clearing_hides_your_feed_but_keeps_the_rows(state, users, alice_scope, bob_scope, clock):
    alice, bob = users["alice"].id, users["bob"].id
    _publish(state, alice, clock, "one")
    _publish(state, alice, clock, "two")
    _publish(state, bob, clock, "bob's")

    assert service.clear_feed(state, alice_scope) == 2
    assert service.list_notifications(state, alice_scope) == []
    assert service.unread_count(state, alice_scope) == 0
    # Bob's feed is untouched.
    assert [i.title for i in service.list_notifications(state, bob_scope)] == ["bob's"]
    # The rows stay, so the audit trail keeps its copy.
    assert state.sql("SELECT COUNT(*) FROM alerts WHERE user_id = ?", [alice])[0][0] == 2
    [audit] = state.sql("SELECT * FROM audit_log WHERE action = 'notify.feed.clear'")
    assert audit["target_id"] == alice and '"cleared": 2' in audit["details_json"]
    # New notifications show again after a clear.
    _publish(state, alice, clock, "three")
    assert [i.title for i in service.list_notifications(state, alice_scope)] == ["three"]
    assert service.clear_feed(state, alice_scope) == 1
    assert service.clear_feed(state, alice_scope) == 0


# ---- retention ------------------------------------------------------------------------


def _age(state, nid: int, days: int) -> None:
    when = iso(NOW - timedelta(days=days))
    state.execute("UPDATE notification_outbox SET created_at = ? WHERE id = ?", [when, nid])
    state.execute(
        "UPDATE alerts SET created_at = ? WHERE id ="
        " (SELECT alert_id FROM notification_outbox WHERE id = ?)",
        [when, nid],
    )
    state.execute(
        "UPDATE notification_deliveries SET created_at = ?, updated_at = ? WHERE notification_id = ?",
        [when, when, nid],
    )


def test_rows_past_retention_are_pruned_and_recent_dead_rows_kept(state, users, clock):
    alice = users["alice"].id
    hook = {"webhook": FakeChannel("webhook", default_enabled=True)}
    old = _publish(state, alice, clock, "old", channels=hook)
    recent = _publish(state, alice, clock, "recent", channels=hook)
    dead = _publish(state, alice, clock, "old but died lately", channels=hook)
    _age(state, old, 181)
    _age(state, recent, 150)
    _age(state, dead, 200)
    state.execute(
        "UPDATE notification_deliveries SET status = 'dead', updated_at = ? WHERE notification_id = ?",
        [iso(NOW - timedelta(days=10)), dead],
    )

    out = prune_notifications(state, OutboxSettings(), now=NOW)

    left = {r["id"] for r in state.sql("SELECT id FROM notification_outbox")}
    assert left == {recent, dead}
    assert out["outbox"] == 1 and out["deliveries"] == 1 and out["feed"] == 1
    titles = {r["title"] for r in state.sql("SELECT title FROM alerts")}
    assert titles == {"recent", "old but died lately"}
    # 25 days later the dead row has had its 30 days: it goes too.
    later = prune_notifications(state, OutboxSettings(), now=NOW + timedelta(days=25))
    assert later["outbox"] == 1
    assert {r["id"] for r in state.sql("SELECT id FROM notification_outbox")} == {recent}


def test_retention_is_a_setting(state, users, clock):
    alice = users["alice"].id
    nid = _publish(state, alice, clock)
    _age(state, nid, 40)
    assert prune_notifications(state, OutboxSettings(retention_days=180), now=NOW)["outbox"] == 0
    assert prune_notifications(state, OutboxSettings(retention_days=30), now=NOW)["outbox"] == 1


def test_the_daily_cleanup_job_prunes_notifications(state, users, clock):
    from types import SimpleNamespace

    from stonks.auth import AuthSettings
    from stonks.config import AccountsConfig
    from stonks.signup.cleanup import run_cleanup

    nid = _publish(state, users["alice"].id, clock)
    _age(state, nid, 365)
    path = state.sql("PRAGMA database_list")[0]["file"]
    settings = SimpleNamespace(
        state=SimpleNamespace(path=path), auth=AuthSettings(), accounts=AccountsConfig()
    )
    out = run_cleanup(settings, clock=lambda: NOW)
    assert out["notifications_pruned"] == 1
    assert state.sql("SELECT COUNT(*) FROM notification_outbox")[0][0] == 0


# ---- webhook signing secret -------------------------------------------------------------


def test_setting_a_webhook_shows_a_new_secret_once(state, users, alice_scope):
    prefs = service.set_webhook(state, alice_scope, WEBHOOK)
    secret = prefs.new_webhook_secret
    assert secret and secret.startswith("whsec_") and len(secret) > 30
    assert prefs.webhook_signed is True
    again = service.get_preferences(state, alice_scope)
    assert again.new_webhook_secret is None and again.webhook_signed is True
    [row] = state.sql("SELECT webhook_secret FROM notification_settings")
    assert row["webhook_secret"] == secret
    # The audit row holds neither the path nor the secret.
    for r in state.sql("SELECT details_json FROM audit_log"):
        assert secret not in (r["details_json"] or "") and "SECRETPATH" not in (
            r["details_json"] or ""
        )


def test_rotating_makes_a_new_secret_and_removing_the_webhook_drops_it(state, users, alice_scope):
    first = service.set_webhook(state, alice_scope, WEBHOOK).new_webhook_secret
    second = service.rotate_webhook_secret(state, alice_scope)
    assert second != first and second.startswith("whsec_")
    service.set_webhook(state, alice_scope, None)
    [row] = state.sql("SELECT webhook_url, webhook_secret FROM notification_settings")
    assert row["webhook_url"] is None and row["webhook_secret"] is None
    assert service.get_preferences(state, alice_scope).webhook_signed is False
    with pytest.raises(AccountsError):
        service.rotate_webhook_secret(state, alice_scope)


def test_the_webhook_channel_signs_with_the_stored_secret(state, users, alice_scope):
    from stonks.notify.channels import WebhookChannel

    secret = service.set_webhook(state, alice_scope, WEBHOOK).new_webhook_secret
    target = WebhookChannel().resolve(state, users["alice"].id, "")
    assert target is not None and target.url == WEBHOOK and target.secret == secret


def test_old_alerts_for_admins_go_too(state):
    for title, days in (("old", 181), ("new", 179)):
        state.execute(
            "INSERT INTO alerts (level, title, message, created_at) VALUES ('error', ?, 'm', ?)",
            [title, iso(NOW - timedelta(days=days))],
        )
    assert prune_notifications(state, OutboxSettings(), now=NOW)["feed"] == 1
    assert [r["title"] for r in state.sql("SELECT title FROM alerts")] == ["new"]
