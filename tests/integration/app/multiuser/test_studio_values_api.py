"""Block values and the cost of a test over the API (REQ-FLOW-LIVE-1, -3, -8,
-9, REQ-FLOW-LIMIT-2, REQ-FLOW-SAFE-2)."""

from __future__ import annotations

import time
from datetime import date, datetime
from typing import Any

import pytest

from stonks.core.interval import Interval
from tests.integration.app.multiuser.test_studio_flow_api import DRAFTS, WINDOW, _Caller

PERFORMANCE = ("return", "sharpe", "drawdown", "profit", "pnl", "equity", "cagr")


@pytest.fixture
def alice(client, people):
    return _Caller(client, people["alice"]["headers"])


@pytest.fixture
def bob(client, people):
    return _Caller(client, people["bob"]["headers"])


def _values(caller: _Caller, draft_id: str, status: int = 200, **body: Any) -> dict[str, Any]:
    deadline = time.monotonic() + 90
    while True:
        answer = caller.send("POST", f"{DRAFTS}/{draft_id}/flow/values", status, **body)
        if status != 200 or answer["status"] != "waiting" or time.monotonic() > deadline:
            return answer
        assert answer["message"]["en"].startswith("Values are waiting for a free moment")
        time.sleep(0.2)


def _keys(value: Any) -> list[str]:
    if isinstance(value, dict):
        return [k for k, v in value.items() for k in (k, *_keys(v))]
    if isinstance(value, list):
        return [k for v in value for k in _keys(v)]
    return []


def test_every_block_has_its_value_up_to_the_practice_end(alice):
    draft_id = alice.draft()
    flow = alice.flow(draft_id)
    answer = _values(alice, draft_id, ticker="UP.US", own=["UP.US", "DOWN.US"], day="2026-03-31")
    assert answer["status"] == "ready", answer.get("message")
    assert answer["revision"] == flow["revision"]
    checks = alice.send("GET", f"{DRAFTS}/{draft_id}/checks")
    end = checks["practice_end"] or checks["practice_end_latest"]
    assert answer["practice_end"] == end
    if end is not None:
        assert date.fromisoformat(answer["day"]) <= date.fromisoformat(end)
    assert answer["ticker"] == "UP.US"
    chosen = {n["ticker"]: n["chosen_by"] for n in answer["names"]}
    assert chosen["UP.US"] == "you" or "UP.US" in [n["ticker"] for n in answer["names"]]
    ids = {b["id"] for b in answer["blocks"]}
    assert ids == {b["id"] for b in flow["document"]["blocks"]}
    assert answer["shown"] == len(answer["names"])
    keys = " ".join(_keys(answer)).lower()
    assert not [w for w in PERFORMANCE if w in keys]


def test_a_name_without_bars_is_listed_and_nothing_is_fetched(alice, settings):
    draft_id = alice.draft()
    answer = _values(alice, draft_id, own=["NOPE.US"], ticker="UP.US")
    assert "NOPE.US" in answer["missing"]
    from stonks.store.lake import DuckDBLake

    lake = DuckDBLake(settings.lake.path)
    try:
        day = Interval.parse("1d")
        bars = lake.get_bars("NOPE.US", day, start=datetime(1900, 1, 1), end=datetime(2200, 1, 1))
        assert bars.empty
    finally:
        lake.close()


def test_another_persons_values_are_not_found(alice, bob):
    draft_id = alice.draft()
    bob.send("POST", f"{DRAFTS}/{draft_id}/flow/values", 404)


def test_at_most_five_names_of_your_own(alice):
    draft_id = alice.draft()
    own = [f"N{i}.US" for i in range(6)]
    alice.send("POST", f"{DRAFTS}/{draft_id}/flow/values", 422, own=own)


def test_a_test_over_its_cost_is_refused_with_fewer_names_or_a_lab_job(alice, settings):
    draft_id = alice.draft()
    estimate = alice.send("POST", f"{DRAFTS}/{draft_id}/estimate", **WINDOW)
    assert estimate["over"] is False and estimate["names"] == 2
    settings.studio.tests.max_seconds = 0.001
    estimate = alice.send("POST", f"{DRAFTS}/{draft_id}/estimate", **WINDOW)
    assert estimate["over"] is True and estimate["names_that_fit"] == 1
    assert "lab" in estimate["message"]["en"]
    refused = alice.send("POST", f"{DRAFTS}/{draft_id}/backtests", 422, **WINDOW)
    assert "Test at most 1 names" in str(refused)


def test_fetch_data_is_one_lab_data_job_for_the_missing_names(alice, bob):
    draft_id = alice.draft()
    body = {"tickers": ["NEW.US"], "day": "2026-03-31"}
    job = alice.send("POST", f"{DRAFTS}/{draft_id}/flow/values/fetch", 202, **body)
    assert job["kind"] == "lab_ensure"
    assert job["params"]["universe"] == ["NEW.US"]
    assert job["params"]["end"] == "2026-03-31"
    bob.send("POST", f"{DRAFTS}/{draft_id}/flow/values/fetch", 404, **body)
