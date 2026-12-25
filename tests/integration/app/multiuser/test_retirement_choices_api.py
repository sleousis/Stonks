"""REQ-STRAT-XA-2 through the REST API: each owner lists and answers only
their own questions about a retired strategy's positions."""

from __future__ import annotations

import json

from stonks.registry.store import StrategyRegistry
from stonks.store.state import SqliteState
from tests.fixtures.governance import seed_status


def _ask(settings, owner_id: str) -> str:
    with SqliteState(settings.state.path) as state:
        registry = StrategyRegistry(state=state, artifacts_dir=settings.registry.artifacts_dir)
        seed_status(registry, "bah_active", "retired")
        state.execute(
            "INSERT INTO portfolios (id, owner_id, name, kind, base_currency, created_at)"
            " VALUES ('pf_a', ?, 'Main', 'simulated', 'USD', 'x')",
            [owner_id],
        )
        state.execute(
            "INSERT INTO retirement_choices (id, strategy_id, portfolio_id, owner_id,"
            " tickers_json, asked_at) VALUES ('rc_1', 'bah_active', 'pf_a', ?, ?, 'x')",
            [owner_id, json.dumps(["UP.US"])],
        )
    return "rc_1"


def test_the_owner_sees_and_answers_their_question(client, people, settings):
    alice, bob, vic = people["alice"], people["bob"], people["vic"]
    choice_id = _ask(settings, alice["id"])
    [item] = client.get("/api/retirement-choices", headers=alice["headers"]).json()["items"]
    assert (item["id"], item["portfolio_name"], item["tickers"]) == (choice_id, "Main", ["UP.US"])
    assert client.get("/api/retirement-choices", headers=bob["headers"]).json()["items"] == []
    url = f"/api/retirement-choices/{choice_id}/answer"
    assert client.post(url, json={"choice": "exit"}, headers=bob["headers"]).status_code == 404
    assert client.post(url, json={"choice": "exit"}, headers=vic["headers"]).status_code == 403
    r = client.post(url, json={"choice": "keep"}, headers=alice["headers"])
    assert r.status_code == 200 and r.json()["choice"] == "keep"
    assert client.post(url, json={"choice": "exit"}, headers=alice["headers"]).status_code == 409
    assert client.get("/api/retirement-choices", headers=alice["headers"]).json()["items"] == []
