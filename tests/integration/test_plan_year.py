"""A year of plan dates on simulated portfolios (REQ-LEAD-PLAN-10).

The scheduler's evening run is stepped day by day through 12 months, with
the troubles a year has: Stonks is off for two days, then for two weeks, a
run stops half way, the person pauses, skips a date, and one ticker loses
its prices. At least 99% of the due dates end as bought, carried, skipped
or missed with a reason, nothing is bought twice, and every cent of every
deposit is found again.
"""

from __future__ import annotations

import math
from datetime import date, timedelta

import pytest

from stonks.plans import runner
from tests.fixtures.plan_world import PlanWorld

START, END = date(2025, 1, 2), date(2026, 1, 9)
ENDED = {"bought", "carried", "skipped", "missed"}

CLOSES = {
    "AAA.US": lambda i: 40.0 + 6.0 * math.sin(i / 9.0) + i * 0.03,
    "BBB.US": lambda i: 115.0 + 12.0 * math.cos(i / 14.0),
    "CCC.US": lambda i: 730.0 + i * 0.8,  # one share costs more than a date
    "DDD.US": lambda i: 21.0 + 2.0 * math.sin(i / 5.0),
}


class _Stopped(BaseException):
    """The process ends here: nothing may catch it."""


@pytest.fixture(scope="module")
def year(tmp_path_factory):
    world = PlanWorld(tmp_path_factory.mktemp("year"), CLOSES, START, END)
    first = world.portfolio("Monthly")
    second = world.portfolio("Weekly")
    third = world.portfolio("Quarterly")
    fourth = world.portfolio("Asks")
    world.at(START)
    plans = {
        "monthly": world.plan(first, {"AAA.US": 0.5, "BBB.US": 0.3, "CCC.US": 0.2}),
        "weekly": world.plan(second, {"AAA.US": 0.6, "DDD.US": 0.4}, cadence="weekly", amount=90.0),
        "quarterly": world.plan(third, {"BBB.US": 1.0}, cadence="quarterly", amount=1_000.0),
        "asks": world.plan(fourth, {"DDD.US": 0.7, "BBB.US": 0.3}, acts="ask", amount=300.0),
    }
    off = {date(2025, 3, 3), date(2025, 3, 4)}  # two evenings, one a due date
    off |= {date(2025, 6, 1) + timedelta(days=n) for n in range(18)}  # over two weeks
    me = world.me()
    for day in world.sessions:
        if day in off:
            continue
        world.at(day)
        if day == date(2025, 4, 1):
            world.plans.act(me, plans["monthly"].id, "skip")
        if day == date(2025, 9, 25):
            world.plans.act(me, plans["weekly"].id, "pause")
        if day == date(2025, 10, 15):
            world.plans.act(me, plans["weekly"].id, "resume")
        if day == date(2025, 8, 4):  # a run stops after its deposits, then runs again
            place = world.orders.place

            def stop(*_args, **_kwargs):
                raise _Stopped

            world.orders.place = stop  # type: ignore[method-assign]
            with pytest.raises(_Stopped):
                world.run(day)
            world.orders.place = place  # type: ignore[method-assign]
        world.run(day)
        world.run(day)  # the job a second time changes nothing
        # the person answers the plan that asks, except in one month
        for d in world.plans.dates(me, plans["asks"].id):
            if d.answer == "waiting" and d.due_date.month != 7:
                world.plans.answer(me, plans["asks"].id, d.due_date, yes=d.due_date.month != 9)
    return world, plans


def test_every_date_ends_with_a_state_and_a_reason(year):
    world, plans = year
    total = done = 0
    for plan in plans.values():
        dates = world.plans.dates(world.me(), plan.id)
        assert dates, plan.id
        for d in dates:
            total += 1
            if d.state in ENDED and (d.state == "bought" or d.reason):
                done += 1
    with world.state() as state:  # no due date went by without a row
        for plan in plans.values():
            row = runner.load_plan(state, plan.id)
            due = runner.scheduled_dates(runner.versions(state, row.id), END - timedelta(days=5))
            known = {d.due_date for d in world.plans.dates(world.me(), plan.id)}
            assert {d for d, _ in due} <= known
    assert total > 65
    assert done / total >= 0.99, (done, total)


def test_the_year_had_its_troubles(year):
    world, plans = year

    def states(name: str) -> dict[date, tuple[str, str | None]]:
        found = world.plans.dates(world.me(), plans[name].id)
        return {d.due_date: (d.state, d.reason) for d in found}

    monthly = states("monthly")
    assert monthly[date(2025, 4, 2)] == ("skipped", "you skipped this date")
    weekly = states("weekly")
    assert any(state == "missed" and why for state, why in weekly.values())
    assert any(state == "skipped" and "paused" in (why or "") for state, why in weekly.values())
    asks = states("asks")
    assert asks[date(2025, 9, 2)][0] == "skipped"  # said no
    assert asks[date(2025, 7, 2)][0] in ("missed", "skipped")  # never answered


def test_nothing_is_bought_or_put_in_twice(year):
    world, plans = year
    for plan in plans.values():
        twice = world.sql(
            "SELECT ticker, client_id, COUNT(*) AS n FROM orders WHERE client_id LIKE ?"
            " GROUP BY ticker, client_id HAVING n > 1",
            [f"%{plan.id}%"],
        )
        assert twice == []
        dates = world.plans.dates(world.me(), plan.id)
        put_in = [d for d in dates if d.state in ("bought", "carried")]
        flows = world.sql(
            "SELECT amount FROM portfolio_cash_flows WHERE created_by = ?", [f"plan:{plan.id}"]
        )
        assert len(flows) == len(put_in)
        fills = world.sql(
            "SELECT f.id FROM fills f JOIN orders o ON o.client_id = f.order_client_id"
            " WHERE o.portfolio_id = ?",
            [plan.portfolio_id],
        )
        ordered = [ln for d in dates for ln in d.lines if ln.filled_shares]
        assert len(fills) == len(ordered) > 0


def test_every_cent_is_found_again(year):
    world, plans = year
    with world.state() as state:
        for plan in plans.values():
            sums = runner.totals(state, plan.id, "paper")
            flows = state.sql(
                "SELECT SUM(amount) AS n FROM portfolio_cash_flows WHERE created_by = ?",
                [f"plan:{plan.id}"],
            )[0]["n"]
            assert sums.deposited == round(flows * 100)
            assert sums.waiting == 0
            assert sums.deposited == sums.invested + sums.fees + sums.carried
            # the portfolio's own ledger holds what the plan says it carries
            spent = state.sql(
                "SELECT SUM(f.quantity * f.price) AS bought, SUM(f.fee) AS fees, COUNT(*) AS n"
                " FROM fills f JOIN orders o ON o.client_id = f.order_client_id"
                " WHERE o.portfolio_id = ?",
                [plan.portfolio_id],
            )[0]
            left = flows - spent["bought"] - spent["fees"]
            # each fill is rounded to a cent once in the plan's sums
            assert left == pytest.approx(sums.carried / 100, abs=0.01 * spent["n"])
            assert sums.carried >= 0
