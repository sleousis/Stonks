"""The portfolios list carries each book's headline figures (readable
tables, Portfolios): value, cash, holdings, day change, total return and
the strategies it follows, so the list answers "how is each book doing"."""

from __future__ import annotations

import pytest

from stonks.accounts import PortfolioRepository, Scope
from stonks.store.state import SqliteState


def _portfolio(settings, person: dict, name: str) -> str:
    with SqliteState(settings.state.path) as state:
        scope = Scope(user_id=person["id"], role=person["role"])
        return PortfolioRepository(state).create(scope, name=name).id


def _snapshot(settings, portfolio_id: str, day: str, cash: float, positions: str, total: float):
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO portfolio_snapshots (taken_at, as_of, cash, positions_json, total_value,"
            " portfolio_id, source) VALUES (?, ?, ?, ?, ?, ?, 'tick')",
            [f"{day}T21:00:00+00:00", day, cash, positions, total, portfolio_id],
        )


def test_the_list_carries_each_books_figures(client, settings, people):
    alice = people["alice"]
    pid = _portfolio(settings, alice, "Swing")
    _snapshot(settings, pid, "2026-03-30", 10_000.0, "{}", 10_000.0)
    _snapshot(settings, pid, "2026-03-31", 2_000.0, '{"UP.US": 10, "FLAT.US": 100, "GONE.US": 0}',
              10_500.0)  # fmt: skip
    followed = client.post(
        "/api/subscriptions",
        json={"strategy_id": "bah_active", "portfolio_id": pid, "mode": "paper"},
        headers=alice["headers"],
    )
    assert followed.status_code == 201, followed.text

    [book] = client.get("/api/portfolios", headers=alice["headers"]).json()["items"]
    assert book["value"] == pytest.approx(10_500.0)
    assert book["cash"] == pytest.approx(2_000.0)
    # a zero quantity is a closed position, not a holding
    assert book["holdings"] == 2
    assert book["day_change_pct"] == pytest.approx(0.05)
    assert book["total_return"] == pytest.approx(0.05)
    assert book["following"] == ["Bah active"]


def test_a_book_before_its_first_snapshot_has_no_figures_yet(client, settings, people):
    alice = people["alice"]
    _portfolio(settings, alice, "New")
    [book] = client.get("/api/portfolios", headers=alice["headers"]).json()["items"]
    assert book["value"] is None and book["cash"] is None
    assert book["holdings"] is None
    assert book["day_change_pct"] is None and book["total_return"] is None
    assert book["following"] == []


def test_a_deposit_is_not_counted_as_return(client, settings, people):
    alice = people["alice"]
    pid = _portfolio(settings, alice, "Funded")
    _snapshot(settings, pid, "2026-03-30", 10_000.0, "{}", 10_000.0)
    recorded = client.post(
        f"/api/portfolios/{pid}/cash-flows",
        json={"kind": "deposit", "amount": 5_000.0, "flow_date": "2026-03-31"},
        headers=alice["headers"],
    )
    # recording the deposit writes the book's new snapshot (15,000 in cash)
    assert recorded.status_code == 201, recorded.text
    [book] = client.get("/api/portfolios", headers=alice["headers"]).json()["items"]
    assert book["total_return"] == pytest.approx(0.0)
