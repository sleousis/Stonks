"""The ``live_submit`` job: send approved order tickets in the submit window
(roadmap 19.8, design ``docs/design/live-trading.md`` sections 3 and 6).

For each portfolio with tickets due:

1. Open the broker. A broker that cannot be opened leaves the tickets as
   they are. They expire at the deadline and the next trading run decides afresh.
2. The submit gate of 19.5 (:func:`~stonks.production.live.checks.submit_gate`):
   reconcile every open order by client id, compare the broker with the
   ledger and store a ``submit`` report. Nothing is sent unless
   :attr:`~stonks.production.live.checks.CheckResult.may_submit` (the broker
   answered, nothing material drifted, no order is still ``unknown``).
3. The halts in force now: a halt of new orders holds every ticket, a halt
   of buys holds the tickets that open or grow a position. So does a
   strategy that stopped after the tick (paused, retired, stopped in the
   portfolio): its opening tickets are held, its exits still go out,
   unless the owner chose to keep its positions (REQ-STRAT-XA-2). A
   plan the person paused or ended holds its buys too (REQ-LEAD-PLAN-7). A
   held ticket stays approved until the deadline. An option ticket that
   only closes (a whole closing combo) goes out under any halt (ADV9): a
   short option left open can be assigned.
4. The pre-open gap check (roadmap 19.14, ``production/live/gap.py``): an
   opening ticket whose latest pre-open quote moved beyond the portfolio's
   ``price_band`` since the decision is held, and the owner is alerted.
   A broker with no pre-open quotes (eToro, Alpaca) is measured against
   the freshest lake bar instead, when the caller gives the lake
   (``lake_quotes``), and the run leaves an audit row the stage gate reads.
   The job runs again later in the window (``live_submit_recheck`` and
   ``live_submit_last_check``), so a held ticket goes out when the price
   came back or the quote arrived, and expires otherwise (REQ-EXEC-TKT-8).
5. Each ticket becomes its order, with the ticket's client id: the row is
   committed ``pending`` first, then sent, then ``submitted``. A rejection
   fails the ticket. A submit with no answer is ``unknown`` until
   reconciliation settles it, never sent twice.
6. Execution algos (roadmap 23.16): a ticket whose order carries an algo
   gets its window for the next session. A broker that runs the algo
   itself (``NativeAlgoBroker``, IBKR) receives one algo order. Otherwise
   a TWAP or VWAP ticket becomes a parent whose child slices the
   ``algo_slices`` job sends (``production.algo_slices``), and an
   Adaptive ticket goes out as a plain order.
   An option order that opens a position gets a last look
   (``options/live/submit_checks.py``): its strategy still runs and still
   has its evidence, and an EU or UK retail buy has its key information
   document. One that fails it is never sent (REQ-LEAD-OPT-2, -4).
7. Live option combos (roadmap 17.8): the tickets of a multi-leg combo
   are sent together as one order (the broker's ``place_combo``), and
   only when every leg's ticket is sendable. Option tickets skip the gap
   check: their limit at the mid already bounds the price. An option order
   with no answer holds every other option order of its underlying, in
   this run and until reconciliation settles it.

Then every submitted ticket follows its order (filled, unfilled,
cancelled, failed). Tickets past their deadline expire first.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from typing import TYPE_CHECKING, Any, Literal

from stonks.accounts.retirement import kept_strategies
from stonks.core.clock import SYSTEM_CLOCK, Clock, today
from stonks.core.options import is_option_id
from stonks.core.progress import counted
from stonks.core.protocols import Broker
from stonks.core.types import Order
from stonks.execution.brokers.base import (
    BatchFunder,
    MarketStateSource,
    NativeAlgoBroker,
    OrderRejectedError,
    OrderStateSource,
    Quote,
    QuoteSource,
    close_broker,
)
from stonks.execution.order_state import TERMINAL, current_state
from stonks.execution.reconcile import never_arrived
from stonks.execution.refusals import SENTENCES, rejection_words
from stonks.execution.send import SendResult, send_one
from stonks.logging import get_logger
from stonks.plans.guard import active_plans
from stonks.production.corporate_actions import ActionsFor
from stonks.production.halts import active_halts
from stonks.production.live.checks import CheckResult, Publish, submit_gate
from stonks.production.live.gap import (
    PREOPEN_FROM_LAKE_ACTION,
    LakeQuotes,
    gap_limit,
    is_opening,
    preopen_holds,
)
from stonks.production.live.settings import LiveSettings
from stonks.production.not_trading import NotTradingReader
from stonks.production.ownership import traded_tickers
from stonks.production.send_lock import send_lock
from stonks.production.submit_combos import (
    held_by_unknown,
    no_answer_reason,
    send_combo,
    settle_tickets,
    split_combos,
)
from stonks.production.tca import record_arrival_quote
from stonks.production.tickets import (
    Ticket,
    due_tickets,
    expire_due,
    note_waiting,
    set_ticket_status,
    sync_submitted,
    ticket_calendar,
)
from stonks.store.state import SqliteState

if TYPE_CHECKING:
    from stonks.config import RiskPolicy

_log = get_logger("stonks.production.submit")

#: Opens the broker a portfolio trades through.
BrokerOpener = Callable[[str], Broker]

PortfolioSubmitStatus = Literal["ok", "partial", "skipped", "error"]


@dataclass(frozen=True)
class PortfolioSubmit:
    portfolio_id: str
    status: PortfolioSubmitStatus
    #: Tickets sent to the broker.
    sent: int = 0
    #: Tickets the broker rejected, or whose submit had no answer.
    failed: int = 0
    #: Tickets a halt or the gap check kept back (they stay approved until
    #: the deadline).
    held: int = 0
    reason: str | None = None
    #: The tickets the pre-open gap check held.
    gap_held: tuple[str, ...] = ()
    #: Tickets held because another order for the same share, or another
    #: option order of the same underlying, has no answer from the broker
    #: yet (also in ``held``).
    unknown_held: tuple[str, ...] = ()
    #: The ``submit`` reconcile report the gate stored.
    report_id: str | None = None


@dataclass(frozen=True)
class SubmitResult:
    portfolios: tuple[PortfolioSubmit, ...] = ()
    #: Tickets that passed their deadline unsent.
    expired: tuple[str, ...] = ()
    #: Submitted tickets that reached their outcome.
    settled: int = 0
    notes: tuple[str, ...] = field(default=())

    @property
    def sent(self) -> int:
        return sum(p.sent for p in self.portfolios)

    @property
    def failed(self) -> int:
        return sum(p.failed for p in self.portfolios)


def submit_tickets(
    state: SqliteState,
    open_broker: BrokerOpener,
    *,
    clock: Clock = SYSTEM_CLOCK,
    portfolio_id: str | None = None,
    risk: RiskPolicy | None = None,
    live: LiveSettings | None = None,
    publish: Publish | None = None,
    actions_for: ActionsFor | None = None,
    lake_quotes: LakeQuotes | None = None,
    not_trading: NotTradingReader | None = None,
) -> SubmitResult:
    """Send every approved ticket inside its window (of ``portfolio_id``
    when given). Never raises for one portfolio's broker.

    ``risk``: the global risk policy (``[production.risk]``). Each
    portfolio's own and its owner's limits tighten it, and its
    ``price_band`` sets the gap check. ``live``: ``[production.live]`` for
    the submit gate. ``publish``: where alerts go (the configured router by
    default). ``actions_for``: the splits of the tickers a portfolio owns, so
    a split day is no drift at the gate (REQ-EXEC-REC-13). ``lake_quotes``:
    the freshest lake bars, read only for the opening tickets the broker gave
    no pre-open quote for. ``not_trading``: the names that no longer trade,
    whose opening tickets are held (REQ-LEAD-BRK-14)."""
    from stonks.options.live.notices import option_ticket_notices

    run = _Run(
        risk=risk,
        live=live or LiveSettings(),
        publish=publish,
        actions_for=actions_for,
        lake_quotes=lake_quotes,
        not_trading=not_trading,
    )
    with option_ticket_notices(state, publish):
        return _submit_all(state, open_broker, clock, portfolio_id, run)


def _submit_all(
    state: SqliteState,
    open_broker: BrokerOpener,
    clock: Clock,
    portfolio_id: str | None,
    run: _Run,
) -> SubmitResult:
    now = clock.now()
    expired = tuple(expire_due(state, now))
    due = due_tickets(state, now, portfolio_id=portfolio_id)
    by_portfolio: dict[str, list[Ticket]] = {}
    for ticket in due:
        by_portfolio.setdefault(ticket.portfolio_id, []).append(ticket)
    results = [
        _submit_portfolio(state, pid, tickets, open_broker, clock, run)
        for pid, tickets in by_portfolio.items()
    ]
    settled = sync_submitted(state, now=clock.now())
    result = SubmitResult(portfolios=tuple(results), expired=expired, settled=settled)
    _log.info(
        "submit.done",
        portfolios=len(results),
        sent=result.sent,
        failed=result.failed,
        expired=len(expired),
        settled=settled,
    )
    return result


#: Order states that end an order without a full fill. A ticket whose
#: client id is in one of them is never sent again.
ENDED: frozenset[str] = TERMINAL - {"filled"}


_never_arrived = never_arrived


@dataclass(frozen=True)
class _Run:
    risk: RiskPolicy | None
    live: LiveSettings
    publish: Publish | None
    actions_for: ActionsFor | None = None
    lake_quotes: LakeQuotes | None = None
    not_trading: NotTradingReader | None = None


def _submit_portfolio(
    state: SqliteState,
    portfolio_id: str,
    tickets: list[Ticket],
    open_broker: BrokerOpener,
    clock: Clock,
    run: _Run,
) -> PortfolioSubmit:
    # one pass per portfolio at a time: a second pass leaves the tickets
    # approved for the next one, and the kill switch waits on this lock
    with send_lock(state, portfolio_id) as taken:
        if not taken:
            _log.warning("submit.busy", portfolio_id=portfolio_id)
            return PortfolioSubmit(portfolio_id, "skipped", reason=BUSY_REASON)
        return _submit_locked(state, portfolio_id, tickets, open_broker, clock, run)


#: Why a pass skipped a portfolio another pass is sending for.
BUSY_REASON = "another send for this portfolio is running; its tickets wait for the next pass"


@dataclass(frozen=True)
class _Stops:
    """What stops a ticket now: the halts in force, the book, the strategies."""

    book_running: bool
    stop_all: bool
    stop_buys: bool
    running: frozenset[str]
    kept: frozenset[str]
    active_plans: frozenset[str]

    def holds(self, ticket: Ticket) -> bool:
        if self.book_running and _option_close(ticket):
            # ADV9: a halt stops every option open, but a close still goes
            # out: a short option left open can be assigned (P40)
            return False
        if ticket.strategy_id in self.kept:
            return True  # REQ-STRAT-XA-2: its owner chose to keep the positions
        # a stopped strategy's exits still go out (P28): only its opens wait
        stopped = ticket.strategy_id is not None and ticket.strategy_id not in self.running
        # REQ-LEAD-PLAN-7: a paused or ended plan buys nothing more
        plan_id = (ticket.order.decision_context or {}).get("plan_id")
        stopped = stopped or (plan_id is not None and plan_id not in self.active_plans)
        return self.stop_all or ((stopped or self.stop_buys) and not _reduces(ticket))


def _stops_now(state: SqliteState, portfolio_id: str, owner: Any, clock: Clock) -> _Stops:
    halts = active_halts(
        state,
        today(clock),
        portfolio_id=portfolio_id,
        user_id=owner["owner_id"] if owner else None,
    )
    book_running = _book_running(state, portfolio_id)
    return _Stops(
        book_running=book_running,
        stop_all=any(h.halt == "all" for h in halts) or not book_running,
        stop_buys=any(h.halt == "buys" for h in halts),
        running=frozenset(_running_strategies(state, portfolio_id)),
        kept=frozenset(kept_strategies(state, portfolio_id)),
        active_plans=active_plans(state, portfolio_id),
    )


def _submit_locked(
    state: SqliteState,
    portfolio_id: str,
    tickets: list[Ticket],
    open_broker: BrokerOpener,
    clock: Clock,
    run: _Run,
) -> PortfolioSubmit:
    log = _log.bind(portfolio_id=portfolio_id)
    try:
        broker = open_broker(portfolio_id)
    except Exception as exc:
        log.warning("submit.broker_unavailable", error=str(exc))
        return PortfolioSubmit(portfolio_id, "error", reason=f"{type(exc).__name__}: {exc}")
    try:
        return _submit_with(state, portfolio_id, tickets, broker, clock, run, log)
    finally:
        # the gateway session goes back, so the recheck run can open it again
        close_broker(broker)


def _submit_with(
    state: SqliteState,
    portfolio_id: str,
    tickets: list[Ticket],
    broker: Broker,
    clock: Clock,
    run: _Run,
    log: Any,
) -> PortfolioSubmit:
    if not isinstance(broker, OrderStateSource):
        return PortfolioSubmit(
            portfolio_id, "error", reason="the broker cannot look orders up by client id"
        )
    try:
        actions = None
        if run.actions_for is not None:
            actions = run.actions_for(traded_tickers(state, [portfolio_id]))
        gate = submit_gate(
            state,
            broker,
            portfolio_id,
            settings=run.live,
            clock=clock,
            actions=actions,
            publish=run.publish,
        )
    except Exception as exc:
        log.warning("submit.gate_failed", error=str(exc))
        return PortfolioSubmit(portfolio_id, "error", reason=f"{type(exc).__name__}: {exc}")
    report_id = gate.report.id
    if not gate.may_submit:
        log.warning("submit.gate_closed", status=gate.status, report_id=report_id)
        closed: PortfolioSubmitStatus = "error" if gate.status in ("outage", "fault") else "skipped"
        return PortfolioSubmit(portfolio_id, closed, reason=_gate_reason(gate), report_id=report_id)

    rows = state.sql(
        "SELECT p.owner_id, p.risk_policy_json, u.risk_policy_json AS owner_risk_json"
        " FROM portfolios p LEFT JOIN users u ON u.id = p.owner_id WHERE p.id = ?",
        [portfolio_id],
    )
    from stonks.options.live.submit_checks import option_refusals

    owner = rows[0] if rows else None
    stops = _stops_now(state, portfolio_id, owner, clock)
    sendable = [t for t in tickets if not stops.holds(t)]
    held = len(tickets) - len(sendable)
    if held:
        log.warning("submit.held_by_halt", held=held)

    refused = option_refusals(state, portfolio_id, sendable)
    for ticket in [t for t in sendable if t.id in refused]:
        log.warning("submit.option_refused", ticket_id=ticket.id, reason=refused[ticket.id])
        set_ticket_status(state, ticket.id, "failed", now=clock.now(), reason=refused[ticket.id])
    held += len(refused)
    sendable, combos, combo_held = split_combos([t for t in sendable if t.id not in refused])
    held += combo_held
    stock_like = [t for t in sendable if not is_option_id(t.ticker)]
    limit = gap_limit(_price_band(run.risk, owner))
    quotes = _preopen_quotes(broker, stock_like, limit, log)
    quotes = _with_lake_quotes(state, portfolio_id, stock_like, quotes, limit, run, clock, log)
    reasons = {
        **preopen_holds([t.order for t in stock_like], quotes, limit),
        **_not_trading_holds(stock_like, run, clock),
    }
    paused = _market_holds(broker, stock_like)
    if paused:
        log.warning("submit.held_by_market", tickets=sorted(paused))
        _alert_paused(state, portfolio_id, paused, clock, run.publish)
    for ticket in stock_like:
        # why it waits, or that nothing holds it any more
        note_waiting(state, ticket.id, paused.get(ticket.id), now=clock.now())
    gapped = [t for t in sendable if t.client_id in reasons]
    if gapped:
        log.warning("submit.held_by_gap", tickets=[t.id for t in gapped])
        coins = [t for t in gapped if ticket_calendar(run.live.submit, t.ticker) == "24/7"]
        others = [t for t in gapped if t not in coins]
        for held_now, is_coins in ((others, False), (coins, True)):
            if held_now:
                _alert_gaps(
                    state, portfolio_id, held_now, reasons, clock, run.publish, coins=is_coins
                )

    unknown_held: list[str] = []
    halted_late = 0

    def stops_now(ticket: Ticket) -> bool:
        return _stops_now(state, portfolio_id, owner, clock).holds(ticket)

    def _waits(order: list[Ticket]) -> bool:
        nonlocal halted_late
        # read before each send: a kill switch pressed during this pass
        # holds every ticket still to go (finding 164)
        now_stops = _stops_now(state, portfolio_id, owner, clock)
        if any(now_stops.holds(t) for t in order):
            halted_late += len(order)
            log.warning("submit.held_by_halt", tickets=[t.id for t in order])
            return True
        # read before each send: an order of this run may have gone unknown
        instrument = held_by_unknown(state, portfolio_id, order)
        if instrument is None:
            return False
        unknown_held.extend(t.id for t in order)
        log.warning("submit.held_by_unknown", instrument=instrument, tickets=[t.id for t in order])
        return True

    sent = failed = 0
    unfunded = _fund_plan_dates(
        state,
        broker,
        [t for t in sendable if t.client_id not in reasons and t.id not in paused],
        stops_now,
        clock,
    )
    late_paused = 0
    for ticket in sendable:
        if ticket.client_id in reasons or ticket.id in paused:
            continue
        if ticket.id in unfunded:
            failed += unfunded[ticket.id] == "failed"
            held += unfunded[ticket.id] == "held"
            continue
        if _waits([ticket]):
            continue
        calendar = ticket_calendar(run.live.submit, ticket.ticker)
        outcome = _send(
            state, broker, ticket, clock, calendar=calendar, quote=quotes.get(ticket.ticker)
        )
        sent += outcome == "sent"
        failed += outcome == "failed"
        late_paused += outcome == "paused"
    for legs in combos:
        if _waits(legs):
            continue
        outcome = send_combo(state, broker, legs, clock)
        sent += len(legs) if outcome == "sent" else 0
        failed += len(legs) if outcome == "failed" else 0
    status: PortfolioSubmitStatus = "partial" if failed else "ok"
    return PortfolioSubmit(
        portfolio_id,
        status,
        sent=sent,
        failed=failed,
        held=held
        + len(gapped)
        + sum(1 for t in sendable if t.id in paused and t.client_id not in reasons)
        + late_paused
        + len(unknown_held)
        + halted_late,
        gap_held=tuple(t.id for t in gapped),
        unknown_held=tuple(unknown_held),
        report_id=report_id,
    )


def _fund_plan_dates(
    state: SqliteState,
    broker: Broker,
    tickets: Sequence[Ticket],
    halted: Callable[[Ticket], bool],
    clock: Clock,
) -> dict[str, Literal["failed", "held"]]:
    """Make the money of each plan date ready in one step before its buys go
    out, so the date converts at most once per currency (REQ-LEAD-COST-3).
    Returns the tickets that must not go out, and whether they are over: a
    broker that refuses the conversion ends them, as it ends a single buy
    without its money, and a broker that gave no answer leaves them for the
    next pass. A date whose buys are halted converts nothing."""
    if not isinstance(broker, BatchFunder):
        return {}
    dates: dict[str, list[Ticket]] = {}
    for t in tickets:
        why = t.order.decision_context or {}
        plan_id, due = why.get("plan_id"), why.get("due_date")
        if plan_id and due and t.order.side == "buy" and current_state(state, t.client_id) is None:
            dates.setdefault(f"plan-{plan_id}-{due}", []).append(t)
    out: dict[str, Literal["failed", "held"]] = {}
    for group, buys in sorted(dates.items()):
        buys = [t for t in buys if not halted(t)]
        if not buys:
            continue
        try:
            broker.prefund([t.order for t in buys], group)
        except OrderRejectedError as exc:
            _log.warning("submit.plan_date_unfunded", group=group, error=str(exc))
            words = rejection_words(exc)
            for t in buys:
                set_ticket_status(state, t.id, "failed", now=clock.now(), reason=words)
                out[t.id] = "failed"
        except Exception as exc:
            _log.warning("submit.plan_date_no_answer", group=group, error=str(exc))
            out |= {t.id: "held" for t in buys}
    return out


def _gate_reason(gate: CheckResult) -> str:
    report = gate.report
    unknown = [i.key for i in report.items if i.kind == "unresolved_order"]
    if unknown:
        names = ", ".join(unknown[:5])
        return f"submit check {report.id}: orders still unknown until reconciled: {names}"
    kinds = ", ".join(sorted({i.kind for i in report.items if i.material}))
    what = f": {kinds}" if kinds else ""
    detail = f" ({report.detail})" if report.detail else ""
    return f"submit check {report.id} is {report.status}{what}{detail}"


def _price_band(risk: RiskPolicy | None, owner: Any) -> Any:
    """The portfolio's ``price_band`` settings: the global policy tightened
    by its owner's limits and its own, as the tick merges them."""
    from stonks.accounts.book import tighter_of
    from stonks.config import RiskPolicy
    from stonks.production.rules._common import settings_of

    base = risk if risk is not None else RiskPolicy()
    overrides: list[Mapping[str, Any]] = []
    if owner is not None:
        for key in ("owner_risk_json", "risk_policy_json"):
            raw = owner[key]
            if raw:
                overrides.append(json.loads(raw))
    return settings_of(tighter_of(base, *overrides), "price_band")


def _preopen_quotes(
    broker: Broker, tickets: Sequence[Ticket], limit: float | None, log: Any
) -> Mapping[str, Quote]:
    """The latest quotes of the opening tickets. Empty while the check is
    off, or when the broker has none (an opening ticket is then held)."""
    if limit is None or not isinstance(broker, QuoteSource):
        return {}
    tickers = sorted({t.ticker for t in tickets if is_opening(t.order)})
    if not tickers:
        return {}
    try:
        return broker.quotes(tickers)
    except Exception as exc:
        log.warning("submit.quotes_failed", error=str(exc))
        return {}


def _not_trading_holds(tickets: Sequence[Ticket], run: _Run, clock: Clock) -> dict[str, str]:
    """The opening tickets on a name that stopped trading after the run
    decided, each with why (REQ-LEAD-BRK-14). Closes always go out."""
    opening = [t for t in tickets if is_opening(t.order)]
    if run.not_trading is None or not opening:
        return {}
    found = run.not_trading(sorted({t.ticker for t in opening}), clock.now())
    return {t.client_id: found[t.ticker] for t in opening if t.ticker in found}


def _market_holds(broker: Broker, tickets: Sequence[Ticket]) -> dict[str, str]:
    """The tickets whose market takes no such order now, buys and sells
    alike, each with why (REQ-LEAD-COIN-10). They stay approved, and the
    next pass of the same submit window asks again."""
    if not tickets or not isinstance(broker, MarketStateSource):
        return {}
    states = broker.market_states(sorted({t.ticker for t in tickets}))
    out: dict[str, str] = {}
    for t in tickets:
        found = states.get(t.ticker)
        reason = found.refuses(t.order.side, t.order.order_type) if found is not None else None
        if reason is not None:
            out[t.id] = SENTENCES[reason]
    return out


def _alert_paused(
    state: SqliteState,
    portfolio_id: str,
    paused: Mapping[str, str],
    clock: Clock,
    publish: Publish | None,
) -> None:
    """Tell the owner, once a day, that the exchange closed a market."""
    from stonks.notify.events import Audience, Event
    from stonks.notify.router import configured_router

    event = Event(
        category="risk",
        level="warning",
        urgency="high",
        title="Coin orders held",
        body=f"{counted(len(paused), 'coin order')} held at submit. "
        f"{next(iter(paused.values()))} Stonks asks again until the send window closes. "
        "Otherwise they expire and the next trading run decides afresh.",
        audience=Audience.owner_of(portfolio_id),
        dedupe_key=f"market_paused:{portfolio_id}:{today(clock).isoformat()}",
        deep_link="/help/runbooks#refused-order",
        portfolio_id=portfolio_id,
    )
    try:
        (publish or configured_router(state).publish)(event)
    except Exception as exc:
        _log.error("submit.notify_failed", error=str(exc))


def _with_lake_quotes(
    state: SqliteState,
    portfolio_id: str,
    tickets: Sequence[Ticket],
    quotes: Mapping[str, Quote],
    limit: float | None,
    run: _Run,
    clock: Clock,
    log: Any,
) -> Mapping[str, Quote]:
    """``quotes`` with the freshest lake bar of each opening ticket the
    broker gave no usable quote for. Each run that uses one leaves an
    audit row, so the stage gate can say the check was weaker here."""
    if limit is None or run.lake_quotes is None:
        return quotes
    missing = sorted(
        {t.ticker for t in tickets if is_opening(t.order) and not _usable(quotes.get(t.ticker))}
    )
    if not missing:
        return quotes
    found = {k: q for k, q in run.lake_quotes(missing, clock.now()).items() if _usable(q)}
    if not found:
        return quotes
    log.info("submit.preopen_from_lake", tickers=sorted(found))
    try:
        from stonks.accounts.audit import AuditLog

        AuditLog(state).record(
            "system:submit",
            PREOPEN_FROM_LAKE_ACTION,
            "portfolio",
            portfolio_id,
            portfolio_id=portfolio_id,
            details={"tickers": sorted(found)},
        )
    except Exception as exc:  # the audit row never stops the send
        log.warning("submit.audit_failed", error=str(exc))
    return {**quotes, **found}


def _usable(quote: Quote | None) -> bool:
    ref = quote.reference if quote is not None else None
    return ref is not None and ref > 0


def _alert_gaps(
    state: SqliteState,
    portfolio_id: str,
    tickets: Sequence[Ticket],
    reasons: Mapping[str, str],
    clock: Clock,
    publish: Publish | None,
    *,
    coins: bool = False,
) -> None:
    """Tell the owner what the gap check held. Coins have their own window
    (REQ-LEAD-COIN-3), so they get their own alert: a coin held just after
    midnight never hides a stock held before that day's open."""
    from stonks.notify.events import Audience, Event
    from stonks.notify.router import configured_router

    title = "Coin orders held" if coins else "Orders held before the open"
    until = "before their window closes" if coins else "before the open"
    key = "preopen_gap:coins" if coins else "preopen_gap"
    event = Event(
        category="risk",
        level="warning",
        urgency="high",
        title=title,
        body=f"{counted(len(tickets), 'opening order')} held at submit: "
        f"{reasons[tickets[0].client_id]}. They are checked again {until} and go out "
        "only if they pass. Otherwise they expire and the next trading run decides afresh.",
        audience=Audience.owner_of(portfolio_id),
        dedupe_key=f"{key}:{portfolio_id}:{today(clock).isoformat()}",
        deep_link="/help/runbooks#refused-order",
        portfolio_id=portfolio_id,
    )
    try:
        (publish or configured_router(state).publish)(event)
    except Exception as exc:
        _log.error("submit.notify_failed", error=str(exc))


def _book_running(state: SqliteState, portfolio_id: str) -> bool:
    """The portfolio is active and its owner is not disabled. A book stopped
    after the tick decided sends nothing (its tickets expire)."""
    rows = state.sql(
        "SELECT p.status AS portfolio_status, u.status AS user_status FROM portfolios p"
        " LEFT JOIN users u ON u.id = p.owner_id WHERE p.id = ?",
        [portfolio_id],
    )
    if not rows:
        return False
    return rows[0]["portfolio_status"] == "active" and rows[0]["user_status"] in (None, "active")


def _running_strategies(state: SqliteState, portfolio_id: str) -> set[str]:
    """Strategies with a running live subscription on ``portfolio_id``:
    enabled, approve or auto, not paused, on an active strategy, and not
    stopped in the portfolio. An opening ticket of any other strategy
    (paused, retired or stopped after the tick) is held, its exits go out."""
    from stonks.production.strategy_stops import stopped_strategies

    rows = state.sql(
        "SELECT s.strategy_id FROM subscriptions s JOIN strategies st ON st.id = s.strategy_id"
        " WHERE s.portfolio_id = ? AND s.enabled = 1 AND s.mode IN ('approve', 'auto')"
        " AND s.paused_reason IS NULL AND st.status = 'active'",
        [portfolio_id],
    )
    return {r["strategy_id"] for r in rows} - stopped_strategies(state, [portfolio_id])


def _reduces(ticket: Ticket) -> bool:
    from stonks.production.tick import _reduces as reduces

    return reduces(ticket.order)


def _option_close(ticket: Ticket) -> bool:
    """An option ticket that only closes: its order and its whole combo
    close positions (owner decision ADV9, REQ-ADV-OPTLIVE-15)."""
    order = ticket.order
    if not is_option_id(ticket.ticker) or order.position_effect != "close":
        return False
    effect = (order.decision_context or {}).get("combo_effect")
    return effect in (None, "close")


#: ``paused``: the exchange closed the market a moment ago (REQ-LEAD-COIN-10).
SendOutcome = Literal["sent", "failed", "known", "paused"]


def _session_bounds(calendar: str, as_of: date) -> tuple[datetime, datetime]:
    """The open and close of the first session after the decision day."""
    from stonks.scheduling.calendar import get_calendar

    session = get_calendar(calendar).next_session(as_of)
    return session.open, session.close


def _route_algo(
    state: SqliteState, broker: Broker, ticket: Ticket, clock: Clock, calendar: str
) -> Order | SendOutcome:
    """The order to send for a ticket with an algo (its window resolved),
    or the outcome when it is not sent as one order (see the module doc)."""
    from stonks.execution.algos import AlgoParamsError, route_for, with_window
    from stonks.production.algo_slices import is_parent, start_parent

    order = ticket.order
    if is_parent(state, order.client_id):
        set_ticket_status(state, ticket.id, "submitted", now=clock.now())
        return "known"
    native = broker.native_algos if isinstance(broker, NativeAlgoBroker) else frozenset()
    try:
        route = route_for(str((order.algo or {}).get("name")), native)
        if route == "plain":
            _log.info("submit.algo_plain", client_id=order.client_id)
            return replace(order, algo=None)
        opens, closes = _session_bounds(calendar, ticket.as_of)
        resolved = replace(order, algo=with_window(order.algo or {}, opens, closes))
        if route == "native":
            return resolved
        start_parent(
            state, resolved, portfolio_id=ticket.portfolio_id, ticket_id=ticket.id, now=clock.now()
        )
    except (AlgoParamsError, ValueError) as exc:
        _log.warning("submit.algo_refused", client_id=order.client_id, error=str(exc))
        set_ticket_status(state, ticket.id, "failed", now=clock.now(), reason=str(exc))
        return "failed"
    set_ticket_status(state, ticket.id, "submitted", now=clock.now())
    return "sent"


def _send(
    state: SqliteState,
    broker: Broker,
    ticket: Ticket,
    clock: Clock,
    *,
    calendar: str = "XNYS",
    quote: Quote | None = None,
) -> SendOutcome:
    """Send one ticket's order. ``known``: the order was sent before (a
    crash after the send): the ticket just follows it. ``quote``: the
    ticker's quote read for this submit, kept with the order."""
    from stonks.execution.algos import algo_name_of

    order = ticket.order
    cid = order.client_id
    if algo_name_of(order.algo) is not None and current_state(state, cid) is None:
        routed = _route_algo(state, broker, ticket, clock, calendar)
        if isinstance(routed, str):
            return routed
        order = routed
    existing = current_state(state, cid)
    if existing == "rejected" and _never_arrived(state, cid):
        # Reconciliation found the broker never received it: nothing to
        # bring back, so the ticket may still go out under its own id.
        existing = None
    if existing in ENDED:
        # A client id names one order for good. Sending an order that was
        # cancelled, rejected or expired again under the same id (after a
        # resume, say) would bring it back: the person decides anew.
        reason = f"order {cid} is already {existing}; it is never sent again"
        _log.warning("submit.ended_order", client_id=cid, state=existing)
        set_ticket_status(state, ticket.id, "failed", now=clock.now(), reason=reason)
        return "failed"

    def keep_quote() -> None:
        try:
            record_arrival_quote(state, cid, quote)
        except Exception as exc:  # a figure never keeps back a claimed order
            _log.warning("submit.quote_not_kept", client_id=cid, error=str(exc))

    def move_ticket(result: SendResult) -> None:
        settle_tickets(state, [ticket], result, clock)

    if existing is None:
        result = send_one(
            state,
            broker,
            order,
            portfolio_id=ticket.portfolio_id,
            clock=clock,
            resend="never_arrived",
            on_claim=keep_quote,
            on_outcome=move_ticket,
            unknown_words=(lambda _: no_answer_reason([ticket]))
            if is_option_id(ticket.ticker)
            else None,
        )
        if result.paused:
            return "paused"
        if result.outcome != "known":
            return "sent" if result.outcome == "sent" else "failed"
    set_ticket_status(state, ticket.id, "submitted", now=clock.now())
    return "known"
