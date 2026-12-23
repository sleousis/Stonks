"""Events, the minimal channel message, the channel registry and settings."""

from __future__ import annotations

import re

import pytest
import requests

from stonks.notify.channels import (
    Channel,
    DeliveryResult,
    LogChannel,
    WebhookChannel,
    build_channels,
    channel_names,
    register_channel,
)
from stonks.notify.events import (
    BODY_MAX,
    CATEGORIES,
    TITLE_MAX,
    TTL_SECONDS,
    Audience,
    Event,
    Message,
    batch_key,
    name_some,
    push_topic,
)
from stonks.notify.settings import NotifySettings


def _event(**kw) -> Event:
    base = {
        "category": "signal",
        "title": "AAPL.US: entry",
        "body": "momentum",
        "audience": Audience.admins(),
    }
    base.update(kw)
    return Event(**base)


def test_urgency_defaults_follow_category_and_level():
    assert _event().urgency == "normal"
    assert _event(category="risk").urgency == "high"
    assert _event(level="error").urgency == "high"
    assert _event(category="risk", urgency="low").urgency == "low"


def test_ttl_by_category():
    assert _event().ttl_seconds == 12 * 3600
    assert _event(category="risk").ttl_seconds == 24 * 3600
    assert _event(category="price_alert").ttl_seconds == 12 * 3600
    assert _event(category="event_alert").ttl_seconds == 24 * 3600
    assert _event(category="screen_alert").ttl_seconds == 24 * 3600


def test_price_and_event_alerts_have_their_own_categories():
    assert {"price_alert", "event_alert", "screen_alert"} <= set(CATEGORIES)
    assert set(TTL_SECONDS) == set(CATEGORIES)
    assert _event(category="price_alert").urgency == "normal"


def test_text_is_single_line_and_capped():
    e = _event(title="a\nb\r\tc" + "x" * 500, body="line1\nline2" + "y" * 1000)
    assert "\n" not in e.title and "\r" not in e.title
    assert len(e.title) <= TITLE_MAX
    assert len(e.body) <= BODY_MAX
    assert e.title.startswith("a b c")


@pytest.mark.parametrize(
    "link",
    [
        "https://evil.example/phish",
        "//evil.example/x",
        "/\\evil.example",
        "javascript:alert(1)",
        "signals",
        "/" + "a" * 600,
    ],
)
def test_deep_link_must_be_app_relative(link):
    with pytest.raises(ValueError):
        _event(deep_link=link)


def test_good_deep_link_is_kept():
    assert _event(deep_link="/signals?strategy=s1").deep_link == "/signals?strategy=s1"


def test_empty_title_rejected():
    with pytest.raises(ValueError):
        _event(title="   ")


def test_unknown_category_rejected():
    with pytest.raises(ValueError):
        _event(category="gossip")


def test_audiences():
    assert Audience.users("u1", "u2").user_ids == ("u1", "u2")
    assert Audience.owner_of("pf_1").portfolio_id == "pf_1"
    sub = Audience.subscribers("s1")
    assert sub.strategy_id == "s1" and sub.modes == ("notify",)
    with pytest.raises(ValueError):
        Audience.users()


def test_push_topic_is_short_urlsafe_and_opaque():
    topic = push_topic("signal:momentum:AAPL.US:entry:2026-01-05")
    assert re.fullmatch(r"[A-Za-z0-9_-]{1,32}", topic)
    assert "AAPL" not in topic
    assert push_topic("x") != push_topic("y")
    assert push_topic(None) is None


def _message(**kw) -> Message:
    base = {
        "notification_id": 1,
        "user_id": "usr_a",
        "category": "order",
        "level": "warning",
        "urgency": "normal",
        "title": "Order rejected",
        "body": "1 order rejected",
        "deep_link": "/orders",
        "dedupe_key": None,
        "ttl_seconds": 3600,
    }
    base.update(kw)
    return Message(**base)


def test_builtin_channels_are_registered():
    assert {"log", "webhook", "webpush", "email"} <= set(channel_names())


def test_build_channels_skips_unconfigured(monkeypatch):
    channels = build_channels(NotifySettings.from_env())
    assert "log" in channels and "webhook" in channels
    assert "webpush" not in channels  # no VAPID keys
    assert "email" not in channels  # no SMTP host


def test_register_channel_rejects_duplicates():
    with pytest.raises(ValueError):

        @register_channel("log")
        class Again(LogChannel):
            pass


def test_register_channel_requires_a_channel():
    with pytest.raises(TypeError):
        register_channel("nope")(object)  # type: ignore[arg-type]


def test_log_channel_sends(capsys):
    assert LogChannel().send(_message(), "").outcome == "sent"


class _Resp:
    def __init__(self, status: int) -> None:
        self.status_code = status

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            err = requests.HTTPError(
                f"{self.status_code} Client Error for url: https://hooks.example/T0/SECRET"
            )
            err.response = self  # type: ignore[attr-defined]
            raise err


class _Session:
    def __init__(self, status: int = 200, exc: Exception | None = None) -> None:
        self.status = status
        self.exc = exc
        self.calls: list[dict] = []

    def post(self, url, json=None, timeout=None, headers=None, allow_redirects=True, data=None):
        self.calls.append(
            {
                "url": url,
                "json": json,
                "data": data,
                "headers": dict(headers or {}),
                "allow_redirects": allow_redirects,
            }
        )
        if self.exc:
            raise self.exc
        return _Resp(self.status)


URL = "https://hooks.example/T0/SECRET"


def _resolve_to(address: str):
    def resolve(host, port, *args, **kwargs):
        return [(2, 1, 6, "", (address, port))]

    return resolve


PUBLIC = _resolve_to("93.184.216.34")


def test_webhook_channel_posts_minimal_body():
    session = _Session()
    result = WebhookChannel(session=session, resolver=PUBLIC).send(_message(), URL)
    assert result.outcome == "sent"
    [call] = session.calls
    assert call["url"] == URL
    assert call["json"]["title"] == "Order rejected"
    assert call["json"]["fields"] == {"category": "order", "deep_link": "/orders"}


def test_webhook_body_is_the_documented_versioned_schema():
    """REQ-NOTIF-MAIL-6: domain fields at the top, a schema name and version,
    and nothing else but the one-line text chat tools read."""
    from stonks.notify.webhook import WEBHOOK_SCHEMA, WEBHOOK_SCHEMA_VERSION

    session = _Session()
    WebhookChannel(session=session, resolver=PUBLIC).send(_message(), URL)
    body = session.calls[0]["json"]
    assert body["schema"] == WEBHOOK_SCHEMA == "stonks.notification"
    assert body["schema_version"] == WEBHOOK_SCHEMA_VERSION == 1
    assert body["category"] == "order"
    assert body["level"] == _message().level
    assert body["title"] == "Order rejected"
    assert body["body"] == _message().body
    assert body["deep_link"] == "/orders"
    # Version 1 keeps the earlier names, so a receiver written for them still works.
    assert body["message"] == body["body"]
    assert body["fields"] == {"category": "order", "deep_link": "/orders"}
    expected = {"schema", "schema_version", "category", "level", "title", "body", "deep_link"}
    assert set(body) == expected | {"message", "fields", "text"}


def test_the_webhook_schema_is_documented():
    from pathlib import Path

    doc = (Path(__file__).parents[2] / "docs" / "notifications-webhook.md").read_text("utf-8")
    for name in ("schema", "schema_version", "category", "level", "title", "body", "deep_link"):
        assert f"`{name}`" in doc


@pytest.mark.parametrize(
    ("status", "outcome"), [(500, "retry"), (429, "retry"), (404, "dead"), (400, "dead")]
)
def test_webhook_channel_classifies_http_errors_and_redacts(status, outcome):
    result = WebhookChannel(session=_Session(status), resolver=PUBLIC).send(_message(), URL)
    assert result.outcome == outcome
    assert "SECRET" not in (result.error or "")


def test_as05_webhook_channel_refuses_a_name_that_resolves_inside():
    session = _Session()
    result = WebhookChannel(session=session, resolver=_resolve_to("10.0.0.5")).send(_message(), URL)
    assert result.outcome == "dead" and session.calls == []
    assert "SECRET" not in (result.error or "")


def test_as05_webhook_channel_never_follows_a_redirect():
    session = _Session(302)
    result = WebhookChannel(session=session, resolver=PUBLIC).send(_message(), URL)
    assert result.outcome == "dead"
    assert session.calls[0]["allow_redirects"] is False


def test_webhook_channel_network_error_retries_redacted():
    exc = requests.ConnectionError(f"Max retries exceeded with url: {URL}")
    result = WebhookChannel(session=_Session(exc=exc), resolver=PUBLIC).send(_message(), URL)
    assert result.outcome == "retry"
    assert "SECRET" not in (result.error or "")


def test_delivery_result_constructors():
    assert DeliveryResult.sent().outcome == "sent"
    assert DeliveryResult.retry("x", after=5).retry_after == 5
    assert DeliveryResult.gone("x").outcome == "gone"
    assert DeliveryResult.dead("x").outcome == "dead"


def test_channel_is_abstract():
    with pytest.raises(TypeError):
        Channel()  # type: ignore[abstract]


def test_settings_read_env_and_hide_secrets(monkeypatch):
    monkeypatch.setenv("STONKS_VAPID_PUBLIC_KEY", "pub")
    monkeypatch.setenv("STONKS_VAPID_PRIVATE_KEY", "priv-SECRET")
    monkeypatch.setenv("STONKS_VAPID_SUBJECT", "mailto:ops@example.com")
    monkeypatch.setenv("STONKS_SMTP_HOST", "smtp.example.com")
    monkeypatch.setenv("STONKS_SMTP_PASSWORD", "pw-SECRET")
    monkeypatch.setenv("STONKS_SMTP_FROM", "stonks@example.com")
    monkeypatch.setenv("STONKS_NOTIFY_MAX_ATTEMPTS", "3")
    s = NotifySettings.from_env()
    assert s.webpush.configured and s.smtp.configured
    assert s.outbox.max_attempts == 3
    assert s.smtp.sender == "stonks@example.com"
    assert "SECRET" not in repr(s)
    assert set(s.secrets()) == {"priv-SECRET", "pw-SECRET"}


def test_deploy_notices_have_their_own_category():
    """REQ-OPS-CD-29: update notices are a category an admin can route."""
    assert "deploy" in CATEGORIES
    assert _event(category="deploy").ttl_seconds == 24 * 3600
    assert _event(category="deploy").urgency == "normal"
    assert _event(category="deploy", level="error").urgency == "high"


def test_webhook_channel_signs_the_exact_body_with_the_persons_secret():
    """REQ-NOTIF-MAIL-5: an HMAC-SHA256 of the raw body, keyed by the
    person's signing secret, so the receiver can prove it came from Stonks."""
    import hashlib
    import hmac
    import json as jsonlib

    from stonks.notify.webhook import SIGNATURE_HEADER, WebhookTarget, sign_body

    session = _Session()
    target = WebhookTarget(url=URL, secret="whsec_test")
    result = WebhookChannel(session=session, resolver=PUBLIC).send(_message(), target)
    assert result.outcome == "sent"
    [call] = session.calls
    raw = call["data"]
    assert isinstance(raw, bytes) and call["json"] is None
    expected = "sha256=" + hmac.new(b"whsec_test", raw, hashlib.sha256).hexdigest()
    assert call["headers"][SIGNATURE_HEADER] == expected == sign_body("whsec_test", raw)
    assert call["headers"]["Content-Type"] == "application/json"
    assert jsonlib.loads(raw)["title"] == "Order rejected"
    # The secret itself never travels.
    assert "whsec_test" not in raw.decode() and "whsec_test" not in str(call["headers"])


def test_webhook_target_never_shows_its_secret():
    from stonks.notify.webhook import WebhookTarget

    text = repr(WebhookTarget(url=URL, secret="whsec_test"))
    assert "whsec_test" not in text and "SECRET" not in text


def test_a_body_names_at_most_five_tickers_and_counts_the_rest():
    tickers = [f"T{i}.US" for i in range(8)]
    assert name_some(tickers) == "T0.US, T1.US, T2.US, T3.US, T4.US and 3 more"
    assert name_some(tickers[:5]) == "T0.US, T1.US, T2.US, T3.US, T4.US"
    assert name_some(["A.US", "A.US"]) == "A.US"  # two orders, one ticker


def test_a_batch_key_names_the_batch_whatever_its_order():
    assert batch_key(["b", "a"]) == batch_key(["a", "b"]) != batch_key(["a"])
    assert len(batch_key(["a"] * 500)) == 16


@pytest.mark.parametrize(
    ("link", "alert_id", "opened"),
    [
        ("/orders", 7, "/orders?notice=7"),
        ("/orders?tab=open", 7, "/orders?tab=open&notice=7"),
        ("/strategies/m#signals", 7, "/strategies/m?notice=7#signals"),
        ("/orders", None, "/orders"),
        (None, 7, None),
    ],
)
def test_an_opened_link_names_its_feed_row(link, alert_id, opened):
    """REQ-NOTIF-FEED-11: push, email and Telegram links mark the row read."""
    message = Message(
        notification_id=1,
        user_id="u",
        category="order",
        level="info",
        urgency="normal",
        title="t",
        body="",
        deep_link=link,
        dedupe_key=None,
        ttl_seconds=60,
        alert_id=alert_id,
    )
    assert message.open_link == opened
