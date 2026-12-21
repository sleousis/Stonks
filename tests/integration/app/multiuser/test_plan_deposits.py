"""A plan records its own deposit on a simulated portfolio (REQ-LEAD-CASH-2):
through the cash flow service, marked as made by the plan, at most once per
date, and again later when a trading run is working."""

from __future__ import annotations

from datetime import date

import pytest

from stonks.accounts import Role, Scope
from stonks.app.cash_flows import CashFlowService
from stonks.app.context import AppContext
from stonks.app.errors import ConflictError
from stonks.store.state import SqliteState
from tests.integration.app.multiuser.test_cash_flows_api import _book

DUE = date(2026, 3, 2)


def _service(settings) -> CashFlowService:
    return CashFlowService(AppContext(settings))


def test_a_plan_deposit_is_marked_as_the_plans_and_listed(client, people, settings):
    alice = people["alice"]
    pid = _book(settings, alice["id"])
    who = Scope(user_id=alice["id"], role=Role.TRADER)
    done = _service(settings).record_for_plan(who, pid, plan_id="p1", due=DUE, amount=200.0)
    assert done.outcome == "recorded" and done.flow is not None
    assert done.flow.source == "plan" and done.flow.amount == 200.0
    listed = client.get(f"/api/portfolios/{pid}/cash-flows", headers=alice["headers"]).json()
    assert [(f["source"], f["amount"]) for f in listed["items"]] == [("plan", 200.0)]
    with SqliteState(settings.state.path) as state:
        audit = state.sql("SELECT actor FROM audit_log WHERE action = 'cash_flow.deposit'")
    assert [a["actor"] for a in audit] == ["plan:p1"]


def test_a_due_date_is_deposited_once(people, settings):
    alice = people["alice"]
    pid = _book(settings, alice["id"])
    who = Scope(user_id=alice["id"], role=Role.TRADER)
    service = _service(settings)
    first = service.record_for_plan(who, pid, plan_id="p1", due=DUE, amount=200.0)
    again = service.record_for_plan(who, pid, plan_id="p1", due=DUE, amount=200.0)
    assert again.outcome == "already" and again.flow is not None
    assert first.flow is not None and again.flow.id == first.flow.id
    other = service.record_for_plan(who, pid, plan_id="p2", due=DUE, amount=50.0)
    assert other.outcome == "recorded"
    with SqliteState(settings.state.path) as state:
        rows = state.sql(
            "SELECT created_by FROM portfolio_cash_flows WHERE portfolio_id = ?", [pid]
        )
    assert sorted(r["created_by"] for r in rows) == ["plan:p1", "plan:p2"]


def test_a_working_run_is_waited_out_then_left_for_later(people, settings):
    alice = people["alice"]
    pid = _book(settings, alice["id"])
    who = Scope(user_id=alice["id"], role=Role.TRADER)
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO tick_runs (id, started_at, status)"
            " VALUES ('t-run', '2026-03-02T15:00:00', 'running')"
        )
    waits: list[float] = []
    out = _service(settings).record_for_plan(
        who, pid, plan_id="p1", due=DUE, amount=200.0, attempts=3, wait=waits.append
    )
    assert out.outcome == "retry" and out.retry_after
    assert len(waits) == 2
    with SqliteState(settings.state.path) as state:
        assert state.sql("SELECT 1 FROM portfolio_cash_flows WHERE portfolio_id = ?", [pid]) == []
        state.execute("UPDATE tick_runs SET status = 'ok' WHERE id = 't-run'")
    later = _service(settings).record_for_plan(who, pid, plan_id="p1", due=DUE, amount=200.0)
    assert later.outcome == "recorded"


def test_a_broker_portfolio_is_refused(people, settings):
    alice = people["alice"]
    pid = _book(settings, alice["id"], kind="broker")
    who = Scope(user_id=alice["id"], role=Role.TRADER)
    with pytest.raises(ConflictError):
        _service(settings).record_for_plan(who, pid, plan_id="p1", due=DUE, amount=200.0)


def test_a_date_worked_late_goes_in_that_day_and_is_found_by_its_due_date(people, settings):
    """REQ-LEAD-PLAN-6: a date worked days late puts its money in on the day
    it is worked, after the book's latest snapshot, and a repeat still finds
    it by the due date."""
    alice = people["alice"]
    pid = _book(settings, alice["id"])
    who = Scope(user_id=alice["id"], role=Role.TRADER)
    later = date(2026, 3, 9)
    service = _service(settings)
    first = service.record_for_plan(who, pid, plan_id="p1", due=DUE, amount=200.0, flow_date=later)
    again = service.record_for_plan(
        who, pid, plan_id="p1", due=DUE, amount=200.0, flow_date=date(2026, 3, 10)
    )
    assert first.outcome == "recorded" and again.outcome == "already"
    assert first.flow is not None and first.flow.flow_date == later
    assert again.flow is not None and again.flow.id == first.flow.id
