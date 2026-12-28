"""Health lists the outside channels this install can send on (REQ-NOTIF-OPS-6)
and the push devices still on an old key (REQ-NOTIF-PUSH-13)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from stonks.config import HealthConfig
from stonks.notify.settings import NotifySettings, SmtpSettings, WebPushSettings
from stonks.notify.webpush import generate_vapid_keys
from stonks.production.channel_checks import notify_channel_checks
from stonks.production.health import check_health
from stonks.store.state import SqliteState
from stonks.telegram.token_state import mark_refused

NOW = datetime(2026, 12, 15, tzinfo=UTC)
KEYS = generate_vapid_keys()


@pytest.fixture
def state(tmp_path, monkeypatch):
    monkeypatch.delenv("STONKS_TELEGRAM_BOT_TOKEN", raising=False)
    with SqliteState(tmp_path / "s.sqlite") as s:
        s.migrate()
        yield s


def _settings(push: bool = True, smtp: bool = True) -> NotifySettings:
    webpush = (
        WebPushSettings(
            public_key=KEYS.public_key, private_key=KEYS.private_key, subject="mailto:a@b.example"
        )
        if push
        else WebPushSettings(public_key=None, private_key=None, subject=None)
    )
    mail = (
        SmtpSettings(host="smtp.example", sender="stonks@example.com")
        if smtp
        else SmtpSettings(host=None, sender=None)
    )
    return NotifySettings(webpush=webpush, smtp=mail)


def _by_name(checks):
    return {c.name: c for c in checks}


def test_every_channel_set_is_ok(state, monkeypatch):
    monkeypatch.setenv("STONKS_TELEGRAM_BOT_TOKEN", "1:abc")
    checks = _by_name(notify_channel_checks(state, _settings()))
    for name in (
        "notification_channel_push",
        "notification_channel_email",
        "notification_channel_telegram",
    ):
        assert checks[name].ok, checks[name]
    assert checks["notification_push_old_key"].ok


def test_a_missing_channel_is_a_warning_not_an_error(state):
    checks = _by_name(notify_channel_checks(state, _settings(push=False, smtp=False)))
    for name in (
        "notification_channel_push",
        "notification_channel_email",
        "notification_channel_telegram",
    ):
        assert not checks[name].ok and checks[name].warning, checks[name]
    assert "STONKS_VAPID" in checks["notification_channel_push"].detail
    assert "STONKS_SMTP" in checks["notification_channel_email"].detail
    assert "STONKS_TELEGRAM_BOT_TOKEN" in checks["notification_channel_telegram"].detail
    # No old-key count without push keys.
    assert "notification_push_old_key" not in checks


def test_a_refused_bot_token_is_a_warning(state, monkeypatch):
    monkeypatch.setenv("STONKS_TELEGRAM_BOT_TOKEN", "1:abc")
    mark_refused(state, now=NOW)
    check = _by_name(notify_channel_checks(state, _settings()))["notification_channel_telegram"]
    assert not check.ok and check.warning and "refused" in check.detail
    assert "1:abc" not in check.detail


def test_devices_on_an_old_key_are_counted(state):
    from stonks.accounts import Role, UserRepository

    uid = (
        UserRepository(state)
        .create(display_name="a", role=Role.TRADER, actor="t", email="a@example.com")
        .id
    )
    for i, key in enumerate(["old", "old", KEYS.public_key, None]):
        state.execute(
            "INSERT INTO push_subscriptions (id, user_id, endpoint, p256dh, auth, created_at,"
            " vapid_key) VALUES (?, ?, ?, 'p', 'a', '2026-12-01', ?)",
            [f"psh_{i}", uid, f"https://fcm.googleapis.com/fcm/send/{i}", key],
        )
    state.execute(
        "INSERT INTO push_subscriptions (id, user_id, endpoint, p256dh, auth, created_at,"
        " vapid_key, revoked_at) VALUES ('psh_gone', ?, 'https://fcm.googleapis.com/x', 'p',"
        " 'a', '2026-12-01', 'old', '2026-12-02')",
        [uid],
    )
    check = _by_name(notify_channel_checks(state, _settings()))["notification_push_old_key"]
    assert not check.ok and check.warning
    assert check.detail.startswith("2 devices on an old push key")


def test_health_includes_the_channel_checks_and_stays_healthy(state, monkeypatch):
    monkeypatch.delenv("STONKS_VAPID_PUBLIC_KEY", raising=False)
    report = check_health(state, None, [], HealthConfig(), NOW, lake_problem="none here")
    names = {c.name for c in report.checks}
    assert "notification_channel_telegram" in names
    assert all(c.name not in {f.name for f in report.failures} for c in report.checks if c.warning)
