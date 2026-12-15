"""Ranking system routes (REQ-LEAD-RANK-1): a trader saves a tree of
factors or formulas with weights, groups and directions, and scores a
universe from 0 to 100. Systems stay with their owner."""

from __future__ import annotations

import pytest

from stonks.store.lake import DuckDBLake
from tests.fixtures.screener import END, seed_market

BASE = "/api/factors/rankings"
MOMENTUM = "$close / Ref($close, 20) - 1"


@pytest.fixture
def market(settings, seeded):
    with DuckDBLake(settings.lake.path) as lake:
        seed_market(lake)


def _tree(*, close_direction: str = "lower") -> dict:
    return {
        "root": {
            "children": [
                {
                    "kind": "group",
                    "name": "Trend",
                    "weight": 3,
                    "children": [{"factor": MOMENTUM, "direction": "higher"}],
                },
                {"factor": "$close", "direction": close_direction, "weight": 1},
            ]
        },
        "missing": "middle",
    }


def test_save_a_ranking_system_and_score_a_universe(client, people, market):
    alice, bob, vic = (people[n]["headers"] for n in ("alice", "bob", "vic"))
    made = client.post(BASE, json={"name": "Trend and cheap", "spec": _tree()}, headers=alice)
    assert made.status_code == 201, made.text
    body = made.json()
    rid = body["id"]
    assert rid.startswith("rks_") and body["factor_count"] == 2
    assert body["spec"]["root"]["children"][0]["weight"] == 3

    scored = client.post(
        f"{BASE}/{rid}/scores",
        json={"universe": ["AAA.US", "BBB.US", "CCC.US", "ZZZ.US"], "as_of": END.isoformat()},
        headers=alice,
    )
    assert scored.status_code == 200, scored.text
    out = scored.json()
    # AAA leads on trend (weight 3), CCC is cheapest, BBB is between
    assert [(n["ticker"], n["score"], n["rank"]) for n in out["names"]] == [
        ("AAA.US", 100.0, 1),
        ("BBB.US", 50.0, 2),
        ("CCC.US", 0.0, 3),
    ]
    assert {n["missing_factors"] for n in out["names"]} == {0}
    assert out["unscored"] == ["ZZZ.US"] and out["factor_count"] == 2

    # an edit replaces the tree, a clash of names is a 409
    flipped = client.patch(
        f"{BASE}/{rid}", json={"spec": _tree(close_direction="higher")}, headers=alice
    )
    assert flipped.status_code == 200, flipped.text
    assert flipped.json()["spec"]["root"]["children"][1]["direction"] == "higher"
    again = client.post(BASE, json={"name": "Trend and cheap", "spec": _tree()}, headers=alice)
    assert again.status_code == 409

    # another person's system is missing to them, and a viewer cannot save one
    assert client.get(f"{BASE}/{rid}", headers=bob).status_code == 404
    assert client.get(BASE, headers=bob).json()["items"] == []
    assert client.post(BASE, json={"name": "V", "spec": _tree()}, headers=vic).status_code == 403
    assert [s["id"] for s in client.get(BASE, headers=alice).json()["items"]] == [rid]

    assert client.delete(f"{BASE}/{rid}", headers=alice).status_code == 204
    assert client.get(f"{BASE}/{rid}", headers=alice).status_code == 404


def test_a_bad_formula_or_too_big_a_tree_is_refused(client, people):
    alice = people["alice"]["headers"]
    bad = {"root": {"children": [{"factor": "Ref($nope, 5)"}]}}
    res = client.post(BASE, json={"name": "Bad", "spec": bad}, headers=alice)
    assert res.status_code == 422, res.text
    big = {"root": {"children": [{"factor": "$close"} for _ in range(51)]}}
    res = client.post(BASE, json={"name": "Big", "spec": big}, headers=alice)
    assert res.status_code == 422
    # the library catalog still answers beside the rankings path
    assert client.get("/api/factors/mom_12_1", headers=alice).status_code == 200
