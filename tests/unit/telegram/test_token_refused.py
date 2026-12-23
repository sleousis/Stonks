"""A bot token Telegram refuses (REQ-NOTIF-TG-14): one admin alert, no more
sends until the token changes."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from stonks.accounts import Role, UserRepository
from stonks.notify.channels import DeliveryResult
from stonks.notify.events import Message
from stonks.store.state import SqliteState
from stonks.telegram.api import TelegramApiError
from stonks.telegram.channel import TelegramChannel
from stonks.telegram.fake import FakeTelegramApi
from stonks.telegram.links import LinkStore
from stonks.telegram.token_state import clear_refused, mark_refused, token_refused

NOW = datetime(2026, 12, 15, tzinfo=UTC)
REFUSED = TelegramApiError("sendMessage: HTTP 401: Unauthorized", status=401, retryable=False)
ALERT_TITLE = "Telegram refused the bot token"


@pytest.fixture
def state(tmp_path, monkeypatch):
    monkeypatch.setenv("STONKS_TELEGRAM_BOT_TOKEN", "1:first")
    with SqliteState(tmp_path / "s.sqlite") as s:
        s.migrate()
        yield s


def _user(state, role=Role.TRADER, name="a") -> str:
    return (
        UserRepository(state)
        .create(display_name=name, role=role, actor="service:test", email=f"{name}@example.com")
        .id
    )


def _linked(state) -> str:
    uid = _user(state)
    store = LinkStore(state)
    store.redeem(store.create_code(uid, minutes=5, actor="t")[0], "77", "alice")
    return uid


def _message(uid: str) -> Message:
    return Message(
        notification_id=1,
        user_id=uid,
        category="order",
        level="info",
        urgency="normal",
        title="AAPL.US filled",
        body="bought 10",
        deep_link="/orders",
        dedupe_key=None,
        ttl_seconds=60,
    )


def _admin_alerts(state, admin: str) -> list[dict]:
    return state.sql(
        "SELECT title, category FROM alerts WHERE user_id = ? AND title = ?",
        [admin, ALERT_TITLE],
    )


def test_a_401_stops_sends_and_alerts_admins_once(state):
    boss = _user(state, Role.ADMIN, "boss")
    uid = _linked(state)
    api = FakeTelegramApi(send_error=REFUSED)
    channel = TelegramChannel(api)
    result = channel.send(_message(uid), "77")
    assert result.outcome == "dead"
    channel.on_failed(state, uid, "77", result, NOW)

    assert token_refused(state)
    assert channel.targets(state, uid) == []
    assert channel.resolve(state, uid, "77") is None
    alerts = _admin_alerts(state, boss)
    assert len(alerts) == 1 and alerts[0]["category"] == "system"
    assert not _admin_alerts(state, uid)  # admins only
    # The link stays: the person did nothing wrong.
    assert LinkStore(state).for_user(uid) is not None

    # A second refusal (another worker pass) raises no second alert.
    again = TelegramChannel(FakeTelegramApi(send_error=REFUSED))
    again.on_failed(state, uid, "77", again.send(_message(uid), "77"), NOW)
    assert len(_admin_alerts(state, boss)) == 1


def test_a_new_token_sends_again(state, monkeypatch):
    uid = _linked(state)
    assert mark_refused(state, now=NOW) is True
    assert mark_refused(state, now=NOW) is False
    assert TelegramChannel(FakeTelegramApi()).targets(state, uid) == []
    monkeypatch.setenv("STONKS_TELEGRAM_BOT_TOKEN", "1:second")
    assert not token_refused(state)
    assert TelegramChannel(FakeTelegramApi()).targets(state, uid) == ["77"]


def test_a_token_telegram_takes_again_sends_again(state):
    """A 401 that was Telegram's own trouble must not silence alerts for good."""
    boss = _user(state, Role.ADMIN, "boss")
    uid = _linked(state)
    assert clear_refused(state) is False  # nothing to clear
    mark_refused(state, now=NOW)
    assert clear_refused(state) is True
    assert not token_refused(state)
    assert TelegramChannel(FakeTelegramApi()).targets(state, uid) == ["77"]
    # A later refusal is news again.
    assert mark_refused(state, now=NOW + timedelta(days=1)) is True
    assert len(_admin_alerts(state, boss)) == 2


def test_other_failures_do_not_mark_the_token(state):
    uid = _linked(state)
    channel = TelegramChannel(FakeTelegramApi())
    channel.on_failed(state, uid, "77", DeliveryResult.dead("HTTP 400: bad"), NOW)
    channel.on_failed(state, uid, "77", DeliveryResult.retry("HTTP 502"), NOW)
    assert not token_refused(state)


def test_the_marker_never_stores_the_token(state):
    mark_refused(state, now=NOW)
    values = " ".join(r["value"] for r in state.sql("SELECT value FROM telegram_bot_state"))
    assert "1:first" not in values and "first" not in values


def test_without_a_token_nothing_is_refused(state, monkeypatch):
    monkeypatch.delenv("STONKS_TELEGRAM_BOT_TOKEN")
    assert mark_refused(state, now=NOW) is False
    assert not token_refused(state)
