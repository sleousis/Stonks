"""The ``options_strategies`` job: one day of every running options strategy
(REQ-LEAD-OPT-1).

It runs after the day's option chains are stored. On a **paper** portfolio
one pass is a whole broker day:

1. yesterday's approved tickets go through the live submit path
   (``production.submit``: the reconcile gate, halts, combos as one order)
   to the paper broker, which fills them on today's chain;
2. the options run of the live path (``run.py``) books assignments and
   expiries, plans expiry closes, asks the strategy, and writes today's
   orders as tickets through the same pricing, gate, risk rules and
   preview. The system approves them;
3. the book is stored as a portfolio snapshot and the day is recorded.

On a **broker** portfolio only the strategy's own orders are planned, with
the broker's live quotes. Its tickets wait for the trader and
``live_submit`` sends them. The evidence, the documents and the live gate
are checked first.

A day counts as paper evidence only when every underlying had real stored
quotes. A day without them is recorded as such, and settles what expired.
Only a closed session since the strategy started is a day: a run by hand at
noon does not use the day up, and past days cannot be run in a row to make
up a month of evidence.

A **stopped** strategy opens nothing more. A real account's expiry closes
stay with the ``options_live`` job. A paper portfolio has no other keeper,
so :func:`day_runs` keeps it in this job until its last option is closed,
and none of those days is evidence.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any, Literal

from stonks.core.clock import SYSTEM_CLOCK, Clock
from stonks.core.protocols import Broker
from stonks.ingest.redact import format_exception
from stonks.logging import get_logger
from stonks.options.live.book import replay, split_since
from stonks.options.live.decide import StrategyDay
from stonks.options.live.paper import PaperOptionBroker
from stonks.options.live.run import PortfolioOptionsRun, run_options_live
from stonks.options.live.settings import OptionsLiveSettings
from stonks.options.live.strategy_runs import (
    OptionStrategyRun,
    RunDay,
    is_paper_book,
    list_runs,
    record_day,
    run_days,
    stop_run,
)
from stonks.production.live.settings import LiveSettings
from stonks.store.state import SqliteState

if TYPE_CHECKING:  # pragma: no cover
    from stonks.store.lake import DuckDBLake

_log = get_logger("stonks.options.live.strategies")

ACTOR = "system:options"


@dataclass(frozen=True)
class StrategyOutcome:
    run_id: str
    portfolio_id: str
    strategy: str
    status: Literal["ok", "no_quotes", "synthetic", "error", "skipped", "stopped"]
    reason: str | None = None
    filled: int = 0
    tickets: int = 0
    #: Order id -> why it was not asked for.
    dropped: Mapping[str, str] = field(default_factory=dict[str, str])
    error_detail: str | None = None

    def detail(self) -> dict[str, Any]:
        return {
            "portfolio_id": self.portfolio_id,
            "strategy": self.strategy,
            "status": self.status,
            "reason": self.reason,
            "filled": self.filled,
            "tickets": self.tickets,
            "dropped": dict(self.dropped),
            **({"error_detail": self.error_detail} if self.error_detail else {}),
        }


@dataclass(frozen=True)
class _Job:
    state: SqliteState
    lake: DuckDBLake
    open_broker: Callable[[str], Broker]
    settings: OptionsLiveSettings
    live: LiveSettings
    risk: Any
    as_of: date
    clock: Clock
    publish: Callable[[Any], object] | None
    default_cash: float
    withholding: float


def run_option_strategies(
    state: SqliteState,
    lake: DuckDBLake,
    open_broker: Callable[[str], Broker],
    *,
    settings: OptionsLiveSettings,
    live: LiveSettings | None = None,
    risk: Any = None,
    as_of: date,
    default_cash: float = 100_000.0,
    withholding: float = 0.0,
    clock: Clock = SYSTEM_CLOCK,
    publish: Callable[[Any], object] | None = None,
) -> list[StrategyOutcome]:
    """One day of every running strategy of an active portfolio. Never
    raises for one of them."""
    job = _Job(
        state,
        lake,
        open_broker,
        settings,
        live or LiveSettings(),
        risk,
        as_of,
        clock,
        publish,
        default_cash,
        withholding,
    )
    out: list[StrategyOutcome] = []
    closed = _not_closed(job)
    for run in day_runs(state):
        rows = state.sql(
            "SELECT p.base_currency, p.initial_cash FROM portfolios p"
            " JOIN users u ON u.id = p.owner_id"
            " WHERE p.id = ? AND p.status = 'active' AND u.status = 'active'",
            [run.portfolio_id],
        )
        if not rows:
            continue
        why = closed
        if why is None and as_of < date.fromisoformat(run.started_at[:10]):
            why = f"{as_of} is before the strategy started"
        if why is not None:
            out.append(StrategyOutcome(run.id, run.portfolio_id, run.strategy, "skipped", why))
            continue
        out.append(_one(job, run, rows[0]))
    return out


def day_runs(state: SqliteState) -> list[OptionStrategyRun]:
    """The strategies with a day to do, oldest first: every running one, and
    a stopped one on paper while its portfolio still holds options. One the
    system stopped at a split has none: its options cannot be followed."""
    every = list_runs(state)
    out = [r for r in every if r.running]
    looked_at = {r.portfolio_id for r in out}
    for run in every:  # newest first: the last one of a portfolio keeps its book
        if run.portfolio_id in looked_at:
            continue
        looked_at.add(run.portfolio_id)
        if run.stopped_by == ACTOR:
            continue
        if is_paper_book(state, run.portfolio_id) and replay(state, run.portfolio_id, 0.0).options:
            out.append(run)
    return sorted(out, key=lambda r: r.started_at)


def last_session(live: LiveSettings, clock: Clock) -> date:
    """The newest US session that has closed."""
    from stonks.scheduling.calendar import get_calendar

    return get_calendar(live.submit.calendar).last_closed(clock.now()).date


def _not_closed(job: _Job) -> str | None:
    """Why ``as_of`` is no day to run, or ``None`` for a closed session."""
    from stonks.scheduling.calendar import get_calendar

    session = get_calendar(job.live.submit.calendar).session(job.as_of)
    if session is None:
        return f"the US market was closed on {job.as_of}"
    if job.clock.now() < session.close:
        return f"the US market has not closed yet on {job.as_of}"
    return None


def _one(job: _Job, run: OptionStrategyRun, portfolio: Any) -> StrategyOutcome:
    days = run_days(job.state, run.id)
    if days and days[-1].as_of >= job.as_of:
        return StrategyOutcome(
            run.id, run.portfolio_id, run.strategy, "skipped", f"{days[-1].as_of} is already done"
        )
    paper = is_paper_book(job.state, run.portfolio_id)
    try:
        day = StrategyDay.load(
            job.lake,
            run,
            job.as_of,
            paper=paper,
            base_currency=portfolio["base_currency"],
            held=_held_underlyings(job.state, run.portfolio_id) if paper else (),
        )
        if paper:
            own = portfolio["initial_cash"]
            cash = job.default_cash if own is None else float(own)
            return _paper_day(job, run, day, cash, days)
        return _real_day(job, run, day)
    except Exception as exc:
        _log.warning("options.strategy.failed", run_id=run.id, error=str(exc))
        reason = "The day stopped because of a problem on our side."
        record_day(
            job.state,
            run.id,
            RunDay(job.as_of, "error", detail={"reason": reason}),
            clock=job.clock,
        )
        return StrategyOutcome(
            run.id,
            run.portfolio_id,
            run.strategy,
            "error",
            reason,
            error_detail=format_exception(exc),
        )


def _held_underlyings(state: SqliteState, portfolio_id: str) -> list[str]:
    ledger = replay(state, portfolio_id, 0.0)
    names = {c.underlying for k, c in ledger.contracts.items() if k in ledger.options}
    return sorted(names | set(ledger.shares))


# ---- paper ----------------------------------------------------------------------------


def _paper_day(
    job: _Job, run: OptionStrategyRun, day: StrategyDay, cash: float, days: list[RunDay]
) -> StrategyOutcome:
    from stonks.production.submit import submit_tickets

    state, pid = job.state, run.portfolio_id
    broker = PaperOptionBroker(
        state,
        pid,
        initial_cash=cash,
        data=day.data,
        as_of=job.as_of,
        withholding=job.withholding,
    )
    since = days[-1].as_of if days else date.fromisoformat(run.started_at[:10])
    split = split_since(day.data.actions, broker.ledger(), since, job.as_of)
    if split is not None and not run.running:
        why = f"{split} split, and a paper book cannot follow its options through that"
        return StrategyOutcome(run.id, pid, run.strategy, "skipped", why)
    if split is not None:
        why = (
            f"{split} split while the paper book held it. The option contracts change then, and"
            " a paper book cannot follow that. Start again on a new paper portfolio."
        )
        stop_run(state, run.id, actor=ACTOR, reason=why, clock=job.clock)
        return StrategyOutcome(run.id, pid, run.strategy, "stopped", why)

    sent = submit_tickets(
        state,
        lambda _pid: broker,
        clock=job.clock,
        portfolio_id=pid,
        risk=job.risk,
        live=job.live,
        publish=_quiet,
    )
    held = [p.reason for p in sent.portfolios if p.reason]
    result = run_options_live(
        state,
        lambda _pid: broker,
        settings=job.settings,
        live=job.live,
        risk=job.risk,
        as_of=job.as_of,
        phase="strategy",
        clock=job.clock,
        publish=_quiet,
        portfolio_ids=[pid],
        strategies={pid: day},
        window=paper_window(job.as_of, job.live),
        initial_cash=cash,
    ).portfolios[0]
    equity = _snapshot(job, broker, day)
    return _record(job, run, day, result, broker.filled_orders, equity, held)


def paper_window(as_of: date, live: LiveSettings) -> Any:
    """When a paper order decided on ``as_of`` may be sent: after the next
    session's close, once that day's chain is stored, and before the live
    window of the session after it. It never meets the ``live_submit`` job."""
    from stonks.production.tickets import SubmitWindow, submit_window
    from stonks.scheduling.calendar import get_calendar

    session = get_calendar(live.submit.calendar).next_session(as_of)
    return SubmitWindow(
        submit_after=session.close,
        expires_at=submit_window(session.date, live.submit).submit_after - timedelta(minutes=1),
    )


def _quiet(event: Any) -> None:
    """Paper orders send no notice: the console shows the run."""


def _snapshot(job: _Job, broker: PaperOptionBroker, day: StrategyDay) -> float:
    from stonks.production.tick import _snapshot_portfolio

    ledger = broker.ledger()
    portfolio, prices = ledger.portfolio(day.spots(), day.marks(ledger))
    pid = day.run.portfolio_id
    _snapshot_portfolio(job.state, None, portfolio, prices, job.as_of, pid)
    return portfolio.total_value(prices)


# ---- a real account -------------------------------------------------------------------


def _real_day(job: _Job, run: OptionStrategyRun, day: StrategyDay) -> StrategyOutcome:
    from stonks.execution.reconcile import reconcile_orders

    pid = run.portfolio_id

    def opener(portfolio_id: str) -> Broker:
        broker = job.open_broker(portfolio_id)
        # the day's fills first: the strategy's book is read from the ledger
        reconcile_orders(broker, job.state, now=job.clock.now(), portfolio_id=portfolio_id)
        return broker

    result = run_options_live(
        job.state,
        opener,
        settings=job.settings,
        live=job.live,
        risk=job.risk,
        as_of=job.as_of,
        phase="strategy",
        clock=job.clock,
        publish=job.publish,
        portfolio_ids=[pid],
        strategies={pid: day},
    ).portfolios[0]
    return _record(job, run, day, result, 0, None, [])


def _record(
    job: _Job,
    run: OptionStrategyRun,
    day: StrategyDay,
    result: PortfolioOptionsRun,
    filled: int,
    equity: float | None,
    held: list[str],
) -> StrategyOutcome:
    status: Any = "error" if result.status == "error" else day.status
    reason = result.reason
    if reason is None and day.missing:
        reason = f"no stored option quotes for {', '.join(day.missing)}"
    notes = [*held, *result.warnings]
    record_day(
        job.state,
        run.id,
        RunDay(
            job.as_of,
            status,
            orders=result.tickets,
            filled=filled,
            equity=equity,
            detail={
                "reason": reason,
                "dropped": sorted(set(result.dropped.values())),
                "notes": notes,
                "events": result.events_booked,
            },
        ),
        clock=job.clock,
    )
    return StrategyOutcome(
        run.id,
        run.portfolio_id,
        run.strategy,
        status,
        reason,
        filled=filled,
        tickets=result.tickets,
        dropped=result.dropped,
        error_detail=result.error_detail,
    )


def running_underlyings(state: SqliteState) -> set[str]:
    """What the strategies with a day to do need stored chains for."""
    out: set[str] = set()
    for run in day_runs(state):
        out |= set(run.underlyings)
    return out
