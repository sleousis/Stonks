"""The market breadth card over HTTP (roadmap 23.14): computed from the
seeded lake, display only, any signed-in reader. The route is time-bounded
(P49): a stalled lake read answers at once and never piles up threads."""

from __future__ import annotations

import threading
import time
from datetime import date

import pytest

from stonks.app.market import MarketDataService
from tests.integration.app.conftest import AUTH

WAIT = 30.0


def _ready(client, services, **params) -> dict:
    """The route's answer once the first value is computed."""
    body = client.get("/api/market/breadth", params=params, headers=AUTH).json()
    if body["status"] == "computing":
        assert services.market.breadth_reader.wait_idle(WAIT)
        body = client.get("/api/market/breadth", params=params, headers=AUTH).json()
    assert body["status"] == "ready", body
    return body


def test_breadth_reads_the_lake(client, services):
    body = _ready(client, services)
    assert body["universe"] == "US common stocks with recent prices"
    assert body["age_seconds"] is not None and body["refreshing"] is False
    b = body["breadth"]
    assert b["as_of"] == "2026-04-01"
    # UP.US rises, DOWN.US falls, FLAT.US holds
    assert (b["members"], b["advancers"], b["decliners"], b["unchanged"]) == (3, 1, 1, 1)
    assert b["above_50"] == {"days": 50, "count": 1, "eligible": 3, "pct": pytest.approx(1 / 3)}
    assert b["above_200"]["eligible"] == 0
    assert (b["new_highs"], b["new_lows"]) == (1, 1)
    # SPY.US is not in the seeded lake: no distribution line
    assert b["distribution_days"] is None
    assert {line["key"] for line in b["lines"]} == {
        "advance_decline",
        "above_average",
        "highs_lows",
    }


def test_breadth_on_an_earlier_day_and_an_empty_one(client, services):
    b = _ready(client, services, as_of="2026-01-15")["breadth"]
    assert b["as_of"] == "2026-01-15"
    empty = services.market.compute_breadth(as_of=date(2020, 1, 1)).breadth
    assert empty.as_of is None and empty.lines[0].key == "empty"


def test_a_stalled_lake_read_still_answers_and_piles_up_no_threads(client, services, monkeypatch):
    release = threading.Event()
    calls: list[int] = []

    def stalled(self, *, as_of=None):
        calls.append(1)
        release.wait(WAIT)
        raise RuntimeError("released")

    monkeypatch.setattr(MarketDataService, "compute_breadth", stalled)
    client.get("/api/health", headers=AUTH)  # the server's own threads are up
    before = threading.active_count()
    try:
        for _ in range(15):
            started = time.monotonic()
            res = client.get("/api/market/breadth", headers=AUTH)
            assert time.monotonic() - started < 3.0
            assert res.status_code == 200, res.text
            body = res.json()
            assert body["status"] == "computing"
            assert body["breadth"] is None
            assert body["expected_seconds"] > 0
        # one refresh thread for every request, and no worker held behind it
        assert len(calls) == 1
        assert threading.active_count() - before <= 1
    finally:
        release.set()
    assert services.market.breadth_reader.wait_idle(WAIT)
    failed = client.get("/api/market/breadth", headers=AUTH).json()
    # The raw error stays in the log (REQ-DATA-SURF-14).
    assert failed["status"] == "failed" and failed["error"] == "breadth could not be measured"
