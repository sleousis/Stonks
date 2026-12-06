"""The Google Calendar provider against a fake Google (REQ-UNIV-CAL-24):
consent URL, code exchange, calendar list, upsert by stable id, delete."""

from __future__ import annotations

import json
from datetime import date
from urllib.parse import parse_qs, urlparse

import httpx2
import pytest

from stonks.calendars.ical import CalendarItem
from stonks.calendars.push.base import PushError
from stonks.calendars.push.google import GoogleCalendarProvider, event_id
from stonks.calendars.push.registry import provider_names
from stonks.calendars.push.settings import CalendarPushSettings

ENV = {
    "STONKS_GOOGLE_CALENDAR_CLIENT_ID": "cid",
    "STONKS_GOOGLE_CALENDAR_CLIENT_SECRET": "sec",
}


class FakeGoogle:
    def __init__(self) -> None:
        self.events: dict[str, dict] = {}
        self.calls: list[tuple[str, str]] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        path = request.url.raw_path.decode().split("?")[0]
        self.calls.append((request.method, path))
        if path == "/token":
            form = parse_qs(request.content.decode())
            if form["grant_type"] == ["authorization_code"]:
                return httpx2.Response(200, json={"refresh_token": "r1", "access_token": "a"})
            if form["refresh_token"] == ["dead"]:
                return httpx2.Response(400, json={"error": "invalid_grant"})
            return httpx2.Response(200, json={"access_token": "a2"})
        if path == "/revoke":
            return httpx2.Response(200)
        assert request.headers["Authorization"] == "Bearer a2"
        if path.endswith("/calendarList"):
            return httpx2.Response(
                200, json={"items": [{"id": "me@x", "summary": "Me", "primary": True}]}
            )
        parts = path.split("/")
        if request.method == "PUT":
            eid = parts[-1]
            if eid not in self.events:
                return httpx2.Response(404)
            self.events[eid] = json.loads(request.content)
            return httpx2.Response(200, json=self.events[eid])
        if request.method == "POST":
            body = json.loads(request.content)
            self.events[body["id"]] = body
            return httpx2.Response(200, json=body)
        if request.method == "DELETE":
            return httpx2.Response(204 if self.events.pop(parts[-1], None) else 410)
        return httpx2.Response(400)


@pytest.fixture
def fake():
    return FakeGoogle()


@pytest.fixture
def provider(fake):
    settings = CalendarPushSettings.model_validate(
        {
            "google": {
                "auth_url": "https://g.example/auth",
                "token_url": "https://g.example/token",
                "revoke_url": "https://g.example/revoke",
                "api_base_url": "https://g.example/calendar/v3",
            }
        }
    )
    return GoogleCalendarProvider(settings, transport=httpx2.MockTransport(fake), env=ENV)


def test_google_is_registered():
    assert "google" in provider_names()


def test_not_configured_without_the_secret():
    p = GoogleCalendarProvider(
        CalendarPushSettings(), env={"STONKS_GOOGLE_CALENDAR_CLIENT_ID": "x"}
    )
    assert p.configured() is False
    with pytest.raises(PushError):
        p.consent_url(state="s", redirect_uri="https://x/cb")


def test_consent_asks_offline_access_with_narrow_scopes(provider):
    url = urlparse(provider.consent_url(state="st", redirect_uri="https://x/cb"))
    q = parse_qs(url.query)
    assert q["access_type"] == ["offline"] and q["state"] == ["st"]
    assert set(q["scope"][0].split()) == {
        "https://www.googleapis.com/auth/calendar.calendarlist.readonly",
        "https://www.googleapis.com/auth/calendar.events",
    }


def test_exchange_list_push_update_and_remove(provider, fake):
    assert provider.exchange(code="c", redirect_uri="https://x/cb") == "r1"
    assert [c.id for c in provider.calendars("r1")] == ["me@x"]
    item = CalendarItem(
        "earnings-aapl.us-20260930@stonks", date(2026, 12, 10), "AAPL.US earnings", "d"
    )
    provider.push("r1", "me@x", [item], [])
    eid = event_id(item.key)
    assert set(eid) <= set("0123456789abcdef")  # inside Google's base32hex alphabet
    assert fake.events[eid]["start"] == {"date": "2026-12-10"}
    assert fake.events[eid]["end"] == {"date": "2026-12-11"}
    moved = CalendarItem(item.key, date(2026, 12, 11), item.summary, "d")
    provider.push("r1", "me@x", [moved], [])
    assert len(fake.events) == 1 and fake.events[eid]["start"] == {"date": "2026-12-11"}
    provider.push("r1", "me@x", [], [item.key, "gone-already"])
    assert fake.events == {}
    assert ("PUT", f"/calendar/v3/calendars/me%40x/events/{eid}") in fake.calls


def test_a_dead_grant_is_a_plain_push_error(provider):
    with pytest.raises(PushError, match="connect Google Calendar again"):
        provider.calendars("dead")
