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


def test_a_part_whose_value_is_money_names_its_currency(client, people, market):
    alice = people["alice"]["headers"]
    tree = {"root": {"children": [{"factor": "dollar_volume_20d"}, {"factor": "return_1m"}]}}
    rid = client.post(BASE, json={"name": "Money", "spec": tree}, headers=alice).json()["id"]
    body = {
        "universe": ["AAA.US", "BBB.US", "CCC.US"],
        "as_of": END.isoformat(),
        "ticker": "AAA.US",
    }
    parts = client.post(f"{BASE}/{rid}/explain", json=body, headers=alice).json()["parts"]
    assert [p["currency"] for p in parts] == ["USD", None]


def test_opening_a_name_shows_parts_that_add_up_to_its_score(client, people, market):
    """REQ-LEAD-RANK-5: value, rank, weight, evidence grade and filing date."""
    alice, bob = people["alice"]["headers"], people["bob"]["headers"]
    tree = _tree()
    tree["root"]["children"].append({"factor": "book_to_market", "weight": 1})
    rid = client.post(BASE, json={"name": "Three", "spec": tree}, headers=alice).json()["id"]
    named = {"universe": ["AAA.US", "BBB.US", "CCC.US"], "as_of": END.isoformat()}
    scores = client.post(f"{BASE}/{rid}/scores", json=named, headers=alice).json()["names"]
    for name in scores:
        res = client.post(
            f"{BASE}/{rid}/explain", json=named | {"ticker": name["ticker"]}, headers=alice
        )
        assert res.status_code == 200, res.text
        out = res.json()
        assert (out["score"], out["rank"], out["ranked"]) == (name["score"], name["rank"], 3)
        parts = out["parts"]
        assert sum(p["score_part"] for p in parts) == pytest.approx(out["score"], abs=1e-6)
        assert sum(p["points"] for p in parts) == pytest.approx(out["average"])
        assert sum(p["share"] for p in parts) == pytest.approx(1.0)
        assert [p["groups"] for p in parts] == [["Trend"], [], []]
        trend, close, book = parts
        assert trend["share"] == pytest.approx(0.6) and close["direction"] == "lower"
        assert trend["filing_date"] is None and trend["grade"] is None
        if book["value"] is not None:
            assert book["statements"] and book["filing_date"] and book["grade"]
        else:  # a missing value takes the middle rank
            assert book["place"] is None and book["rank"] == 50.0
    assert (
        client.post(
            f"{BASE}/{rid}/explain", json=named | {"ticker": "AAA.US"}, headers=bob
        ).status_code
        == 404
    )
    gone = client.post(f"{BASE}/{rid}/explain", json=named | {"ticker": "NOPE.US"}, headers=alice)
    assert gone.status_code == 404


def test_a_rank_test_of_a_saved_system_runs_as_a_job(client, people, market):
    """REQ-LAB-PERF-1: queued, private to its owner and typed."""
    alice, bob, vic = (people[n]["headers"] for n in ("alice", "bob", "vic"))
    rid = client.post(BASE, json={"name": "Trend", "spec": _tree()}, headers=alice).json()["id"]
    body = {
        "factor": rid,
        "universe": ["AAA.US", "BBB.US", "CCC.US"],
        "start": END.replace(year=END.year - 1).isoformat(),
        "end": END.isoformat(),
        "n_buckets": 5,
        "min_names": 3,
        "benchmark": "none",
    }
    tests = "/api/factors/rank-tests"
    assert client.post(tests, json=body, headers=vic).status_code == 403
    assert client.post(tests, json=body, headers=bob).status_code == 404
    job = client.post(tests, json=body, headers=alice)
    assert job.status_code == 202, job.text
    client.app.state.services.runner.wait(job.json()["id"], timeout=60)
    got = client.get(f"{tests}/{job.json()['id']}/result", headers=alice)
    assert got.status_code == 200, got.text
    assert got.json()["status"] in ("ok", "n/a") and got.json()["n_buckets"] == 5
    assert client.get(f"{tests}/{job.json()['id']}/result", headers=bob).status_code == 404


def test_the_parts_of_a_score_in_a_big_universe_run_as_a_job(client, people, market, settings):
    """The request says it needs a job, and there is one (REQ-LEAD-RANK-5)."""
    alice, bob = people["alice"]["headers"], people["bob"]["headers"]
    rid = client.post(BASE, json={"name": "Slow", "spec": _tree()}, headers=alice).json()["id"]
    body = {
        "universe": ["AAA.US", "BBB.US", "CCC.US"], "as_of": END.isoformat(), "ticker": "AAA.US",
    }  # fmt: skip
    path = f"{BASE}/{rid}/explain"
    direct = client.post(path, json=body, headers=alice).json()
    settings.factors.request_seconds = 1e-9
    refused = client.post(path, json=body, headers=alice)
    assert (refused.status_code, refused.json()["code"]) == (409, "needs_job")
    queued = client.post(f"{path}/jobs", json=body, headers=alice)
    assert queued.status_code == 202, queued.text
    job = queued.json()
    assert job["kind"] == "ranking_explain"
    client.app.state.services.runner.wait(job["id"], timeout=60)
    result = f"{path}/jobs/{job['id']}/result"
    assert client.get(result, headers=alice).json() == direct
    assert client.get(result, headers=bob).status_code == 404
    assert client.post(f"{path}/jobs", json=body, headers=bob).status_code == 404
