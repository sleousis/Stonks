"""REQ-UNIV-MKT-11: a one-year daily chart with fills and signals answers
in under 1 second at p95, and a five-ticker compare in under 2 seconds,
through the whole API on the local stack (TestClient, a real lake and
state file)."""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime

import pandas as pd

from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState

LEGACY = {"Authorization": "Bearer test-token-123"}  # owns pf_default
TICKERS = [f"SPEED{i}.US" for i in range(1, 6)]
RUNS = 20


def _p95(samples: list[float]) -> float:
    ordered = sorted(samples)
    return ordered[max(0, round(0.95 * len(ordered)) - 1)]


def _seed(settings) -> None:
    days = pd.bdate_range(end=datetime.now(UTC).date(), periods=252 + 199)
    rows = [
        {
            "ticker": ticker,
            "date": d.date(),
            "open": 100.0 + i,
            "high": 101.0 + i,
            "low": 99.0 + i,
            "close": 100.5 + i,
            "adj_close": 100.5 + i,
            "volume": 1_000_000,
        }
        for ticker in TICKERS
        for i, d in enumerate(days)
    ]
    with DuckDBLake(settings.lake.path) as lake:
        lake.upsert_prices(pd.DataFrame(rows))
    shown = days[-252:]
    with SqliteState(settings.state.path) as state:
        for i, d in enumerate(shown[::5]):
            day = d.date().isoformat()
            at = f"{day}T20:00:00+00:00"
            side = "buy" if i % 2 == 0 else "sell"
            state.execute(
                "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status,"
                " created_at, updated_at, portfolio_id, origin) VALUES (?, ?, ?, 10, 'market',"
                " 'filled', ?, ?, 'pf_default', 'manual')",
                [f"speed-{i}", TICKERS[0], side, at, at],
            )
            state.execute(
                "INSERT INTO fills (order_client_id, ticker, quantity, price, fee, filled_at,"
                " portfolio_id) VALUES (?, ?, ?, 100.0, 0, ?, 'pf_default')",
                [f"speed-{i}", TICKERS[0], 10 if side == "buy" else -10, at],
            )
            state.execute(
                "INSERT OR REPLACE INTO signal_events (as_of, strategy_id, ticker, kind, tick_id,"
                " strength, reason_json, created_at) VALUES (?, 'bah_active', ?, 'entry', 't',"
                " 0.5, ?, ?)",
                [day, TICKERS[0], json.dumps({"text": "trend"}), datetime.now(UTC).isoformat()],
            )


def _timed(client, url: str, params: dict) -> float:
    began = time.perf_counter()
    got = client.get(url, params=params, headers=LEGACY)
    took = time.perf_counter() - began
    assert got.status_code == 200, got.text
    return took


def test_a_one_year_chart_and_a_five_ticker_compare_are_fast(client, settings):
    _seed(settings)
    first = client.get(f"/api/charts/{TICKERS[0]}", params={"limit": 451}, headers=LEGACY).json()
    assert len(first["bars"]) == 451 and len(first["fills"]) >= 50 and len(first["signals"]) >= 50

    chart = [_timed(client, f"/api/charts/{TICKERS[0]}", {"limit": 451}) for _ in range(RUNS)]
    compare = [
        _timed(client, "/api/charts/compare", {"tickers": ",".join(TICKERS), "limit": 252})
        for _ in range(RUNS)
    ]
    assert _p95(chart) < 1.0, f"one-year chart p95 {_p95(chart):.3f}s"
    assert _p95(compare) < 2.0, f"five-ticker compare p95 {_p95(compare):.3f}s"
