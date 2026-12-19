"""The quick test and "Why did it buy this?" over the API (REQ-FLOW-TEST-1,
REQ-FLOW-TRACE-1, -2, -5)."""

from __future__ import annotations

import time
from datetime import date
from typing import Any

import pytest

from tests.integration.app.multiuser.test_studio_flow_api import DRAFTS, _Caller
from tests.integration.app.multiuser.test_studio_values_api import _values


@pytest.fixture
def alice(client, people):
    return _Caller(client, people["alice"]["headers"])


def _finished(caller: _Caller, job: dict[str, Any]) -> dict[str, Any]:
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        job = caller.send("GET", f"/api/jobs/{job['id']}")
        if job["status"] in ("succeeded", "failed", "cancelled"):
            assert job["status"] == "succeeded", job["error"]
            return job
        time.sleep(0.05)
    raise AssertionError("the quick test did not finish")


def _quick(caller: _Caller, draft_id: str, **body: Any) -> dict[str, Any]:
    return caller.send("POST", f"{DRAFTS}/{draft_id}/quick-test", 202, **body)


def test_a_quick_test_is_the_real_backtest_over_names_from_the_lineage(alice, settings):
    draft_id = alice.draft()
    job = _quick(alice, draft_id, own=["up.us"])
    assert job["kind"] == "backtest"
    params = job["params"]
    assert params["quick"]["own"] == ["UP.US"]
    assert params["quick"]["names"] == len(params["universe"]) <= 20
    assert "UP.US" in params["universe"]
    start, end = date.fromisoformat(params["start"]), date.fromisoformat(params["end"])
    assert end.year - start.year == settings.studio.tests.quick_years
    checks = alice.send("GET", f"{DRAFTS}/{draft_id}/checks")
    practice_end = checks["practice_end"] or checks["practice_end_latest"]
    if practice_end is not None:
        assert end <= date.fromisoformat(practice_end)
    done = _finished(alice, job)
    assert done["result"]["trade_count"] is not None

    jobs = alice.send("GET", f"{DRAFTS}/{draft_id}/jobs")
    assert jobs["backtest"]["quick"]["names"] == params["quick"]["names"]
    assert jobs["lab_run"] is None  # a quick test never stands for a lab run

    again = _quick(alice, draft_id)
    assert _quick(alice, draft_id)["params"]["universe"] == again["params"]["universe"]
    copy = alice.draft(copy_of=draft_id)
    copied = _quick(alice, copy)
    assert copied["params"]["universe"] == again["params"]["universe"]


def test_at_most_five_names_of_your_own_in_a_quick_test(alice):
    draft_id = alice.draft()
    alice.send("POST", f"{DRAFTS}/{draft_id}/quick-test", 422, own=[f"N{i}.US" for i in range(6)])


def test_why_did_it_buy_a_trade_of_a_test(alice):
    draft_id = alice.draft()
    job = _finished(alice, _quick(alice, draft_id, own=["UP.US"]))
    trades = [t for t in job["result"]["summary"]["trades"] if t["ticker"] == "UP.US"]
    assert trades, "the trend rule buys the rising stock"
    first = min(trades, key=lambda t: t["bought"])
    bought = first["bought"][:10]
    answer = _values(alice, draft_id, ticker="UP.US", test=job["id"], bought=bought)
    assert answer["status"] == "ready", answer.get("message")
    assert answer["test"] == job["id"] and answer["test_note"] is None
    assert answer["day"] < bought  # the decision the day before it filled
    trace = answer["trace"]
    assert trace["decision"] == "bought", trace["sentence"]
    assert trace["sentence"]["en"].startswith("Bought because")
    assert [s["id"] for s in trace["steps"]] == trace["path"]
    # The prices after the day come with a trade of a test (REQ-FLOW-TRACE-5).
    assert answer["later"]["days"] and answer["later"]["days"][0] > answer["day"]
    assert len(answer["prices"]) == len(answer["days"])


def test_the_values_stop_at_the_day_until_later_is_asked(alice):
    draft_id = alice.draft()
    plain = _values(alice, draft_id, ticker="UP.US", own=["UP.US"], day="2026-01-15")
    assert plain["status"] == "ready", plain.get("message")
    assert plain["later"] is None and plain["day"] <= "2026-01-15"
    assert all(d <= "2026-01-15" for d in plain["days"])
    shown = _values(alice, draft_id, ticker="UP.US", own=["UP.US"], day="2026-01-15", later=True)
    assert shown["later"]["days"][0] > shown["day"]
    assert shown["prices"] == plain["prices"]


def test_a_test_of_another_draft_is_not_found(alice):
    mine, other = alice.draft(), alice.draft()
    job = _quick(alice, other)
    alice.send("POST", f"{DRAFTS}/{mine}/flow/values", 404, ticker="UP.US", test=job["id"])
