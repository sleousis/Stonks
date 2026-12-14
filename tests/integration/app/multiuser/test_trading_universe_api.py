"""The stored universe the production tick trades (``[production].universe``
set to a universe id) decides what every book buys. Changing it is an admin
setting (``settings.manage``, step-up), so a trader's ``lab.run`` must not
change it through the universe routes either."""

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


def _create(client, people, universe_id: str, spec: dict, who: str = "ada") -> None:
    body = {"id": universe_id, "kind": "list", "spec": spec, "reason": "set up the book"}
    resp = client.post("/api/universes", json=body, headers=people[who]["headers"])
    assert resp.status_code == 201, resp.text


def test_a_trader_cannot_replace_the_trading_universe(client, people):
    _create(client, people, TRADING, {"tickers": ["UP.US"]})
    body = {"kind": "list", "spec": {"tickers": ["DOWN.US"]}}
    resp = client.put(f"/api/universes/{TRADING}", json=body, headers=people["alice"]["headers"])
    assert resp.status_code == 403, resp.text
    kept = client.get(f"/api/universes/{TRADING}", headers=people["alice"]["headers"]).json()
    assert kept["spec"]["tickers"] == ["UP.US"]


def test_a_trader_still_edits_other_universes(client, people):
    _create(client, people, "research", {"tickers": ["UP.US"]}, who="alice")
    body = {"kind": "list", "spec": {"tickers": ["DOWN.US"]}}
    resp = client.put("/api/universes/research", json=body, headers=people["alice"]["headers"])
    assert resp.status_code == 200, resp.text


def test_an_admin_replaces_the_trading_universe(client, people):
    _create(client, people, TRADING, {"tickers": ["UP.US"]})
    body = {"kind": "list", "spec": {"tickers": ["DOWN.US"]}, "reason": "swap the name"}
    resp = client.put(f"/api/universes/{TRADING}", json=body, headers=people["ada"]["headers"])
    assert resp.status_code == 200, resp.text


def test_a_trading_universe_change_needs_a_reason_and_others_do_not(client, people, settings):
    """Owner UNIV2 (REQ-UNIV-SET-18): a reason only for the trading universe;
    every change writes an audit row with the old and new spec."""
    from stonks.store.state import SqliteState

    ada = people["ada"]["headers"]
    _create(client, people, TRADING, {"tickers": ["UP.US"]})
    body = {"kind": "list", "spec": {"tickers": ["DOWN.US"]}}
    missing = client.put(f"/api/universes/{TRADING}", json=body, headers=ada)
    assert missing.status_code == 422, missing.text
    assert "say why" in missing.text
    gone = client.delete(f"/api/universes/{TRADING}", headers=ada)
    assert gone.status_code == 409 and "the daily trading run" in gone.text
    other = {"id": "scratch", "kind": "list", "spec": {"tickers": ["UP.US"]}}
    assert client.post("/api/universes", json=other, headers=ada).status_code == 201
    assert client.put("/api/universes/scratch", json=body, headers=ada).status_code == 200
    with SqliteState(settings.state.path) as state:
        rows = state.sql(
            "SELECT action, target_id, details_json FROM audit_log"
            " WHERE target_kind = 'universe' ORDER BY id"
        )
    actions = [(r["action"], r["target_id"]) for r in rows]
    assert actions == [
        ("universe.created", TRADING),
        ("universe.created", "scratch"),
        ("universe.updated", "scratch"),
    ]
    assert '"reason": "set up the book"' in rows[0]["details_json"]
    assert '"old"' in rows[2]["details_json"] and "DOWN.US" in rows[2]["details_json"]


def test_a_trader_cannot_rewrite_the_index_the_trading_universe_follows(client, people):
    body = {
        "id": TRADING,
        "kind": "index",
        "spec": {"index_id": "toy"},
        "reason": "set up the book",
    }
    resp = client.post("/api/universes", json=body, headers=people["ada"]["headers"])
    assert resp.status_code == 201, resp.text
    content = "date,ticker,action\n2026-01-02,DOWN.US,member\n"
    imported = client.post(
        "/api/universes/index-history",
        json={"index_id": "toy", "format": "csv", "content": content},
        headers=people["alice"]["headers"],
    )
    assert imported.status_code == 403, imported.text
    other = client.post(
        "/api/universes/index-history",
        json={"index_id": "other", "format": "csv", "content": content},
        headers=people["alice"]["headers"],
    )
    assert other.status_code == 200, other.text


def test_a_trader_cannot_create_the_trading_universe_while_it_is_missing(client, people):
    # the setting may name a universe that does not exist yet (or was deleted)
    alice = people["alice"]["headers"]
    body = {"id": TRADING, "kind": "list", "spec": {"tickers": ["DOWN.US"]}}
    assert client.post("/api/universes", json=body, headers=alice).status_code == 403
    screen = {"universe_id": TRADING, "spec": {}, "refresh": False}
    resp = client.post("/api/screener/universes", json=screen, headers=alice)
    assert resp.status_code == 403, resp.text
    assert client.get(f"/api/universes/{TRADING}", headers=alice).status_code == 404
