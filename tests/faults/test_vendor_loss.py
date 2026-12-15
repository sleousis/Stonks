"""EODHD is gone: its key is refused, its calls are used up, or it does not
answer (REQ-DATA-LOSS-3). Nothing stored is lost, and charts, backtests and
lab runs work up to the last stored day and name it."""

from __future__ import annotations

import pytest
import requests

from stonks.ingest.pipeline import IngestPipeline
from stonks.store.lake import DuckDBLake
from tests.integration.app.conftest import AUTH

LAST = "2026-04-01"
WINDOW = {"start": "2025-10-01", "end": "2026-06-30"}
BAH = "stonks.strategies.examples.buy_and_hold:BuyAndHold"
MOMENTUM = "stonks.strategies.examples.momentum:Momentum"


@pytest.fixture(params=[401, 402, "unreachable"])
def gone(request, faults, monkeypatch):
    """The EODHD source of every service, refusing every call."""
    status = request.param if isinstance(request.param, int) else 401
    source, calls = faults.vendor(status)
    if request.param == "unreachable":

        def refuse(*_args, **_kwargs):
            calls.append("refused")
            raise requests.ConnectionError("no route to the vendor")

        monkeypatch.setattr(source._session, "get", refuse)
    return source, calls


def _stored(settings) -> dict[str, int]:
    with DuckDBLake(settings.lake.path) as lake:
        return {
            table: int(lake.sql(f"SELECT COUNT(*) AS n FROM {table}").n[0])
            for table in ("bars", "instruments", "stock_splits", "dividends")
        }


def _result(client, services, path, body):
    started = client.post(path, json=body, headers=AUTH)
    assert started.status_code == 202, started.text
    job = services.jobs.wait(started.json()["id"], timeout=120)
    assert job.status == "succeeded", job.error
    return client.get(f"/api/jobs/{job.id}").json()["result"]


def test_stored_data_still_serves_everything(gone, client, services, settings, seeded):
    source, calls = gone
    before = _stored(settings)
    with DuckDBLake(settings.lake.path) as lake:
        pipeline = IngestPipeline(source, lake)
        run = pipeline.run_prices(["UP.US", "DOWN.US"])
    assert calls and run.tickers_ok == 0
    assert _stored(settings) == before

    chart = client.get("/api/charts/UP.US", params={"limit": 50}).json()
    assert chart["data_as_of"] == LAST and chart["bars"]

    body = {
        "strategy": {"class_path": BAH, "params": {"ticker": "UP.US"}},
        "universe": ["UP.US"],
        **WINDOW,
    }
    backtest = _result(client, services, "/api/lab/backtests", body)
    assert backtest["data_as_of"] == LAST and backtest["final_return"] > 0

    lab = {
        "strategy": {"class_path": MOMENTUM},
        "universe": ["UP.US", "DOWN.US"],
        "budget": 1,
        "survival_tests": ["oos"],
        **WINDOW,
    }
    assert _result(client, services, "/api/lab/runs", lab)["data_as_of"] == LAST
