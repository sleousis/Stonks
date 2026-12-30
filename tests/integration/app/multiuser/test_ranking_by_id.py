"""A saved ranking system by its id wherever a factor is asked for
(REQ-LEAD-RANK-2) and the version a test keeps (REQ-LEAD-RANK-6)."""

from __future__ import annotations

import json
from datetime import date, timedelta

import pytest

from stonks.factors.ranking_ref import FrozenRanking
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState
from tests.fixtures.screener import END, seed_market

BASE = "/api/factors/rankings"
NAMES = ["AAA.US", "BBB.US", "CCC.US"]
FACTOR = "stonks.strategies.examples.factor_strategy:FactorStrategy"


@pytest.fixture
def market(settings, seeded):
    with DuckDBLake(settings.lake.path) as lake:
        seed_market(lake)


def _tree(close: str = "lower") -> dict:
    return {
        "root": {
            "children": [
                {"factor": "$close / Ref($close, 20) - 1", "weight": 3},
                {"factor": "$close", "direction": close},
            ]
        }
    }


@pytest.fixture
def ranking(client, people, market) -> str:
    made = client.post(
        BASE, json={"name": "Mine", "spec": _tree()}, headers=people["alice"]["headers"]
    )
    assert made.status_code == 201, made.text
    assert made.json()["version"] == 1
    return made.json()["id"]


def _scores(client, headers, rid) -> dict[str, float]:
    res = client.post(
        f"{BASE}/{rid}/scores",
        json={"universe": NAMES, "as_of": END.isoformat()},
        headers=headers,
    )
    assert res.status_code == 200, res.text
    return {n["ticker"]: n["score"] for n in res.json()["names"]}


def _values(client, headers, factor):
    return client.post(
        "/api/factors/values",
        json={"factor": factor, "universe": NAMES, "as_of": END.isoformat()},
        headers=headers,
    )


def test_every_edit_makes_a_numbered_version(client, people, ranking):
    alice, bob = people["alice"]["headers"], people["bob"]["headers"]
    url = f"{BASE}/{ranking}"
    renamed = client.patch(url, json={"name": "Renamed"}, headers=alice).json()
    assert renamed["version"] == 1
    same = client.patch(url, json={"spec": _tree()}, headers=alice).json()
    assert same["version"] == 1
    edited = client.patch(url, json={"spec": _tree("higher")}, headers=alice).json()
    assert edited["version"] == 2

    history = client.get(f"{url}/versions", headers=alice)
    assert history.status_code == 200, history.text
    body = history.json()
    assert [v["version"] for v in body["versions"]] == [2, 1]
    assert [v["spec"]["root"]["children"][1]["direction"] for v in body["versions"]] == [
        "higher",
        "lower",
    ]
    assert body["current"] == 2 and body["used_by"] == []
    assert client.get(f"{url}/versions", headers=bob).status_code == 404


def test_a_stored_version_cannot_be_rewritten(settings, client, people, ranking):
    with SqliteState(settings.state.path) as state, pytest.raises(Exception, match="never changed"):
        state.execute("UPDATE ranking_versions SET spec_json = '{}'")


def test_the_id_gives_the_same_value_as_the_scores(client, people, ranking):
    alice, bob = people["alice"]["headers"], people["bob"]["headers"]
    want = _scores(client, alice, ranking)
    client.patch(f"{BASE}/{ranking}", json={"spec": _tree("higher")}, headers=alice)

    old = _values(client, alice, f"{ranking}@1")
    assert old.status_code == 200, old.text
    assert old.json()["factor_id"] == f"{ranking}@1"
    assert {v["ticker"]: v["value"] for v in old.json()["values"]} == want
    new = _values(client, alice, ranking).json()
    assert new["factor_id"] == f"{ranking}@2"
    assert {v["ticker"]: v["value"] for v in new["values"]} == _scores(client, alice, ranking)

    assert _values(client, alice, f"{ranking}@9").status_code == 404
    assert _values(client, bob, ranking).status_code == 404


def test_a_screen_takes_the_id_and_keeps_its_version(client, people, ranking):
    alice, bob = people["alice"]["headers"], people["bob"]["headers"]
    spec = {
        "asset_classes": ["equity"],
        "sort_by": f"factor:{ranking}",
        "filters": [{"metric": f"factor:{ranking}", "min": 0}],
    }
    body = {"spec": spec, "as_of": END.isoformat()}
    res = client.post("/api/screener/run", json=body, headers=alice)
    assert res.status_code == 200, res.text
    out = res.json()
    metric = f"factor:{ranking}@1"
    assert out["metrics"] == [metric]
    got = {r["ticker"]: r["values"][metric] for r in out["rows"]}
    # the same names give the same score as the ranking's own list
    named = client.post(
        f"{BASE}/{ranking}/scores",
        json={"universe": list(got), "as_of": END.isoformat()},
        headers=alice,
    ).json()["names"]
    assert got == {n["ticker"]: pytest.approx(n["score"]) for n in named}

    saved = client.post("/api/screener/screens", json={"name": "S", "spec": spec}, headers=alice)
    assert saved.status_code == 201, saved.text
    client.patch(f"{BASE}/{ranking}", json={"spec": _tree("higher")}, headers=alice)
    client.delete(f"{BASE}/{ranking}", headers=alice)
    kept = client.post(
        "/api/screener/run",
        json={"screen_id": saved.json()["id"], "as_of": END.isoformat()},
        headers=alice,
    )
    assert kept.status_code == 200, kept.text
    assert {r["ticker"]: r["values"][metric] for r in kept.json()["rows"]} == got

    assert client.post("/api/screener/run", json=body, headers=bob).status_code == 404


def test_a_backtest_keeps_the_version_it_was_started_with(client, people, ranking):
    alice, bob = people["alice"]["headers"], people["bob"]["headers"]
    body = {
        "strategy": {"class_path": FACTOR, "params": {"factor": ranking, "top_pct": 0.5}},
        "universe": NAMES,
        "start": (END - timedelta(days=90)).isoformat(),
        "end": END.isoformat(),
    }
    assert client.post("/api/lab/backtests", json=body, headers=bob).status_code == 404
    res = client.post("/api/lab/backtests", json=body, headers=alice)
    assert res.status_code == 202, res.text
    frozen = FrozenRanking.read(res.json()["params"]["strategy"]["params"]["factor"])
    assert frozen is not None and (frozen.id, frozen.version) == (ranking, 1)
    client.app.state.services.runner.wait(res.json()["id"], timeout=60)
    done = client.get(f"/api/jobs/{res.json()['id']}", headers=alice).json()
    assert done["status"] == "succeeded", done

    ic = client.post(
        "/api/lab/signal-ic",
        json={
            "strategy": body["strategy"],
            "universe": NAMES,
            "start": body["start"],
            "end": body["end"],
        },
        headers=alice,
    )
    assert ic.status_code == 202, ic.text
    assert FrozenRanking.read(ic.json()["params"]["strategy"]["params"]["factor"]) == frozen


def test_a_strategy_shows_which_version_it_holds(client, people, ranking):
    alice = people["alice"]["headers"]
    services = client.app.state.services
    owner = people["alice"]["id"]
    params = services.ranking.pin_params(owner, {"factor": ranking, "top_pct": 0.2})
    from stonks.strategies.examples.factor_strategy import FactorStrategy

    with services.context.registry() as registry:
        registry.register(FactorStrategy(params), [], strategy_id="factor_ranked")
    client.patch(f"{BASE}/{ranking}", json={"spec": _tree("higher")}, headers=alice)

    used = client.get(f"{BASE}/{ranking}/versions", headers=alice).json()["used_by"]
    assert [(u["strategy_id"], u["version"], u["status"]) for u in used] == [
        ("factor_ranked", 1, "shadow")
    ]
    with services.context.registry() as registry:
        held = registry.load("factor_ranked")
    assert held.factor.id == f"{ranking}@1"
    assert [leaf.direction for leaf in held.factor.spec.leaves()] == ["higher", "lower"]


def test_scores_of_a_big_universe_run_as_a_job(client, people, ranking):
    alice, bob = people["alice"]["headers"], people["bob"]["headers"]
    body = {"universe": NAMES, "as_of": END.isoformat()}
    url = f"{BASE}/{ranking}/scores/jobs"
    assert client.post(url, json=body, headers=bob).status_code == 404
    job = client.post(url, json=body, headers=alice)
    assert job.status_code == 202, job.text
    client.app.state.services.runner.wait(job.json()["id"], timeout=60)
    done = client.get(f"{url}/{job.json()['id']}/result", headers=alice)
    assert done.status_code == 200, done.text
    assert {n["ticker"]: n["score"] for n in done.json()["names"]} == _scores(
        client, alice, ranking
    )
    assert done.json()["version"] == 1
    assert client.get(f"{url}/{job.json()['id']}/result", headers=bob).status_code == 404


def test_a_rank_test_takes_one_version(client, people, ranking):
    alice = people["alice"]["headers"]
    client.patch(f"{BASE}/{ranking}", json={"spec": _tree("higher")}, headers=alice)
    job = client.post(
        "/api/factors/rank-tests",
        json={
            "factor": f"{ranking}@1",
            "universe": NAMES,
            "start": date(END.year - 1, END.month, 1).isoformat(),
            "end": END.isoformat(),
            "n_buckets": 5,
            "min_names": 3,
            "benchmark": "none",
        },
        headers=alice,
    )
    assert job.status_code == 202, job.text
    assert job.json()["params"]["system"]["version"] == 1


def test_scores_and_their_parts_answer_for_one_version(client, people, ranking):
    """The console asks by version, so a list on screen explains itself."""
    alice, bob = people["alice"]["headers"], people["bob"]["headers"]
    body = {"universe": NAMES, "as_of": END.isoformat()}
    before = _scores(client, alice, ranking)
    client.patch(f"{BASE}/{ranking}", json={"spec": _tree("higher")}, headers=alice)
    old = client.post(f"{BASE}/{ranking}@1/scores", json=body, headers=alice)
    assert old.status_code == 200, old.text
    assert old.json()["version"] == 1 and old.json()["ranking_id"] == ranking
    assert {n["ticker"]: n["score"] for n in old.json()["names"]} == before
    name = old.json()["names"][0]["ticker"]
    why = client.post(f"{BASE}/{ranking}@1/explain", json={**body, "ticker": name}, headers=alice)
    assert why.status_code == 200, why.text
    assert why.json()["score"] == before[name]
    assert client.post(f"{BASE}/{ranking}@9/scores", json=body, headers=alice).status_code == 404
    assert client.post(f"{BASE}/{ranking}@1/scores", json=body, headers=bob).status_code == 404


def test_the_library_lists_the_screener_figures(client, people):
    alice = people["alice"]["headers"]
    got = client.get("/api/factors", params={"kind": "screen"}, headers=alice)
    assert got.status_code == 200, got.text
    factors = got.json()["factors"]
    assert factors and {f["kind"] for f in factors} == {"screen"}


@pytest.mark.parametrize("factor", ["nope(", "rkm_someoneelse"])
def test_a_screen_checks_the_ranking_text_it_is_handed(client, people, ranking, factor):
    """The console sends the written-out ranking back, so anyone can send
    another one: a factor it cannot run is refused in words, never a crash."""
    ref = "rks_mine@1"
    spec = {"root": {"children": [{"factor": factor}]}}
    held = "ranking:" + json.dumps({"id": "rks_mine", "version": 1, "name": "X", "spec": spec})
    screen = {"asset_classes": ["equity"], "sort_by": f"factor:{ref}", "rankings": {ref: held}}
    alice = people["alice"]["headers"]
    run = client.post("/api/screener/run", json={"spec": screen}, headers=alice)
    assert run.status_code == 422, run.text
    saved = client.post("/api/screener/screens", json={"name": "S", "spec": screen}, headers=alice)
    assert saved.status_code == 422, saved.text
