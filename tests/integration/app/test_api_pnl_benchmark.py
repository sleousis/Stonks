"""REQ-PORT-PNL-21: ``/api/pnl`` for one portfolio with 5 years of daily
history answers in under 1 second at p95. Owner decision PORT11: the
benchmark warns on a regression and never blocks."""

from __future__ import annotations

import time
import warnings
from datetime import date, timedelta

from stonks.store.state import SqliteState
from tests.integration.app.test_api import AUTH
from tools.api_load import percentile

P95_BUDGET_SECONDS = 1.0
CALLS = 20


def _five_years(settings) -> int:
    day = date(2021, 3, 22)
    rows = []
    value = 10_000.0
    while day < date(2026, 3, 20):
        if day.weekday() < 5:
            value *= 1.0003
            rows.append((day.isoformat(), f"{day.isoformat()}T21:00:00Z", value, value))
        day += timedelta(days=1)
    with SqliteState(settings.state.path) as state, state.transaction():
        state.con.executemany(
            "INSERT INTO portfolio_snapshots (tick_id, as_of, taken_at, cash, positions_json,"
            " total_value, portfolio_id) VALUES (NULL, ?, ?, ?, '{}', ?, 'pf_default')",
            rows,
        )
    return len(rows)


def test_pnl_for_five_years_of_daily_history_answers_within_budget(client, settings):
    days = _five_years(settings)
    assert days > 1_250
    client.get("/api/pnl", headers=AUTH)  # warm the app once
    seconds = []
    for _ in range(CALLS):
        start = time.perf_counter()
        resp = client.get("/api/pnl", headers=AUTH)
        seconds.append(time.perf_counter() - start)
        assert resp.status_code == 200
    assert len(resp.json()["rows"]) > 1_250
    p95 = percentile(seconds, 0.95)
    if p95 > P95_BUDGET_SECONDS:
        warnings.warn(
            f"REQ-PORT-PNL-21: /api/pnl p95 {p95:.2f} s over {days} days,"
            f" above the {P95_BUDGET_SECONDS:.0f} s budget",
            stacklevel=1,
        )
