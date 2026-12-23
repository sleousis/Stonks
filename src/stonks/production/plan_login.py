"""A plan date when the broker login has lapsed (REQ-LEAD-PLAN-13).

Interactive Brokers logs the gateway out each week until the person
approves the login on their phone (REQ-EXEC-OPS-3). When that happens on a
plan's date on a broker portfolio, :func:`lapsed_login_step` decides what
the plan does each day:

- ``ask_login``: the login has lapsed. The person is told that day
  (:func:`lapsed_login_event`, once per day) to approve it, and the plan
  tries again on each of the 5 trading days after the date.
- ``send``: the login is back and the price is fresh: the buys go out.
- ``wait_price``: the login is back but the newest price is too old. A
  late order never goes out without a fresh price, so the plan waits for
  the next trading day.
- ``wait``: a closed day. Nothing is tried and nothing is counted.
- ``missed``: 5 trading days have passed. The date is marked missed and
  the person is told. Nothing is bought late by itself.
- ``done``: the date's buys already went out. A date is never bought twice
  (the plan's key on plan and date, REQ-LEAD-PLAN-5).

Pure over what it is given: the caller reads the gateway status
(:func:`login_lapsed`), the date's order key and the newest price.
REQ-LEAD-PLAN-6 covers Stonks itself being off.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Literal

from stonks.notify.events import Audience, Event
from stonks.production.broker_health import GatewayStatus
from stonks.scheduling.calendar import MarketCalendar

__all__ = [
    "RETRY_TRADING_DAYS",
    "LoginRetry",
    "LoginStep",
    "lapsed_login_event",
    "lapsed_login_step",
    "login_lapsed",
]

#: Trading days after the date on which the plan tries again.
RETRY_TRADING_DAYS = 5

LoginStep = Literal["send", "wait_price", "ask_login", "wait", "missed", "done"]


@dataclass(frozen=True)
class LoginRetry:
    """What the plan does with one date today, and why."""

    action: LoginStep
    reason: str
    #: Trading days after the date, up to today.
    days_late: int
    #: Trading days left to try after today.
    tries_left: int
    #: Tell the person today.
    notify: bool = False


def login_lapsed(status: GatewayStatus | None) -> bool:
    """Whether the broker login is not usable now: the gateway is down,
    refused the login or was never checked."""
    return status is None or not status.connected or status.fault is not None


def lapsed_login_step(
    *,
    due: date,
    today: date,
    calendar: MarketCalendar,
    login_ok: bool,
    ordered: bool,
    price_at: datetime | None,
    now: datetime,
    max_price_age: timedelta,
    retry_days: int = RETRY_TRADING_DAYS,
) -> LoginRetry:
    """What the plan does today with the date ``due``. ``ordered`` is true
    when the date's buys already went out, ``price_at`` is when the newest
    price was taken."""
    if today < due:
        raise ValueError(f"{today.isoformat()} is before the date {due.isoformat()}")
    late = len(calendar.sessions(due + timedelta(days=1), today)) if today > due else 0
    left = max(retry_days - late, 0)
    if ordered:
        return LoginRetry("done", "the date's buys already went out", late, 0)
    if late > retry_days:
        return LoginRetry(
            "missed",
            f"the broker login was not approved within {retry_days} trading days of the date",
            late,
            0,
            notify=True,
        )
    if not calendar.is_trading_day(today):
        return LoginRetry("wait", "the market is closed today", late, left)
    if not login_ok:
        return LoginRetry(
            "ask_login",
            "the broker login has lapsed: approve it at your broker",
            late,
            left,
            notify=True,
        )
    if price_at is None or now - price_at > max_price_age:
        return LoginRetry(
            "wait_price",
            "no fresh price yet: a late order never goes out on an old price",
            late,
            left,
        )
    return LoginRetry("send", "the login is back and the price is fresh", late, left)


def _deep_link(plan_id: str, due: date) -> str:
    return f"/plans/{plan_id}?date={due.isoformat()}"


def lapsed_login_event(
    *,
    plan_id: str,
    label: str,
    portfolio_id: str,
    due: date,
    today: date,
    step: LoginRetry,
) -> Event:
    """The message for a date whose login has lapsed, or that was missed
    because of it. The login message goes out once per day, the missed one
    once per date (the same key the plan's other missed dates use)."""
    audience = Audience.owner_of(portfolio_id)
    when = due.isoformat()
    if step.action == "missed":
        return Event(
            category="order",
            title=f"Plan date missed: {label}",
            body=(
                f"Nothing was bought for {when}: the broker login was not approved within "
                f"{RETRY_TRADING_DAYS} trading days. Open the plan to buy it now if you "
                "still want it."
            ),
            audience=audience,
            level="warning",
            urgency="normal",
            dedupe_key=f"plan:{plan_id}:missed:{when}",
            deep_link=_deep_link(plan_id, due),
            portfolio_id=portfolio_id,
        )
    if step.tries_left:
        tries = f"The plan tries again on each of the next {step.tries_left} trading days."
    else:
        tries = "Today is the last try. After it the date is missed."
    return Event(
        category="order",
        title=f"Approve your broker login: {label}",
        body=(
            f"The plan date {when} is waiting because the broker login has lapsed. Approve "
            f"the login in your broker's app today. {tries} Nothing is bought twice."
        ),
        audience=audience,
        level="warning",
        urgency="high",
        dedupe_key=f"plan:{plan_id}:login:{when}:{today.isoformat()}",
        deep_link=_deep_link(plan_id, due),
        portfolio_id=portfolio_id,
    )
