"""Paper futures through the REST API and the scheduler (REQ-LEAD-FUT-4)."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from stonks.app.futures import FuturesService
from stonks.store.state import SqliteState

NOW = datetime(2025, 3, 10, 22, tzinfo=UTC)
TERMS = {
    "root": "MES",
    "exchange": "CME",
    "multiplier": 5,
    "tick_size": 0.25,
    "currency": "USD",
    "session": "CMES",
    "settlement": "cash",
    "initial_margin": 2500,
}
CONTRACTS = [
    {**TERMS, "symbol": "MESH25", "first_notice": "2025-03-21", "last_trade": "2025-03-21"},
    {**TERMS, "symbol": "MESM25", "first_notice": "2025-06-20", "last_trade": "2025-06-20"},
]


@pytest.fixture
def service(app):
    services = app.state.services
    services.futures = FuturesService(
        services.context, services.runner, publish=lambda e: None, clock=lambda: NOW
    )
    return services.futures


@pytest.fixture
def book(client, people, settings, service):
    ada, alice = people["ada"]["headers"], people["alice"]
    out = client.post("/api/futures/contracts", json={"contracts": CONTRACTS}, headers=ada)
    assert out.status_code == 200 and out.json() == {"stored": 2}, out.text
    prices = [{"symbol": "MESH25", "day": "2025-03-10", "close": 5000}]
    out = client.post("/api/futures/prices", json={"prices": prices}, headers=ada)
    assert out.status_code == 200 and out.json() == {"stored": 1}, out.text
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO portfolios (id, owner_id, name, kind, base_currency, created_at)"
            " VALUES ('pf_af', ?, 'Paper', 'simulated', 'USD', '2025-01-01T00:00:00+00:00')",
            [alice["id"]],
        )
    url = "/api/futures/books/pf_af"
    made = client.post(url, json={"cash": 100000}, headers=alice["headers"])
    assert made.status_code == 201, made.text
    return url


def test_a_trader_holds_a_paper_future_and_the_run_rolls_it(client, people, book, service):
    alice, ada = people["alice"]["headers"], people["ada"]["headers"]
    held = client.put(f"{book}/position", json={"symbol": "MESH25", "weight": 0.6}, headers=alice)
    assert held.status_code == 200, held.text
    assert [(p["symbol"], p["quantity"]) for p in held.json()["positions"]] == [("MESH25", 2)]
    service._clock = lambda: datetime(2025, 3, 18, 22, tzinfo=UTC)
    prices = [
        {"symbol": s, "day": "2025-03-18", "close": c}
        for s, c in (("MESH25", 5000), ("MESM25", 5020))
    ]
    assert client.post("/api/futures/prices", json={"prices": prices}, headers=ada).is_success
    ran = client.post("/api/futures/run", json={}, headers=ada).json()
    assert (ran["books"], ran["rolled"], ran["failed"]) == (1, 1, 0)
    view = client.get(book, headers=alice).json()
    assert [p["symbol"] for p in view["positions"]] == ["MESM25"]
    assert view["roll_cost"] > 0


def test_books_are_private_and_the_data_is_the_operators(client, people, book):
    for who in ("bob", "ada"):
        headers = people[who]["headers"]
        assert client.get(book, headers=headers).status_code == 404
        body = {"symbol": "MESH25", "weight": 0.1}
        assert client.put(f"{book}/position", json=body, headers=headers).status_code == 404
    alice = people["alice"]["headers"]
    for path, body in (
        ("contracts", {"contracts": CONTRACTS}),
        ("prices", {"prices": [{"symbol": "MESH25", "day": "2025-03-10", "close": 1}]}),
        ("run", {}),
    ):
        assert client.post(f"/api/futures/{path}", json=body, headers=alice).status_code == 403


def test_refusals(client, people, book, monkeypatch):
    alice, ada = people["alice"]["headers"], people["ada"]["headers"]
    assert client.post(book, json={"cash": 1}, headers=alice).status_code == 409
    short = client.put(f"{book}/position", json={"symbol": "MESH25", "weight": -0.5}, headers=alice)
    assert short.status_code == 409 and "short" in short.json()["detail"]
    late = {"prices": [{"symbol": "MESH25", "day": "2025-03-11", "close": 1}]}
    assert client.post("/api/futures/prices", json=late, headers=ada).status_code == 422
    other = {"prices": [{"symbol": "AAPL.US", "day": "2025-03-10", "close": 1}]}
    assert client.post("/api/futures/prices", json=other, headers=ada).status_code == 422
    monkeypatch.setattr("stonks.app.plans.trades_at_broker", lambda *a: True)
    real = client.put(f"{book}/position", json={"symbol": "MESH25", "weight": 0.5}, headers=alice)
    assert real.status_code == 409 and "paper" in real.json()["detail"]


def test_a_contract_says_what_it_lacks(client, people, service):
    ada = people["ada"]["headers"]
    body = {"contracts": [{"symbol": "ZNH25", "root": "ZN"}]}
    assert client.post("/api/futures/contracts", json=body, headers=ada).is_success
    row = client.get("/api/futures/contracts", headers=ada).json()["items"][0]
    assert row["symbol"] == "ZNH25" and "last_trade" in row["missing"]


def test_the_job_runs_on_every_backend_and_skips_without_a_book(settings, app):
    from stonks.scheduling.api_backend import API_ACTIONS
    from stonks.scheduling.in_process import IN_PROCESS_ACTIONS
    from stonks.scheduling.jobs import JobSpec, RunContext
    from stonks.scheduling.local import LOCAL_ACTIONS, futures_outcome, futures_roll_action
    from stonks.scheduling.triggers import DailyTrigger, Fire

    for registry in (LOCAL_ACTIONS, IN_PROCESS_ACTIONS, API_ACTIONS):
        assert "futures_roll" in registry.names()
    ctx = RunContext(
        spec=JobSpec("futures_roll", "futures_roll", DailyTrigger(NOW.time())),
        fire=Fire(NOW, date(2025, 3, 10), "2025-03-10"),
        run_id="srun_f",
        now=NOW,
        settings=settings,
        notifier=None,  # type: ignore[arg-type]
    )
    assert futures_roll_action(ctx).status == "skipped"
    assert futures_outcome({"broken": 1}).status == "failed"
    assert futures_outcome({"failed": 1}).status == "succeeded"
