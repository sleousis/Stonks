"""A private universe (REQ-UNIV-SET-23) is refused everywhere a request can
name one, not only on the universe routes (REQ-QUAL-OPEN-18): lab runs,
backtests, sweeps, factor values and tear sheets, and research sessions. The
answer is the one a universe that does not exist gets."""

from __future__ import annotations

import pytest

from stonks.app.lab_outcome import LabRunOutcome, save_outcome
from stonks.app.lab_views import BenchmarkStatsView
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState
from stonks.universes.refresh import refresh_universe
from tests.integration.app.test_api import BAH

WINDOW = {"start": "2025-10-01", "end": "2026-04-01"}
WHY = {
    "hypothesis": "Names that went up keep going up because money moves in slowly.",
    "premortem": "Costs eat the edge, or the trend turns and every holding falls at once.",
}
STRATEGY = {"class_path": BAH, "params": {"ticker": "UP.US"}}

#: Every write route that takes a ``universe_id`` outside the universe and
#: screener routes, with a body that is fine apart from it.
BODIES = {
    "/api/lab/backtests": {"strategy": STRATEGY, **WINDOW},
    "/api/lab/runs": {"strategy": STRATEGY, **WINDOW, **WHY},
    "/api/lab/sweeps": {"strategies": ["momentum"], **WINDOW, **WHY},
    "/api/factors/values": {"factor": "ROC20", "as_of": "2026-03-02"},
    "/api/factors/tearsheets": {"factor": "ROC20", **WINDOW},
    "/api/assistant/research": {"goal": "find a momentum edge in these names"},
}


@pytest.fixture
def bobs(app, client, settings, people) -> str:
    """Bob's private universe, with members. Nothing queued runs."""
    app.state.services.runner.set_start_gate(lambda kind, owner: False)
    body = {"id": "u_bobs", "kind": "list", "spec": {"tickers": ["UP.US"]}}
    made = client.post("/api/universes", json=body, headers=people["bob"]["headers"])
    assert made.status_code == 201, made.text
    with DuckDBLake(settings.lake.path) as lake:
        refresh_universe(lake, "u_bobs", source_factory=lambda sid: None)
    return "u_bobs"


@pytest.mark.parametrize("url", sorted(BODIES))
def test_another_persons_private_universe_reads_as_missing(client, people, bobs, url):
    alice = people["alice"]["headers"]
    refused = client.post(url, json=BODIES[url] | {"universe_id": bobs}, headers=alice)
    assert refused.status_code == 404, (url, refused.text)
    assert "UP.US" not in refused.json()["detail"]
    ghost = client.post(url, json=BODIES[url] | {"universe_id": "ghost"}, headers=alice)
    assert ghost.status_code == 404, (url, ghost.text)
    assert refused.json()["detail"].replace(bobs, "ghost") == ghost.json()["detail"]
    assert client.get("/api/jobs", headers=alice).json()["total"] == 0


@pytest.mark.parametrize("url", sorted(set(BODIES) - {"/api/assistant/research"}))
def test_the_owner_an_admin_and_a_shared_universe_pass(client, people, bobs, url):
    body = BODIES[url] | {"universe_id": bobs}
    for who in ("bob", "ada"):
        resp = client.post(url, json=body, headers=people[who]["headers"])
        assert resp.status_code in (200, 202), (who, url, resp.text)
    shared = client.put(
        f"/api/universes/{bobs}/sharing", json={"shared": True}, headers=people["bob"]["headers"]
    )
    assert shared.status_code == 200, shared.text
    resp = client.post(url, json=body, headers=people["alice"]["headers"])
    assert resp.status_code in (200, 202), (url, resp.text)


def test_the_shared_ledger_leaves_out_another_persons_private_universe(
    client, settings, people, bobs
):
    """The ledger is shared so trials are counted for everyone, but the id
    of a private universe stays with its owner and admins."""
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO lab_runs (id, strategy_class, dataset_json, started_at)"
            " VALUES ('lab_bob', 'm:C', ?, '2026-03-02T00:00:00+00:00')",
            [f'{{"universe_id": "{bobs}", "universe": ["UP.US"]}}'],
        )
        figures = dict.fromkeys(BenchmarkStatsView.model_fields, 0.1)
        bench = {**figures, "name": "EW", "spec": "EW", "n_obs": 5}
        bench |= {"members": ["UP.US"], "excluded": []}
        save_outcome(state, "lab_bob", LabRunOutcome.model_validate({"benchmark": bench}))

    def named(who: str) -> list[str | None]:
        headers = people[who]["headers"]
        listed = client.get("/api/lab/ledger", headers=headers)
        assert listed.status_code == 200, listed.text
        one = client.get("/api/lab/ledger/lab_bob", headers=headers)
        assert one.status_code == 200, one.text
        # an equal-weight benchmark names the universe's members
        members = one.json()["outcome"]["benchmark"]["members"]
        assert members == (["UP.US"] if one.json()["universe_id"] else [])
        return [listed.json()["items"][0]["universe_id"], one.json()["universe_id"]]

    assert named("alice") == [None, None]
    assert named("bob") == [bobs, bobs]
    assert named("ada") == [bobs, bobs]
    shared = client.put(
        f"/api/universes/{bobs}/sharing", json={"shared": True}, headers=people["bob"]["headers"]
    )
    assert shared.status_code == 200, shared.text
    assert named("alice") == [bobs, bobs]


def test_a_rule_universe_cannot_range_over_another_persons_private_universe(client, people, bobs):
    """A rule universe of Alice's over Bob's private one would hand her its
    members. Making one, or pointing one of hers at it, reads as missing."""
    alice = people["alice"]["headers"]

    def rule(base: str) -> dict:
        return {"kind": "rule", "spec": {"universe_id": base, "start": "2026-01-05"}}

    made = client.post("/api/universes", json={"id": "peek", **rule(bobs)}, headers=alice)
    ghost = client.post("/api/universes", json={"id": "peek", **rule("ghost")}, headers=alice)
    assert (made.status_code, ghost.status_code) == (404, 404), (made.text, ghost.text)
    assert made.json()["detail"].replace(bobs, "ghost") == ghost.json()["detail"]
    mine = {"id": "mine", "kind": "list", "spec": {"tickers": ["DOWN.US"]}}
    assert client.post("/api/universes", json=mine, headers=alice).status_code == 201
    moved = client.put("/api/universes/mine", json=rule(bobs), headers=alice)
    assert moved.status_code == 404, moved.text
    # Shared, it works. Private again, a refresh stops reading it.
    bob = people["bob"]["headers"]
    sharing = f"/api/universes/{bobs}/sharing"
    assert client.put(sharing, json={"shared": True}, headers=bob).status_code == 200
    made = client.post("/api/universes", json={"id": "peek", **rule(bobs)}, headers=alice)
    assert made.status_code == 201, made.text
    assert client.put(sharing, json={"shared": False}, headers=bob).status_code == 200
    assert client.post("/api/universes/peek/refresh", headers=alice).status_code == 404
