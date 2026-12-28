"""The run list of Today's first screen fits its budget, also for books that
follow many strategies (REQ-API-MOB-1)."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta

import pytest

from stonks.app.first_screen import MAX_BYTES, first_screen_paths
from stonks.config import RiskPolicy
from stonks.store.state import SqliteState

#: No single read may take more than this part of the whole answer.
SHARE = 0.25
DAYS = 30
STRATEGIES = 20
HOLDINGS = 40


def _summary(books: list[str], day: str) -> dict:
    limits = RiskPolicy().model_dump(mode="json")
    book = {
        "orders_placed": 2,
        "fills": 2,
        "risk_limits": {
            "policy": limits,
            "strategies": {f"strat_{n}": limits for n in range(STRATEGIES)},
        },
        "bar_sessions": {day: [f"T{n}.US" for n in range(HOLDINGS)]},
    }
    return {
        "orders_placed": 4,
        "fills": 4,
        "winner_strategy_id": "strat_0",
        "dry_run": False,
        "owner": {"pid": 1},
        "portfolios": {b: dict(book) for b in books},
    }


def _weekdays(count: int) -> list[date]:
    day, out = datetime.now(UTC).date(), []
    while len(out) < count:
        if day.weekday() < 5:
            out.append(day)
        day -= timedelta(days=1)
    return out[::-1]


@pytest.fixture
def old_books(client, people, settings):
    headers = people["alice"]["headers"]
    books = [
        client.post("/api/portfolios", json={"name": name}, headers=headers).json()["id"]
        for name in ("Main", "Second")
    ]
    days = _weekdays(DAYS)
    positions = json.dumps({f"T{n}.US": 10 for n in range(HOLDINGS)})
    with SqliteState(settings.state.path) as state, state.transaction():
        for book in books:
            for n, day in enumerate(days):
                value = 100_000.0 + 137.5 * n
                state.execute(
                    "INSERT INTO portfolio_snapshots (as_of, taken_at, cash, positions_json,"
                    " total_value, portfolio_id) VALUES (?, ?, 5000, ?, ?, ?)",
                    [day.isoformat(), f"{day}T21:00:00+00:00", positions, value, book],
                )
        for day in days[-10:]:
            state.execute(
                "INSERT INTO tick_runs (id, started_at, finished_at, status, summary_json)"
                " VALUES (?, ?, ?, 'ok', ?)",
                [
                    f"tick_{day}_x",
                    f"{day}T21:00:00+00:00",
                    f"{day}T21:01:00+00:00",
                    json.dumps(_summary(books, day.isoformat())),
                ],
            )
    return books


def test_the_run_list_stays_far_under_the_cap(client, people, old_books):
    [path] = [p for p in first_screen_paths(old_books[0]) if p.startswith("/api/ticks")]
    answer = client.get(path, headers=people["alice"]["headers"])
    assert len(answer.json()["items"]) == 10
    assert len(answer.content) < MAX_BYTES * SHARE


def test_the_list_of_runs_leaves_the_limits_to_the_run_itself(client, people, old_books):
    headers = people["alice"]["headers"]
    [listed] = client.get("/api/ticks?limit=1", headers=headers).json()["items"]
    one = client.get(f"/api/ticks/{listed['id']}", headers=headers).json()
    assert listed["summary"]["orders_placed"] == 4
    for book in old_books:
        assert set(one["summary"]["portfolios"][book]) - set(
            listed["summary"]["portfolios"][book]
        ) == {"risk_limits", "bar_sessions"}
        assert listed["summary"]["portfolios"][book]["fills"] == 2
