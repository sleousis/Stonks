"""The ``options_live`` and ``options_expiry_watch`` jobs (roadmap 17.8).

While an admin has live options off (``[production.options] live =
false``) both still run: nothing opens, and closes, expiry closes and
expiry alerts go on, so a held option is never left alone (P28).

``options_live`` runs after the close, per live option portfolio (a broker
portfolio at ``live_small`` or higher, or one with an approval level):

1. open its broker; one without the options capability is skipped;
2. book the broker's assignments, exercises and expiries into the ledger
   (``events.py``) and tell the owner;
3. plan the expiry closes and rolls (``expiry.py``);
4. price every combo at the mid from live quotes (``pricing.py``); a combo
   with no usable quote is not made, and a short that cannot be closed is
   reported;
5. run the option risk rules on the live book (``risk.py``); an opening
   combo also needs the gate (``gate.py``);
6. preview each combo's margin with the broker's what-if;
7. write one ticket per leg. Option tickets wait for a person (hold
   ``options``) unless ``auto_approve_closes`` lets a closing combo go
   out approved by the system. The ``live_submit`` job sends approved
   tickets before the next open, a multi-leg combo as one order.

``options_expiry_watch`` runs on expiry days before the close: a short
option that expires today, still held and in or near the money, raises a
high urgency alert. It never sends an order.

An options strategy (REQ-LEAD-OPT-1, ``strategies.py``) plans through the
same steps: its orders are priced, gated, checked by the risk rules,
previewed and written as tickets here, on paper and with real money. An
order it opens also needs:

- on a real account, the evidence of ``evidence.py`` and, for an option it
  buys, a key information document where the account needs one;
- a worst loss known before entry and covered by cash or shares
  (``known_loss.py``), which the ticket shows in euro.

On a paper portfolio the gate asks for no install switch, live stage or
approval level (nothing real can open), the strategy works under the
``spreads`` level, and the system approves its tickets.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime
from typing import Any, Literal

from stonks.core.clock import SYSTEM_CLOCK, Clock
from stonks.core.combos import ComboOrder
from stonks.core.options import OptionContract, is_option_id, parse_contract_id
from stonks.core.progress import counted
from stonks.core.protocols import Broker
from stonks.execution.brokers.base import QuoteSource
from stonks.execution.brokers.capability_checks import OPTION_QUOTES, record_check
from stonks.ingest.redact import format_exception
from stonks.logging import get_logger
from stonks.options.chain import OptionQuote
from stonks.options.live.approval import approvals_enabled, get_approval
from stonks.options.live.broker import OptionBroker
from stonks.options.live.decide import STRATEGY_KEY, StrategyDay
from stonks.options.live.documents import buy_refusal, names_missing_document
from stonks.options.live.events import book_events
from stonks.options.live.evidence import evidence_of
from stonks.options.live.expiry import (
    ExpiryWarning,
    SessionsLeft,
    calendar_sessions,
    expiry_watch,
    plan_expiry,
)
from stonks.options.live.gate import NO_OPTION_QUOTES, OptionsLiveState, options_live_state
from stonks.options.live.known_loss import KnownLoss, known_losses, strategy_level
from stonks.options.live.notices import tell_events, tell_tickets
from stonks.options.live.orders import to_leg_orders
from stonks.options.live.pricing import price_combo
from stonks.options.live.risk import (
    ComboRefusal,
    check_combos,
    combo_decisions,
    contract_prices,
    live_policy,
    live_view,
)
from stonks.options.live.settings import OptionsLiveSettings
from stonks.options.live.strategy_runs import RUN_KEY, RunCombo, record_combo
from stonks.production.live.settings import LiveSettings
from stonks.production.live.stages import get_stage, stages_enabled
from stonks.store.state import SqliteState

_log = get_logger("stonks.options.live.run")

#: ``strategy``: the orders of the options strategies alone (a real
#: account's expiry closes were planned by the ``options_live`` job).
Phase = Literal["plan", "watch", "strategy"]
Publish = Callable[[Any], object]
BrokerOpener = Callable[[str], Broker]

#: Why a ticket of a live option order waits for a person.
OPTIONS_HOLD = "options"

#: The run id of an options run's decision rows: ``options:<day>``.
OPTIONS_RUN_PREFIX = "options:"


@dataclass(frozen=True)
class PortfolioOptionsRun:
    portfolio_id: str
    status: Literal["ok", "skipped", "error"]
    #: Why it did not run, in plain words.
    reason: str | None = None
    #: The raw error behind ``reason`` (admins only, see ``app/schedule.py``).
    error_detail: str | None = None
    events_booked: int = 0
    tickets: int = 0
    awaiting_approval: int = 0
    #: Combo client id -> why no ticket was written for it.
    dropped: Mapping[str, str] = field(default_factory=dict[str, str])
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class OptionsLiveRun:
    enabled: bool
    phase: Phase = "plan"
    portfolios: tuple[PortfolioOptionsRun, ...] = ()

    def detail(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "phase": self.phase,
            "portfolios": {
                p.portfolio_id: {
                    "status": p.status,
                    "reason": p.reason,
                    **({"error_detail": p.error_detail} if p.error_detail else {}),
                    "events_booked": p.events_booked,
                    "tickets": p.tickets,
                    "awaiting_approval": p.awaiting_approval,
                    "dropped": dict(p.dropped),
                    "warnings": list(p.warnings),
                }
                for p in self.portfolios
            },
        }

    @property
    def errors(self) -> dict[str, str]:
        return {p.portfolio_id: p.reason or "" for p in self.portfolios if p.status == "error"}


#: What everyone reads when a portfolio's options run did not finish.
BROKER_UNAVAILABLE = "The broker could not be reached, so no option order was planned."
RUN_FAILED = (
    "The options check stopped because of a problem on our side. Check expiring options by hand."
)


def _errored(pid: str, reason: str, exc: Exception) -> PortfolioOptionsRun:
    return PortfolioOptionsRun(pid, "error", reason=reason, error_detail=format_exception(exc))


def option_portfolios(state: SqliteState) -> list[str]:
    """Broker portfolios at a real-money stage, and any with an approval
    level above ``none`` (so a demoted book still gets its expiry care)."""
    ids: set[str] = set()
    if stages_enabled(state):
        rows = state.sql(
            "SELECT id FROM portfolios WHERE kind = 'broker' AND status = 'active'"
            " AND live_stage IN ('live_small', 'live_scale')"
        )
        ids |= {r["id"] for r in rows}
    if approvals_enabled(state):
        rows = state.sql(
            "SELECT a.portfolio_id FROM option_approvals a JOIN portfolios p"
            " ON p.id = a.portfolio_id WHERE a.level <> 'none' AND p.status = 'active'"
        )
        ids |= {r["portfolio_id"] for r in rows}
    return sorted(ids)


def run_options_live(
    state: SqliteState,
    open_broker: BrokerOpener,
    *,
    settings: OptionsLiveSettings,
    live: LiveSettings | None = None,
    risk: Any = None,
    as_of: date,
    phase: Phase = "plan",
    clock: Clock = SYSTEM_CLOCK,
    publish: Publish | None = None,
    sessions_left: SessionsLeft | None = None,
    portfolio_ids: Sequence[str] | None = None,
    strategies: Mapping[str, StrategyDay] | None = None,
    window: Any = None,
    initial_cash: float = 0.0,
) -> OptionsLiveRun:
    """Run one phase for every live option portfolio. Never raises for one
    portfolio's broker.

    ``strategies``: the options strategy of a portfolio and its day (phase
    ``strategy``). ``window``: the submit window of the tickets, the live
    one by default. ``initial_cash``: what a paper book started with."""
    run = _Run(
        state=state,
        settings=settings,
        live=live or LiveSettings(),
        risk=risk,
        as_of=as_of,
        clock=clock,
        publish=publish,
        sessions_left=sessions_left or calendar_sessions((live or LiveSettings()).submit.calendar),
        window=window,
        initial_cash=initial_cash,
    )
    results: list[PortfolioOptionsRun] = []
    for pid in portfolio_ids if portfolio_ids is not None else option_portfolios(state):
        try:
            broker = open_broker(pid)
        except Exception as exc:
            _log.warning("options.live.broker_unavailable", portfolio_id=pid, error=str(exc))
            results.append(_errored(pid, BROKER_UNAVAILABLE, exc))
            continue
        try:
            if not isinstance(broker, OptionBroker):
                results.append(
                    PortfolioOptionsRun(pid, "skipped", reason="the broker cannot trade options")
                )
                continue
            if phase == "watch":
                results.append(_watch(run, pid, broker))
            else:
                results.append(_plan(run, pid, broker, (strategies or {}).get(pid)))
        except Exception as exc:
            _log.warning("options.live.failed", portfolio_id=pid, error=str(exc))
            results.append(_errored(pid, RUN_FAILED, exc))
        finally:
            close = getattr(broker, "close", None)
            if callable(close):
                try:
                    close()
                except Exception as exc:  # the run's outcome matters more
                    _log.warning("options.live.close_failed", error=str(exc))
    return OptionsLiveRun(enabled=settings.live, phase=phase, portfolios=tuple(results))


@dataclass(frozen=True)
class _Run:
    state: SqliteState
    settings: OptionsLiveSettings
    live: LiveSettings
    risk: Any
    as_of: date
    clock: Clock
    publish: Publish | None
    sessions_left: SessionsLeft
    window: Any = None
    initial_cash: float = 0.0


# ---- plan -----------------------------------------------------------------------------


def _spots(
    broker: Broker, underlyings: set[str], quotes: Mapping[str, OptionQuote]
) -> dict[str, float]:
    spots: dict[str, float] = {}
    if underlyings and isinstance(broker, QuoteSource):
        try:
            for ticker, q in broker.quotes(sorted(underlyings)).items():
                ref = q.reference
                if ref is not None:
                    spots[ticker] = ref
        except Exception as exc:
            _log.warning("options.live.spot_quotes_failed", error=str(exc))
    for q in quotes.values():
        u = q.contract.underlying
        if u not in spots and q.underlying_price:
            spots[u] = q.underlying_price
    return spots


def _plan(
    run: _Run, pid: str, broker: Any, strategy: StrategyDay | None = None
) -> PortfolioOptionsRun:
    state, s = run.state, run.settings
    paper = strategy is not None and strategy.paper
    #: A real account's expiry work was done by the ``options_live`` job.
    expiry = strategy is None or paper
    booked = book_events(state, pid, broker.option_events(), clock=run.clock) if expiry else []
    tell_events(state, pid, booked, run.publish)
    account = broker.fetch_portfolio()
    positions = dict(account.positions)

    def chain(underlying: str) -> list[OptionContract]:
        rows = broker.option_chain(
            underlying,
            run.as_of,
            max_expiry_days=s.chain_max_expiry_days,
            strike_band=s.chain_strike_band,
        )
        return [r.contract for r in rows]

    items = (
        plan_expiry(
            positions,
            run.as_of,
            s.expiry,
            portfolio_id=pid,
            sessions_left=run.sessions_left,
            # a stopped strategy opens nothing, so it does not roll either
            chain=chain
            if s.expiry.action == "roll" and (strategy is None or strategy.run.running)
            else None,
        )
        if expiry
        else []
    )
    dropped: dict[str, str] = {}
    warnings: list[str] = []
    groups: tuple[Mapping[str, float], ...] = ()
    asked: list[ComboOrder] = []
    if strategy is not None:
        decision = strategy.decide(state, account, run.initial_cash)
        groups = decision.groups
        warnings.extend(decision.notes)
        asked = _strategy_orders(run, pid, strategy, decision.combos, dropped)
    closing = {leg.instrument for c in asked if c.effect == "close" for leg in c.legs}
    combos = [i.combo for i in items if i.contract.contract_id not in closing] + asked
    if not combos:
        return PortfolioOptionsRun(
            pid, "ok", events_booked=len(booked), dropped=dropped, warnings=tuple(warnings)
        )

    wanted = sorted(
        {leg.instrument for c in combos for leg in c.legs if leg.is_option}
        | {k for k in positions if is_option_id(k)}
    )
    quotes = dict(broker.option_quotes(wanted, run.as_of))
    # REQ-ADV-OPTLIVE-12: none at all means the account has no options
    # market data. Kept, so the gate and the Going live card say so.
    quotes_ok = bool(quotes) if wanted else None
    if quotes_ok is not None and not paper:
        record_check(
            state,
            pid,
            OPTION_QUOTES,
            quotes_ok,
            None if quotes_ok else NO_OPTION_QUOTES,
            clock=run.clock,
        )
    underlyings = {parse_contract_id(k).underlying for k in wanted}
    if strategy is not None:
        underlyings |= set(strategy.run.underlyings)
    spots = _spots(broker, underlyings, quotes)

    if paper:
        gate = paper_gate(quotes_ok)
    else:
        gate = options_live_state(
            s.live,
            get_stage(state, pid) if stages_enabled(state) else None,
            get_approval(state, pid).level,
            quotes=quotes_ok,
        )
    priced: list[ComboOrder] = []
    leg_limits: dict[str, dict[str, float]] = {}
    for combo in combos:
        if quotes_ok is False and combo.effect != "close":
            dropped[combo.client_id] = gate.refusal or NO_OPTION_QUOTES
            if combo.structure == "expiry_roll":
                warnings.append(f"cannot roll {combo.legs[0].instrument}: {NO_OPTION_QUOTES}")
            continue
        got = price_combo(
            combo,
            quotes,
            collar_share=s.collar_share,
            max_spread_pct=s.max_spread_pct,
            spots=spots if paper else None,
        )
        if got.combo is None:
            dropped[combo.client_id] = got.reason or "not priced"
            if combo.effect == "close" or combo.structure == "expiry_roll":
                warnings.append(f"cannot price the expiry order for {combo.legs[0].instrument}")
            continue
        priced.append(got.combo)
        leg_limits[combo.client_id] = dict(got.leg_limits or {})

    halted = _halt_refusal(state, pid, run.as_of)
    allowed: list[ComboOrder] = []
    for combo in priced:
        if combo.effect != "close" and halted is not None:
            # ADV9: a halt blocks every option open; closes still go out
            dropped[combo.client_id] = halted
            if combo.structure == "expiry_roll":
                warnings.append(f"cannot roll {combo.legs[0].instrument}: {halted}")
            continue
        if combo.effect != "close" and not gate.allowed:
            dropped[combo.client_id] = gate.refusal or "options may not open"
            if combo.structure == "expiry_roll":
                warnings.append(f"cannot roll {combo.legs[0].instrument}: {gate.refusal}")
            continue
        allowed.append(combo)

    view = replace(live_view(run.as_of, quotes, spots), groups=groups)
    losses: dict[str, KnownLoss] = {}
    if strategy is not None:
        allowed = _with_known_loss(strategy, allowed, account, view, losses, dropped)
    level = gate.level if strategy is None else strategy_level(gate.level)
    policy = live_policy(_book_policy(state, pid, run.risk), level, s)
    outcome = check_combos(
        allowed,
        portfolio=account,
        prices=contract_prices(quotes, spots),
        view=view,
        policy=policy,
        as_of=run.as_of,
        portfolio_id=pid,
    )
    dropped.update(outcome.dropped)
    _record_refusals(run, pid, outcome.refusals, strategy)
    tickets, awaiting = _write_tickets(
        run,
        pid,
        broker,
        list(outcome.kept),
        positions,
        leg_limits,
        losses=losses,
        dropped=dropped,
        paper=paper,
    )
    if warnings and strategy is None:
        _tell(
            run, pid, "Option expiry needs you", "An option expiry order could not be made.", "exp"
        )
    return PortfolioOptionsRun(
        pid,
        "ok",
        events_booked=len(booked),
        tickets=tickets,
        awaiting_approval=awaiting,
        dropped=dropped,
        warnings=tuple(warnings),
    )


def _record_refusals(
    run: _Run, pid: str, refusals: Sequence[ComboRefusal], strategy: StrategyDay | None
) -> None:
    """The combos the option rules dropped, as decision rows of this
    portfolio (REQ-ADV-OPTRISK-7). A second run of the day replaces them.
    The strategy pass has its own rows, so it never wipes those of the
    expiry pass before it."""
    from stonks.production.decisions import record_decisions

    try:
        record_decisions(
            run.state,
            tick_id=f"{OPTIONS_RUN_PREFIX}{run.as_of.isoformat()}"
            + ("" if strategy is None else ":strategy"),
            portfolio_id=pid,
            as_of=run.as_of,
            decisions=combo_decisions(refusals),
        )
    except Exception as exc:  # the explanation is a nicety, the orders are not
        _log.warning("options.live.decisions_failed", portfolio_id=pid, error=str(exc))


def paper_gate(quotes: bool | None) -> OptionsLiveState:
    """The gate of a paper portfolio: nothing real can open there, so only
    the quotes count. The strategy works under the ``spreads`` level."""
    reasons = (NO_OPTION_QUOTES,) if quotes is False else ()
    return OptionsLiveState(enabled=True, stage="sim_paper", level="spreads", reasons=reasons)


def _strategy_orders(
    run: _Run,
    pid: str,
    strategy: StrategyDay,
    combos: Sequence[ComboOrder],
    dropped: dict[str, str],
) -> list[ComboOrder]:
    """The strategy's orders that may go on: not one a ticket already works
    on, and an opening one on a real account only with the evidence and the
    documents it needs. The rest lands in ``dropped`` with its reason."""
    waiting = _waiting_contracts(run.state, pid)
    evidence = (
        None
        if strategy.paper
        else evidence_of(run.state, _owner(run.state, pid), strategy.run.fingerprint)
    )
    kept: list[ComboOrder] = []
    for combo in combos:
        why = None
        busy = sorted({leg.instrument for leg in combo.legs} & waiting)
        if busy:
            why = f"an order for {busy[0]} is already on its way"
        elif any(leg.contract and leg.contract.settlement == "cash" for leg in combo.legs):
            why = "options settled in cash (index options) are not supported here"
        elif combo.effect != "close" and evidence is not None:
            why = evidence.refusal or _real_open_refusal(run.state, pid, combo)
        if why is None:
            kept.append(combo)
        else:
            dropped[combo.client_id] = why
    return kept


def _real_open_refusal(state: SqliteState, pid: str, combo: ComboOrder) -> str | None:
    if not combo.option_legs:
        return "a strategy does not buy shares in a real account: it uses the shares you hold"
    bought = [
        leg.contract.underlying
        for leg in combo.option_legs
        if leg.side == "buy" and leg.contract is not None
    ]
    return buy_refusal(state, pid, bought)


def _waiting_contracts(state: SqliteState, pid: str) -> set[str]:
    """What the portfolio's open tickets and working orders trade."""
    from stonks.production.tickets import OPEN_STATUSES, tickets_recorded

    if not tickets_recorded(state):
        return set()
    statuses = sorted({*OPEN_STATUSES, "submitted"})
    marks = ", ".join("?" for _ in statuses)
    rows = state.sql(
        f"SELECT ticker FROM order_tickets WHERE portfolio_id = ? AND status IN ({marks})",
        [pid, *statuses],
    )
    return {r["ticker"] for r in rows}


def _owner(state: SqliteState, pid: str) -> str | None:
    rows = state.sql("SELECT owner_id FROM portfolios WHERE id = ?", [pid])
    return rows[0]["owner_id"] if rows else None


def _with_known_loss(
    strategy: StrategyDay,
    combos: Sequence[ComboOrder],
    account: Any,
    view: Any,
    losses: dict[str, KnownLoss],
    dropped: dict[str, str],
) -> list[ComboOrder]:
    """The closes, and the opens whose worst loss is known and covered
    (REQ-LEAD-OPT-3)."""
    known, refused = known_losses(
        [c for c in combos if c.effect != "close" and RUN_KEY in c.tags],
        strategy.strategy,
        account=account,
        view=view,
        base_currency=strategy.base_currency,
        convert=strategy.convert,
    )
    losses.update(known)
    dropped.update(refused)
    return [c for c in combos if c.client_id not in refused]


def _halt_refusal(state: SqliteState, pid: str, as_of: date) -> str | None:
    """Why no option may open in ``pid`` now: a global, owner or portfolio
    halt in force (kill switch, circuit breaker, operational, drift), or
    time off its owner has not confirmed (REQ-EXEC-DOWN-6). ``None`` when
    nothing holds it (owner decision ADV9, REQ-ADV-OPTLIVE-15)."""
    from stonks.production.halts import active_halts
    from stonks.production.live.downtime import hold_reason, real_money_hold

    rows = state.sql("SELECT owner_id FROM portfolios WHERE id = ?", [pid])
    halts = active_halts(state, as_of, portfolio_id=pid, user_id=rows[0][0] if rows else None)
    if halts:
        return f"trading is stopped ({halts[0].kind}): no option opens"
    hold = real_money_hold(state, pid)
    return hold_reason(hold) if hold is not None else None


def _write_tickets(
    run: _Run,
    pid: str,
    broker: Any,
    combos: list[ComboOrder],
    positions: Mapping[str, float],
    leg_limits: Mapping[str, Mapping[str, float]],
    *,
    losses: Mapping[str, KnownLoss],
    dropped: dict[str, str],
    paper: bool = False,
) -> tuple[int, int]:
    from stonks.production.tickets import submit_window, tickets_recorded, write_tickets

    if not combos or not tickets_recorded(run.state):
        return 0, 0
    orders = []
    previews: dict[str, dict[str, Any]] = {}
    closing: set[str] = set()
    for combo in combos:
        what_if = _what_if(broker, combo)
        warning = (what_if.get("what_if") or {}).get("warning")
        if RUN_KEY in combo.tags and combo.effect != "close" and names_missing_document(warning):
            dropped[combo.client_id] = f"the broker would refuse it: {warning}"[:300]
            continue
        legs = to_leg_orders(combo, positions, leg_limits[combo.client_id])
        loss = losses.get(combo.client_id)
        if RUN_KEY in combo.tags:
            _keep_combo(run, pid, combo, loss)
        for o in legs:
            multiplier = float((o.decision_context or {}).get("multiplier", 100.0))
            previews[o.client_id] = {
                "notional": round(o.quantity * float(o.limit_price or 0.0) * multiplier, 2),
                "multiplier": multiplier,
                "net_limit": combo.net_limit,
                "structure": combo.structure,
                "combo_id": combo.client_id,
                **({STRATEGY_KEY: combo.tags[STRATEGY_KEY]} if STRATEGY_KEY in combo.tags else {}),
                **(loss.preview() if loss is not None else {}),
                **what_if,
            }
            if combo.effect == "close":
                closing.add(o.client_id)
        orders.extend(legs)
    if not orders:
        return 0, 0
    auto = run.settings.auto_approve_closes
    written = write_tickets(
        run.state,
        orders,
        portfolio_id=pid,
        tick_id=None,
        as_of=run.as_of,
        window=run.window or submit_window(run.as_of, run.live.submit),
        hold=lambda o: (  # type: ignore[arg-type,return-value]
            None if paper or (auto and o.client_id in closing) else OPTIONS_HOLD
        ),
        now=datetime.now(UTC),
        previews=previews,
    )
    waiting = [t for t in written if t.awaiting_approval]
    tell_tickets(run.state, waiting, run.publish)
    awaiting = len(waiting)
    _log.info("options.live.tickets", portfolio_id=pid, written=len(written), awaiting=awaiting)
    return len(written), awaiting


def _keep_combo(run: _Run, pid: str, combo: ComboOrder, loss: KnownLoss | None) -> None:
    """Remember what the strategy asked for: the next day's book and the
    evidence are read from it."""
    expiries = [leg.contract.expiry for leg in combo.option_legs if leg.contract is not None]
    record_combo(
        run.state,
        pid,
        RunCombo(
            run_id=combo.tags[RUN_KEY],
            combo_id=combo.client_id,
            group_id=combo.group_id or combo.client_id,
            structure=combo.structure,
            underlying=min(combo.underlyings),
            effect=combo.effect,
            decided_on=run.as_of,
            first_expiry=min(expiries) if expiries else None,
            max_loss=None if loss is None else loss.amount,
            max_loss_currency=None if loss is None else loss.currency,
            max_loss_eur=None if loss is None else loss.eur,
            covered_by=None if loss is None else loss.covered_by,
        ),
        clock=run.clock,
    )


def _what_if(broker: Any, combo: ComboOrder) -> dict[str, Any]:
    try:
        p = broker.what_if_combo(combo)
    except Exception as exc:
        _log.warning("options.live.what_if_failed", combo_id=combo.client_id, error=str(exc))
        return {"what_if_error": str(exc)[:200]}
    return {
        "what_if": {
            "commission": p.commission,
            "commission_currency": p.commission_currency,
            "initial_margin_change": p.initial_margin_change,
            "maintenance_margin_change": p.maintenance_margin_change,
            "equity_with_loan_after": p.equity_with_loan_after,
            "warning": p.warning,
        }
    }


def _book_policy(state: SqliteState, pid: str, risk: Any) -> Any:
    """The global policy tightened by the owner's and the portfolio's own."""
    from stonks.accounts.book import tighter_of
    from stonks.config import RiskPolicy

    base = risk if risk is not None else RiskPolicy()
    rows = state.sql(
        "SELECT p.risk_policy_json, u.risk_policy_json AS owner_risk_json FROM portfolios p"
        " LEFT JOIN users u ON u.id = p.owner_id WHERE p.id = ?",
        [pid],
    )
    overrides = []
    if rows:
        for key in ("owner_risk_json", "risk_policy_json"):
            raw = rows[0][key]
            if raw:
                overrides.append(json.loads(raw))
    return tighter_of(base, *overrides)


# ---- watch ----------------------------------------------------------------------------


def _watch(run: _Run, pid: str, broker: Any) -> PortfolioOptionsRun:
    account = broker.fetch_portfolio()
    positions = dict(account.positions)
    today_shorts = [
        k
        for k, q in positions.items()
        if q < 0 and is_option_id(k) and parse_contract_id(k).expiry == run.as_of
    ]
    if not today_shorts:
        return PortfolioOptionsRun(pid, "ok")
    quotes = dict(broker.option_quotes(today_shorts, run.as_of))
    underlyings = {parse_contract_id(k).underlying for k in today_shorts}
    spots = _spots(broker, underlyings, quotes)
    found = expiry_watch(positions, run.as_of, run.settings.expiry, spots=spots, quotes=quotes)
    for w in found:
        _log.warning("options.live.expiry_warning", portfolio_id=pid, detail=w.text)
    if found:
        _tell(
            run,
            pid,
            "Short option expires today",
            f"{counted(len(found), 'short option')} expiring today in or near the money. Close them or "
            "they may be assigned.",
            "watch",
            level="error",
        )
    return PortfolioOptionsRun(pid, "ok", warnings=tuple(w.text for w in found))


# ---- notices --------------------------------------------------------------------------


def _tell(run: _Run, pid: str, title: str, body: str, key: str, *, level: str = "warning") -> None:
    """A high urgency notice for the owner. No tickers or amounts leave
    the server: the details are in the console."""
    from stonks.notify.events import Audience, Event
    from stonks.notify.router import configured_router

    event = Event(
        category="risk",
        level=level,  # type: ignore[arg-type]
        urgency="high",
        title=title,
        body=body,
        audience=Audience.owner_of(pid),
        dedupe_key=f"options:{key}:{pid}:{run.as_of.isoformat()}",
        deep_link="/orders/approvals",
        portfolio_id=pid,
    )
    try:
        (run.publish or configured_router(run.state).publish)(event)
    except Exception as exc:
        _log.error("options.live.notify_failed", portfolio_id=pid, error=str(exc))


__all__ = [
    "OPTIONS_HOLD",
    "ExpiryWarning",
    "OptionsLiveRun",
    "PortfolioOptionsRun",
    "option_portfolios",
    "paper_gate",
    "run_options_live",
]
