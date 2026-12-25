"""Each strategy's own return over HTTP (REQ-LEAD-GAP-7)."""

from __future__ import annotations

import pytest

from stonks.store.state import SqliteState
from tests.integration.app.multiuser.test_insights_api import _portfolio, _snapshot

Q = "/api/insights/strategy-returns"
DAYS = ("2026-03-27", "2026-03-30", "2026-03-31")


@pytest.fixture
def book(settings, people) -> str:
    """``up`` holds 10 UP.US, ``flat`` holds 100 FLAT.US, on three days."""
    path = settings.state.path
    pid = _portfolio(path, people["alice"]["id"], "Two sleeves")
    for day in DAYS:
        _snapshot(path, pid, day, 0.0, '{"UP.US": 10, "FLAT.US": 100}', 7_000.0)
    with SqliteState(path) as state:
        state.execute("INSERT INTO tick_runs (id, started_at, status) VALUES ('t_sr', 'x', 'ok')")
        for sid in ("up", "flat"):
            state.execute(
                "INSERT OR IGNORE INTO strategies (id, class_path, params_json, status,"
                " created_at, updated_at) VALUES (?, 'x.Y', '{}', 'active', 'x', 'x')",
                [sid],
            )
        for day in DAYS:
            for sid, ticker, qty in (("up", "UP.US", 10.0), ("flat", "FLAT.US", 100.0)):
                state.execute(
                    "INSERT INTO position_attribution (tick_id, portfolio_id, as_of, ticker,"
                    " strategy_id, quantity, weight_share, source, created_at)"
                    " VALUES ('t_sr', ?, ?, ?, ?, ?, 1.0, 'target', 'x')",
                    [pid, day, ticker, sid, qty],
                )
    return pid


def test_each_strategy_has_its_own_return(client, people, book):
    r = client.get(Q, params={"portfolio_id": book}, headers=people["alice"]["headers"])
    assert r.status_code == 200, r.text
    body = r.json()
    views = {s["strategy_id"]: s for s in body["strategies"]}
    assert set(views) == {"up", "flat"}
    assert views["flat"]["twr"] == pytest.approx(0.0)
    assert views["up"]["twr"] > 0 and views["up"]["worst_drop"] == 0.0
    assert views["up"]["sessions"] == 2 and views["up"]["yearly"] is None
    assert body["notes"]


def test_someone_elses_portfolio_is_not_found(client, people, book):
    r = client.get(Q, params={"portfolio_id": book}, headers=people["bob"]["headers"])
    assert r.status_code == 404
