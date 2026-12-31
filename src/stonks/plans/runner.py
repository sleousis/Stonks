"""Working a plan's due dates (REQ-LEAD-PLAN-2 to -6, -10 to -12,
REQ-LEAD-MSG-1 to -3).

The ``plans`` scheduler job calls :func:`run_plans` once a trading day,
after the closes are in and before the trading run. For every plan that
has not ended it first brings the plan up to date: splits since its lists
(:mod:`stonks.plans.splits`) and tickers that cannot be bought any more
(:mod:`stonks.plans.stops`, told the same day). Then it looks at each due
date up to today:

1. **Not ready yet.** A due date on a closed day waits for the next open
   day of each ticker's exchange (:func:`ready_day`).
2. **Paused or skipped.** A date of a paused plan, and the one date the
   person chose to skip, ends ``skipped`` with the reason. So does a date
   that was claimed and had put nothing in when the plan was paused or
   ended, and a date of a paused or archived portfolio. A person whose
   account is off has no date worked.
3. **Too late.** When more than :data:`CATCH_UP_TRADING_DAYS` trading days
   have passed since the date was ready (Stonks was off, or the date could
   not be started), it ends ``missed`` and the person is told. They can
   still buy it with one tap (:func:`catch_up`). When several dates are
   open, only the latest is worked and the older ones end ``missed``: an
   amount is never doubled without a tap. A date at a broker whose stage or account checks do not
   allow orders now ends ``missed`` too, with that reason.
4. **Worked.** Otherwise the date is worked, in steps that each leave a
   mark in ``invest_plan_dates`` and ``invest_plan_lines``, so a second
   run continues from the first step without its mark and never repeats
   one. What the steps are depends on whose money it is
   (:mod:`stonks.plans.books`):

   - **By hand** (Remind me): the list, then one message.
   - **On paper**: the deposit, the list, the buys, one message. Ask me
     first writes the list and the message and waits: :func:`answer_date`
     makes the deposit and the buys, or closes the date. A step that only
     has to wait (:class:`PlanWaits`) leaves the date open for the next run.
   - **At the broker**: the list, sized to the settled free cash the broker
     reports, then one order ticket per line, then one message. Ask me
     first holds the tickets for the person's approval. The date stays
     ``working`` until every ticket has its outcome, which a later run
     reads. While the money is short, or the broker login has lapsed, the
     date waits and looks again on each of the 5 trading days that follow.
     A date missed for want of money asks what to do
     (:func:`choose_money`), and three business days before a date the
     person is told when its money is not there yet.

A plan on a followed strategy only adds money for the strategy to invest
(REQ-LEAD-PLAN-9): it deposits, or reminds, and never buys.

A list nobody answered is repeated once after :data:`REPEAT_AFTER_DAYS`
days and then only stays open in the app.

What the person marks on a reminder list (:func:`mark_line`) is their own
record, labelled entered by you. It sets the plan's holdings and carry-over
for the next date and is never a Stonks fill.

Every step stays inside one plan: a plan that fails is logged and counted,
and the next one is worked (P49).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Literal, Protocol

from stonks.core.clock import SYSTEM_CLOCK, iso_now
from stonks.core.corporate_actions import Split
from stonks.insights.flows import plan_actor
from stonks.logging import get_logger
from stonks.notify.events import Event
from stonks.plans import messages
from stonks.plans.books import AT_BROKER, PlanBook, plan_book, record_paper_day
from stonks.plans.schedule import due_dates, next_due, open_day, trading_days_after
from stonks.plans.sizing import REASONS, BuyRules, size_lines
from stonks.plans.splits import apply_splits, looks_old, splits_needed
from stonks.plans.stops import TickerStop, mark_told, open_stops, sync_stops, untold_stops
from stonks.plans.terms import MixTarget, PlanTerms
from stonks.portfolio.plan_cash import (
    MissedChoice,
    plan_spend,
    short_cash_step,
    short_cash_warning_day,
)
from stonks.scheduling.calendar import MarketCalendar
from stonks.store.state import SqliteState

__all__ = [
    "CATCH_UP_TRADING_DAYS",
    "REPEAT_AFTER_DAYS",
    "BrokerTrade",
    "Fill",
    "PlanActions",
    "PlanRow",
    "PlanStopped",
    "PlanTotals",
    "PlanWaits",
    "PlannedCost",
    "RunSummary",
    "Ticketed",
    "Version",
    "answer_date",
    "carried",
    "catch_up",
    "choose_money",
    "close_date",
    "deposit_note",
    "holdings",
    "load_plan",
    "mark_line",
    "next_date",
    "plan_client_key",
    "ready_day",
    "refresh_splits",
    "reserved",
    "run_plans",
    "scheduled_dates",
    "terms_on",
    "totals",
    "versions",
]

_log = get_logger("stonks.plans.runner")

#: A date worked at most this many trading days late; later it is missed.
CATCH_UP_TRADING_DAYS = 5
#: An unanswered list is repeated once after this many days (REQ-LEAD-MSG-3).
REPEAT_AFTER_DAYS = 2

#: A trade of the broker's own recurring plan is looked for from the day
#: before a date until this many days after it (REQ-LEAD-BUY-9).
BROKER_PLAN_DAYS = 7
#: How far the money of such a trade may be from the line's, as a fraction.
BROKER_PLAN_TOLERANCE = 0.1
#: Days a conversion's real cost is still asked for after its date.
_COST_DAYS = 14

DateState = Literal["working", "bought", "reminded", "carried", "skipped", "missed"]
LineMark = Literal["done", "changed", "skipped"]

#: A due date without a row is still the next one to be worked for this many
#: days: a closed day moves it, and a stop of Stonks is caught up.
_PENDING_DAYS = 10

PAUSED = "the plan was paused"
ENDED = "the plan ended"
SKIPPED = "you skipped this date"
LATER_WORKED = "a later date was worked, and two dates are never bought at once"
DECLINED = "you said no to this date"
NOT_ANSWERED = "you did not answer before the next date, so nothing was bought"
MONEY_WAITS = "the money is not at your broker yet"
MONEY_MISSED = "the money was not at your broker within 5 trading days, so nothing was bought"
#: The broker did not answer, or answered in another currency. Stonks does not
#: know then whether the money is there, and never says that it is not.
CASH_UNKNOWN = "your broker did not say how much money is free in the plan's currency"
#: The broker's weekly login ran out (REQ-LEAD-PLAN-13).
LOGIN_WAITS = "your broker login has lapsed, so the date waits for you to approve it"
LOGIN_MISSED = "the broker login was not approved within 5 trading days, so nothing was bought"
CASH_UNKNOWN_MISSED = (
    "your broker did not say within 5 trading days how much money is free in the plan's"
    " currency, so nothing was bought"
)


def _late(days: int) -> str:
    return (
        f"Stonks was off for {days} trading days after the date, more than"
        f" {CATCH_UP_TRADING_DAYS}, so nothing was bought"
    )


def _not_started(days: int) -> str:
    return (
        f"the date could not be worked for {days} trading days, more than"
        f" {CATCH_UP_TRADING_DAYS}, so nothing was bought"
    )


class PlanWaits(RuntimeError):
    """The step cannot run right now (a trading run is working, or the app
    prepares to restart). Nothing is refused: the date stays open and the
    next run goes on from this step."""


class PlanStopped(RuntimeError):
    """The plan may not put money in any more: its portfolio left the
    simulator. Said in words to a person who taps, logged by the run."""


@dataclass(frozen=True)
class Version:
    version: int
    terms: PlanTerms
    effective_from: date


@dataclass(frozen=True)
class PlanRow:
    id: str
    owner_id: str
    portfolio_id: str
    status: Literal["active", "paused", "ended"]
    version: int
    terms: PlanTerms
    skip_date: date | None

    @property
    def label(self) -> str:
        return self.terms.name or "your plan"


@dataclass(frozen=True)
class Fill:
    """What one plan order did. ``price`` and ``fee`` are in the plan's
    currency."""

    status: Literal["filled", "refused"]
    client_id: str | None
    shares: float = 0.0
    #: In the plan's currency; ``None`` when no rate gives it.
    price: float | None = None
    reason: str | None = None
    fee: float = 0.0
    #: The day it filled (``None``: the day it is read). A split after it
    #: still applies to its shares.
    day: date | None = None


@dataclass(frozen=True)
class Ticketed:
    """One buy as an order ticket: the shares the limits left, or why none."""

    shares: float = 0.0
    ticket_id: str | None = None
    client_id: str | None = None
    reason: str | None = None


@dataclass(frozen=True)
class BrokerTrade:
    """A buy a broker sync brought that is not a Stonks order. ``price``
    and ``fee`` are in the plan's currency."""

    id: int
    ticker: str
    day: date
    shares: float
    price: float
    fee: float = 0.0


@dataclass(frozen=True)
class PlannedCost:
    """What a date's buys are expected to cost, in the plan's currency."""

    fee: float
    conversion: float


class PlanActions(Protocol):
    """What working a date needs from the rest of Stonks. The app gives
    the real one (:mod:`stonks.app.plan_actions`), tests a fake."""

    def prices(
        self, tickers: Sequence[str], day: date, currency: str
    ) -> Mapping[str, tuple[float, date]]:
        """The latest close on or before ``day`` in ``currency`` and its
        date, per ticker. A ticker with no close or no rate is left out."""
        ...

    def rules(self, plan: PlanRow, book: PlanBook, tickers: Sequence[str]) -> BuyRules:
        """The lots and the costs of the plan's book."""
        ...

    def statuses(self, plan: PlanRow, day: date) -> Mapping[str, TickerStop]:
        """The tickers of the plan that cannot be bought on ``day``, and why."""
        ...

    def splits(self, tickers: Sequence[str], since: date, until: date) -> Sequence[Split]:
        """The splits with ``since < ex_date <= until``."""
        ...

    def deposit(self, plan: PlanRow, due: date, amount: float, day: date) -> int:
        """Record the date's deposit on the paper book and return its id. A
        second call for the same plan and date returns the first id.
        :class:`PlanWaits` when it has to wait."""
        ...

    def buy(self, plan: PlanRow, due: date, ticker: str, shares: float, day: date) -> Fill:
        """Buy ``shares`` on the paper book. A second call for the same plan,
        date and ticker returns the first order. :class:`PlanWaits` when it
        has to wait, any other error refuses it."""
        ...

    def broker_blockers(self, plan: PlanRow) -> Sequence[str]:
        """Why the plan may send no order to its broker now (its stage, the
        person's account checks). Empty when it may."""
        ...

    def free_cash(self, plan: PlanRow) -> float | None:
        """The settled free cash the broker reports, in the plan's currency
        (``None`` when it cannot be read)."""
        ...

    def login_ok(self, plan: PlanRow) -> bool:
        """Whether the broker login works now. True for a broker that has
        no login that runs out."""
        ...

    def planned_cost(
        self, plan: PlanRow, book: PlanBook, buys: Mapping[str, tuple[float, float]], day: date
    ) -> PlannedCost | None:
        """What ``buys`` (ticker to shares and price in the plan's currency)
        should cost, or ``None`` when that is not known."""
        ...

    def conversion_cost(self, plan: PlanRow, due: date) -> float | None:
        """What the date's currency conversions really cost, as the broker
        reported it, or ``None`` until it did."""
        ...

    def broker_trades(self, plan: PlanRow, since: date, until: date) -> Sequence[BrokerTrade]:
        """The synced buys of the plan's tickers in its portfolio that are
        no Stonks order."""
        ...

    def tickets(
        self, plan: PlanRow, due: date, buys: Mapping[str, float], day: date, *, ask: bool
    ) -> Mapping[str, Ticketed]:
        """One order ticket per buy after every risk rule, held for the
        person when ``ask``. A second call for the same plan and date finds
        the tickets of the first."""
        ...

    def outcome(self, plan: PlanRow, ticket_id: str) -> Fill | None:
        """What the ticket did, or ``None`` while it is still open."""
        ...

    def halted(self, plan: PlanRow, day: date) -> bool:
        """Whether a halt of every order covers the plan's portfolio."""
        ...

    def publish(self, event: Event) -> None: ...

    def calendar(self, ticker: str | None) -> MarketCalendar:
        """The calendar of a ticker's exchange (``None``: New York)."""
        ...


@dataclass
class RunSummary:
    plans: int = 0
    worked: int = 0
    skipped: int = 0
    missed: int = 0
    waiting: int = 0
    failed: int = 0
    states: dict[str, int] = field(default_factory=dict)

    def as_dict(self) -> dict[str, int | dict[str, int]]:
        return {
            "plans": self.plans,
            "worked": self.worked,
            "skipped": self.skipped,
            "missed": self.missed,
            "waiting": self.waiting,
            "failed": self.failed,
            "states": dict(self.states),
        }


Crash = Callable[[str], None]


def _no_crash(step: str) -> None:
    return None


def _now() -> str:
    return iso_now(SYSTEM_CLOCK)


def plan_client_key(plan_id: str, due: date, ticker: str) -> str:
    """The idempotency key of a plan's order: one per plan, date and ticker."""
    safe = "".join(c if c.isalnum() or c in "-_" else "-" for c in ticker)
    return f"plan-{plan_id}-{due.isoformat()}-{safe}"


# ---- reads -----------------------------------------------------------------------------


def load_plan(state: SqliteState, plan_id: str) -> PlanRow:
    rows = state.sql("SELECT * FROM invest_plans WHERE id = ?", [plan_id])
    if not rows:
        raise LookupError(f"no plan {plan_id!r}")
    r = rows[0]
    return PlanRow(
        id=r["id"],
        owner_id=r["owner_id"],
        portfolio_id=r["portfolio_id"],
        status=r["status"],
        version=int(r["version"]),
        terms=PlanTerms.from_json(r["terms_json"]),
        skip_date=date.fromisoformat(r["skip_date"]) if r["skip_date"] else None,
    )


def versions(state: SqliteState, plan_id: str) -> list[Version]:
    rows = state.sql(
        "SELECT version, terms_json, effective_from FROM invest_plan_versions"
        " WHERE plan_id = ? ORDER BY version",
        [plan_id],
    )
    return [
        Version(
            version=int(r["version"]),
            terms=PlanTerms.from_json(r["terms_json"]),
            effective_from=date.fromisoformat(r["effective_from"]),
        )
        for r in rows
    ]


def scheduled_dates(all_versions: Sequence[Version], end: date) -> list[tuple[date, Version]]:
    """Every due date up to ``end``, each with the version that applies to
    it. A version applies from its ``effective_from`` until the next one."""
    out: list[tuple[date, Version]] = []
    for i, v in enumerate(all_versions):
        stop = all_versions[i + 1].effective_from if i + 1 < len(all_versions) else None
        last = end if stop is None else min(end, date.fromordinal(stop.toordinal() - 1))
        if last < v.effective_from:
            continue
        for day in due_dates(v.terms.first_date, v.terms.cadence, v.effective_from, last):
            out.append((day, v))
    return out


def next_date(
    state: SqliteState, plan: PlanRow, all_versions: Sequence[Version], today: date
) -> date | None:
    """The next due date that has no row yet, or ``None`` for an ended plan.
    A date of the last days that still waits (its exchange was closed, or
    Stonks was off) comes first: it is the one the next run works."""
    if plan.status == "ended" or not all_versions:
        return None
    if plan.status == "active":
        yesterday = date.fromordinal(today.toordinal() - 1)
        past = scheduled_dates(all_versions, yesterday)
        if (
            past
            and (today - past[-1][0]).days <= _PENDING_DAYS
            and _date_row(state, plan.id, past[-1][0]) is None
        ):
            return past[-1][0]
    latest = all_versions[-1]
    day = max(today, latest.effective_from)
    for _ in range(1000):
        due = next_due(latest.terms.first_date, latest.terms.cadence, day)
        if _date_row(state, plan.id, due) is None:
            return due
        day = date.fromordinal(due.toordinal() + 1)
    return None


def terms_on(plan: PlanRow, all_versions: Sequence[Version], due: date) -> PlanTerms:
    """The terms ``due`` is worked with: the version that applies to it."""
    applying = [v for v in all_versions if v.effective_from <= due]
    return applying[-1].terms if applying else plan.terms


def ready_day(terms: PlanTerms, due: date, actions: PlanActions) -> date:
    """The day a due date can be worked: the latest of the next open days of
    its tickers' exchanges (New York for a plan on a strategy)."""
    tickers: Iterable[str | None] = terms.tickers or [None]
    return max(open_day(due, actions.calendar(t)) for t in tickers)


def _main_calendar(terms: PlanTerms, actions: PlanActions) -> MarketCalendar:
    return actions.calendar(terms.tickers[0] if terms.tickers else None)


@dataclass(frozen=True)
class PlanTotals:
    """A plan's money on one book, in cents. ``deposited`` is always
    ``invested + fees + waiting + carried`` (REQ-LEAD-BUY-4)."""

    deposited: int = 0
    invested: int = 0
    fees: int = 0
    #: Money of lines that still wait for the person or for an order.
    waiting: int = 0

    @property
    def carried(self) -> int:
        return self.deposited - self.invested - self.fees - self.waiting

    def __add__(self, other: PlanTotals) -> PlanTotals:
        return PlanTotals(
            self.deposited + other.deposited,
            self.invested + other.invested,
            self.fees + other.fees,
            self.waiting + other.waiting,
        )


def _cents(value: object) -> int:
    return round(float(value or 0.0) * 100)  # type: ignore[arg-type]


def totals(
    state: SqliteState, plan_id: str, book: PlanBook, before: date | None = None
) -> PlanTotals:
    """What the plan's finished dates on ``book`` before ``before`` put in,
    bought, paid in fees and still wait for. Counted over all dates, so a
    line marked skipped late still carries its money to the next one."""
    sql = "SELECT * FROM invest_plan_dates WHERE plan_id = ? AND book = ? AND state != 'working'"
    params: list[object] = [plan_id, book]
    if before is not None:
        sql += " AND due_date < ?"
        params.append(before.isoformat())
    out = PlanTotals()
    for row in state.sql(sql, params):
        out += _date_totals(state, dict(row))
    return out


def carried(state: SqliteState, plan_id: str, book: PlanBook, before: date | None = None) -> float:
    """The money the plan carries into a date (never below zero)."""
    return max(0, totals(state, plan_id, book, before).carried) / 100


def _date_totals(state: SqliteState, row: Mapping[str, object]) -> PlanTotals:
    if row["state"] in ("skipped", "missed") or row["answer"] in ("waiting", "declined"):
        return PlanTotals()  # nothing was put in
    amount = _cents(row["amount"])
    lines = state.sql(
        "SELECT * FROM invest_plan_lines WHERE plan_id = ? AND due_date = ?",
        [row["plan_id"], row["due_date"]],
    )
    if not lines:
        # a strategy plan: the money went in for the strategy, or the person
        # was reminded to add it at their broker
        spent = amount if row["state"] in ("bought", "reminded") else 0
        return PlanTotals(deposited=amount, invested=spent)
    invested = fees = waiting = 0
    for line in lines:
        status = line["status"]
        if status == "ordered":
            # a fill whose price is not known in the plan's currency still
            # spent its money: about what the list said
            paid = line["fill_price"] if line["fill_price"] is not None else line["price"]
            invested += _cents(float(line["filled_shares"] or 0.0) * float(paid or 0.0))
            fees += _cents(line["fill_fee"])
        elif status in ("done", "changed"):
            shares = float(line["entered_shares"] or 0.0)
            invested += _cents(shares * float(line["entered_price"] or 0.0))
            fees += _cents(line["entered_fee"])
        elif status == "open":
            waiting += _cents(line["money"])
    return PlanTotals(amount, invested, fees, waiting)


def holdings(state: SqliteState, plan_id: str, book: PlanBook) -> dict[str, float]:
    """What the plan bought so far on ``book``, in today's shares: filled
    orders, and what the person marked as bought on their lists."""
    rows = state.sql(
        "SELECT l.ticker, SUM(l.split_factor * (COALESCE(l.filled_shares, 0) + CASE WHEN"
        " l.status IN ('done', 'changed') THEN COALESCE(l.entered_shares, 0) ELSE 0 END))"
        " AS shares FROM invest_plan_lines l JOIN invest_plan_dates d"
        " ON d.plan_id = l.plan_id AND d.due_date = l.due_date"
        " WHERE l.plan_id = ? AND d.book = ? GROUP BY l.ticker ORDER BY l.ticker",
        [plan_id, book],
    )
    return {
        r["ticker"]: round(float(r["shares"] or 0.0), 8) for r in rows if (r["shares"] or 0) > 0
    }


def reserved(
    state: SqliteState, plan_id: str, book: PlanBook, before: date | None = None
) -> dict[str, float]:
    """The money earlier dates kept for each ticker they could not buy,
    since the last date that could."""
    sql = (
        "SELECT l.ticker, l.held_back, l.reason FROM invest_plan_lines l"
        " JOIN invest_plan_dates d ON d.plan_id = l.plan_id AND d.due_date = l.due_date"
        " WHERE l.plan_id = ? AND d.book = ? AND d.state NOT IN ('working', 'skipped', 'missed')"
        " AND COALESCE(d.answer, '') NOT IN ('waiting', 'declined')"
    )
    params: list[object] = [plan_id, book]
    if before is not None:
        sql += " AND l.due_date < ?"
        params.append(before.isoformat())
    out: dict[str, float] = {}
    for r in state.sql(sql + " ORDER BY l.due_date", params):
        # a date that could buy the ticker used what was kept for it
        blocked = r["reason"] in ("stopped", "no_price")
        out[r["ticker"]] = (
            out.get(r["ticker"], 0.0) + float(r["held_back"] or 0.0) if blocked else 0.0
        )
    return {t: round(v, 2) for t, v in out.items() if v > 0}


def _date_row(state: SqliteState, plan_id: str, due: date) -> dict[str, Any] | None:
    rows = state.sql(
        "SELECT * FROM invest_plan_dates WHERE plan_id = ? AND due_date = ?",
        [plan_id, due.isoformat()],
    )
    return dict(rows[0]) if rows else None


# ---- the run ---------------------------------------------------------------------------


def run_plans(
    state: SqliteState,
    actions: PlanActions,
    today: date,
    *,
    plan_ids: Sequence[str] | None = None,
    crash: Crash = _no_crash,
) -> RunSummary:
    """Work every due date of every plan that has not ended (module doc)."""
    summary = RunSummary()
    if plan_ids is None:
        ids = [
            r["id"]
            for r in state.sql(
                "SELECT p.id FROM invest_plans p JOIN users u ON u.id = p.owner_id"
                " WHERE u.status = 'active' AND (p.status != 'ended' OR EXISTS (SELECT 1 FROM"
                " invest_plan_dates d WHERE d.plan_id = p.id AND d.state = 'working'))"
                " ORDER BY p.created_at, p.id"
            )
        ]
    else:
        ids = list(plan_ids)
    for plan_id in ids:
        summary.plans += 1
        try:
            _run_one(state, actions, plan_id, today, summary, crash)
        except Exception as exc:  # one plan never stops the others (P49)
            summary.failed += 1
            _log.warning("plans.run.failed", plan_id=plan_id, error=str(exc))
    return summary


def _run_one(
    state: SqliteState,
    actions: PlanActions,
    plan_id: str,
    today: date,
    summary: RunSummary,
    crash: Crash,
) -> None:
    plan = load_plan(state, plan_id)
    shut = _shut(state, plan.portfolio_id)
    refresh_splits(state, actions, plan, today)
    if plan.status != "ended" and shut is None:
        _refresh_stops(state, actions, plan, today)
    all_versions = versions(state, plan_id)
    open_dates: list[tuple[date, Version, date]] = []
    for due, version in scheduled_dates(all_versions, today):
        row = _date_row(state, plan_id, due)
        if row is not None and row["state"] != "working":
            continue
        if row is not None:  # a run stopped half way, or orders at a broker
            ended = _end_unstarted(state, actions, plan, version, due, today, row, shut)
            if ended == "missed":
                summary.missed += 1
                _tell_missed(state, actions, plan, [due])
                continue
            if ended == "skipped":
                summary.skipped += 1
                continue
            _work(state, actions, plan, version, due, today, crash)
            summary.worked += 1
            _count(summary, state, plan_id, due)
            continue
        if plan.status == "ended":
            continue
        ready = ready_day(version.terms, due, actions)
        if ready > today:
            summary.waiting += 1
            continue
        open_dates.append((due, version, ready))
    candidates: list[tuple[date, Version, int]] = []
    for due, version, ready in open_dates:
        if plan.status == "paused":
            close_date(state, plan, version, due, today, "skipped", PAUSED)
            summary.skipped += 1
        elif shut is not None:
            close_date(state, plan, version, due, today, "skipped", shut)
            summary.skipped += 1
        elif plan.skip_date == due:
            close_date(state, plan, version, due, today, "skipped", SKIPPED)
            with state.transaction():
                state.execute(
                    "UPDATE invest_plans SET skip_date = NULL WHERE id = ? AND skip_date = ?",
                    [plan.id, due.isoformat()],
                )
            summary.skipped += 1
        else:
            late = trading_days_after(_main_calendar(version.terms, actions), ready, today)
            candidates.append((due, version, late))
    if candidates:
        missed: list[date] = []
        *older, (due, version, late) = candidates
        refusal = _refusal(state, actions, plan, version, late)
        for old_due, old_version, old_late in older:
            too_late = old_late > CATCH_UP_TRADING_DAYS
            reason = _late(old_late) if too_late else refusal or LATER_WORKED
            close_date(state, plan, old_version, old_due, today, "missed", reason)
            summary.missed += 1
            missed.append(old_due)
        if refusal is not None:
            close_date(state, plan, version, due, today, "missed", refusal)
            summary.missed += 1
            missed.append(due)
        if missed:  # before the work: a step that waits never hides it
            _tell_missed(state, actions, plan, missed)
        if refusal is None:
            _close_unanswered(state, plan, due)
            _claim(state, plan, version, due, today, late)
            crash("claim")
            _work(state, actions, plan, version, due, today, crash)
            summary.worked += 1
            _count(summary, state, plan_id, due)
    _real_costs(state, actions, plan, today)
    if shut is not None:
        return
    _match_broker_plan(state, actions, plan, all_versions, today)
    _warn_short(state, actions, plan, all_versions, today)
    _repeat(state, actions, plan, all_versions, today)
    _paper_day(state, actions, plan, today)


def _end_unstarted(
    state: SqliteState,
    actions: PlanActions,
    plan: PlanRow,
    version: Version,
    due: date,
    today: date,
    row: Mapping[str, Any],
    shut: str | None,
) -> Literal["missed", "skipped"] | None:
    """End a claimed date that has put nothing in and may not start any
    more: its plan was paused or ended, its portfolio is not active, or it
    could not start for too long. ``None``: go on with it. A date at a
    broker counts the days it waits for its money itself
    (:func:`_work_broker`), and a yes counts from the day it was given."""
    if _started(state, plan.id, due, row):
        return None
    if shut is not None or plan.status != "active":
        reason = shut or (PAUSED if plan.status == "paused" else ENDED)
        _give_up(state, plan.id, due, "skipped", reason)
        return "skipped"
    if row["book"] in AT_BROKER:
        return None
    since = (
        date.fromisoformat(str(row["answered_at"])[:10])
        if row["answer"] == "approved" and row["answered_at"]
        else ready_day(version.terms, due, actions)
    )
    late = trading_days_after(_main_calendar(version.terms, actions), since, today)
    if late <= CATCH_UP_TRADING_DAYS:
        return None
    _give_up(state, plan.id, due, "missed", _not_started(late))
    return "missed"


def _refusal(
    state: SqliteState, actions: PlanActions, plan: PlanRow, version: Version, late: int
) -> str | None:
    """Why the latest open date is not worked now: too late, or its broker
    may get no order from this plan today."""
    if late > CATCH_UP_TRADING_DAYS:
        return _late(late)
    if plan_book(state, plan.portfolio_id, version.terms) in AT_BROKER:
        blockers = list(actions.broker_blockers(plan))
        if blockers:
            return "no order could go to your broker: " + ", ".join(blockers)
    return None


def _shut(state: SqliteState, portfolio_id: str) -> str | None:
    """Why the plan's portfolio takes no money now: a paused or an archived
    one trades nothing (REQ-ACCT-PF-5). ``None`` while it is active."""
    rows = state.sql("SELECT status FROM portfolios WHERE id = ?", [portfolio_id])
    if not rows or rows[0]["status"] == "active":
        return None
    return f"the portfolio is {rows[0]['status']}"


def _refuse_shut(state: SqliteState, plan: PlanRow) -> None:
    if reason := _shut(state, plan.portfolio_id):
        raise ValueError(f"{reason}. Make it active again first")


def _started(state: SqliteState, plan_id: str, due: date, row: Mapping[str, Any]) -> bool:
    """Whether a date being worked did something already. On paper that is
    its deposit, marked on the row or not (Ask me first writes the list
    before the yes). Everywhere else it is the list."""
    if row["deposit_flow_id"] is not None:
        return True
    if row["book"] != "paper":
        key = [plan_id, due.isoformat()]
        sql = "SELECT 1 FROM invest_plan_lines WHERE plan_id = ? AND due_date = ? LIMIT 1"
        return bool(state.sql(sql, key))
    return bool(
        state.sql(
            "SELECT 1 FROM portfolio_cash_flows WHERE created_by = ? AND note = ?"
            " AND reverses_id IS NULL LIMIT 1",
            [plan_actor(plan_id), deposit_note(due)],
        )
    )


def _give_up(
    state: SqliteState,
    plan_id: str,
    due: date,
    final: Literal["missed", "skipped"],
    reason: str | None,
) -> None:
    """A claimed date that never started ends, with nothing put in."""
    with state.transaction():
        state.execute(
            "UPDATE invest_plan_dates SET state = ?, reason = ?, amount = 0,"
            " updated_at = ? WHERE plan_id = ? AND due_date = ? AND state = 'working'",
            [final, reason, _now(), plan_id, due.isoformat()],
        )
        _close_lines(state, plan_id, due)
        _recarry(state, plan_id, due)


def deposit_note(due: date) -> str:
    """The note of a plan's deposit: it names the due date, so a date worked
    late is found again by it."""
    return f"Plan deposit for {due.isoformat()}"


def _count(summary: RunSummary, state: SqliteState, plan_id: str, due: date) -> None:
    row = _date_row(state, plan_id, due)
    if row is not None:
        key = str(row["state"])
        summary.states[key] = summary.states.get(key, 0) + 1


def choose_money(
    state: SqliteState,
    actions: PlanActions,
    plan_id: str,
    due: date,
    today: date,
    choice: MissedChoice,
) -> str:
    """The person's answer to a date missed for want of money
    (REQ-LEAD-CASH-4). ``skip`` leaves it missed for good, which is also
    what no answer does. ``invest_what_arrived`` buys with the money that is
    there now, up to the date's amount and carry-over. ``wait`` looks again
    for 5 trading days. Returns the date's state."""
    plan = load_plan(state, plan_id)
    row = _date_row(state, plan_id, due)
    if row is None or row["state"] != "missed" or row["money_choice"] != "asked":
        raise ValueError("this date does not ask about its money")
    if choice == "skip":
        with state.transaction():
            state.execute(
                "UPDATE invest_plan_dates SET money_choice = 'skip', updated_at = ?"
                " WHERE plan_id = ? AND due_date = ? AND money_choice = 'asked'",
                [_now(), plan_id, due.isoformat()],
            )
        return "missed"
    if choice == "invest_what_arrived":
        cash = actions.free_cash(plan)
        if cash is None:
            raise ValueError(f"{CASH_UNKNOWN}. Try again in a moment")
        if cash <= 0:
            raise ValueError("no money has arrived at your broker yet")
    return catch_up(state, actions, plan_id, due, today, choice=choice)


def catch_up(
    state: SqliteState,
    actions: PlanActions,
    plan_id: str,
    due: date,
    today: date,
    *,
    choice: MissedChoice | None = None,
) -> str:
    """Work a missed date because the person tapped it: once, and only a
    date that was missed. Returns the date's final state. When it cannot
    start now it stays missed, so the person can tap it again. ``choice``
    is the answer of :func:`choose_money`."""
    plan = load_plan(state, plan_id)
    if plan.status == "ended":
        raise ValueError("the plan has ended")
    _refuse_shut(state, plan)
    row = _date_row(state, plan_id, due)
    if row is None or row["state"] not in ("missed", "working"):
        raise ValueError("only a missed date can be bought later")
    version = next(v for d, v in scheduled_dates(versions(state, plan_id), due) if d == due)
    if row["state"] == "missed":
        refusal = _refusal(state, actions, plan, version, 0)
        if refusal is not None:
            raise ValueError(refusal)
        book = plan_book(state, plan.portfolio_id, version.terms)
        with state.transaction():
            cur = state.execute(
                "UPDATE invest_plan_dates SET state = 'working', reason = NULL, work_date = ?,"
                " carried_in = ?, amount = ?, book = ?, answer = NULL, answered_at = NULL,"
                " repeated_at = NULL, notified_at = NULL, money_choice = ?, updated_at = ?"
                " WHERE plan_id = ? AND due_date = ? AND state = 'missed'",
                [
                    today.isoformat(),
                    carried(state, plan_id, book),
                    version.terms.amount,
                    book,
                    choice,
                    _now(),
                    plan_id,
                    due.isoformat(),
                ],
            )
            if cur.rowcount != 1:
                raise ValueError("the date is being worked already")
            # a list written before the date was missed bought nothing
            state.execute(
                "DELETE FROM invest_plan_lines WHERE plan_id = ? AND due_date = ?",
                [plan_id, due.isoformat()],
            )
    try:
        _work(state, actions, plan, version, due, today, _no_crash)
    except Exception:
        left = _date_row(state, plan_id, due)
        if row["state"] == "missed" and left and not _started(state, plan_id, due, left):
            _give_up(state, plan_id, due, "missed", row["reason"])
            if row["money_choice"] is not None:  # the question stands again
                state.execute(
                    "UPDATE invest_plan_dates SET money_choice = ? WHERE plan_id = ?"
                    " AND due_date = ? AND state = 'missed'",
                    [row["money_choice"], plan_id, due.isoformat()],
                )
        raise
    final = _date_row(state, plan_id, due)
    return str(final["state"]) if final else "working"


def answer_date(
    state: SqliteState,
    actions: PlanActions,
    plan_id: str,
    due: date,
    today: date,
    *,
    yes: bool,
) -> str:
    """The person's yes or no to a list that asked first, once. Yes puts the
    amount in and buys the list, no closes the date. Returns the date's
    state."""
    plan = load_plan(state, plan_id)
    if plan.status == "ended":
        raise ValueError("the plan has ended")
    if yes and plan.status == "paused":
        raise ValueError("the plan is paused, so nothing is bought until you resume it")
    if yes:
        _refuse_shut(state, plan)
    row = _date_row(state, plan_id, due)
    if row is None or (row["answer"] != "waiting" and row["state"] != "working"):
        raise ValueError("this date does not wait for an answer")
    now = _now()
    if row["answer"] == "waiting":
        with state.transaction():
            cur = state.execute(
                "UPDATE invest_plan_dates SET answer = ?, answered_at = ?, state = ?, reason = ?,"
                " updated_at = ? WHERE plan_id = ? AND due_date = ? AND answer = 'waiting'",
                [
                    "approved" if yes else "declined",
                    now,
                    "working" if yes else "skipped",
                    None if yes else DECLINED,
                    now,
                    plan_id,
                    due.isoformat(),
                ],
            )
            if cur.rowcount != 1:
                raise ValueError("this date is answered already")
            if not yes:
                _close_lines(state, plan_id, due)
                _recarry(state, plan_id, due)
    if yes:
        refresh_splits(state, actions, plan, today)
        version = next(v for d, v in scheduled_dates(versions(state, plan_id), due) if d == due)
        try:
            _work(state, actions, plan, version, due, today, _no_crash)
        except PlanWaits as exc:  # the yes is kept, and the next run goes on
            _log.info("plans.answer.waits", plan_id=plan_id, reason=str(exc))
        except PlanStopped:
            _ask_again(state, plan_id, due)
            raise
    final = _date_row(state, plan_id, due)
    return str(final["state"]) if final else "working"


def _ask_again(state: SqliteState, plan_id: str, due: date) -> None:
    """Take back a yes that could not be acted on: nothing was put in."""
    row = _date_row(state, plan_id, due)
    if row is None or _started(state, plan_id, due, row):
        return
    with state.transaction():
        state.execute(
            "UPDATE invest_plan_dates SET answer = 'waiting', answered_at = NULL,"
            " state = 'reminded', updated_at = ? WHERE plan_id = ? AND due_date = ?"
            " AND answer = 'approved' AND state = 'working'",
            [_now(), plan_id, due.isoformat()],
        )


def _close_lines(state: SqliteState, plan_id: str, due: date) -> None:
    state.execute(
        "UPDATE invest_plan_lines SET status = 'skipped', updated_at = ?"
        " WHERE plan_id = ? AND due_date = ? AND status = 'open'",
        [_now(), plan_id, due.isoformat()],
    )


def _close_unanswered(state: SqliteState, plan: PlanRow, before: date) -> None:
    """A list that asked first and got no answer ends when a later date is
    worked: two dates are never bought at once."""
    rows = state.sql(
        "SELECT due_date FROM invest_plan_dates WHERE plan_id = ? AND due_date < ?"
        " AND answer = 'waiting'",
        [plan.id, before.isoformat()],
    )
    for r in rows:
        due = date.fromisoformat(r["due_date"])
        with state.transaction():
            state.execute(
                "UPDATE invest_plan_dates SET answer = 'declined', state = 'skipped', reason = ?,"
                " updated_at = ? WHERE plan_id = ? AND due_date = ? AND answer = 'waiting'",
                [NOT_ANSWERED, _now(), plan.id, r["due_date"]],
            )
            _close_lines(state, plan.id, due)
            _recarry(state, plan.id, due)


# ---- up to date: splits and tickers that stopped ------------------------------------------


def refresh_splits(state: SqliteState, actions: PlanActions, plan: PlanRow, today: date) -> int:
    """Bring the plan's lines into today's shares (REQ-LEAD-PLAN-12)."""
    tickers, since = splits_needed(state, plan.id)
    if since is None or since >= today:
        return 0
    found = actions.splits(tickers, since, today)
    if not found:
        return 0
    quotes = actions.prices(sorted({s.ticker for s in found}), today, plan.terms.currency)
    return apply_splits(state, plan.id, found, today, quotes.get)


def _refresh_stops(state: SqliteState, actions: PlanActions, plan: PlanRow, today: date) -> None:
    """Stop or resume buying tickers, and say so the same day (REQ-LEAD-PLAN-11)."""
    if not isinstance(plan.terms.target, MixTarget):
        return
    try:
        found = actions.statuses(plan, today)
    except Exception as exc:  # what stopped before stays stopped
        _log.warning("plans.statuses.failed", plan_id=plan.id, error=str(exc))
        return
    cleared = sync_stops(state, plan.id, plan.owner_id, plan.terms.tickers, found, today)
    if cleared:
        _publish(actions, plan, messages.cleared_event(plan, cleared, today))
    untold = untold_stops(state, plan.id)
    if untold and _publish(actions, plan, messages.stopped_event(plan, untold, today)):
        mark_told(state, plan.id, untold)


def _paper_day(state: SqliteState, actions: PlanActions, plan: PlanRow, today: date) -> None:
    """Count a session the plan held its mix on paper (REQ-LEAD-PLAN-3)."""
    terms = plan.terms
    if plan.status != "active" or not isinstance(terms.target, MixTarget):
        return
    if plan_book(state, plan.portfolio_id, terms) != "paper":
        return
    if not _main_calendar(terms, actions).is_trading_day(today) or actions.halted(plan, today):
        return
    record_paper_day(state, plan.id, plan.owner_id, today)


# ---- steps -----------------------------------------------------------------------------


def _claim(
    state: SqliteState, plan: PlanRow, version: Version, due: date, today: date, late: int
) -> None:
    now = _now()
    book = plan_book(state, plan.portfolio_id, version.terms)
    with state.transaction():
        state.execute(
            "INSERT INTO invest_plan_dates (plan_id, due_date, owner_id, version, state, book,"
            " work_date, late_days, amount, carried_in, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, 'working', ?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT (plan_id, due_date) DO NOTHING",
            [
                plan.id,
                due.isoformat(),
                plan.owner_id,
                version.version,
                book,
                today.isoformat(),
                late,
                version.terms.amount,
                carried(state, plan.id, book, before=due),
                now,
                now,
            ],
        )


def close_date(
    state: SqliteState,
    plan: PlanRow,
    version: Version,
    due: date,
    today: date,
    final: DateState,
    reason: str,
) -> None:
    """A date that is not worked: skipped or missed. Its money is not put in,
    and what earlier dates carried stays carried."""
    now = _now()
    book = plan_book(state, plan.portfolio_id, version.terms)
    keep = carried(state, plan.id, book, before=due)
    with state.transaction():
        state.execute(
            "INSERT INTO invest_plan_dates (plan_id, due_date, owner_id, version, state, reason,"
            " book, work_date, amount, carried_in, carried_out, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?)"
            " ON CONFLICT (plan_id, due_date) DO NOTHING",
            [
                plan.id,
                due.isoformat(),
                plan.owner_id,
                version.version,
                final,
                reason,
                book,
                today.isoformat(),
                keep,
                keep,
                now,
                now,
            ],
        )


def _work(
    state: SqliteState,
    actions: PlanActions,
    plan: PlanRow,
    version: Version,
    due: date,
    today: date,
    crash: Crash,
) -> None:
    row = _date_row(state, plan.id, due)
    assert row is not None and row["state"] == "working"
    job = _Job(state, actions, plan, version.terms, due, today, row["book"], crash)
    if row["book"] == "paper":
        _work_paper(job, row)
    elif row["book"] in AT_BROKER:
        _work_broker(job, row)
    else:
        _work_by_hand(job, row)


@dataclass(frozen=True)
class _Job:
    """One date being worked."""

    state: SqliteState
    actions: PlanActions
    plan: PlanRow
    terms: PlanTerms
    due: date
    today: date
    book: PlanBook
    crash: Crash

    @property
    def key(self) -> list[object]:
        return [self.plan.id, self.due.isoformat()]

    def mark(self, **values: object) -> None:
        """Write columns of the date's row."""
        sets = ", ".join(f"{k} = ?" for k in values)
        with self.state.transaction():
            self.state.execute(
                f"UPDATE invest_plan_dates SET {sets}, updated_at = ?"
                " WHERE plan_id = ? AND due_date = ?",
                [*values.values(), _now(), *self.key],
            )

    def lines(self, where: str = "1 = 1") -> list[Any]:
        return self.state.sql(
            "SELECT * FROM invest_plan_lines WHERE plan_id = ? AND due_date = ?"
            f" AND {where} ORDER BY ticker",
            self.key,
        )


def _money(row: Mapping[str, Any]) -> float:
    return float(row["amount"] or 0.0) + float(row["carried_in"] or 0.0)


def _work_by_hand(job: _Job, row: Mapping[str, Any]) -> None:
    if isinstance(job.terms.target, MixTarget):
        _lines(job, job.terms.target, _money(row))
        job.crash("lines")
    _tell_once(job, row)
    _finish(job)


def _work_paper(job: _Job, row: Mapping[str, Any]) -> None:
    target = job.terms.target
    if job.terms.acts == "ask" and row["answer"] != "approved":
        if isinstance(target, MixTarget):
            _lines(job, target, _money(row))
            job.crash("lines")
        _tell_once(job, row)
        job.mark(answer="waiting")
        _finish(job)
        return
    if row["deposit_flow_id"] is None:
        amount = float(row["amount"] or 0.0)
        flow_id = job.actions.deposit(job.plan, job.due, amount, job.today)
        job.crash("deposit")
        job.mark(deposit_flow_id=flow_id)
        job.crash("deposit-marked")
    if isinstance(target, MixTarget):
        _lines(job, target, _money(row))
        job.crash("lines")
        _orders(job)
    _tell_once(job, row)
    _finish(job)


def _work_broker(job: _Job, row: Mapping[str, Any]) -> None:
    """A date at the broker (module doc). It stays ``working`` until its
    money is there and every ticket has its outcome."""
    target = job.terms.target
    assert isinstance(target, MixTarget)
    if not job.lines():
        job, row = _same_book(job, row)
        if _waits_for_login(job, row):
            return
        wanted = _money(row)
        cash = job.actions.free_cash(job.plan)
        spend = plan_spend(
            float(row["amount"] or 0.0),
            carry=float(row["carried_in"] or 0.0),
            settled_free_cash=cash,
        )
        began = date.fromisoformat(row["work_date"])
        waited = trading_days_after(_main_calendar(job.terms, job.actions), began, job.today)
        put_in = float(row["amount"] or 0.0)
        if row["money_choice"] == "invest_what_arrived" and spend.short and spend.money > 0:
            # only what is there now was put in, never the plan's full amount
            put_in = round(max(0.0, spend.money - float(row["carried_in"] or 0.0)), 2)
            job.mark(amount=put_in)
            wanted, spend = spend.money, replace(spend, short_by=0.0)
        step = short_cash_step(cash_ok=not spend.short, trading_days_after=waited)
        if step == "retry":
            why, tell = (
                (CASH_UNKNOWN, messages.broker_silent_event)
                if cash is None
                else (MONEY_WAITS, messages.money_short_event)
            )
            if row["reason"] != why:
                _publish(job.actions, job.plan, tell(job.plan, job.due))
            job.mark(reason=why)
            return
        if step == "missed":
            why = CASH_UNKNOWN_MISSED if cash is None else MONEY_MISSED
            job.mark(state="missed", reason=why, amount=0, money_choice="asked")
            if _publish(job.actions, job.plan, messages.money_missed_event(job.plan, job.due)):
                job.mark(notified_at=_now())
            return
        job.mark(reason=None)
        _lines(job, target, wanted, put_in)
        job.crash("lines")
    waiting = job.lines("status = 'open' AND shares > 0 AND ticket_id IS NULL")
    if waiting:
        buys = {r["ticker"]: float(r["shares"]) for r in waiting}
        made = job.actions.tickets(job.plan, job.due, buys, job.today, ask=job.terms.acts == "ask")
        job.crash("tickets")
        for ticker in buys:
            _ticketed(job, ticker, made.get(ticker, Ticketed(reason="no order was made")))
    _tell_once(job, row)
    for line in job.lines("status = 'open' AND ticket_id IS NOT NULL"):
        fill = job.actions.outcome(job.plan, line["ticket_id"])
        if fill is not None:
            _filled(job, line["ticker"], fill)
    if not job.lines("status = 'open'"):
        _finish(job)


def _waits_for_login(job: _Job, row: Mapping[str, Any]) -> bool:
    """A date whose broker login has lapsed (REQ-LEAD-PLAN-13): the person
    is told each trading day, the plan tries again for 5 of them, and once
    the login is back it still waits for a fresh price. True: nothing more
    to do with the date today."""
    from stonks.production.plan_login import lapsed_login_event, lapsed_login_step

    ok = job.actions.login_ok(job.plan)
    if ok and row["reason"] != LOGIN_WAITS:
        return False
    now = datetime.combine(job.today, time(23, 59), UTC)
    step = lapsed_login_step(
        due=date.fromisoformat(row["work_date"]),
        today=job.today,
        calendar=_main_calendar(job.terms, job.actions),
        login_ok=ok,
        ordered=False,
        price_at=now if ok and _fresh_prices(job) else None,
        now=now,
        max_price_age=timedelta(days=1),
    )
    if step.action == "send":
        return False
    missed = step.action == "missed"
    if missed:
        job.mark(state="missed", reason=LOGIN_MISSED, amount=0)
    else:
        job.mark(reason=LOGIN_WAITS)
    if step.notify:
        event = lapsed_login_event(
            plan_id=job.plan.id,
            label=job.plan.label,
            portfolio_id=job.plan.portfolio_id,
            due=job.due,
            today=job.today,
            step=step,
        )
        event = replace(event, live=job.book == "real")
        if _publish(job.actions, job.plan, event) and missed:
            job.mark(notified_at=_now())
    return True


def _fresh_prices(job: _Job) -> bool:
    """Every ticker's price is of the last session of its exchange, or newer."""
    quotes = job.actions.prices(job.terms.tickers, job.today, job.terms.currency)
    return bool(quotes) and all(
        day >= job.actions.calendar(ticker).previous_session(job.today).date
        for ticker, (_, day) in quotes.items()
    )


def _same_book(job: _Job, row: Mapping[str, Any]) -> tuple[_Job, Mapping[str, Any]]:
    """The date on the book its orders go to now. A date that waited for its
    money while the portfolio moved from the broker's paper account to real
    money is a real-money date: what it buys is never counted as paper."""
    book = plan_book(job.state, job.plan.portfolio_id, job.terms)
    if book == row["book"] or book not in AT_BROKER:
        return job, row
    carry = carried(job.state, job.plan.id, book, before=job.due)
    job.mark(book=book, carried_in=carry)
    return replace(job, book=book), dict(row) | {"book": book, "carried_in": carry}


def _lines(job: _Job, target: MixTarget, money: float, put_in: float | None = None) -> None:
    """Write the date's list, once, with what it should cost. ``put_in``:
    the new money of the date (default: the plan's amount)."""
    if job.lines():
        return
    state, plan, due = job.state, job.plan, job.due
    quotes = job.actions.prices(list(target.weights), job.today, job.terms.currency)
    sizing = size_lines(
        money,
        target.weights,
        {t: q[0] for t, q in quotes.items()},
        holdings(state, plan.id, job.book),
        amount=job.terms.amount if put_in is None else put_in,
        stopped=open_stops(state, plan.id).keys() & set(target.weights),
        reserved=reserved(state, plan.id, job.book, before=due),
        rules=job.actions.rules(plan, job.book, list(target.weights)),
    )
    now = _now()
    with state.transaction():
        for line in sizing.lines:
            quote = quotes.get(line.ticker)
            trade_date = open_day(due, job.actions.calendar(line.ticker))
            state.execute(
                "INSERT INTO invest_plan_lines (plan_id, due_date, owner_id, ticker, trade_date,"
                " shares, money, price, price_date, reason, held_back, basis_date, status,"
                " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
                " ON CONFLICT (plan_id, due_date, ticker) DO NOTHING",
                [
                    plan.id,
                    due.isoformat(),
                    plan.owner_id,
                    line.ticker,
                    trade_date.isoformat(),
                    line.shares,
                    line.money,
                    line.price,
                    quote[1].isoformat() if quote else None,
                    line.reason,
                    line.held_back,
                    (quote[1] if quote else job.today).isoformat(),
                    "open" if line.shares > 0 else "skipped",
                    now,
                    now,
                ],
            )
    buys = {
        ln.ticker: (ln.shares, ln.price)
        for ln in sizing.lines
        if ln.shares > 0 and ln.price is not None
    }
    try:
        cost = job.actions.planned_cost(plan, job.book, buys, job.today) if buys else None
    except Exception as exc:  # a figure to compare with never holds up a buy
        _log.warning("plans.cost_unknown", plan_id=plan.id, error=type(exc).__name__)
        cost = None
    if cost is not None:
        job.mark(planned_fee=round(cost.fee, 2), planned_conversion=round(cost.conversion, 2))


def _filled(job: _Job, ticker: str, fill: Fill) -> None:
    """What an order did, on its line. Its shares count from the day it filled."""
    done = fill.status == "filled"
    with job.state.transaction():
        job.state.execute(
            "UPDATE invest_plan_lines SET status = ?, order_client_id = COALESCE(?,"
            " order_client_id), filled_shares = ?, fill_price = ?, fill_fee = ?, note = ?,"
            " basis_date = ?, split_factor = 1, updated_at = ?"
            " WHERE plan_id = ? AND due_date = ? AND ticker = ?",
            [
                "ordered" if done else "refused",
                fill.client_id,
                fill.shares if done else None,
                fill.price,
                fill.fee if done else None,
                fill.reason,
                (fill.day or job.today).isoformat(),
                _now(),
                *job.key,
                ticker,
            ],
        )


def _ticketed(job: _Job, ticker: str, made: Ticketed) -> None:
    if made.ticket_id is None:
        _filled(job, ticker, Fill("refused", made.client_id, reason=made.reason))
        return
    with job.state.transaction():
        job.state.execute(
            "UPDATE invest_plan_lines SET ticket_id = ?, order_client_id = ?, note = ?,"
            " money = CASE WHEN shares > 0 THEN money * ? / shares ELSE money END, shares = ?,"
            " updated_at = ? WHERE plan_id = ? AND due_date = ? AND ticker = ?",
            [
                made.ticket_id,
                made.client_id,
                made.reason,
                made.shares,
                made.shares,
                _now(),
                *job.key,
                ticker,
            ],
        )


def _orders(job: _Job) -> None:
    for r in job.lines("status = 'open' AND shares > 0"):
        ticker = r["ticker"]
        try:
            fill = job.actions.buy(job.plan, job.due, ticker, float(r["shares"]), job.today)
        except PlanWaits:
            raise  # the line stays open, and the next run buys it
        except Exception as exc:  # a refused order carries its money
            fill = Fill(status="refused", client_id=None, reason=str(exc)[:300])
        job.crash(f"order:{ticker}")
        _filled(job, ticker, fill)
        job.crash(f"order-marked:{ticker}")


def _recarry(state: SqliteState, plan_id: str, since: date) -> None:
    """Write again what each finished date from ``since`` on carries."""
    rows = state.sql(
        "SELECT due_date, book FROM invest_plan_dates WHERE plan_id = ? AND due_date >= ?"
        " AND state != 'working' ORDER BY due_date",
        [plan_id, since.isoformat()],
    )
    for r in rows:
        after = date.fromordinal(date.fromisoformat(r["due_date"]).toordinal() + 1)
        state.execute(
            "UPDATE invest_plan_dates SET carried_out = ?, updated_at = ?"
            " WHERE plan_id = ? AND due_date = ?",
            [carried(state, plan_id, r["book"], before=after), _now(), plan_id, r["due_date"]],
        )


def _finish(job: _Job) -> None:
    """The date's final state, why, and what it carries."""
    state, terms = job.state, job.terms
    statuses = [r["status"] for r in job.lines()]
    waiting = _date_row(state, job.plan.id, job.due)
    asks = waiting is not None and waiting["answer"] == "waiting"
    reason: str | None = None
    final: DateState
    if asks:
        final = "reminded"
    elif job.book == "own":
        final = "reminded"
        if isinstance(terms.target, MixTarget) and "open" not in statuses:
            final, reason = "carried", _carry_reason(job)
    elif isinstance(terms.target, MixTarget):
        if "ordered" in statuses:
            final = "bought"
        else:
            final, reason = "carried", _carry_reason(job)
    else:
        final = "bought"
        reason = f"the money went in for {terms.target.strategy_id} to invest at its next run"
    with state.transaction():
        state.execute(
            "UPDATE invest_plan_dates SET state = ?, reason = COALESCE(?, reason),"
            " updated_at = ? WHERE plan_id = ? AND due_date = ? AND state = 'working'",
            [final, reason, _now(), *job.key],
        )
        _recarry(state, job.plan.id, job.due)
    job.crash("finish")


def _carry_reason(job: _Job) -> str:
    rows = job.lines("status IN ('skipped', 'refused')")
    if not rows:
        return "nothing was bought, so the money is carried to the next date"
    parts = [
        f"{r['ticker']}: {REASONS.get(r['reason'] or '', r['note'] or 'the order was refused')}"
        for r in rows[:5]
    ]
    return "carried to the next date. " + "; ".join(parts)


# ---- what a date cost, and the broker's own plan ------------------------------------------


def _real_costs(state: SqliteState, actions: PlanActions, plan: PlanRow, today: date) -> None:
    """Read what recent conversions really cost (REQ-LEAD-COST-4). The
    broker reports it after the order, so a later run asks again."""
    rows = state.sql(
        "SELECT due_date FROM invest_plan_dates WHERE plan_id = ? AND conversion_fee IS NULL"
        " AND book IN ('broker_paper', 'real') AND work_date >= ?"
        " AND state NOT IN ('missed', 'skipped')",
        [plan.id, (today - timedelta(days=_COST_DAYS)).isoformat()],
    )
    for r in rows:
        paid = actions.conversion_cost(plan, date.fromisoformat(r["due_date"]))
        if paid is None:
            continue
        with state.transaction():
            state.execute(
                "UPDATE invest_plan_dates SET conversion_fee = ?, updated_at = ?"
                " WHERE plan_id = ? AND due_date = ?",
                [round(paid, 2), _now(), plan.id, r["due_date"]],
            )


def _match_broker_plan(
    state: SqliteState,
    actions: PlanActions,
    plan: PlanRow,
    all_versions: Sequence[Version],
    today: date,
) -> None:
    """Fill in the lists the broker's own recurring plan bought
    (REQ-LEAD-BUY-9). A synced buy belongs to a line when it is of its
    ticker, on a day near the date, and for about its money. Several fills
    of one day are one buy. A buy that fits no line is left alone: it may be
    the person's own."""
    ours = {v.version for v in all_versions if v.terms.broker_plan}
    if not ours:
        return
    rows = state.sql(
        "SELECT l.*, d.version FROM invest_plan_lines l JOIN invest_plan_dates d"
        " ON d.plan_id = l.plan_id AND d.due_date = l.due_date"
        " WHERE l.plan_id = ? AND l.status = 'open' AND d.book = 'own' AND l.due_date >= ?"
        " ORDER BY l.due_date, l.ticker",
        [plan.id, (today - timedelta(days=4 * BROKER_PLAN_DAYS)).isoformat()],
    )
    rows = [r for r in rows if int(r["version"]) in ours]
    if not rows:
        return
    first = date.fromisoformat(rows[0]["due_date"]) - timedelta(days=1)
    used = {
        int(r["broker_trade_id"])
        for r in state.sql(
            "SELECT broker_trade_id FROM invest_plan_lines WHERE broker_trade_id IS NOT NULL"
        )
    }
    buys: dict[tuple[str, date], list[BrokerTrade]] = {}
    for t in actions.broker_trades(plan, first, today):
        buys.setdefault((t.ticker, t.day), []).append(t)
    free = {k: v for k, v in buys.items() if min(t.id for t in v) not in used}
    for r in rows:
        due, money = date.fromisoformat(r["due_date"]), float(r["money"] or 0.0)
        until = due + timedelta(days=BROKER_PLAN_DAYS)
        for (ticker, day), trades in sorted(free.items(), key=lambda kv: kv[0][1]):
            if ticker != r["ticker"] or not due - timedelta(days=1) <= day <= until:
                continue
            shares = sum(t.shares for t in trades)
            paid = sum(t.shares * t.price for t in trades)
            if money <= 0 or abs(paid - money) > BROKER_PLAN_TOLERANCE * money:
                continue
            with state.transaction():
                mark_line(
                    state,
                    plan.id,
                    due,
                    ticker,
                    "changed",
                    shares=shares,
                    price=paid / shares,
                    fee=sum(t.fee for t in trades),
                    counted="new",
                    today=day,
                )
                state.execute(
                    "UPDATE invest_plan_lines SET broker_trade_id = ? WHERE plan_id = ?"
                    " AND due_date = ? AND ticker = ?",
                    [min(t.id for t in trades), plan.id, r["due_date"], ticker],
                )
            del free[ticker, day]
            break


# ---- messages --------------------------------------------------------------------------


def _publish(actions: PlanActions, plan: PlanRow, event: Event) -> bool:
    try:
        actions.publish(event)
    except Exception as exc:  # the date still counts as worked; the list is in the app
        _log.warning("plans.notify.failed", plan_id=plan.id, error=str(exc))
        return False
    return True


#: The lines that say a date buys something: a ticket at a broker, an order
#: that filled on paper, a line still to buy on a list.
_BUYS = {
    ("remind", False): "status = 'open'",
    ("ask", False): "status = 'open'",
    ("auto", False): "status = 'ordered'",
    ("ask", True): "ticket_id IS NOT NULL",
    ("auto", True): "ticket_id IS NOT NULL",
}


def _tell_once(job: _Job, row: Mapping[str, Any]) -> None:
    """One message for a worked date on the person's channels (no amount:
    the details open in the app)."""
    if row["notified_at"] is not None:
        return
    buying = len(job.lines(_BUYS[job.terms.acts, job.book in AT_BROKER]))
    buys: messages.Buys = "none"
    if buying:
        buys = "all" if buying == len(job.lines()) else "some"
    event = messages.due_event(job.plan, job.terms, job.due, book=job.book, buys=buys)
    if _publish(job.actions, job.plan, event):
        job.mark(notified_at=_now())
    job.crash("notify")


def _tell_missed(
    state: SqliteState, actions: PlanActions, plan: PlanRow, missed: Sequence[date]
) -> None:
    if not _publish(actions, plan, messages.missed_event(plan, missed)):
        return
    marks = ",".join("?" for _ in missed)
    with state.transaction():
        state.execute(
            f"UPDATE invest_plan_dates SET notified_at = ? WHERE plan_id = ?"
            f" AND due_date IN ({marks})",
            [_now(), plan.id, *[d.isoformat() for d in missed]],
        )


def _warn_short(
    state: SqliteState,
    actions: PlanActions,
    plan: PlanRow,
    all_versions: Sequence[Version],
    today: date,
) -> None:
    """Say three business days ahead that the money of the next date at the
    broker is not there yet (REQ-LEAD-CASH-4). Once per date: the message
    has one key. A broker that gives no answer is not told as missing money."""
    if plan.status != "active":
        return
    due = next_date(state, plan, all_versions, today)
    if due is None or due <= today or plan.skip_date == due:
        return
    terms = terms_on(plan, all_versions, due)
    book = plan_book(state, plan.portfolio_id, terms)
    if book not in AT_BROKER or today < short_cash_warning_day(ready_day(terms, due, actions)):
        return
    cash = actions.free_cash(plan) if actions.login_ok(plan) else None
    if cash is None:
        return
    carry = carried(state, plan.id, book, before=due)
    if plan_spend(terms.amount, carry=carry, settled_free_cash=cash).short:
        _publish(actions, plan, messages.money_ahead_event(plan, due))


def _repeat(
    state: SqliteState,
    actions: PlanActions,
    plan: PlanRow,
    all_versions: Sequence[Version],
    today: date,
) -> None:
    """Repeat the plan's latest list once when nobody answered it (REQ-LEAD-MSG-3)."""
    rows = state.sql(
        "SELECT d.* FROM invest_plan_dates d WHERE d.plan_id = ? AND d.state != 'skipped'"
        " ORDER BY d.due_date DESC LIMIT 1",
        [plan.id],
    )
    if not rows or rows[0]["state"] != "reminded":
        return
    row = rows[0]
    if row["notified_at"] is None or row["repeated_at"] is not None:
        return
    if today < date.fromisoformat(row["work_date"]) + timedelta(days=REPEAT_AFTER_DAYS):
        return
    lines = state.sql(
        "SELECT status FROM invest_plan_lines WHERE plan_id = ? AND due_date = ?",
        [plan.id, row["due_date"]],
    )
    by_hand = bool(lines) and all(r["status"] in ("open", "skipped") for r in lines)
    untouched = by_hand and any(r["status"] == "open" for r in lines)
    if row["answer"] != "waiting" and not untouched:
        return
    version = next((v for v in all_versions if v.version == row["version"]), None)
    if version is None or version.terms.broker_plan:
        return  # the broker's own plan buys: there is nothing to answer
    due = date.fromisoformat(row["due_date"])
    if _publish(actions, plan, messages.repeat_event(plan, version.terms, due)):
        with state.transaction():
            state.execute(
                "UPDATE invest_plan_dates SET repeated_at = ? WHERE plan_id = ? AND due_date = ?",
                [_now(), plan.id, row["due_date"]],
            )


# ---- marking a reminder list ------------------------------------------------------------


def mark_line(
    state: SqliteState,
    plan_id: str,
    due: date,
    ticker: str,
    mark: LineMark,
    *,
    shares: float | None = None,
    price: float | None = None,
    fee: float | None = None,
    counted: Literal["old", "new"] | None = None,
    today: date | None = None,
) -> dict[str, object]:
    """Mark one line of a reminder list: ``done`` (bought as listed, at the
    price typed), ``changed`` (bought a different number of shares) or
    ``skipped`` (not bought: its money is carried). The entry is the
    person's own record, entered by you, and moves the plan's holdings and
    carry-over (REQ-LEAD-MSG-2).

    When the ticker split after the list was made and the numbers look like
    old shares, :class:`~stonks.plans.splits.SplitQuestion` is raised and
    nothing is stored (REQ-LEAD-PLAN-12). ``counted`` is the person's
    answer: ``old`` numbers are turned into new shares first."""
    rows = state.sql(
        "SELECT l.*, d.book FROM invest_plan_lines l JOIN invest_plan_dates d"
        " ON d.plan_id = l.plan_id AND d.due_date = l.due_date"
        " WHERE l.plan_id = ? AND l.due_date = ? AND l.ticker = ?",
        [plan_id, due.isoformat(), ticker],
    )
    if not rows:
        raise LookupError(f"no line {ticker} on {due.isoformat()}")
    line = dict(rows[0])
    if line["book"] != "own":
        raise ValueError("Stonks worked this line, so it cannot be marked by hand")
    if mark == "skipped":
        values: list[object] = [None, None, None]
    else:
        if price is None or price <= 0:
            raise ValueError("type the price you paid")
        if fee is not None and fee < 0:
            raise ValueError("a fee is never negative")
        if counted is None:
            question = looks_old(line, shares=shares, price=price)
            if question is not None:
                raise question
        if shares is None and mark == "done":
            old = counted == "old" and line["listed_shares"]
            shares = float(line["listed_shares"] if old else line["shares"])
        if shares is None or shares <= 0:
            raise ValueError("type how many shares you bought")
        if counted == "old":
            factor = float(line["split_factor"] or 1.0)
            shares, price = shares * factor, price / factor
        values = [round(float(shares), 8), float(price), float(fee or 0.0)]
    now = _now()
    basis, factor = line["basis_date"], line["split_factor"]
    if mark != "skipped":  # what was typed counts from today, in today's shares
        basis, factor = (today or SYSTEM_CLOCK.now().date()).isoformat(), 1.0
    with state.transaction():
        state.execute(
            "UPDATE invest_plan_lines SET status = ?, entered_shares = ?, entered_price = ?,"
            " entered_fee = ?, entered_at = ?, basis_date = ?, split_factor = ?, updated_at = ?"
            " WHERE plan_id = ? AND due_date = ? AND ticker = ?",
            [mark, *values, now, basis, factor, now, plan_id, due.isoformat(), ticker],
        )
        _recarry(state, plan_id, due)
    return dict(
        state.sql(
            "SELECT * FROM invest_plan_lines WHERE plan_id = ? AND due_date = ? AND ticker = ?",
            [plan_id, due.isoformat(), ticker],
        )[0]
    )
