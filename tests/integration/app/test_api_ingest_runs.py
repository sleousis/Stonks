"""Ingest jobs over the API: a running ingest can be cancelled and stops
after the ticker in flight (REQ-DATA-ING-8), a request is bounded
(REQ-DATA-ING-14), and starting, cancelling and failing write audit rows
(REQ-DATA-ING-15). A fake vendor, no network."""

from __future__ import annotations

import json
import threading
import time
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from stonks.api import create_app
from stonks.ingest.schemas import RawPriceBar
from stonks.store.state import SqliteState
from tests.integration.app.conftest import AUTH, LOOPBACK, FakeDataSource

WAIT = 60.0


def _bar(ticker: str) -> RawPriceBar:
    return RawPriceBar(
        ticker=ticker,
        date=date(2026, 4, 1),
        open=10.0,
        high=11.0,
        low=9.0,
        close=10.5,
        adj_close=10.5,
        volume=100,
    )


class _GateSource(FakeDataSource):
    """Holds the fetch of ``B.US`` until ``release``; ``BOOM.US`` breaks
    the lake write with a programmer error that aborts the run."""

    def __init__(self) -> None:
        super().__init__(prices={t: [_bar(t)] for t in ("A.US", "B.US", "C.US")})
        self.waiting = threading.Event()
        self.release = threading.Event()
        self.calls: list[str] = []

    def fetch_prices(self, ticker, since=None, until=None):  # type: ignore[override]
        self.calls.append(ticker)
        if ticker == "B.US":
            self.waiting.set()
            assert self.release.wait(WAIT), "the test never released the vendor"
        return super().fetch_prices(ticker, since, until)


@pytest.fixture
def gate() -> _GateSource:
    return _GateSource()


@pytest.fixture
def app(settings, seeded, gate):
    settings.api.allowed_hosts = ["testserver"]
    settings.ingest.requests.max_tickers = 3
    return create_app(settings, source_factory=lambda: gate, sse_poll_seconds=0.02)


@pytest.fixture
def client(app):
    with TestClient(app, client=LOOPBACK) as c:
        yield c


def _wait(client: TestClient, job_id: str) -> dict:
    deadline = time.monotonic() + WAIT
    while time.monotonic() < deadline:
        job = client.get(f"/api/jobs/{job_id}", headers=AUTH).json()
        if job["status"] in ("succeeded", "failed", "cancelled"):
            return job
        time.sleep(0.05)
    raise AssertionError(f"job {job_id} did not finish")


def _audit(settings, job_id: str) -> list[dict]:
    with SqliteState(settings.state.path) as state:
        rows = state.sql(
            "SELECT actor, action, target_kind, details_json FROM audit_log "
            "WHERE target_id = ? ORDER BY id",
            [job_id],
        )
    return [{**dict(r), "details": json.loads(r["details_json"])} for r in rows]


def _last_run(settings) -> dict:
    from stonks.store.lake import DuckDBLake

    with DuckDBLake(settings.lake.path) as lake:
        return lake.sql("SELECT * FROM ingest_runs ORDER BY id DESC LIMIT 1").to_dict("records")[0]


def test_a_running_ingest_cancels_after_the_ticker_in_flight(client, settings, gate):
    started = client.post(
        "/api/ingest/runs",
        json={"reason": "a test", "kind": "prices", "tickers": ["A.US", "B.US", "C.US"]},
        headers=AUTH,
    )
    assert started.status_code == 202
    job_id = started.json()["id"]
    assert gate.waiting.wait(WAIT)
    running = client.get(f"/api/jobs/{job_id}", headers=AUTH).json()
    assert running["status"] == "running"
    assert running["cancellable"] is True

    asked = client.post(f"/api/ingest/jobs/{job_id}/cancel", headers=AUTH)
    assert asked.status_code == 200, asked.text
    assert asked.json()["cancel_requested"] is True
    gate.release.set()
    done = _wait(client, job_id)

    assert done["status"] == "cancelled"
    assert gate.calls == ["A.US", "B.US"]
    run = _last_run(settings)
    assert (run["status"], run["tickers_ok"]) == ("cancelled", 2)
    actions = [(a["action"], a["target_kind"]) for a in _audit(settings, job_id)]
    assert actions == [("ingest.start", "job"), ("ingest.cancel", "job")]
    start = _audit(settings, job_id)[0]
    assert start["details"] == {
        "kind": "prices",
        "source": "eodhd",
        "tickers": ["A.US", "B.US", "C.US"],
        "ticker_count": 3,
        "reason": "a test",
        "exchange": None,
    }
    assert start["actor"].startswith(("user:", "service:"))


def test_the_ingest_cancel_route_refuses_other_job_kinds(client, seeded):
    tick = client.post("/api/ticks", json={"dry_run": True, "tickers": ["UP.US"]}, headers=AUTH)
    assert tick.status_code == 202
    resp = client.post(f"/api/ingest/jobs/{tick.json()['id']}/cancel", headers=AUTH)
    assert resp.status_code == 404


def test_a_failed_ingest_writes_an_audit_row(client, settings, gate, monkeypatch):
    from stonks.app import ingest as ingest_mod

    def boom(self, pipeline, req, tickers):
        raise RuntimeError("the lake went away")

    monkeypatch.setattr(ingest_mod.IngestService, "_dispatch", boom)
    started = client.post(
        "/api/ingest/runs",
        json={"reason": "a test", "kind": "prices", "tickers": ["A.US"]},
        headers=AUTH,
    )
    job_id = started.json()["id"]
    assert _wait(client, job_id)["status"] == "failed"
    rows = _audit(settings, job_id)
    assert [r["action"] for r in rows] == ["ingest.start", "ingest.fail"]
    assert rows[1]["details"]["ticker_count"] == 1
    assert rows[1]["details"]["error"]


def test_too_many_tickers_is_a_422_naming_the_limit(client):
    resp = client.post(
        "/api/ingest/runs",
        json={"reason": "a test", "kind": "prices", "tickers": ["A.US", "B.US", "C.US", "D.US"]},
        headers=AUTH,
    )
    assert resp.status_code == 422
    assert "3" in resp.json()["detail"]


@pytest.mark.parametrize(
    "dates",
    [
        {"since": "2026-04-02", "until": "2026-04-01"},
        {"until": (datetime.now(UTC).date() + timedelta(days=5)).isoformat()},
    ],
)
def test_a_bad_date_range_is_a_422(client, dates):
    resp = client.post(
        "/api/ingest/runs",
        json={"reason": "a test", "kind": "prices", "tickers": ["A.US"], **dates},
        headers=AUTH,
    )
    assert resp.status_code == 422


@pytest.mark.parametrize(
    ("tickers", "status"), [(["X.US", "Y.US"], "failed"), (["A.US", "X.US"], "succeeded")]
)
def test_an_update_that_failed_for_every_ticker_is_a_failed_job(
    client, settings, gate, monkeypatch, tickers, status
):
    """REQ-DATA-ING-21. One that stored something stays as it was."""
    from stonks.ingest.sources.base import DataSourceError

    fetch = gate.fetch_prices

    def refuse(ticker, since=None, until=None):
        if ticker in ("X.US", "Y.US"):
            raise DataSourceError("422 for /api/eod")
        return fetch(ticker, since, until)

    monkeypatch.setattr(gate, "fetch_prices", refuse)
    body = {"reason": "a test", "kind": "prices", "tickers": tickers}
    job_id = client.post("/api/ingest/runs", json=body, headers=AUTH).json()["id"]
    job = _wait(client, job_id)
    assert job["status"] == status
    if status == "succeeded":
        assert (job["error"], job["result"]["status"]) == (None, "partial")
        return
    assert job["error"].startswith("The data provider could not supply 2 of 2 items.")
    assert "422" in job["error_detail"]
    # the counts stay readable, and the audit log says it failed
    assert (job["result"]["status"], job["result"]["tickers_failed"]) == ("error", 2)
    assert [r["action"] for r in _audit(settings, job_id)] == ["ingest.start", "ingest.fail"]
