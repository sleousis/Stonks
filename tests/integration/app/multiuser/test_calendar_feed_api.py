# ruff: noqa: F811 - the calendar fixtures are imported and requested by name
"""The iCalendar feed (REQ-UNIV-CAL-17, -23) and the Google Calendar push
(REQ-UNIV-CAL-24) through the API, with a fake provider behind the seam."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from typing import ClassVar

import pytest

from stonks.calendars.ical import CalendarItem
from stonks.calendars.push.base import (
    CalendarGoneError,
    CalendarPushProvider,
    PushCalendar,
    PushError,
    PushEvent,
)
from stonks.security import KeyRing, SecretBox, generate_key
from stonks.store.state import SqliteState
from tests.integration.app.multiuser.test_calendars_api import (  # noqa: F401 - fixtures
    _refresh,
    app,
    books,
    calendar_source,
    client,
)


def _token(path: str) -> str:
    return path.rsplit("/", 1)[1].removesuffix(".ics")


def test_feed_lists_holdings_by_ticker_and_is_revocable(client, people, books, settings):
    _refresh(client, people["ada"]["headers"])
    alice = people["alice"]["headers"]
    assert client.get("/api/calendars/feed", headers=alice).json()["active"] is False
    made = client.post("/api/calendars/feed", headers=alice)
    assert made.status_code == 201, made.text
    path = made.json()["path"]
    assert path.startswith("/api/calendar-feed/") and path.endswith(".ics")

    # no session, no header: the token alone reads the feed
    feed = client.get(path, headers={})
    assert feed.status_code == 200
    assert feed.headers["content-type"].startswith("text/calendar")
    text = feed.text
    assert "UP.US earnings" in text
    assert "QUANTITY" not in text.upper() and "VALUE:" not in text  # tickers only
    status = client.get("/api/calendars/feed", headers=alice).json()
    assert status["active"] is True and status["last_read_at"] is not None

    # the token is not an API credential
    as_bearer = client.get("/api/calendars", headers={"Authorization": f"Bearer {_token(path)}"})
    assert as_bearer.status_code == 401

    # a new URL replaces the old one
    again = client.post("/api/calendars/feed", headers=alice).json()["path"]
    assert client.get(path).status_code == 404
    assert client.get(again).status_code == 200

    assert client.delete("/api/calendars/feed", headers=alice).status_code == 204
    assert client.get(again).status_code == 404
    assert client.get("/api/calendars/feed", headers=alice).json()["active"] is False


def test_feed_dies_with_a_disabled_account(client, people, books, settings):
    bob = people["bob"]
    path = client.post("/api/calendars/feed", headers=bob["headers"]).json()["path"]
    assert client.get(path).status_code == 200
    with SqliteState(settings.state.path) as state:
        state.execute("UPDATE users SET status = 'disabled' WHERE id = ?", [bob["id"]])
    assert client.get(path).status_code == 404


def test_viewers_cannot_make_a_feed_and_unknown_tokens_are_404(client, people):
    assert client.post("/api/calendars/feed", headers=people["vic"]["headers"]).status_code == 403
    assert client.get("/api/calendar-feed/" + "x" * 43 + ".ics").status_code == 404


class FakeGoogle(CalendarPushProvider):
    name: ClassVar[str] = "google"
    label: ClassVar[str] = "Google Calendar"

    def __init__(self) -> None:
        self.pushed: list[tuple[str, list[PushEvent], list[str]]] = []
        self.revoked: list[str] = []
        self.fail = False
        #: Stop after this many events, like an outage half way.
        self.fail_after: int | None = None
        self.gone: set[str] = set()
        #: What each calendar holds at Google.
        self.held: dict[str, dict[str, PushEvent]] = {}

    def configured(self) -> bool:
        return True

    def consent_url(self, *, state: str, redirect_uri: str) -> str:
        return f"https://consent.example/?state={state}&redirect_uri={redirect_uri}"

    def exchange(self, *, code: str, redirect_uri: str) -> str:
        if code == "bad":
            raise PushError("refused")
        return f"refresh-{code}"

    def calendars(self, refresh_token: str) -> list[PushCalendar]:
        return [PushCalendar("primary@x", "Me", True), PushCalendar("fam@x", "Family")]

    def push(
        self,
        refresh_token: str,
        calendar_id: str,
        events: Sequence[PushEvent],
        remove: Sequence[str],
        on_done=lambda key: None,
    ) -> int:
        if self.fail:
            raise PushError("Google Calendar refused a call (HTTP 500)")
        if calendar_id in self.gone:
            raise CalendarGoneError("Google Calendar refused a call (HTTP 404)")
        assert refresh_token.startswith("refresh-")
        self.pushed.append((calendar_id, list(events), list(remove)))
        held = self.held.setdefault(calendar_id, {})
        for n, event in enumerate(events):
            if n == self.fail_after:
                raise PushError("Google Calendar refused a call (HTTP 503)")
            held[event.key] = event
            on_done(event.key)
        for key in remove:
            held.pop(key, None)
            on_done(key)
        return len(events) + len(remove)

    def revoke(self, refresh_token: str) -> None:
        self.revoked.append(refresh_token)


@pytest.fixture
def google(client):
    fake = FakeGoogle()
    push = client.app.state.services.calendar_push
    box = SecretBox(KeyRing.parse(f"k1:{generate_key()}"))
    push._factory = lambda name, settings: fake
    push._box = lambda: box
    push._base_url = lambda: "https://stonks.example"
    return fake


def _connect(client, headers, code="abc"):
    started = client.post("/api/calendars/push/google/connect", headers=headers)
    assert started.status_code == 200, started.text
    url = started.json()["url"]
    assert "redirect_uri=https://stonks.example/api/calendars/push/google/callback" in url
    state = url.split("state=")[1].split("&")[0]
    back = client.get(
        "/api/calendars/push/google/callback",
        params={"state": state, "code": code},
        headers=headers,
        follow_redirects=False,
    )
    assert back.status_code == 303
    return back.headers["location"]


def test_google_push_connects_picks_a_calendar_pushes_and_revokes(
    client, people, books, google, settings
):
    _refresh(client, people["ada"]["headers"])
    alice = people["alice"]["headers"]
    status = client.get("/api/calendars/push", headers=alice).json()
    assert status[0]["provider"] == "google" and status[0]["available"] is True
    assert _connect(client, alice) == "/calendar?push=connected"
    with SqliteState(settings.state.path) as state:
        sealed = state.sql("SELECT refresh_token_enc FROM calendar_push_links")[0][0]
    assert "refresh-abc" not in sealed  # sealed, never plain

    cals = client.get("/api/calendars/push/calendars", headers=alice).json()
    assert [c["name"] for c in cals] == ["Me", "Family"]
    bad = client.put("/api/calendars/push/calendar", json={"calendar_id": "nope"}, headers=alice)
    assert bad.status_code == 422
    chosen = client.put(
        "/api/calendars/push/calendar", json={"calendar_id": "fam@x"}, headers=alice
    ).json()
    assert chosen["connected"] is True and chosen["calendar_name"] == "Family"

    job = client.post("/api/calendars/push/run", headers=alice)
    assert job.status_code == 202, job.text
    final = client.app.state.services.runner.wait(job.json()["id"], timeout=30)
    assert final.status == "succeeded", final.error
    cal, events, remove = google.pushed[-1]
    assert cal == "fam@x"
    assert [e.summary for e in events] == ["UP.US earnings"]
    assert remove == []

    # the daily refresh pushes again for everyone linked
    _refresh(client, people["ada"]["headers"])
    assert len(google.pushed) == 2

    assert client.delete("/api/calendars/push", headers=alice).status_code == 204
    assert google.revoked == ["refresh-abc"]
    assert client.get("/api/calendars/push", headers=alice).json()[0]["connected"] is False


def _pick(client, headers, calendar_id):
    body = {"calendar_id": calendar_id}
    done = client.put("/api/calendars/push/calendar", json=body, headers=headers)
    assert done.status_code == 200, done.text


def _push(client, headers):
    job = client.post("/api/calendars/push/run", headers=headers)
    assert job.status_code == 202, job.text
    final = client.app.state.services.runner.wait(job.json()["id"], timeout=30)
    assert final.status == "succeeded", final.error


def _summaries(google, calendar_id):
    return sorted(e.summary for e in google.held.get(calendar_id, {}).values())


def test_another_calendar_takes_the_events_and_the_old_one_is_cleaned(
    client, people, books, google
):
    _refresh(client, people["ada"]["headers"])
    alice = people["alice"]["headers"]
    _connect(client, alice)
    _pick(client, alice, "fam@x")
    _push(client, alice)
    assert _summaries(google, "fam@x") == ["UP.US earnings"]

    _pick(client, alice, "primary@x")
    _push(client, alice)
    assert _summaries(google, "primary@x") == ["UP.US earnings"]
    assert _summaries(google, "fam@x") == []

    # connecting again asks for a calendar again and forgets nothing
    _connect(client, alice, code="def")
    assert google.revoked == []  # revoking would end the new consent as well
    _pick(client, alice, "fam@x")
    _push(client, alice)
    assert _summaries(google, "fam@x") == ["UP.US earnings"]
    assert _summaries(google, "primary@x") == []


def test_a_push_sends_only_what_changed(client, people, books, google):
    _refresh(client, people["ada"]["headers"])
    alice = people["alice"]["headers"]
    _connect(client, alice)
    _pick(client, alice, "fam@x")
    _push(client, alice)
    _push(client, alice)
    assert [len(events) for _, events, _ in google.pushed] == [1, 0]


def test_a_push_that_stops_half_way_goes_on_and_cleans_up(
    client, people, books, google, monkeypatch
):
    alice = people["alice"]["headers"]
    _connect(client, alice)
    _pick(client, alice, "fam@x")
    items = [CalendarItem(f"k{n}", date(2026, 12, n + 1), f"e{n}", "d") for n in range(3)]
    monkeypatch.setattr("stonks.app.calendar_push.calendar_items", lambda *a: items)
    google.fail_after = 1
    _push(client, alice)
    status = client.get("/api/calendars/push", headers=alice).json()[0]
    assert "HTTP 503" in status["last_error"]
    assert _summaries(google, "fam@x") == ["e0"]

    google.fail_after = None
    _push(client, alice)
    assert [e.key for e in google.pushed[-1][1]] == ["k1", "k2"]  # k0 landed before
    # an event that leaves the calendar goes, also one from the half push
    items[:] = items[2:]
    _push(client, alice)
    assert _summaries(google, "fam@x") == ["e2"]


def test_an_old_calendar_that_is_gone_does_not_fail_the_push(client, people, books, google):
    _refresh(client, people["ada"]["headers"])
    alice = people["alice"]["headers"]
    _connect(client, alice)
    _pick(client, alice, "fam@x")
    _push(client, alice)
    _pick(client, alice, "primary@x")
    google.gone = {"fam@x"}
    _push(client, alice)
    assert client.get("/api/calendars/push", headers=alice).json()[0]["last_error"] is None
    asked = len(google.pushed)
    _push(client, alice)
    assert [c for c, _, _ in google.pushed[asked:]] == ["primary@x"]


def test_the_provider_is_made_once(client, people, google):
    push = client.app.state.services.calendar_push
    made = []
    push._factory = lambda name, settings: made.append(name) or google
    push._providers.clear()
    for _ in range(3):
        client.get("/api/calendars/push", headers=people["alice"]["headers"])
    assert made == ["google"]


def test_a_failed_push_is_recorded_and_never_fails_the_refresh(client, people, books, google):
    alice = people["alice"]["headers"]
    _connect(client, alice)
    client.put("/api/calendars/push/calendar", json={"calendar_id": "primary@x"}, headers=alice)
    google.fail = True
    result = _refresh(client, people["ada"]["headers"])
    assert result["status"] == "ok"
    status = client.get("/api/calendars/push", headers=alice).json()[0]
    assert "HTTP 500" in status["last_error"]


def test_consent_state_is_one_time_and_bound_to_the_person(client, people, google):
    alice, bob = people["alice"]["headers"], people["bob"]["headers"]
    url = client.post("/api/calendars/push/google/connect", headers=alice).json()["url"]
    state = url.split("state=")[1].split("&")[0]
    stolen = client.get(
        "/api/calendars/push/google/callback",
        params={"state": state, "code": "abc"},
        headers=bob,
        follow_redirects=False,
    )
    assert stolen.headers["location"].startswith("/calendar?push=failed")
    # used up, even by its owner
    again = client.get(
        "/api/calendars/push/google/callback",
        params={"state": state, "code": "abc"},
        headers=alice,
        follow_redirects=False,
    )
    assert again.headers["location"].startswith("/calendar?push=failed")
    declined = client.get(
        "/api/calendars/push/google/callback",
        params={"state": "x", "error": "access_denied"},
        headers=alice,
        follow_redirects=False,
    )
    assert declined.headers["location"] == "/calendar?push=declined&reason=access_denied"


def test_push_is_unavailable_until_the_operator_sets_google_up(client, people):
    status = client.get("/api/calendars/push", headers=people["alice"]["headers"]).json()
    assert status[0]["available"] is False
    assert "not set up" in status[0]["unavailable_reason"]
    started = client.post("/api/calendars/push/google/connect", headers=people["alice"]["headers"])
    assert started.status_code == 409


def test_a_slow_calendar_provider_answers_503_naming_it(client, people, google, settings):
    # REQ-API-ERR-12: a vendor call inside a request has a deadline.
    import threading

    alice = people["alice"]["headers"]
    assert _connect(client, alice) == "/calendar?push=connected"
    settings.api.upstream_timeout_seconds = 0.2
    release = threading.Event()
    google.calendars = lambda refresh_token: release.wait(5) and []  # type: ignore[method-assign]
    try:
        resp = client.get("/api/calendars/push/calendars", headers=alice)
    finally:
        release.set()
    assert resp.status_code == 503
    body = resp.json()
    assert body["code"] == "upstream_unavailable"
    assert body["provider"] == "Google Calendar"
    assert "refresh-" not in resp.text


def test_a_slow_consent_exchange_fails_the_connect_without_hanging(
    client, people, google, settings
):
    import threading

    settings.api.upstream_timeout_seconds = 0.2
    release = threading.Event()
    google.exchange = lambda **kw: release.wait(5) and "x"  # type: ignore[method-assign]
    try:
        location = _connect(client, people["alice"]["headers"])
    finally:
        release.set()
    assert location.startswith("/calendar?push=failed")
    assert "Google+Calendar" in location
