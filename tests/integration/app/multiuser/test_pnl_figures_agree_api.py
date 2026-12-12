"""P&L figures agree across surfaces and never mix kinds.

- REQ-BOOKS-PNL-8: an MWR over less than a year is the plain rate over the
  range, and the response says whether it is per year.
- REQ-BOOKS-PNL-14: a book with one snapshot says it has not enough history.
- REQ-UX-DATA-1: value, day change and holdings agree on every surface.
- REQ-PORT-PNL-14, REQ-UX-DATA-3: the admin totals never add paper and real
  money into one figure.
"""

from __future__ import annotations

import pytest

from stonks.accounts import PortfolioRepository, Role
from stonks.accounts.scope import Scope
from stonks.store.state import SqliteState
from tests.integration.app.test_api import AUTH


def _portfolio(path, user_id: str, name: str) -> str:
    with SqliteState(path) as state:
        scope = Scope(user_id=user_id, role=Role.TRADER)
        return PortfolioRepository(state).create(scope, name=name).id


def _snapshot(path, portfolio_id: str, day: str, cash: float, positions: str, total: float):
    with SqliteState(path) as state:
        state.execute(
            "INSERT INTO portfolio_snapshots (taken_at, as_of, cash, positions_json, total_value,"
            " portfolio_id, source) VALUES (?, ?, ?, ?, ?, ?, 'tick')",
            [f"{day}T21:00:00+00:00", day, cash, positions, total, portfolio_id],
        )


def _get(client, url: str, pid: str, headers) -> dict:
    res = client.get(url, params={"portfolio_id": pid}, headers=headers)
    assert res.status_code == 200, res.text
    return res.json()


def test_mwr_under_a_year_is_not_annualized_and_says_so(client, settings, people):
    alice = people["alice"]
    pid = _portfolio(settings.state.path, alice["id"], "Half year")
    _snapshot(settings.state.path, pid, "2026-01-02", 1_000.0, "{}", 1_000.0)
    _snapshot(settings.state.path, pid, "2026-07-02", 1_100.0, "{}", 1_100.0)
    insights = _get(client, "/api/insights", pid, alice["headers"])
    pnl = _get(client, "/api/pnl", pid, alice["headers"])
    for body in (insights, pnl):
        assert body["mwr"] == pytest.approx(0.10, rel=1e-9)
        assert body["mwr_annualized"] is False
    assert insights["enough_history"] is True


def test_one_snapshot_is_not_enough_history(client, settings, people):
    alice = people["alice"]
    pid = _portfolio(settings.state.path, alice["id"], "Fresh")
    _snapshot(settings.state.path, pid, "2026-03-31", 1_000.0, "{}", 1_000.0)
    body = _get(client, "/api/insights", pid, alice["headers"])
    assert body["enough_history"] is False
    assert body["mwr"] is None and body["mwr_annualized"] is None
    for row in body["pnl"]:
        assert row["change"] is None and row["change_pct"] is None and row["twr"] is None
    assert body["risk"]["history"] is None  # no drawdown either


def test_value_day_change_and_holdings_agree_on_every_surface(client, settings, people):
    """REQ-UX-DATA-1: Today and Portfolio read /api/pnl, /api/portfolio and
    /api/portfolios, Insights /api/insights, the Telegram bot the same
    portfolio service. For one as-of time they show one figure."""
    alice = people["alice"]
    pid = _portfolio(settings.state.path, alice["id"], "Same everywhere")
    _snapshot(settings.state.path, pid, "2026-03-30", 10_000.0, "{}", 10_000.0)
    _snapshot(settings.state.path, pid, "2026-03-31", 9_000.0, '{"FLAT.US": 20}', 10_500.0)
    headers = alice["headers"]
    [listed] = [
        b for b in client.get("/api/portfolios", headers=headers).json()["items"] if b["id"] == pid
    ]
    pnl = _get(client, "/api/pnl", pid, headers)
    insights = _get(client, "/api/insights", pid, headers)
    current = _get(client, "/api/portfolio", pid, headers)

    value = pnl["day_change"]["value"]
    assert listed["value"] == pytest.approx(value)
    assert insights["day_change"]["value"] == pytest.approx(value)
    assert pnl["rows"][-1]["total_value"] == pytest.approx(value)
    # Portfolio and the Telegram bot read PortfolioService.current: its
    # snapshot figure is the same value (total_value revalues at later closes)
    assert current["snapshot_total_value"] == pytest.approx(value)

    assert pnl["day_change"] == insights["day_change"]
    assert listed["day_change_pct"] == pytest.approx(pnl["day_change"]["change_pct"])

    held = [p for p in current["positions"] if abs(p["quantity"]) > 1e-12]
    assert listed["holdings"] == len(held) == 1


def test_admin_totals_never_add_paper_and_real_money(client, people):
    """REQ-PORT-PNL-14, REQ-UX-DATA-3: each total names its kind; no field
    holds paper and real money together."""
    for url in ("/api/portfolio/totals", "/api/insights/totals"):
        body = client.get(url, headers=AUTH).json()
        assert "cash" not in body and "total_value" not in body, url
        assert set(body["paper"]) >= {"cash", "total_value"}
        assert set(body["live"]) >= {"cash", "total_value"}
