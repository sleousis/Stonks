"""One-click unsubscribe from alert email (REQ-NOTIF-MAIL-3, RFC 8058)."""

from __future__ import annotations

from urllib.parse import parse_qs, urlsplit

import pytest

from stonks.notify.events import Audience, Event
from stonks.notify.prefs import Preference, PreferenceStore
from stonks.notify.router import NotificationRouter
from stonks.notify.settings import OutboxSettings
from stonks.notify.unsubscribe import UnsubscribeLinks, unsubscribe_email
from stonks.security import KeyRing, SecretBox

from .conftest import NOW
from .fakes import FakeChannel


def _links(base: str | None = "https://stonks.example", byte: bytes = b"k") -> UnsubscribeLinks:
    return UnsubscribeLinks(SecretBox(KeyRing([("k1", byte * 32)])), base)


def _token(url: str) -> str:
    parts = urlsplit(url)
    assert parts.scheme == "https" and parts.path == "/api/notifications/unsubscribe"
    return parse_qs(parts.query)["token"][0]


def test_a_link_names_the_person_and_the_categories_only():
    links = _links()
    url = links.url("usr_a", ["signal"])
    assert url is not None and "usr_a" not in url
    assert links.read(_token(url)) == ("usr_a", ("signal",))


def test_no_link_without_https_or_a_key():
    # RFC 8058 needs an https URL.
    assert _links("http://stonks.example").url("u", ["signal"]) is None
    assert _links(None).url("u", ["signal"]) is None
    assert UnsubscribeLinks(None, "https://stonks.example").url("u", ["signal"]) is None


def test_a_forged_or_changed_token_reads_as_nothing():
    links = _links()
    token = _token(links.url("usr_a", ["signal"]) or "")
    # Not the last character: some of its bits are padding, so a change there
    # can leave the very same token.
    flipped = token[:-9] + ("A" if token[-9] != "A" else "B") + token[-8:]
    assert links.read(flipped) is None
    assert links.read("nope") is None
    assert _links(byte=b"x").read(token) is None


@pytest.fixture
def alice(state, users):
    uid = users["alice"].id
    PreferenceStore(state).set(
        uid,
        [
            Preference("signal", "email", True),
            Preference("order", "email", True),
            Preference("signal", "email", True, strategy_id="momentum"),
        ],
        now=NOW,
    )
    return uid


def test_it_turns_email_off_for_that_category_only(state, alice, clock):
    channels = {"email": FakeChannel("email", fallback=True), "webhook": FakeChannel("webhook")}
    router = NotificationRouter(state, channels, OutboxSettings(), clock=clock)

    def event(category="signal", **kw):
        return Event(category=category, title="t", body="b", audience=Audience.users(alice), **kw)

    assert router.publish(event()).deliveries == 1
    assert unsubscribe_email(state, alice, ("signal",), now=NOW) is True
    # What was still queued for that category is not sent.
    rows = state.sql("SELECT status FROM notification_deliveries")
    assert [r["status"] for r in rows] == ["skipped"]
    assert router.publish(event()).deliveries == 0
    assert router.publish(event(strategy_id="momentum")).deliveries == 0
    assert router.publish(event("order")).deliveries == 1
    # Twice is fine: the mail client may post again.
    assert unsubscribe_email(state, alice, ("signal",), now=NOW) is True
    audit = state.sql("SELECT action FROM audit_log WHERE action = 'notify.email.unsubscribe'")
    assert len(audit) == 2


def test_an_unknown_person_or_category_changes_nothing(state, alice):
    assert unsubscribe_email(state, "usr_gone", ("signal",), now=NOW) is False
    assert unsubscribe_email(state, alice, ("nope",), now=NOW) is False
