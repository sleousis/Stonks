"""Fast-growing lists page with a cursor that stays stable while new rows
arrive (REQ-API-LIST-3): orders, fills, the audit log, jobs and lab runs.
Notifications page with ``before_id``, which is a cursor already."""

from __future__ import annotations

from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient

from stonks.accounts.models import DEFAULT_PORTFOLIO_ID
from stonks.app.jobs import JobStore
from stonks.store.state import SqliteState
from tests.integration.app.conftest import AUTH, REMOTE

AT = "2026-03-20T00:00:00+00:00"
LATER = "2026-03-21T00:00:00+00:00"


@pytest.fixture
def api(app):
    with TestClient(app, client=REMOTE) as c:
        yield c


def _add_orders(path, names: list[str], at: str) -> None:
    with SqliteState(path) as state:
        for name in names:
            state.execute(
                "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status,"
                " created_at, updated_at, portfolio_id)"
                " VALUES (?, 'AAPL.US', 'buy', 1, 'market', 'filled', ?, ?, ?)",
                [name, at, at, DEFAULT_PORTFOLIO_ID],
            )
            state.execute(
                "INSERT INTO fills (order_client_id, ticker, quantity, price, filled_at,"
                " portfolio_id) VALUES (?, 'AAPL.US', 1, 100, ?, ?)",
                [name, at, DEFAULT_PORTFOLIO_ID],
            )


def _add_audit(path, n: int, at: str) -> None:
    with SqliteState(path) as state:
        for i in range(n):
            state.execute(
                "INSERT INTO audit_log (actor, action, target_kind, target_id, created_at)"
                " VALUES ('service:test', 'test.cursor', 'thing', ?, ?)",
                [f"t{i}", at],
            )


def _add_jobs(path, n: int) -> None:
    store = JobStore(path)
    for i in range(n):
        store.create("ingest", {"n": i}, held=True)


def _add_runs(path, names: list[str], at: str) -> None:
    with SqliteState(path) as state:
        cols = {r["name"] for r in state.sql("PRAGMA table_info(lab_runs)")}
        assert {"id", "started_at"} <= cols
        for name in names:
            state.execute(
                "INSERT INTO lab_runs (id, strategy_class, started_at) VALUES (?, 'm:C', ?)",
                [name, at],
            )


def _walk(api: TestClient, url: str, key: str, add_more: Callable[[], None]) -> list:
    """Every row through cursor pages of 2, with new rows added after the
    first page."""
    first = api.get(url, params={"limit": 2}, headers=AUTH)
    assert first.status_code == 200, first.text
    body = first.json()
    seen = [row[key] for row in body["items"]]
    assert body["next_cursor"], body
    add_more()
    cursor = body["next_cursor"]
    while cursor:
        page = api.get(url, params={"limit": 2, "cursor": cursor}, headers=AUTH)
        assert page.status_code == 200, page.text
        seen += [row[key] for row in page.json()["items"]]
        cursor = page.json()["next_cursor"]
    return seen


def test_orders_and_fills_page_by_cursor_while_new_ones_arrive(api, settings):
    path = settings.state.path
    old = [f"cur-{i}" for i in range(5)]
    _add_orders(path, old, AT)  # one timestamp: the tiebreaker decides
    before = {
        o["client_id"]
        for o in api.get("/api/orders", params={"limit": 500}, headers=AUTH).json()["items"]
    }
    seen = _walk(api, "/api/orders", "client_id", lambda: _add_orders(path, ["new-1"], LATER))
    assert len(seen) == len(set(seen)) == len(before)
    assert "new-1" not in seen
    fills = _walk(api, "/api/orders/fills", "id", lambda: _add_orders(path, ["new-2"], LATER))
    assert len(fills) == len(set(fills)) >= len(old)


def test_the_audit_log_pages_by_cursor(api, settings):
    path = settings.state.path
    _add_audit(path, 5, AT)
    total = api.get("/api/audit", params={"limit": 1}, headers=AUTH).json()["total"]
    seen = _walk(api, "/api/audit", "id", lambda: _add_audit(path, 3, LATER))
    # The search that read the total is itself audited (REQ-ACCT-AUD-7). Pages
    # read with a cursor are not, or the walk would add rows as it goes.
    assert len(seen) == len(set(seen)) == total + 1
    assert seen == sorted(seen, reverse=True)


def test_jobs_page_by_cursor(api, settings):
    path = settings.state.path
    _add_jobs(path, 5)
    total = api.get("/api/jobs", params={"limit": 1}, headers=AUTH).json()["total"]
    seen = _walk(api, "/api/jobs", "id", lambda: _add_jobs(path, 2))
    assert len(seen) == len(set(seen)) == total


def test_lab_runs_page_by_cursor(api, settings):
    path = settings.state.path
    _add_runs(path, [f"lab_{i}" for i in range(5)], AT)
    total = api.get("/api/lab/ledger", params={"limit": 1}, headers=AUTH).json()["total"]
    seen = _walk(api, "/api/lab/ledger", "id", lambda: _add_runs(path, ["lab_new"], LATER))
    assert len(seen) == len(set(seen)) == total
    assert "lab_new" not in seen


def test_a_bad_cursor_or_cursor_with_offset_is_422(api):
    bad = api.get("/api/orders", params={"cursor": "garbage!"}, headers=AUTH)
    assert bad.status_code == 422, bad.text
    both = api.get("/api/jobs", params={"cursor": "WzFd", "offset": 2}, headers=AUTH)
    assert both.status_code == 422, both.text
