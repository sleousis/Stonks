"""A plan date whose broker login has lapsed: the person is told that day,
the plan tries again on each of the 5 trading days that follow, then the
date is missed, with no double buy and no late order without a fresh price
(REQ-LEAD-PLAN-13)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from stonks.production.broker_health import GatewayStatus
from stonks.production.plan_login import (
    RETRY_TRADING_DAYS,
    lapsed_login_event,
    lapsed_login_step,
    login_lapsed,
)
from stonks.scheduling.calendar import get_calendar

NYSE = get_calendar("XNYS")
DUE = date(2027, 1, 4)  # a Monday
FRESH = timedelta(hours=18)


def _at(day: date, hour: int = 14) -> datetime:
    return datetime(day.year, day.month, day.day, hour, tzinfo=UTC)


def _step(today: date, *, login_ok: bool, ordered: bool = False, price_day: date | None = None):
    price_at = _at(price_day or today, 13)
    return lapsed_login_step(
        due=DUE,
        today=today,
        calendar=NYSE,
        login_ok=login_ok,
        ordered=ordered,
        price_at=price_at,
        now=_at(today),
        max_price_age=FRESH,
    )


def test_a_lapsed_login_on_the_date_tells_the_person_that_day():
    step = _step(DUE, login_ok=False)
    assert step.action == "ask_login" and step.notify
    assert step.days_late == 0
    assert step.tries_left == RETRY_TRADING_DAYS == 5


def test_the_plan_tries_again_on_each_of_the_five_trading_days_after():
    # Mon 4 Jan to Mon 11 Jan 2027: five sessions after the date
    days = [d.date for d in NYSE.sessions(DUE + timedelta(days=1), date(2027, 1, 11))]
    assert len(days) == 5
    for n, day in enumerate(days, start=1):
        step = _step(day, login_ok=False)
        assert step.action == "ask_login" and step.days_late == n
        assert step.tries_left == 5 - n


def test_after_five_trading_days_the_date_is_missed():
    step = _step(date(2027, 1, 12), login_ok=False)
    assert step.action == "missed" and step.notify
    assert "5 trading days" in step.reason
    # the login coming back later does not revive the date
    assert _step(date(2027, 1, 12), login_ok=True).action == "missed"


def test_the_login_back_with_a_fresh_price_sends_the_buys():
    step = _step(date(2027, 1, 6), login_ok=True)
    assert step.action == "send" and not step.notify


def test_a_late_order_never_goes_out_on_an_old_price():
    step = _step(date(2027, 1, 6), login_ok=True, price_day=DUE)
    assert step.action == "wait_price"
    assert "fresh price" in step.reason
    no_price = lapsed_login_step(
        due=DUE,
        today=date(2027, 1, 6),
        calendar=NYSE,
        login_ok=True,
        ordered=False,
        price_at=None,
        now=_at(date(2027, 1, 6)),
        max_price_age=FRESH,
    )
    assert no_price.action == "wait_price"


def test_a_date_already_ordered_is_never_bought_twice():
    for day in (DUE, date(2027, 1, 6), date(2027, 1, 20)):
        assert _step(day, login_ok=True, ordered=True).action == "done"


def test_a_closed_day_neither_retries_nor_counts():
    saturday = date(2027, 1, 9)
    step = _step(saturday, login_ok=False)
    assert step.action == "wait" and not step.notify
    assert step.days_late == 4


def test_a_day_before_the_date_is_refused():
    with pytest.raises(ValueError, match="before"):
        _step(DUE - timedelta(days=1), login_ok=False)


def _status(**kw) -> GatewayStatus:
    base = {
        "gateway": "live",
        "mode": "live",
        "connected": True,
        "last_check_at": "2027-01-04T13:00:00+00:00",
        "last_ok_at": "2027-01-04T13:00:00+00:00",
        "down_since": None,
        "consecutive_failures": 0,
        "fault": None,
        "detail": None,
        "latency_ms": 5.0,
        "alerted_at": None,
        "paused_at": None,
    }
    base.update(kw)
    return GatewayStatus(**base)


def test_the_gateway_status_says_when_the_login_has_lapsed():
    assert not login_lapsed(_status())
    assert login_lapsed(_status(connected=False))
    assert login_lapsed(_status(fault="login_refused"))
    assert login_lapsed(None)


def test_the_message_asks_for_the_login_once_a_day_with_the_tries_left():
    step = _step(DUE, login_ok=False)
    event = lapsed_login_event(
        plan_id="p1", label="World fund", portfolio_id="pf_live", due=DUE, today=DUE, step=step
    )
    assert event.portfolio_id == "pf_live" and event.audience.portfolio_id == "pf_live"
    assert event.dedupe_key == "plan:p1:login:2027-01-04:2027-01-04"
    assert "approve" in event.body.lower() and "5" in event.body
    assert event.deep_link == "/plans/p1?date=2027-01-04"
    missed = lapsed_login_event(
        plan_id="p1",
        label="World fund",
        portfolio_id="pf_live",
        due=DUE,
        today=date(2027, 1, 12),
        step=_step(date(2027, 1, 12), login_ok=False),
    )
    assert "missed" in missed.title.lower()
    assert missed.dedupe_key == "plan:p1:missed:2027-01-04"
