"""Working a plan's due dates (REQ-LEAD-PLAN-2, -4 to -6, REQ-LEAD-MSG-1, -2).

The ``plans`` scheduler job calls :func:`run_plans` once a trading day,
after the closes are in and before the trading run. For every plan that
has not ended it looks at each due date up to today:

1. **Not ready yet.** A due date on a closed day waits for the next open
   day of each ticker's exchange (:func:`ready_day`).
2. **Paused or skipped.** A date of a paused plan, and the one date the
   person chose to skip, ends ``skipped`` with the reason.
   So does a date that was claimed and had not started when the plan was
   paused. A date of a paused or archived portfolio ends ``skipped`` too,
   and a person whose account is off has no date worked.
3. **Too late.** When more than :data:`CATCH_UP_TRADING_DAYS` trading days
   have passed since the date was ready (Stonks was off, or the date could
   not be started), it ends ``missed`` and the person is told. They can
   still buy it with one tap (:func:`catch_up`). When several dates are open, only the latest is
   worked and the older ones end ``missed``: an amount is never doubled
   without a tap.
4. **Worked.** Otherwise the date is worked, in steps that each leave a
   mark in ``invest_plan_dates`` and ``invest_plan_lines``:

   - ``claim``: the date's row is inserted. Its primary key (plan, date)
     makes a date worked at most once. A second run finds the row and
     continues from the first step without its mark.
   - ``deposit`` (simulated portfolio): the amount is recorded once
     through :meth:`PlanActions.deposit`, which finds a deposit it already
     made instead of making a second one.
   - ``lines``: the list of the date (:mod:`stonks.plans.sizing`).
   - ``orders`` (simulated mix): each line is bought once, by an order
     whose client id is fixed by the plan, the date and the ticker. An
     order that only has to wait (:class:`PlanWaits`) leaves its line open
     for the next run. A refused one carries its money.
   - ``notify``: one message on the person's channels.
   - ``finish``: the date's final state and what it carries.

A plan on a followed strategy only adds money for the strategy to invest
(REQ-LEAD-PLAN-9): it deposits, or reminds, and never buys.

What the person marks on a reminder list (:func:`mark_line`) is their own
record, labelled entered by you. It sets the plan's holdings and carry-over
for the next date and is never a Stonks fill.

Every step stays inside one plan: a plan that fails is logged and counted,
and the next one is worked (P49).
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Literal, Protocol

from stonks.core.clock import SYSTEM_CLOCK, iso_now
from stonks.insights.flows import plan_actor
from stonks.logging import get_logger
from stonks.notify.events import Audience, Event
from stonks.plans.schedule import due_dates, next_due, open_day, trading_days_after
from stonks.plans.sizing import REASONS, size_lines
from stonks.plans.terms import MixTarget, PlanTerms
from stonks.scheduling.calendar import MarketCalendar
from stonks.store.state import SqliteState

__all__ = [
    "CATCH_UP_TRADING_DAYS",
    "Fill",
    "PlanActions",
    "PlanRow",
    "PlanStopped",
    "PlanWaits",
    "RunSummary",
    "Splits",
    "Version",
    "carried",
    "catch_up",
    "deposit_note",
    "holdings",
    "load_plan",
    "mark_line",
    "next_date",
    "plan_client_key",
    "ready_day",
    "run_plans",
    "scheduled_dates",
    "terms_on",
    "versions",
]

_log = get_logger("stonks.plans.runner")

#: A date worked at most this many trading days late; later it is missed.
CATCH_UP_TRADING_DAYS = 5

DateState = Literal["working", "bought", "reminded", "carried", "skipped", "missed"]
LineMark = Literal["done", "changed", "skipped"]

#: A due date without a row is still the next one to be worked for this many
#: days: a closed day moves it, and a stop of Stonks is caught up.
_PENDING_DAYS = 10

PAUSED = "the plan was paused"
#: Its owner paused or archived the portfolio (REQ-ACCT-PF-5).
PORTFOLIO_OFF = {
    "paused": "the portfolio is paused",
    "archived": "the portfolio is archived",
}
SKIPPED = "you skipped this date"
LATER_WORKED = "a later date was worked, and two dates are never bought at once"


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


#: Splits per ticker: the first day in new shares, and new shares per old one.
Splits = Mapping[str, Sequence[tuple[date, float]]]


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
    """What one plan order did on a simulated portfolio."""

    status: Literal["filled", "refused"]
    client_id: str | None
    shares: float = 0.0
    #: In the plan's currency; ``None`` when no rate gives it.
    price: float | None = None
    reason: str | None = None


class PlanActions(Protocol):
    """What working a date needs from the rest of Stonks. The app gives
    the real one (:mod:`stonks.app.plans`), tests a fake."""

    def prices(
        self, tickers: Sequence[str], day: date, currency: str
    ) -> Mapping[str, tuple[float, date]]:
        """The latest close on or before ``day`` in ``currency`` and its
        date, per ticker. A ticker with no close or no rate is left out."""
        ...

    def splits(self, tickers: Sequence[str]) -> Splits:
        """Every known split per ticker: its first day and how many new
        shares one old share became."""
        ...

    def deposit(self, plan: PlanRow, due: date, amount: float, day: date) -> int:
        """Record the date's deposit on the simulated portfolio and return its
        id. A second call for the same plan and date returns the first id.
        :class:`PlanWaits` when it has to wait."""
        ...

    def buy(self, plan: PlanRow, due: date, ticker: str, shares: float, day: date) -> Fill:
        """Buy ``shares`` on the simulated portfolio. A second call for the
        same plan, date and ticker returns the first order.
        :class:`PlanWaits` when it has to wait, any other error refuses it."""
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


def carried(state: SqliteState, plan_id: str, before: date | None = None) -> float:
    """The money the plan carries into a date: everything its finished dates
    before ``before`` put in, less what was bought and less the lines still
    waiting for the person's mark. Counted over all dates, so a line marked
    skipped late still carries its money to the next worked date."""
    sql = "SELECT * FROM invest_plan_dates WHERE plan_id = ? AND state != 'working'"
    params: list[object] = [plan_id]
    if before is not None:
        sql += " AND due_date < ?"
        params.append(before.isoformat())
    total = 0.0
    for row in state.sql(sql, params):
        total += _net(state, dict(row))
    return round(max(0.0, total), 2)


def _net(state: SqliteState, row: Mapping[str, object]) -> float:
    """What one finished date leaves of its own amount: the amount, less
    what it bought and less its lines still waiting for a mark."""
    amount = float(row["amount"] or 0.0)  # type: ignore[arg-type]
    if row["state"] in ("skipped", "missed"):
        return 0.0
    lines = state.sql(
        "SELECT * FROM invest_plan_lines WHERE plan_id = ? AND due_date = ?",
        [row["plan_id"], row["due_date"]],
    )
    if not lines:
        # a strategy plan: the money went in for the strategy, or the person
        # was reminded to add it at their broker
        return 0.0 if row["state"] in ("bought", "reminded") else amount
    out = 0.0
    for line in lines:
        status = line["status"]
        if status == "ordered":
            # a fill whose price is not known in the plan's currency still
            # spent its money: about what the list said
            paid = line["fill_price"] if line["fill_price"] is not None else line["price"]
            out += float(line["filled_shares"] or 0.0) * float(paid or 0.0)
        elif status in ("done", "changed"):
            out += float(line["entered_shares"] or 0.0) * float(line["entered_price"] or 0.0)
            out += float(line["entered_fee"] or 0.0)
        elif status == "open":
            out += float(line["money"] or 0.0)
    return amount - out


def holdings(
    state: SqliteState, plan_id: str, splits: Splits | None = None, day: date | None = None
) -> dict[str, float]:
    """What the plan bought so far: filled orders, and what the person marked
    as bought on their lists. With ``splits`` the shares are in ``day``'s
    share basis, as its closes are: a split after a date was worked scales
    what that date bought. Without it a 10 for 1 split would look like a
    tenth of the holding, and every later date would buy that ticker."""
    rows = state.sql(
        "SELECT l.ticker, COALESCE(d.work_date, l.due_date) AS bought_on,"
        " COALESCE(l.filled_shares, 0) + CASE WHEN l.status IN ('done', 'changed')"
        " THEN COALESCE(l.entered_shares, 0) ELSE 0 END AS shares"
        " FROM invest_plan_lines l JOIN invest_plan_dates d"
        " ON d.plan_id = l.plan_id AND d.due_date = l.due_date"
        " WHERE l.plan_id = ? ORDER BY l.ticker, l.due_date",
        [plan_id],
    )
    out: dict[str, float] = {}
    for r in rows:
        shares = float(r["shares"] or 0.0)
        if shares <= 0:
            continue
        bought_on = date.fromisoformat(r["bought_on"])
        for ex_date, ratio in (splits or {}).get(r["ticker"], ()):
            if bought_on < ex_date and (day is None or ex_date <= day):
                shares *= ratio
        out[r["ticker"]] = out.get(r["ticker"], 0.0) + shares
    return out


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
                " WHERE p.status != 'ended' AND u.status = 'active'"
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
    if plan.status == "ended":
        return
    all_versions = versions(state, plan_id)
    off = _portfolio_off(state, plan.portfolio_id)
    open_dates: list[tuple[date, Version, date]] = []
    missed: list[date] = []
    for due, version in scheduled_dates(all_versions, today):
        row = _date_row(state, plan_id, due)
        if row is not None and row["state"] != "working":
            continue
        if row is not None:  # a run stopped half way: finish it
            if not _started(state, plan_id, due, row):
                ready = ready_day(version.terms, due, actions)
                late = trading_days_after(_main_calendar(version.terms, actions), ready, today)
                if late > CATCH_UP_TRADING_DAYS or off:
                    reason = off or _not_started(late)
                    _give_up(state, plan_id, due, "missed", reason)
                    summary.missed += 1
                    missed.append(due)
                    continue
                if plan.status == "paused":
                    _give_up(state, plan_id, due, "skipped", PAUSED)
                    summary.skipped += 1
                    continue
            _work(state, actions, plan, version, due, today, int(row["late_days"] or 0), crash)
            summary.worked += 1
            _count(summary, state, plan_id, due)
            continue
        ready = ready_day(version.terms, due, actions)
        if ready > today:
            summary.waiting += 1
            continue
        open_dates.append((due, version, ready))
    candidates: list[tuple[date, Version, int]] = []
    for due, version, ready in open_dates:
        if plan.status == "paused":
            _close(state, plan, version, due, today, "skipped", PAUSED)
            summary.skipped += 1
        elif off:
            _close(state, plan, version, due, today, "skipped", off)
            summary.skipped += 1
        elif plan.skip_date == due:
            _close(state, plan, version, due, today, "skipped", SKIPPED)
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
        *older, (due, version, late) = candidates
        worked = late <= CATCH_UP_TRADING_DAYS
        for old_due, old_version, old_late in older:
            too_late = old_late > CATCH_UP_TRADING_DAYS
            reason = _late(old_late) if too_late or not worked else LATER_WORKED
            _close(state, plan, old_version, old_due, today, "missed", reason)
            summary.missed += 1
            missed.append(old_due)
        if worked:
            _claim(state, plan, version, due, today, late)
            crash("claim")
            _work(state, actions, plan, version, due, today, late, crash)
            summary.worked += 1
            _count(summary, state, plan_id, due)
        else:
            _close(state, plan, version, due, today, "missed", _late(late))
            summary.missed += 1
            missed.append(due)
    if missed:
        _tell_missed(state, actions, plan, missed)


def _portfolio_off(state: SqliteState, portfolio_id: str) -> str | None:
    """Why the portfolio takes no money now, or ``None`` while it is active."""
    rows = state.sql("SELECT status FROM portfolios WHERE id = ?", [portfolio_id])
    status = str(rows[0]["status"]) if rows else "active"
    return None if status == "active" else PORTFOLIO_OFF.get(status, PORTFOLIO_OFF["paused"])


def _started(state: SqliteState, plan_id: str, due: date, row: Mapping[str, Any]) -> bool:
    """Whether a date being worked did something already: its deposit is in
    (marked on the row or not) or its list is written."""
    if row["deposit_flow_id"] is not None:
        return True
    key = [plan_id, due.isoformat()]
    if state.sql("SELECT 1 FROM invest_plan_lines WHERE plan_id = ? AND due_date = ? LIMIT 1", key):
        return True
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


def catch_up(state: SqliteState, actions: PlanActions, plan_id: str, due: date, today: date) -> str:
    """Work a missed date because the person tapped it: once, and only a
    date that was missed. Returns the date's final state. When it cannot
    start now it stays missed, so the person can tap it again."""
    plan = load_plan(state, plan_id)
    if plan.status == "ended":
        raise ValueError("the plan has ended")
    if off := _portfolio_off(state, plan.portfolio_id):
        raise ValueError(off)
    row = _date_row(state, plan_id, due)
    if row is None or row["state"] not in ("missed", "working"):
        raise ValueError("only a missed date can be bought later")
    version = next(v for d, v in scheduled_dates(versions(state, plan_id), due) if d == due)
    if row["state"] == "missed":
        with state.transaction():
            cur = state.execute(
                "UPDATE invest_plan_dates SET state = 'working', reason = NULL, work_date = ?,"
                " carried_in = ?, amount = ?, updated_at = ?"
                " WHERE plan_id = ? AND due_date = ? AND state = 'missed'",
                [
                    today.isoformat(),
                    carried(state, plan_id),
                    version.terms.amount,
                    _now(),
                    plan_id,
                    due.isoformat(),
                ],
            )
            if cur.rowcount != 1:
                raise ValueError("the date is being worked already")
    try:
        _work(state, actions, plan, version, due, today, int(row["late_days"] or 0), _no_crash)
    except Exception:
        left = _date_row(state, plan_id, due)
        if row["state"] == "missed" and left and not _started(state, plan_id, due, left):
            _give_up(state, plan_id, due, "missed", row["reason"])
        raise
    final = _date_row(state, plan_id, due)
    return str(final["state"]) if final else "working"


# ---- steps -----------------------------------------------------------------------------


def _claim(
    state: SqliteState, plan: PlanRow, version: Version, due: date, today: date, late: int
) -> None:
    now = _now()
    with state.transaction():
        state.execute(
            "INSERT INTO invest_plan_dates (plan_id, due_date, owner_id, version, state,"
            " work_date, late_days, amount, carried_in, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, 'working', ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT (plan_id, due_date) DO NOTHING",
            [
                plan.id,
                due.isoformat(),
                plan.owner_id,
                version.version,
                today.isoformat(),
                late,
                version.terms.amount,
                carried(state, plan.id, before=due),
                now,
                now,
            ],
        )


def _close(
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
    keep = carried(state, plan.id, before=due)
    with state.transaction():
        state.execute(
            "INSERT INTO invest_plan_dates (plan_id, due_date, owner_id, version, state, reason,"
            " work_date, amount, carried_in, carried_out, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?)"
            " ON CONFLICT (plan_id, due_date) DO NOTHING",
            [
                plan.id,
                due.isoformat(),
                plan.owner_id,
                version.version,
                final,
                reason,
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
    late: int,
    crash: Crash,
) -> None:
    terms = version.terms
    row = _date_row(state, plan.id, due)
    assert row is not None and row["state"] == "working"
    money = float(row["amount"] or 0.0) + float(row["carried_in"] or 0.0)
    simulated = terms.runs_as == "simulated"
    if simulated and row["deposit_flow_id"] is None:
        flow_id = actions.deposit(plan, due, terms.amount, today)
        crash("deposit")
        with state.transaction():
            state.execute(
                "UPDATE invest_plan_dates SET deposit_flow_id = ?, updated_at = ?"
                " WHERE plan_id = ? AND due_date = ?",
                [flow_id, _now(), plan.id, due.isoformat()],
            )
        crash("deposit-marked")
    if isinstance(terms.target, MixTarget):
        _lines(state, actions, plan, terms.target, due, today, money, terms.currency)
        crash("lines")
        if simulated:
            _orders(state, actions, plan, due, today, crash)
    if row["notified_at"] is None:
        _tell_due(state, actions, plan, terms, due)
        crash("notify")
    _finish(state, plan.id, due, terms)
    crash("finish")


def _lines(
    state: SqliteState,
    actions: PlanActions,
    plan: PlanRow,
    target: MixTarget,
    due: date,
    today: date,
    money: float,
    currency: str,
) -> None:
    if state.sql(
        "SELECT 1 FROM invest_plan_lines WHERE plan_id = ? AND due_date = ? LIMIT 1",
        [plan.id, due.isoformat()],
    ):
        return  # the list of this date is written already
    quotes = actions.prices(list(target.weights), today, currency)
    sizing = size_lines(
        money,
        target.weights,
        {t: q[0] for t, q in quotes.items()},
        holdings(state, plan.id, actions.splits(list(target.weights)), today),
    )
    now = _now()
    with state.transaction():
        for line in sizing.lines:
            quote = quotes.get(line.ticker)
            state.execute(
                "INSERT INTO invest_plan_lines (plan_id, due_date, owner_id, ticker, trade_date,"
                " shares, money, price, price_date, reason, status, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
                " ON CONFLICT (plan_id, due_date, ticker) DO NOTHING",
                [
                    plan.id,
                    due.isoformat(),
                    plan.owner_id,
                    line.ticker,
                    open_day(due, actions.calendar(line.ticker)).isoformat(),
                    line.shares,
                    line.money,
                    line.price,
                    quote[1].isoformat() if quote else None,
                    line.reason,
                    "open" if line.shares > 0 else "skipped",
                    now,
                    now,
                ],
            )


def _orders(
    state: SqliteState,
    actions: PlanActions,
    plan: PlanRow,
    due: date,
    today: date,
    crash: Crash,
) -> None:
    rows = state.sql(
        "SELECT ticker, shares FROM invest_plan_lines WHERE plan_id = ? AND due_date = ?"
        " AND status = 'open' AND shares > 0 ORDER BY ticker",
        [plan.id, due.isoformat()],
    )
    for r in rows:
        try:
            fill = actions.buy(plan, due, r["ticker"], float(r["shares"]), today)
        except PlanWaits:
            raise  # the line stays open, and the next run buys it
        except Exception as exc:  # a refused order carries its money
            fill = Fill(status="refused", client_id=None, reason=str(exc)[:300])
        crash(f"order:{r['ticker']}")
        with state.transaction():
            state.execute(
                "UPDATE invest_plan_lines SET status = ?, order_client_id = ?, filled_shares = ?,"
                " fill_price = ?, note = ?, updated_at = ?"
                " WHERE plan_id = ? AND due_date = ? AND ticker = ?",
                [
                    "ordered" if fill.status == "filled" else "refused",
                    fill.client_id,
                    fill.shares if fill.status == "filled" else None,
                    fill.price,
                    fill.reason,
                    _now(),
                    plan.id,
                    due.isoformat(),
                    r["ticker"],
                ],
            )
        crash(f"order-marked:{r['ticker']}")


def date_carry(state: SqliteState, plan_id: str, due: date) -> float:
    """What the plan carries after ``due``: its money less what was bought,
    by Stonks on a simulated portfolio or by the person on a list. An
    unanswered line carries nothing until it is marked, so the next date
    never doubles an amount without the person's tap."""
    return carried(state, plan_id, before=date.fromordinal(due.toordinal() + 1))


def _recarry(state: SqliteState, plan_id: str, since: date) -> None:
    """Write again what each finished date from ``since`` on carries."""
    rows = state.sql(
        "SELECT due_date FROM invest_plan_dates WHERE plan_id = ? AND due_date >= ?"
        " AND state != 'working' ORDER BY due_date",
        [plan_id, since.isoformat()],
    )
    for r in rows:
        day = date.fromisoformat(r["due_date"])
        state.execute(
            "UPDATE invest_plan_dates SET carried_out = ?, updated_at = ?"
            " WHERE plan_id = ? AND due_date = ?",
            [date_carry(state, plan_id, day), _now(), plan_id, r["due_date"]],
        )


def _finish(state: SqliteState, plan_id: str, due: date, terms: PlanTerms) -> None:
    lines = state.sql(
        "SELECT status FROM invest_plan_lines WHERE plan_id = ? AND due_date = ?",
        [plan_id, due.isoformat()],
    )
    statuses = [r["status"] for r in lines]
    reason: str | None = None
    final: DateState
    if terms.runs_as == "remind":
        final = "reminded"
        if isinstance(terms.target, MixTarget) and statuses and "open" not in statuses:
            final, reason = "carried", _carry_reason(state, plan_id, due)
    elif isinstance(terms.target, MixTarget):
        if "ordered" in statuses:
            final = "bought"
        else:
            final, reason = "carried", _carry_reason(state, plan_id, due)
    else:
        final = "bought"
        reason = f"the money went in for {terms.target.strategy_id} to invest at its next run"
    with state.transaction():
        state.execute(
            "UPDATE invest_plan_dates SET state = ?, reason = COALESCE(?, reason),"
            " updated_at = ? WHERE plan_id = ? AND due_date = ? AND state = 'working'",
            [final, reason, _now(), plan_id, due.isoformat()],
        )
        _recarry(state, plan_id, due)


def _carry_reason(state: SqliteState, plan_id: str, due: date) -> str:
    rows = state.sql(
        "SELECT ticker, reason, note FROM invest_plan_lines WHERE plan_id = ? AND due_date = ?"
        " AND status IN ('skipped', 'refused') ORDER BY ticker",
        [plan_id, due.isoformat()],
    )
    if not rows:
        return "nothing was bought, so the money is carried to the next date"
    parts = [
        f"{r['ticker']}: {REASONS.get(r['reason'] or '', r['note'] or 'the order was refused')}"
        for r in rows[:5]
    ]
    return "carried to the next date. " + "; ".join(parts)


# ---- messages --------------------------------------------------------------------------


def _tell_due(
    state: SqliteState, actions: PlanActions, plan: PlanRow, terms: PlanTerms, due: date
) -> None:
    """One message for a worked date on the person's channels (no amount:
    the details open in the app)."""
    if terms.runs_as == "remind":
        if isinstance(terms.target, MixTarget):
            title = f"Plan due: {plan.label}"
            body = (
                f"Your list for {due.isoformat()} is ready. Open it to see what to buy and"
                " mark each line done, changed or skipped."
            )
        else:
            title = f"Plan due: {plan.label}"
            body = (
                f"The date {due.isoformat()} has come. Add the money to the portfolio at your"
                f" broker for {terms.target.strategy_id} to invest."
            )
        event = Event(
            category="order",
            title=title,
            body=body,
            audience=Audience.users(plan.owner_id),
            dedupe_key=f"plan:{plan.id}:{due.isoformat()}",
            deep_link=f"/plans/{plan.id}?date={due.isoformat()}",
            level="info",
            urgency="normal",
        )
    else:
        event = Event(
            category="order",
            title=f"Plan worked: {plan.label}",
            body=_worked_text(state, plan.id, terms, due),
            audience=Audience.owner_of(plan.portfolio_id),
            dedupe_key=f"plan:{plan.id}:{due.isoformat()}",
            deep_link=f"/plans/{plan.id}?date={due.isoformat()}",
            level="info",
            urgency="low",
        )
    try:
        actions.publish(event)
    except Exception as exc:  # the date still counts as worked; the list is in the app
        _log.warning("plans.notify.failed", plan_id=plan.id, due=due.isoformat(), error=str(exc))
        return
    with state.transaction():
        state.execute(
            "UPDATE invest_plan_dates SET notified_at = ? WHERE plan_id = ? AND due_date = ?",
            [_now(), plan.id, due.isoformat()],
        )


def _worked_text(state: SqliteState, plan_id: str, terms: PlanTerms, due: date) -> str:
    """What a date did on a simulated portfolio, as it really went."""
    day = due.isoformat()
    if not isinstance(terms.target, MixTarget):
        return f"The deposit of {day} is in, for {terms.target.strategy_id} to invest."
    rows = state.sql(
        "SELECT status FROM invest_plan_lines WHERE plan_id = ? AND due_date = ?",
        [plan_id, day],
    )
    statuses = {r["status"] for r in rows}
    if "ordered" not in statuses:
        return (
            f"The deposit of {day} is in, but nothing was bought. The money is carried to the"
            " next date. Open the plan to see why."
        )
    if statuses != {"ordered"}:
        return (
            f"The deposit of {day} is in and some of the mix was bought. The rest of the money"
            " is carried to the next date. Open the plan to see why."
        )
    return f"The deposit and the buys of {day} are on the portfolio."


def _tell_missed(
    state: SqliteState, actions: PlanActions, plan: PlanRow, missed: Sequence[date]
) -> None:
    days = ", ".join(d.isoformat() for d in missed[:5])
    event = Event(
        category="order",
        title=f"Plan date missed: {plan.label}",
        body=(
            f"Nothing was bought for {days}. Open the plan to see why, and buy a missed"
            " date there if you still want it."
        ),
        audience=Audience.users(plan.owner_id),
        dedupe_key=f"plan:{plan.id}:missed:{missed[-1].isoformat()}",
        deep_link=f"/plans/{plan.id}?date={missed[-1].isoformat()}",
        level="warning",
        urgency="normal",
    )
    try:
        actions.publish(event)
    except Exception as exc:
        _log.warning("plans.notify.failed", plan_id=plan.id, error=str(exc))
        return
    marks = ",".join("?" for _ in missed)
    with state.transaction():
        state.execute(
            f"UPDATE invest_plan_dates SET notified_at = ? WHERE plan_id = ?"
            f" AND due_date IN ({marks})",
            [_now(), plan.id, *[d.isoformat() for d in missed]],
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
) -> dict[str, object]:
    """Mark one line of a reminder list: ``done`` (bought as listed, at the
    price typed), ``changed`` (bought a different number of shares) or
    ``skipped`` (not bought: its money is carried). The entry is the
    person's own record, entered by you, and moves the plan's holdings and
    carry-over (REQ-LEAD-MSG-2)."""
    rows = state.sql(
        "SELECT l.*, d.deposit_flow_id FROM invest_plan_lines l JOIN invest_plan_dates d"
        " ON d.plan_id = l.plan_id AND d.due_date = l.due_date"
        " WHERE l.plan_id = ? AND l.due_date = ? AND l.ticker = ?",
        [plan_id, due.isoformat(), ticker],
    )
    if not rows:
        raise LookupError(f"no line {ticker} on {due.isoformat()}")
    line = rows[0]
    if line["status"] in ("ordered", "refused") or line["deposit_flow_id"] is not None:
        raise ValueError("this line was worked on a simulated portfolio and cannot be marked")
    if mark == "skipped":
        values: list[object] = [None, None, None]
    else:
        if price is None or price <= 0:
            raise ValueError("type the price you paid")
        if fee is not None and fee < 0:
            raise ValueError("a fee is never negative")
        if mark == "done":
            shares = float(line["shares"]) if shares is None else shares
        if shares is None or shares <= 0:
            raise ValueError("type how many shares you bought")
        values = [float(shares), float(price), float(fee or 0.0)]
    now = _now()
    with state.transaction():
        state.execute(
            "UPDATE invest_plan_lines SET status = ?, entered_shares = ?, entered_price = ?,"
            " entered_fee = ?, entered_at = ?, updated_at = ?"
            " WHERE plan_id = ? AND due_date = ? AND ticker = ?",
            [mark, *values, now, now, plan_id, due.isoformat(), ticker],
        )
        _recarry(state, plan_id, due)
    return dict(
        state.sql(
            "SELECT * FROM invest_plan_lines WHERE plan_id = ? AND due_date = ? AND ticker = ?",
            [plan_id, due.isoformat(), ticker],
        )[0]
    )


def terms_json(terms: PlanTerms) -> str:
    return json.dumps(json.loads(terms.to_json()), sort_keys=True)
