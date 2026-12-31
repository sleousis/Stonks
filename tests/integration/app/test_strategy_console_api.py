"""What the Strategies pages read from the API: status words, who a status
change told, and how fast the list and a strategy's tabs answer
(REQ-STRAT-UI-9, REQ-STRAT-STATE-9, REQ-STRAT-LIM-7, REQ-STRAT-LIM-8).

The speed tests follow owner decision STRAT12: a benchmark warns on a
regression and never blocks."""

from __future__ import annotations

import json
import time
import warnings

import pytest

from stonks.store.state import SqliteState
from tests.integration.app.stepup import allow_step_up
from tests.integration.app.test_api import AUTH, BAH
from tools.api_load import percentile

LONG_REASON = "owner override: incubation cut short, see ticket 42"


@pytest.fixture(autouse=True)
def _fresh_second_factor(app):
    allow_step_up(app)


def test_the_list_and_the_history_carry_the_status_words(client, seeded):
    items = client.get("/api/strategies", headers=AUTH).json()["items"]
    words = {s["status"]: s["status_label"] for s in items}
    # The seeded one was approved without its check, and every page says so (U-14).
    assert words == {"active": "Approved by override", "shadow": "On trial"}
    detail = client.get(f"/api/strategies/{seeded['active_id']}", headers=AUTH).json()
    change = detail["status_history"][-1]
    assert (change["from_label"], change["to_label"]) == ("On trial", "Approved by override")
    # A plain read was no status change: nobody was told anything.
    assert detail["notified"] is None


def test_an_approval_says_how_many_people_it_told(client, seeded, settings):
    sid = seeded["shadow_id"]
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO subscriptions (id, user_id, strategy_id, portfolio_id, mode,"
            " created_at, updated_at) VALUES ('sub_auto', 'usr_owner', ?, 'pf_default',"
            " 'auto', 'now', 'now')",
            [sid],
        )
    resp = client.post(
        f"/api/strategies/{sid}/promote",
        json={"reason": LONG_REASON, "override": True},
        headers=AUTH,
    )
    assert resp.status_code == 200, resp.json()
    body = resp.json()
    # The new status and its history row come back with the change, named as
    # an override on every page (U-14).
    assert body["status_label"] == "Approved by override"
    assert body["approved_by_override"] is True
    assert body["status_history"][-1]["to_label"] == "Approved by override"
    rows = client.get("/api/strategies/leaderboard", headers=AUTH).json()["rows"]
    assert {r["strategy_id"]: r["approved_by_override"] for r in rows}[sid] is True
    # The auto follow was paused, and its owner (the caller) was told.
    assert body["notified"] == {"people": 1, "you": True}


@pytest.mark.parametrize("move", ["shadow", "retire"])
@pytest.mark.parametrize("mode", ["auto", "paper", "notify"])
def test_stepping_back_counts_every_follower(client, seeded, settings, move, mode):
    """A step back or a retirement tells every follower, in any mode
    (REQ-STRAT-XA-3), so the page must not say that nobody was told."""
    sid = seeded["active_id"]
    with SqliteState(settings.state.path) as state:
        state.execute("DELETE FROM subscriptions WHERE strategy_id = ?", [sid])
        state.execute(
            "INSERT INTO subscriptions (id, user_id, strategy_id, portfolio_id, mode,"
            " created_at, updated_at) VALUES ('sub_auto', 'usr_owner', ?, 'pf_default',"
            " ?, 'now', 'now')",
            [sid, mode],
        )
    resp = client.post(
        f"/api/strategies/{sid}/{move}", json={"reason": "edge decayed"}, headers=AUTH
    )
    assert resp.status_code == 200, resp.json()
    assert resp.json()["notified"] == {"people": 1, "you": True}


def test_a_change_that_tells_nobody_says_so(client, seeded, settings):
    with SqliteState(settings.state.path) as state:
        state.execute("DELETE FROM subscriptions")
    resp = client.post(
        f"/api/strategies/{seeded['active_id']}/shadow",
        json={"reason": "edge decayed"},
        headers=AUTH,
    )
    assert resp.status_code == 200, resp.json()
    assert resp.json()["notified"] == {"people": 0, "you": False}


# ---- speed (owner decision STRAT12: warn, never block) -------------------------

LIST_P95_BUDGET_SECONDS = 0.5
TAB_P95_BUDGET_SECONDS = 1.0
CALLS = 10


def _register_many(settings, n: int) -> None:
    now = "2026-01-02T00:00:00+00:00"
    rows = [
        (
            f"bench_{i:04d}",
            BAH,
            json.dumps({"ticker": "UP.US", "allocation": 0.5}),
            f"bench_{i:04d}",
            ("shadow", "active", "retired")[i % 3],
            now,
            now,
        )
        for i in range(n)
    ]
    with SqliteState(settings.state.path) as state, state.transaction():
        state.con.executemany(
            "INSERT INTO strategies (id, class_path, params_json, artifact_path, status,"
            " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            rows,
        )


def _p95(client, url: str) -> float:
    client.get(url, headers=AUTH)  # warm the app once
    seconds = []
    for _ in range(CALLS):
        start = time.perf_counter()
        resp = client.get(url, headers=AUTH)
        seconds.append(time.perf_counter() - start)
        assert resp.status_code == 200, resp.text
    return percentile(seconds, 0.95)


def test_the_list_of_500_strategies_answers_within_budget(client, seeded, settings):
    """REQ-STRAT-LIM-7: 500 registered strategies, the list in under 500 ms at p95."""
    _register_many(settings, 498)
    page = client.get("/api/strategies?limit=500", headers=AUTH).json()
    assert page["total"] == 500
    assert len(page["items"]) == 500
    p95 = _p95(client, "/api/strategies?limit=500")
    if p95 > LIST_P95_BUDGET_SECONDS:
        warnings.warn(
            f"REQ-STRAT-LIM-7: /api/strategies p95 {p95:.2f} s for 500 strategies,"
            f" above the {LIST_P95_BUDGET_SECONDS} s budget",
            stacklevel=1,
        )


@pytest.mark.parametrize("tab", ["", "/history", "/tearsheet", "/golive"])
def test_a_strategy_tab_answers_within_budget(client, seeded, settings, tab):
    """REQ-STRAT-LIM-8: each read behind a strategy page tab in under 1 s at
    p95, with 500 strategies registered next to it."""
    _register_many(settings, 498)
    url = f"/api/strategies/{seeded['active_id']}{tab}"
    p95 = _p95(client, url)
    if p95 > TAB_P95_BUDGET_SECONDS:
        warnings.warn(
            f"REQ-STRAT-LIM-8: {url} p95 {p95:.2f} s, above the {TAB_P95_BUDGET_SECONDS} s budget",
            stacklevel=1,
        )
