"""What a plan tells the person (REQ-LEAD-MSG-1, REQ-LEAD-MSG-3).

Every message says what happened and where to see it. None names an amount,
a price or a number of shares, and none urges: a plan that is not answered
costs nothing, and the person decides when to look. An unanswered list is
repeated once and then only stays open in the app.

Each message has a key made of the plan and what it is about, so a run
that starts again never sends the same one twice.
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from dataclasses import replace
from datetime import date
from typing import TYPE_CHECKING, Literal

from stonks.notify.events import Audience, Event
from stonks.plans.books import AT_BROKER, PlanBook
from stonks.plans.stops import TickerStop
from stonks.plans.terms import MixTarget, PlanTerms

if TYPE_CHECKING:  # pragma: no cover
    from stonks.plans.runner import PlanRow

#: How much of a date's list is bought or to buy.
Buys = Literal["all", "some", "none"]

__all__ = [
    "Buys",
    "broker_silent_event",
    "cleared_event",
    "due_event",
    "missed_event",
    "money_ahead_event",
    "money_missed_event",
    "money_short_event",
    "repeat_event",
    "stopped_event",
]


def _event(
    plan: PlanRow,
    title: str,
    body: str,
    key: str,
    *,
    on: date | None = None,
    level: Literal["info", "warning"] = "info",
    urgency: Literal["low", "normal"] = "normal",
) -> Event:
    """A message that opens the plan, at the date ``on`` when it has one."""
    return Event(
        category="order",
        title=f"{title}: {plan.label}",
        body=body,
        audience=Audience.users(plan.owner_id),
        dedupe_key=f"plan:{plan.id}:{key}",
        deep_link=f"/plans/{plan.id}?date={on.isoformat()}" if on else f"/plans/{plan.id}",
        level=level,
        urgency=urgency,
    )


def _names_key(stops: Sequence[TickerStop]) -> str:
    """A short key for the tickers named (a mix can hold 20 long ones)."""
    names = ",".join(sorted(s.ticker for s in stops))
    return hashlib.sha256(names.encode("utf-8")).hexdigest()[:12]


def due_event(
    plan: PlanRow, terms: PlanTerms, due: date, *, book: PlanBook, buys: Buys = "all"
) -> Event:
    """The one message of a worked date. A plan that buys says whose money
    it is (PAPER or LIVE). ``buys`` is how much of the list is bought or to
    buy: a date that bought nothing, or not everything, says so."""
    event = _due(plan, terms, due, at_broker=book in AT_BROKER, buys=buys)
    if book == "own":
        return event
    return replace(event, portfolio_id=plan.portfolio_id, live=book == "real")


def _due(plan: PlanRow, terms: PlanTerms, due: date, *, at_broker: bool, buys: Buys) -> Event:
    if terms.acts == "remind":
        title, body = "Plan due", _due_by_hand(terms, due.isoformat(), buys != "none")
    elif terms.acts == "ask":
        title, body = (
            "Plan asks first",
            _due_asks(terms, due.isoformat(), at_broker, buys != "none"),
        )
    else:
        title, body = "Plan worked", _due_worked(terms, due.isoformat(), at_broker, buys)
    return _event(
        plan,
        title,
        body,
        due.isoformat(),
        on=due,
        urgency="low" if terms.acts == "auto" else "normal",
    )


def _due_by_hand(terms: PlanTerms, day: str, buys: bool) -> str:
    if terms.broker_plan:
        return (
            f"Your broker's own plan buys for {day}. Stonks sends no order. The list fills itself"
            " in when your broker's sync brings the buys."
        )
    if not isinstance(terms.target, MixTarget):
        return (
            f"The date {day} has come. Add the money to the portfolio at your broker for"
            f" {terms.target.strategy_id} to invest."
        )
    if not buys:
        return f"There is nothing to buy for {day}. Open the plan to see why."
    return (
        f"Your list for {day} is ready. Open it to see what to buy and mark each line"
        " done, changed or skipped."
    )


def _no_order(day: str) -> str:
    return f"No order was made for {day}. Open the plan to see why."


def _due_asks(terms: PlanTerms, day: str, at_broker: bool, buys: bool) -> str:
    if not isinstance(terms.target, MixTarget):
        return (
            f"The deposit for {day} waits for your yes. Without it {terms.target.strategy_id}"
            " gets no new money."
        )
    if at_broker:
        return (
            f"The orders for {day} wait for your yes on the Tickets page. Without it nothing is"
            " bought."
            if buys
            else _no_order(day)
        )
    return f"The list for {day} waits for your yes. Without it nothing is bought."


def _due_worked(terms: PlanTerms, day: str, at_broker: bool, buys: Buys) -> str:
    if not isinstance(terms.target, MixTarget):
        return (
            f"The deposit of {day} is on the portfolio for {terms.target.strategy_id} to invest"
            " at its next run."
        )
    if at_broker:
        return (
            f"The orders for {day} are ready and go to your broker before the market opens."
            if buys != "none"
            else _no_order(day)
        )
    if buys == "all":
        return f"The deposit and the buys of {day} are on the portfolio."
    if buys == "some":
        return (
            f"The deposit of {day} is on the portfolio and some of the mix was bought. The rest of"
            " the money is carried to the next date. Open the plan to see why."
        )
    return (
        f"The deposit of {day} is on the portfolio, and nothing was bought. The money is carried"
        " to the next date. Open the plan to see why."
    )


def repeat_event(plan: PlanRow, terms: PlanTerms, due: date) -> Event:
    """The one repeat of a list nobody answered."""
    what = "waits for your yes" if terms.acts == "ask" else "is still open"
    return _event(
        plan,
        "Plan list still open",
        f"The list for {due.isoformat()} {what}. It stays open in the app, and this is the only"
        " time it is repeated.",
        f"{due.isoformat()}:repeat",
        on=due,
        urgency="low",
    )


def missed_event(plan: PlanRow, missed: Sequence[date]) -> Event:
    days = ", ".join(d.isoformat() for d in missed[:5])
    return _event(
        plan,
        "Plan date missed",
        f"Nothing was bought for {days}. Open the plan to see why. A missed date can still be"
        " bought there.",
        f"missed:{missed[-1].isoformat()}",
        on=missed[-1],
        level="warning",
    )


def money_short_event(plan: PlanRow, due: date) -> Event:
    return _event(
        plan,
        "Plan waits for its money",
        f"The money for {due.isoformat()} is not at your broker yet. The plan looks again each"
        " trading day for 5 trading days and then marks the date missed.",
        f"{due.isoformat()}:money",
        on=due,
        level="warning",
    )


def money_ahead_event(plan: PlanRow, due: date) -> Event:
    """Three business days before a date (REQ-LEAD-CASH-4)."""
    return _event(
        plan,
        "Money for the plan is not there yet",
        f"The money for {due.isoformat()} is not at your broker yet. If your standing order is on"
        " its way there is nothing to do. The plan never borrows and never sells to pay for a"
        " date.",
        f"{due.isoformat()}:money-ahead",
        on=due,
    )


def money_missed_event(plan: PlanRow, due: date) -> Event:
    """The money never came. Nothing happens without an answer."""
    return _event(
        plan,
        "Plan date missed",
        f"The money for {due.isoformat()} did not reach your broker within 5 trading days, so"
        " nothing was bought. You can skip the date, invest what arrived or wait longer. If you"
        " do nothing it is skipped.",
        f"missed:{due.isoformat()}",
        on=due,
        level="warning",
    )


def broker_silent_event(plan: PlanRow, due: date) -> Event:
    """The broker did not say what is free: never told as missing money."""
    return _event(
        plan,
        "Plan waits for your broker",
        "Your broker did not say how much money is free in the plan's currency, so nothing is"
        f" bought for {due.isoformat()} yet. The plan looks again each trading day for 5 trading"
        " days and then marks the date missed.",
        f"{due.isoformat()}:broker",
        on=due,
        level="warning",
    )


def stopped_event(plan: PlanRow, stops: Sequence[TickerStop], today: date) -> Event:
    """The plan stopped buying tickers: which, why, and what it does with
    their money."""
    named = ". ".join(f"{s.ticker}: {s.reason}" for s in stops[:5])
    more = f". And {len(stops) - 5} more" if len(stops) > 5 else ""
    return _event(
        plan,
        "Plan stopped buying a ticker",
        f"{named}{more}. Its share of the money is kept, and nothing else is bought in its"
        " place. Change the mix in the plan if you want another ticker.",
        f"stopped:{today.isoformat()}:{_names_key(stops)}",
        level="warning",
    )


def cleared_event(plan: PlanRow, stops: Sequence[TickerStop], today: date) -> Event:
    names = ", ".join(s.ticker for s in stops)
    return _event(
        plan,
        "Plan buys a ticker again",
        f"{names} can be bought again. The money kept for it is used from the next date.",
        f"cleared:{today.isoformat()}:{_names_key(stops)}",
        urgency="low",
    )
