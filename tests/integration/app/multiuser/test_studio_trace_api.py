"""The quick test and "Why did it buy this?" over the API (REQ-FLOW-TEST-1,
REQ-FLOW-TRACE-1, -2, -5)."""

from __future__ import annotations

import time
from datetime import date, timedelta
from typing import Any

import pytest

from stonks.app.fair_tests import FairTests
from stonks.app.studio_values import ChoosableNames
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


def test_every_trade_a_test_lists_is_explained_as_bought(alice):
    """The test is the fact: no trade it made is ever "Not bought"."""
    draft_id = alice.draft()
    job = _finished(alice, _quick(alice, draft_id))
    trades = job["result"]["summary"]["trades"]
    assert trades
    for trade in trades[:12]:
        assert trade["ticker"] not in trade["book"]["held"]
        answer = _values(
            alice, draft_id, ticker=trade["ticker"], test=job["id"], bought=trade["bought"]
        )
        assert answer["status"] == "ready", answer.get("message")
        said = answer["trace"]["sentence"]["en"]
        assert answer["trace"]["decision"] == "bought", said
        assert said.startswith("Bought because ") and "place" in said
        assert answer["test_names"] == len(job["params"]["universe"])
        assert not [b for b in answer["blocks"] if b["reason"] == "not_member"]


def test_a_trade_is_explained_by_the_rules_the_test_ran(alice):
    """REQ-FLOW-TRACE-2: the real numbers of the tested run, after an edit too."""
    draft_id = alice.draft()
    job = _finished(alice, _quick(alice, draft_id, own=["UP.US"]))
    trades = [t for t in job["result"]["summary"]["trades"] if t["ticker"] == "UP.US"]
    asked = {"ticker": "UP.US", "test": job["id"], "bought": trades[-1]["bought"][:10]}
    before = _values(alice, draft_id, **asked)
    assert before["test_note"] is None

    buy = next(b for b in alice.flow(draft_id)["document"]["blocks"] if b["id"] == "buy")
    (form, row), *_ = [(k, v) for k, v in buy["set"].items() if v is not None]
    left, op, right = row if form == "is" else row[0]
    assert op == ">"
    turned = [left, "<", right] if form == "is" else [[left, "<", right]]
    alice.edit(draft_id, {"op": "set_fields", "id": "buy", "set": {form: turned}})

    after = _values(alice, draft_id, **asked)
    assert after["status"] == "ready", after.get("message")
    assert after["trace"] == before["trace"]
    assert "from the rules it ran" in after["test_note"]["en"]
    said = {b["id"]: b["current"] for b in after["blocks"]}
    assert said["buy"] is False  # the steps show the rules as they are now

    # Away from the trade's day the reason is of the rules as they are now.
    stepped = _values(alice, draft_id, ticker="UP.US", test=job["id"], day=after["day"])
    assert stepped["trace"]["decision"] == "not_bought"
    assert "as they are now" in stepped["test_note"]["en"]


def test_a_trade_of_a_large_test_says_its_places_and_no_rank(alice, settings):
    """Past ``trace_names`` the values read some of the test's names, so the
    candidates are not all known and no rank is made up."""
    settings.studio.values.trace_names = 1
    draft_id = alice.draft()
    job = _finished(alice, _quick(alice, draft_id, own=["UP.US"]))
    assert len(job["params"]["universe"]) > 1
    trade = next(t for t in job["result"]["summary"]["trades"] if t["ticker"] == "UP.US")
    answer = _values(alice, draft_id, ticker="UP.US", test=job["id"], bought=trade["bought"][:10])
    said = answer["trace"]["sentence"]["en"]
    assert answer["trace"]["decision"] == "bought"
    assert "candidate" not in said and " free place" in said


def test_the_values_stop_at_the_day_until_later_is_asked(alice):
    draft_id = alice.draft()
    plain = _values(alice, draft_id, ticker="UP.US", own=["UP.US"], day="2026-01-15")
    assert plain["status"] == "ready", plain.get("message")
    assert plain["later"] is None and plain["day"] <= "2026-01-15"
    assert all(d <= "2026-01-15" for d in plain["days"])
    shown = _values(alice, draft_id, ticker="UP.US", own=["UP.US"], day="2026-01-15", later=True)
    assert shown["later"]["days"][0] > shown["day"]
    assert shown["prices"] == plain["prices"]


def test_a_step_forward_goes_to_the_next_day_with_a_price(alice):
    draft_id = alice.draft()
    friday = _values(alice, draft_id, ticker="UP.US", day="2026-01-16")
    assert friday["day"] == "2026-01-16" and friday["next_day"] == "2026-01-19"
    sunday = _values(alice, draft_id, ticker="UP.US", day="2026-01-18")
    assert (sunday["day"], sunday["next_day"]) == ("2026-01-16", "2026-01-19")
    last = _values(alice, draft_id, ticker="UP.US")
    assert last["next_day"] is None, "never past the practice end"


def test_a_stock_the_strategy_cannot_choose_says_so(alice, monkeypatch):
    monkeypatch.setattr(ChoosableNames, "on", lambda self, day, lake: ["DOWN.US"])
    answer = _values(alice, alice.draft(), ticker="UP.US", own=["UP.US"], day="2026-01-15")
    assert answer["trace"]["decision"] == "not_member"
    assert "not on the list" in answer["trace"]["sentence"]["en"]


def test_a_trade_past_the_practice_end_gets_no_made_up_reason(alice, monkeypatch):
    """A test of before the practice end was kept: its last trades filled
    after it, and the bars a preview reads stop there."""
    draft_id = alice.draft()
    job = _finished(alice, _quick(alice, draft_id, own=["UP.US"]))
    trade = next(t for t in job["result"]["summary"]["trades"] if t["ticker"] == "UP.US")
    end = date.fromisoformat(trade["bought"][:10]) - timedelta(days=10)
    monkeypatch.setattr(FairTests, "practice_end_of", lambda self, _id: end)
    answer = _values(alice, draft_id, ticker="UP.US", test=job["id"], bought=trade["bought"])
    assert answer["day"] <= end.isoformat()
    assert "filled after the practice end" in answer["test_note"]["en"]
    assert answer["test_note"]["el"] != answer["test_note"]["en"]


def test_a_test_of_another_draft_is_not_found(alice):
    mine, other = alice.draft(), alice.draft()
    job = _quick(alice, other)
    alice.send("POST", f"{DRAFTS}/{mine}/flow/values", 404, ticker="UP.US", test=job["id"])


def test_a_market_filter_holds_back_the_same_buys_in_the_values_and_in_a_test(alice):
    """REQ-STRAT-STUDIO-21: a test buys nothing while the market is under its
    average, so the values may not show a stock as bought or held."""
    draft_id = alice.draft()
    ask = {"ticker": "UP.US", "own": ["UP.US"], "day": "2026-03-31"}

    def hold(answer: dict[str, Any]) -> dict[str, Any]:
        assert answer["status"] == "ready", answer.get("message")
        return next(b for b in answer["blocks"] if b["id"] == "hold")["holdings"]

    assert "UP.US" in hold(_values(alice, draft_id, **ask))["held"]
    shut = {"market_above_average": True, "market_ticker": "DOWN.US", "market_average": 5}
    alice.edit(draft_id, {"op": "set_fields", "id": "hold", "set": shut})
    answer = _values(alice, draft_id, **ask)
    assert hold(answer)["held"] == []
    assert answer["trace"]["decision"] == "not_bought" and answer["trace"]["first_no"] == "hold"
    assert "DOWN.US was under its 5-day average" in answer["trace"]["sentence"]["en"]

    job = _finished(alice, _quick(alice, draft_id, own=["UP.US"]))
    assert job["result"]["trade_count"] == 0
    stopped = _values(alice, draft_id, test=job["id"])["stopped_by"]
    assert stopped["id"] == "hold" and "market filter" in stopped["text"]["en"]
