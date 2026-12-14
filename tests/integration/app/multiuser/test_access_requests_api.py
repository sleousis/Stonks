"""A viewer asks for trader access and the admins answer (REQ-UX-ROLE-10)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

from stonks.accounts import Role
from stonks.accounts.erasure import AccountErasure
from stonks.app.access_requests import AccessRequestService
from stonks.app.errors import ConflictError, NotFoundError, RateLimitedError
from stonks.auth.errors import PermissionDenied
from stonks.store.state import SqliteState
from tests.integration.auth.helpers import session_principal


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 14, 9, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def service(app, clock) -> AccessRequestService:
    return AccessRequestService(app.state.services.context, clock=clock)


def _as(people, name):
    return session_principal(people[name]["id"], people[name]["role"])


@pytest.fixture
def mine(auth, people):
    """The person's own request, as ``GET /api/auth/me`` reads it."""
    return lambda name: auth.me(_as(people, name)).access_request


def _feed(settings, user_id) -> list[tuple[str, str, str]]:
    with SqliteState(settings.state.path) as state:
        rows = state.sql(
            "SELECT title, message, context_json FROM alerts WHERE user_id = ? ORDER BY id",
            [user_id],
        )
    return [(r["title"], r["message"], json.loads(r["context_json"])["deep_link"]) for r in rows]


def test_a_request_tells_every_admin_and_nobody_else(service, people, settings, mine):
    sent = service.send(_as(people, "vic"))
    assert sent.status == "sent"
    [(title, body, link)] = _feed(settings, people["ada"]["id"])
    assert title == "Someone asks for trader access"
    assert body.startswith("vic ") and link == "/admin/users"
    for other in ("alice", "bob", "vic"):
        assert _feed(settings, people[other]["id"]) == []
    assert mine("vic") == sent
    [waiting] = service.waiting(_as(people, "ada"))
    assert (waiting.user_id, waiting.display_name) == (people["vic"]["id"], "vic")


def test_once_a_week_whatever_became_of_the_last_one(service, people, clock, settings):
    vic, ada = _as(people, "vic"), _as(people, "ada")
    first = service.send(vic)
    clock.now += timedelta(days=6, hours=23)
    with pytest.raises(RateLimitedError) as refused:
        service.send(vic)
    assert refused.value.retry_after == 3600
    clock.now += timedelta(hours=1)
    # Still waiting: the same request, asked again, and the admins hear again.
    again = service.send(vic)
    assert again.id == first.id and again.sent_at > first.sent_at
    assert len(_feed(settings, people["ada"]["id"])) == 2
    service.decline(ada, again.id, reason="Not yet")
    with pytest.raises(RateLimitedError):
        service.send(vic)
    clock.now += timedelta(days=7)
    assert service.send(vic).id != first.id


def test_a_declined_request_says_why(service, people, settings, mine):
    vic, ada = _as(people, "vic"), _as(people, "ada")
    sent = service.send(vic)
    service.decline(ada, sent.id, reason="  Read the risk notice first. ")
    mine = mine("vic")
    assert mine is not None and mine.status == "declined"
    assert mine.reason == "Read the risk notice first." and mine.decided_at is not None
    assert _feed(settings, people["vic"]["id"]) == [
        (
            "Your request for trader access was declined",
            "Read the risk notice first.",
            "/profile#access",
        )
    ]
    assert service.waiting(ada) == []
    with pytest.raises(ConflictError):
        service.decline(ada, sent.id, reason="Twice")
    with pytest.raises(NotFoundError):
        service.decline(ada, 999, reason="Nobody")


@pytest.mark.parametrize("role", [Role.TRADER, Role.ADMIN])
def test_making_the_person_a_trader_grants_the_request(service, people, auth, mine, role):
    vic, ada = _as(people, "vic"), _as(people, "ada")
    service.send(vic)
    auth.update_user(ada, people["vic"]["id"], role=role)
    mine = mine("vic")
    assert mine is not None and mine.status == "granted"
    assert service.waiting(ada) == []


def test_only_a_viewer_asks_and_only_an_admin_answers(service, people, mine):
    for name in ("alice", "ada"):
        with pytest.raises(ConflictError):
            service.send(_as(people, name))
    sent = service.send(_as(people, "vic"))
    for name in ("vic", "alice"):
        with pytest.raises(PermissionDenied):
            service.waiting(_as(people, name))
        with pytest.raises(PermissionDenied):
            service.decline(_as(people, name), sent.id, reason="Not mine to say")
    assert mine("alice") is None


def test_a_disabled_or_deleted_person_leaves_the_list(service, people, auth, settings):
    service.send(_as(people, "vic"))
    ada = _as(people, "ada")
    auth.update_user(ada, people["vic"]["id"], status="disabled")
    assert service.waiting(ada) == []
    with SqliteState(settings.state.path) as state:
        AccountErasure(state).erase(people["vic"]["id"], actor=ada.actor, by="admin")
        assert state.sql("SELECT * FROM access_requests") == []


def test_over_http(app, client, people):
    vic, ada = people["vic"]["headers"], people["ada"]["headers"]
    assert client.get("/api/auth/me", headers=vic).json()["access_request"] is None
    # Asking needs a signed-in browser, never a token.
    assert client.post("/api/access-requests", headers=vic).status_code == 403
    assert client.get("/api/access-requests", headers=vic).status_code == 403
    assert client.get("/api/access-requests", headers=ada).json()["items"] == []
    AccessRequestService(app.state.services.context).send(_as(people, "vic"))
    asked = client.get("/api/auth/me", headers=vic).json()["access_request"]
    assert asked["status"] == "sent" and asked["next_at"] > asked["sent_at"]
    [row] = client.get("/api/access-requests", headers=ada).json()["items"]
    url = f"/api/access-requests/{row['id']}/decline"
    assert client.post(url, json={"reason": "  "}, headers=ada).status_code == 422
    done = client.post(url, json={"reason": "Not yet"}, headers=ada)
    assert done.status_code == 200 and done.json()["reason"] == "Not yet"
    assert client.post(url, json={"reason": "Again"}, headers=ada).status_code == 409
    assert client.get("/api/access-requests", headers=ada).json()["items"] == []
