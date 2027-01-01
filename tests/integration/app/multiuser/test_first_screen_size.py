"""Every read of Today's first screen fits its budget, also for a book that
is years old and follows many strategies (REQ-API-MOB-1)."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta

import pytest

from stonks.app.first_screen import MAX_BYTES, first_screen_paths
from stonks.config import RiskPolicy
from stonks.store.state import SqliteState

#: No single read may take more than this part of the whole answer.
SHARE = 0.25
YEARS = 3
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
    days = _weekdays(YEARS * 260)
    positions = json.dumps({f"T{n}.US": 10 for n in range(HOLDINGS)})
    with SqliteState(settings.state.path) as state, state.transaction():
        for book in books:
            for n, day in enumerate(days):
                # the worst day is long gone: day 100 of three years
                value = 60_000.0 if n == 100 else 100_000.0 + 137.5 * n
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
                    f"{day}T23:59:58+00:00",  # after the seeded run, at any hour
                    f"{day}T23:59:59+00:00",
                    json.dumps(_summary(books, day.isoformat())),
                ],
            )
    return books


def test_every_read_stays_far_under_the_cap(client, people, old_books):
    headers = people["alice"]["headers"]
    sizes = {}
    for path in first_screen_paths(old_books[0]):
        answer = client.get(path, headers=headers)
        if answer.status_code == 200:
            sizes[path] = len(answer.content)
    assert {p: n for p, n in sizes.items() if n > MAX_BYTES * SHARE} == {}
    assert sum(sizes.values()) < MAX_BYTES


def test_the_overview_has_the_figures_of_the_whole_history(client, people, old_books):
    headers = people["alice"]["headers"]
    book = f"portfolio_id={old_books[0]}"
    full = client.get(f"/api/pnl?{book}", headers=headers).json()
    small = client.get(f"/api/pnl?{book}&view=overview", headers=headers).json()
    assert len(full["rows"]) == YEARS * 260
    assert small["rows"] == full["rows"][-len(small["rows"]) :]
    assert 60 <= len(small["rows"]) <= 70
    assert small["max_drawdown"] == min(r["drawdown"] for r in full["rows"]) < -0.3
    assert small["first_day"] == full["rows"][0]["day"]
    left_out = {"rows", "base_rows", "fx_missing", "fx_as_of", "fx_stale_day"}
    assert {k: v for k, v in small.items() if k not in left_out} == {
        k: v for k, v in full.items() if k not in left_out
    }


def test_the_list_of_runs_leaves_the_limits_to_the_run_itself(client, people, old_books):
    headers = people["alice"]["headers"]
    # by name: from 21:00 UTC on, the run the fixtures traded is the newest
    runs = client.get("/api/ticks?limit=5", headers=headers).json()["items"]
    listed = next(r for r in runs if r["id"].endswith("_x"))
    one = client.get(f"/api/ticks/{listed['id']}", headers=headers).json()
    assert listed["summary"]["orders_placed"] == 4
    for book in old_books:
        assert set(one["summary"]["portfolios"][book]) - set(
            listed["summary"]["portfolios"][book]
        ) == {"risk_limits", "bar_sessions"}
        assert listed["summary"]["portfolios"][book]["fills"] == 2


def test_a_run_that_names_its_limits_shows_them_in_full(client, people, settings, old_books):
    from stonks.production.risk_limit_sets import limits_entry

    limits = {"policy": RiskPolicy().model_dump(mode="json"), "strategies": {}}
    with SqliteState(settings.state.path) as state:
        entry = limits_entry(state, limits)
        books = {book: {"fills": 1, **entry} for book in old_books}
        state.execute(
            "INSERT INTO tick_runs (id, started_at, finished_at, status, summary_json)"
            " VALUES ('tick_named', '2020-01-02T21:00:00+00:00', '2020-01-02T21:00:01+00:00',"
            " 'ok', ?)",
            [json.dumps({"portfolios": books})],
        )
    headers = people["alice"]["headers"]
    one = client.get("/api/ticks/tick_named", headers=headers).json()["summary"]["portfolios"]
    assert one[old_books[0]] == {"fills": 1, "risk_limits": limits}
    runs = client.get("/api/ticks?limit=100", headers=headers).json()["items"]
    [listed] = [r for r in runs if r["id"] == "tick_named"]
    assert listed["summary"]["portfolios"][old_books[0]] == {"fills": 1}
