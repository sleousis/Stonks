"""Who may change universes nobody owns and the index histories they
follow (platform review items 12 and 13, REQ-UNIV-SET-23)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from stonks.api import create_app
from stonks.app.context import AppContext
from stonks.app.services import Services
from stonks.app.universes import UniverseCreate
from tests.integration.app.multiuser.conftest import BASE
from tests.integration.app.test_api import REMOTE

INDEX = "/api/universes/index-history"


@pytest.fixture
def svc(settings, seeded, fake_source):
    settings.api.allowed_hosts = ["testserver"]
    return Services.create(AppContext(settings, source_factory=lambda: fake_source))


@pytest.fixture
def client(settings, svc, auth):
    application = create_app(settings, services=svc)
    application.state.auth = auth
    with TestClient(application, client=REMOTE, base_url=BASE) as c:
        yield c


def _csv(day: date, *tickers: str) -> str:
    rows = "".join(f"{day.isoformat()},{t},member\n" for t in tickers)
    return "date,ticker,action\n" + rows


def _import(client, headers, index_id: str, content: str, **extra):
    body = {"index_id": index_id, "format": "csv", "content": content, **extra}
    return client.post(INDEX, json=body, headers=headers)


# ---- item 13: a universe with no owner is the admins' ----------------------------------


def test_a_universe_with_no_owner_is_read_only_for_traders(client, svc, people):
    # made by the shell or before owners existed: no owner row
    svc.universes.create(UniverseCreate(id="old", kind="list", spec={"tickers": ["UP.US"]}), None)
    alice, ada = people["alice"]["headers"], people["ada"]["headers"]
    assert client.get("/api/universes/old", headers=alice).status_code == 200
    body = {"kind": "list", "spec": {"tickers": ["DOWN.US"]}}
    assert client.put("/api/universes/old", json=body, headers=alice).status_code == 403
    assert client.post("/api/universes/old/refresh", headers=alice).status_code == 403
    unshare = client.put("/api/universes/old/sharing", json={"shared": False}, headers=alice)
    assert unshare.status_code == 403
    view = client.get("/api/universes/old", headers=alice).json()
    assert view["owner_id"] is None and view["shared"] is True
    # an admin still changes it
    assert client.put("/api/universes/old", json=body, headers=ada).status_code == 200


# ---- item 12: index histories --------------------------------------------------------


def test_an_index_snapshot_dated_in_the_future_is_refused(client, people):
    alice = people["alice"]["headers"]
    later = datetime.now(UTC).date() + timedelta(days=30)
    resp = _import(client, alice, "mine_idx", _csv(later, "UP.US"))
    assert resp.status_code == 422, resp.text
    assert "future" in resp.json()["detail"]
    change = f"date,ticker,action\n{later.isoformat()},UP.US,add\n"
    assert _import(client, alice, "mine_idx", change).status_code == 422


def test_a_shared_index_needs_universe_admin(client, people):
    alice, bob, ada = (people[n]["headers"] for n in ("alice", "bob", "ada"))
    past = date(2026, 1, 2)
    # an index a source offers belongs to everyone
    assert _import(client, alice, "sp500", _csv(past, "UP.US")).status_code == 403
    assert _import(client, ada, "sp500", _csv(past, "UP.US")).status_code == 200
    # a new index is the importer's own until someone else relies on it
    assert _import(client, alice, "alice_idx", _csv(past, "UP.US")).status_code == 200
    assert _import(client, alice, "alice_idx", _csv(past, "FLAT.US")).status_code == 200
    assert _import(client, bob, "alice_idx", _csv(past, "DOWN.US")).status_code == 403
    follow = {"id": "bobs", "kind": "index", "spec": {"index_id": "alice_idx"}}
    assert client.post("/api/universes", json=follow, headers=bob).status_code == 201
    assert _import(client, alice, "alice_idx", _csv(past, "UP.US")).status_code == 403


def test_an_admin_deletes_an_index_snapshot(client, people):
    alice, ada = people["alice"]["headers"], people["ada"]["headers"]
    assert _import(client, ada, "toy", _csv(date(2026, 1, 2), "UP.US")).status_code == 200
    assert _import(client, ada, "toy", _csv(date(2026, 2, 2), "DOWN.US")).status_code == 200
    path = f"{INDEX}/toy/2026-02-02"
    assert client.delete(path, params={"reason": "bad"}, headers=alice).status_code == 403
    assert client.delete(path, headers=ada).status_code == 422  # a reason is needed
    gone = client.delete(path, params={"reason": "a wrong file"}, headers=ada)
    assert gone.status_code == 200, gone.text
    assert gone.json()["as_of"] == "2026-01-02"  # the snapshot before it is the latest again
    assert client.delete(path, params={"reason": "again"}, headers=ada).status_code == 404
