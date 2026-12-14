"""Universe owners and the one "shared with everyone" switch
(REQ-UNIV-SET-23, -17, Owner UNIV1)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from stonks.api import create_app
from stonks.app.context import AppContext
from stonks.app.services import Services
from tests.integration.app.multiuser.conftest import BASE
from tests.integration.app.test_api import REMOTE

TRADING = "trade_u"


@pytest.fixture
def client(settings, seeded, fake_source, auth):
    settings.api.allowed_hosts = ["testserver"]
    settings.production.universe = TRADING
    svc = Services.create(AppContext(settings, source_factory=lambda: fake_source))
    application = create_app(settings, services=svc)
    application.state.auth = auth
    with TestClient(application, client=REMOTE, base_url=BASE) as c:
        yield c


def _ids(client, headers) -> list[str]:
    return [u["id"] for u in client.get("/api/universes", headers=headers).json()["items"]]


def test_a_new_universe_is_private_until_its_owner_shares_it(client, people):
    alice, bob, ada = (people[n]["headers"] for n in ("alice", "bob", "ada"))
    made = client.post(
        "/api/universes",
        json={"id": "mine", "kind": "list", "spec": {"tickers": ["UP.US"]}},
        headers=alice,
    )
    assert made.status_code == 201, made.text
    view = made.json()
    assert view["owner_id"] == people["alice"]["id"]
    assert view["shared"] is False and view["mine"] is True

    assert "mine" not in _ids(client, bob)
    assert client.get("/api/universes/mine", headers=bob).status_code == 404
    assert client.get("/api/universes/mine/members", headers=bob).status_code == 404
    assert "mine" in _ids(client, ada)  # admins see everything

    # only the owner (or an admin) flips the switch
    assert (
        client.put("/api/universes/mine/sharing", json={"shared": True}, headers=bob).status_code
        == 404
    )
    shared = client.put("/api/universes/mine/sharing", json={"shared": True}, headers=alice)
    assert shared.status_code == 200 and shared.json()["shared"] is True
    assert "mine" in _ids(client, bob)
    bob_view = client.get("/api/universes/mine", headers=bob).json()
    assert bob_view["mine"] is False

    # shared means read only
    body = {"kind": "list", "spec": {"tickers": ["DOWN.US"]}}
    assert client.put("/api/universes/mine", json=body, headers=bob).status_code == 403
    assert client.post("/api/universes/mine/refresh", headers=bob).status_code == 403
    assert (
        client.put("/api/universes/mine/sharing", json={"shared": False}, headers=bob).status_code
        == 403
    )
    assert client.put("/api/universes/mine", json=body, headers=alice).status_code == 200
    assert client.put("/api/universes/mine", json=body, headers=ada).status_code == 200

    client.put("/api/universes/mine/sharing", json={"shared": False}, headers=ada)
    assert "mine" not in _ids(client, bob)


def test_the_trading_universe_is_readable_by_everyone(client, people):
    ada, bob = people["ada"]["headers"], people["bob"]["headers"]
    body = {"id": TRADING, "kind": "list", "spec": {"tickers": ["UP.US"]}, "reason": "book"}
    assert client.post("/api/universes", json=body, headers=ada).status_code == 201
    view = client.get(f"/api/universes/{TRADING}", headers=bob)
    assert view.status_code == 200
    assert view.json()["trading"] is True and view.json()["shared"] is False


def test_a_universe_says_who_made_it_and_who_changed_it_last(client, people):
    """REQ-UNIV-SET-17."""
    alice, ada = people["alice"]["headers"], people["ada"]["headers"]
    body = {"kind": "list", "spec": {"tickers": ["UP.US"]}}
    made = client.post("/api/universes", json={"id": "mine", **body}, headers=alice).json()
    assert made["owner_name"] and made["changed_by"] == made["owner_name"]
    assert made["changed_at"] and made["can_edit"] is True

    client.put("/api/universes/mine", json=body, headers=ada)
    view = client.get("/api/universes/mine", headers=alice).json()
    assert view["owner_name"] == made["owner_name"]
    assert view["changed_by"] not in (None, made["owner_name"])
    assert view["changed_at"] > made["changed_at"]
    listed = client.get("/api/universes", headers=alice).json()["items"]
    assert next(u for u in listed if u["id"] == "mine")["changed_by"] == view["changed_by"]

    client.put("/api/universes/mine/sharing", json={"shared": True}, headers=alice)
    bob = client.get("/api/universes/mine", headers=people["bob"]["headers"]).json()
    assert bob["changed_by"] == made["owner_name"] and bob["can_edit"] is False


def test_a_universe_without_an_owner_is_an_admins_to_change(client, settings, people):
    """REQ-UNIV-SET-17: one stored before owners existed stays readable, and
    a person who signed up cannot rewrite, refresh, fill, take or delete it."""
    from stonks.store.lake import DuckDBLake
    from stonks.universes import UniverseDefinition
    from stonks.universes.store import UniverseStore

    alice, ada = people["alice"]["headers"], people["ada"]["headers"]
    with client.app.state.services.context.lake() as lake:
        assert isinstance(lake, DuckDBLake)
        UniverseStore(lake).save(
            UniverseDefinition(id="old", kind="list", spec={"tickers": ["UP.US"]})
        )
    view = client.get("/api/universes/old", headers=alice).json()
    assert view["owner_name"] is None and view["can_edit"] is False
    body = {"kind": "list", "spec": {"tickers": ["DOWN.US"]}}
    span = {"start": "2026-01-01", "end": "2026-02-01"}
    answers = [
        client.put("/api/universes/old", json=body, headers=alice),
        client.post("/api/universes/old/refresh", headers=alice),
        client.post("/api/universes/old/ensure", json=span, headers=alice),
        client.put("/api/universes/old/sharing", json={"shared": False}, headers=alice),
    ]
    assert [a.status_code for a in answers] == [403] * 4, [a.text for a in answers]
    assert "only an admin" in answers[0].text
    assert client.put("/api/universes/old", json=body, headers=ada).status_code == 200
