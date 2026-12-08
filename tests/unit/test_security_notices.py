"""Security notice text, device and place labels (REQ-ACCT-AUTH-15)."""

from __future__ import annotations

import pytest

from stonks.auth.notices import (
    SESSIONS_LINK,
    SecurityNotice,
    describe_device,
    describe_place,
    notice_event,
    router_notifier,
)

FIREFOX_WIN = "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:133.0) Gecko/20100101 Firefox/133.0"
CHROME_ANDROID = (
    "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko)"
    " Chrome/131.0 Mobile Safari/537.36"
)
SAFARI_IPHONE = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15"
    " (KHTML, like Gecko) Version/18.1 Mobile/15E148 Safari/604.1"
)
EDGE_WIN = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko)"
    " Chrome/131.0 Safari/537.36 Edg/131.0"
)


@pytest.mark.parametrize(
    ("ua", "label"),
    [
        (FIREFOX_WIN, "Firefox on Windows"),
        (CHROME_ANDROID, "Chrome on Android"),
        (SAFARI_IPHONE, "Safari on iOS"),
        (EDGE_WIN, "Edge on Windows"),
        ("curl/8.5.0", "curl"),
        (None, "Unknown device"),
        ("", "Unknown device"),
        ("SomethingElse/1.0", "Unknown device"),
    ],
)
def test_describe_device(ua, label):
    assert describe_device(ua) == label


@pytest.mark.parametrize(
    ("ip", "place"),
    [
        ("127.0.0.1", "This computer"),
        ("::1", "This computer"),
        ("100.101.102.103", "Tailscale"),
        ("192.168.1.20", "Home network"),
        ("10.0.0.1", "Home network"),
        ("8.8.8.8", "Internet"),
        (None, "Unknown network"),
        ("not an ip", "Unknown network"),
    ],
)
def test_describe_place(ip, place):
    assert describe_place(ip) == place


def test_sign_in_is_sent_only_when_new_or_after_failures():
    assert not SecurityNotice("u1", "sign_in").worth_sending
    assert SecurityNotice("u1", "sign_in", new_device=True).worth_sending
    assert SecurityNotice("u1", "sign_in", failures=2).worth_sending
    assert SecurityNotice("u1", "password_changed").worth_sending


def test_unknown_kind_is_refused():
    with pytest.raises(ValueError):
        SecurityNotice("u1", "nope")  # type: ignore[arg-type]


def test_sign_in_event_names_device_place_and_failures():
    event = notice_event(
        SecurityNotice(
            "u1", "sign_in", ip="100.64.0.5", user_agent=FIREFOX_WIN, new_device=True, failures=3
        )
    )
    assert event.title == "New sign-in after failed tries"
    assert "Firefox on Windows, Tailscale" in event.body
    assert "3 failed tries" in event.body
    assert event.audience.user_ids == ("u1",)
    assert event.category == "system" and event.urgency == "high"
    assert event.deep_link == SESSIONS_LINK
    # The IP address itself never goes to push services.
    assert "100.64.0.5" not in event.body


def test_credential_change_events():
    assert notice_event(SecurityNotice("u1", "password_changed")).title == (
        "Your password was changed"
    )
    token = notice_event(SecurityNotice("u1", "token_created", token_name="backup"))
    assert "backup" in token.body
    assert "Not you?" in token.body


def test_router_notifier_skips_quiet_sign_ins():
    sent = []
    notify = router_notifier(lambda state, event: sent.append(event))
    notify(None, SecurityNotice("u1", "sign_in"))  # type: ignore[arg-type]
    notify(None, SecurityNotice("u1", "mfa_reset"))  # type: ignore[arg-type]
    assert [e.title for e in sent] == ["Your two-step sign-in was reset"]
