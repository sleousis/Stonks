"""Block values and the cost of a test over the API (REQ-FLOW-LIVE-1, -3, -8,
-9, REQ-FLOW-LIMIT-2, REQ-FLOW-SAFE-2)."""

from __future__ import annotations

import time
from datetime import date, datetime, timedelta
from typing import Any

import pandas as pd
import pytest

from stonks.core.interval import Interval
from stonks.store.lake import DuckDBLake
from stonks.strategies.rules.company import CompanyReports
from tests.integration.app.multiuser.test_studio_flow_api import DRAFTS, WINDOW, _Caller

DAY = Interval.parse("1d")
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
    lake = DuckDBLake(settings.lake.path)
    try:
        bars = lake.get_bars("NOPE.US", DAY, start=datetime(1900, 1, 1), end=datetime(2200, 1, 1))
        assert bars.empty
    finally:
        lake.close()


def test_fetched_prices_show_at_the_next_ask(alice, client, settings):
    """The console asks again when Fetch data is done: the same question must
    not get the answer from before the prices came (REQ-FLOW-LIVE-8)."""
    draft_id = alice.draft()
    ask = {"own": ["NEW.US"], "ticker": "NEW.US", "day": "2026-03-31"}
    before = _values(alice, draft_id, **ask)
    assert before["missing"] == ["NEW.US"]
    fetch = {"tickers": ["NEW.US"], "day": "2026-03-31"}
    job = alice.send("POST", f"{DRAFTS}/{draft_id}/flow/values/fetch", 202, **fetch)
    assert _values(alice, draft_id, **ask)["missing"] == ["NEW.US"], "asked while it runs"
    # the fetch writes the same rows, and two writers at once clash
    client.app.state.services.runner.wait(job["id"], timeout=30)
    lake = DuckDBLake(settings.lake.path)
    try:
        bars = lake.get_bars("UP.US", DAY, start=datetime(1900, 1, 1), end=datetime(2200, 1, 1))
        lake.upsert_bars(bars.assign(ticker="NEW.US"), DAY)
    finally:
        lake.close()
    after = _values(alice, draft_id, **ask)
    assert after["missing"] == []
    assert any(b["current"] is not None for b in after["blocks"] if b["kind"] == "number")


def test_a_day_step_reads_no_lake_once_the_names_are_known(alice, client, monkeypatch):
    """Stepping through days and changing a setting ask again and again: what
    the app holds in memory answers them, so other requests keep their time
    (REQ-FLOW-LIVE-7, REQ-FLOW-TRACE-4)."""
    draft_id = alice.draft()
    days = _values(alice, draft_id, ticker="UP.US", day="2026-03-31")["days"]
    context = client.app.state.services.context
    opened: list[int] = []
    real = context.lake
    monkeypatch.setattr(context, "lake", lambda: (opened.append(1), real())[1])
    for day in days[-6:-1]:
        answer = _values(alice, draft_id, ticker="UP.US", day=day)
        assert answer["status"] == "ready" and answer["day"] == day
    assert opened == []


def _reports(settings, filed: date, *, known_at: datetime) -> pd.DataFrame:
    """Four quarters of UP.US filed on ``filed``, a return on equity of 0.2."""
    ends = [filed - timedelta(days=30 + 91 * k) for k in range(4)]
    keys = {"ticker": "UP.US", "period_end": ends, "frequency": "Q", "filing_date": filed}
    income = pd.DataFrame({**keys, "net_income": 10.0, "revenue": 100.0})
    lake = DuckDBLake(settings.lake.path)
    try:
        lake.upsert_income_statement(income, known_at=known_at)
        lake.upsert_balance_sheet(pd.DataFrame({**keys, "total_stockholder_equity": 200.0}))
    finally:
        lake.close()
    return income


def _good_business(caller: _Caller) -> str:
    """A draft that buys on a return on equity over 0.1."""
    roe = {
        "type": "compare",
        "left": {"type": "indicator", "id": "roe"},
        "op": ">",
        "right": {"type": "constant", "value": 0.1},
    }
    figures = [{"id": "roe", "kind": "roe"}, {"id": "close", "kind": "close"}]
    spec = {"version": 1, "indicators": figures, "entry": roe, "rank": {"by": "close"}}
    return caller.draft(name="Good business", spec=spec)


def test_a_failed_read_of_the_reports_is_read_again_at_the_next_ask(alice, settings, monkeypatch):
    """The answer without the reports is not kept as the answer (REQ-FLOW-LIVE-4)."""
    days = _values(alice, alice.draft(), ticker="UP.US", day="2026-03-31")["days"]
    _reports(settings, date.fromisoformat(days[-60]), known_at=datetime.fromisoformat(days[-60]))
    draft_id = _good_business(alice)

    def roe() -> dict[str, Any]:
        answer = _values(alice, draft_id, ticker="UP.US", day=days[-1])
        return next(b for b in answer["blocks"] if b["id"] == "roe")

    def broken(lake: Any, ticker: str) -> CompanyReports:
        raise OSError("the lake is busy")

    with monkeypatch.context() as patched:
        patched.setattr(CompanyReports, "read", broken)
        assert roe()["current"] is None
    assert roe()["current"] == pytest.approx(0.2)


def test_a_restated_company_figure_shows_from_the_day_stonks_saw_it(alice, settings):
    """The value on a day is the one a backtest reads on it (REQ-FLOW-LIVE-4,
    P12): the report as filed until its restatement was seen."""
    days = _values(alice, alice.draft(), ticker="UP.US", day="2026-03-31")["days"]
    # Seen at noon: midnight is the close of the day before, so it would show then.
    filed, seen = date.fromisoformat(days[-60]), datetime.fromisoformat(f"{days[-30]}T12:00")
    income = _reports(settings, filed, known_at=datetime.fromisoformat(days[-60]))
    lake = DuckDBLake(settings.lake.path)
    try:
        lake.upsert_income_statement(income.assign(net_income=-10.0), known_at=seen)
    finally:
        lake.close()
    draft_id = _good_business(alice)

    def on(day: str) -> tuple[dict[str, Any], dict[str, Any]]:
        answer = _values(alice, draft_id, ticker="UP.US", day=day)
        assert answer["status"] == "ready", answer.get("message")
        blocks = {b["id"]: b for b in answer["blocks"]}
        chart = dict(zip(answer["days"], blocks["roe"]["chart"], strict=True))
        buy = next(b for b in answer["blocks"] if b["kind"] == "yes_no")
        assert blocks["roe"]["current"] == chart[day]
        return {**blocks["roe"], "by_day": chart}, buy

    early, unknown = on(days[-60])
    assert early["reason"] == "not_published" and unknown["reason"] == "not_published"
    before, buy = on(days[-31])
    assert before["current"] == pytest.approx(0.2) and buy["current"] is True
    after, buy = on(days[-1])
    assert after["current"] == pytest.approx(-0.2) and buy["current"] is False
    assert after["by_day"][days[-31]] == pytest.approx(0.2)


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
    assert "Test at most 1 stock over the same years" in refused["detail"]
    assert refused["said"] == estimate["message"]


def test_fetch_data_is_one_lab_data_job_for_the_missing_names(alice, bob):
    draft_id = alice.draft()
    body = {"tickers": ["NEW.US"], "day": "2026-03-31"}
    job = alice.send("POST", f"{DRAFTS}/{draft_id}/flow/values/fetch", 202, **body)
    assert job["kind"] == "lab_ensure"
    assert job["params"]["universe"] == ["NEW.US"]
    assert job["params"]["end"] == "2026-03-31"
    bob.send("POST", f"{DRAFTS}/{draft_id}/flow/values/fetch", 404, **body)
