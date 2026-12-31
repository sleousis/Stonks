"""Daily gate metrics and gate reports of the live stages (roadmap 19.9).

**Gate days.** After each session the ``live_gate_days`` job writes one row
per portfolio in ``broker_paper`` or higher (:func:`record_gate_days`):

- orders sent, filled, rejected by the broker, refused by our own rules
  (not failures), and stuck (still open although the session they were for
  is over, :func:`~stonks.production.live.unfinished.unfinished_orders`: a
  stop that rests at the broker and an order sent for the next open are
  not);
- fills and fills with no commission booked;
- fill quality: the mean TCA gap (realised shortfall minus the cost
  model's estimate, in bps) of the session's orders;
- the book's return and its model book's return, for tracking error;
- unexplained reconciliation items (drift), read through
  :class:`DriftSource`.

A session is **clean** with no drift, no stuck order, every commission
booked and a rejection rate under ``max_reject_rate``. A week that is not
clean raises an alert to the owner. It never changes the stage or the
allocation (owner decision).

**Gate reports.** :func:`gate_report` checks what a promotion to the next
stage needs (design section 1), always computed at that moment. A check
whose data does not exist yet (no reconcile reports before 19.5, no
drills before 19.11) is ``unavailable``: shown, logged in the report, and
not blocking.
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, date
from typing import TYPE_CHECKING, Any, Protocol

import numpy as np

from stonks.accounts.paper import traded_follows
from stonks.backtest.market_taxes import MarketTaxSettings
from stonks.core.clock import SYSTEM_CLOCK, Clock, iso_now
from stonks.core.progress import counted
from stonks.execution.brokers.base import StopSupport
from stonks.logging import get_logger
from stonks.plans.books import MixPlan, mix_plan_running
from stonks.production.live.amount_costs import amount_checks, separate_account_check
from stonks.production.live.paper_limits import (
    PAPER_SIMULATOR_LIMITS,
    PAPER_STAGE,
    unexercised_algo_note,
    unsupported_paper_algos,
)
from stonks.production.live.practice import BrokerRoute
from stonks.production.live.settings import StageGateSettings
from stonks.production.live.stages import (
    PRACTICE,
    STAGES,
    LiveStage,
    get_stage,
    next_stage,
    stage_history,
    stages_enabled,
)
from stonks.production.live.unfinished import unfinished_orders
from stonks.production.live.uptime import window_uptime
from stonks.production.order_kinds import PLAIN_ROUTE, OrderRoute, order_routes
from stonks.store.state import SqliteState

if TYPE_CHECKING:
    from stonks.production.risk_curve import FxLoader

_log = get_logger("stonks.production.live.gates")

TABLE = "live_gate_days"
_TRADING_DAYS = 252
_BOOTSTRAP_DRAWS = 2000


# ---- the seams: drift and the model book ------------------------------------------


class DriftSource(Protocol):
    """Unexplained reconciliation items of a portfolio for a session, or
    ``None`` when there is no reconcile report to read."""

    def unexplained(self, state: SqliteState, portfolio_id: str, day: date) -> int | None: ...


class ReconcileReportDrift:
    """Reads ``reconcile_reports`` (roadmap 19.5): the unexplained items of
    the session's last end-of-day report, else of its last report of any
    kind. ``None`` when the session has no report (or on a state DB from
    before migration 034)."""

    def unexplained(self, state: SqliteState, portfolio_id: str, day: date) -> int | None:
        if not _table_exists(state, "reconcile_reports"):
            return None
        rows = state.sql(
            "SELECT items_json FROM reconcile_reports WHERE portfolio_id = ?"
            " AND as_of = ?"
            " ORDER BY CASE kind WHEN 'eod' THEN 0 ELSE 1 END, taken_at DESC LIMIT 1",
            [portfolio_id, day.isoformat()],
        )
        if not rows:
            return None
        try:
            items = json.loads(rows[0]["items_json"] or "[]")
        except (TypeError, ValueError):
            return None
        return len(items) if isinstance(items, list) else None


class ModelBook(Protocol):
    """The model book's return for a session (``None``: unknown)."""

    def session_return(self, state: SqliteState, portfolio_id: str, day: date) -> float | None: ...


class ShadowModelBook:
    """The weighted return of the model books (``shadow_portfolio_snapshots``)
    of the portfolio's approve and auto subscriptions. Active strategies
    keep a model book with ``[production] model_books = "all"``."""

    def session_return(self, state: SqliteState, portfolio_id: str, day: date) -> float | None:
        subs = state.sql(
            "SELECT strategy_id, weight FROM subscriptions WHERE portfolio_id = ?"
            " AND enabled = 1 AND mode IN ('approve', 'auto') AND weight > 0",
            [portfolio_id],
        )
        total = 0.0
        weighted = 0.0
        for sub in subs:
            rows = state.sql(
                "SELECT as_of, total_value FROM shadow_portfolio_snapshots"
                " WHERE strategy_id = ? AND as_of <= ? ORDER BY as_of DESC LIMIT 2",
                [sub["strategy_id"], day.isoformat()],
            )
            r = _period_return(rows, day)
            if r is None:
                continue
            weighted += float(sub["weight"]) * r
            total += float(sub["weight"])
        return weighted / total if total > 0 else None


# ---- one session ------------------------------------------------------------------


@dataclass(frozen=True)
class GateDay:
    portfolio_id: str
    session_date: date
    stage: LiveStage
    orders_sent: int = 0
    orders_filled: int = 0
    orders_rejected: int = 0
    orders_refused: int = 0
    stuck_orders: int = 0
    fills: int = 0
    fills_missing_commission: int = 0
    tca_orders: int = 0
    tca_gap_bps: float | None = None
    live_return: float | None = None
    model_return: float | None = None
    drift_items: int | None = None
    clean: bool = True
    computed_at: str = ""

    @property
    def reject_rate(self) -> float:
        return self.orders_rejected / self.orders_sent if self.orders_sent else 0.0

    @property
    def tracking_diff(self) -> float | None:
        if self.live_return is None or self.model_return is None:
            return None
        return self.live_return - self.model_return

    def dirty_reasons(self, settings: StageGateSettings) -> list[str]:
        """Why the session is not clean (empty: clean)."""
        out: list[str] = []
        if self.drift_items:
            out.append(f"{counted(self.drift_items, 'unexplained drift item')}")
        if self.stuck_orders:
            out.append(f"{counted(self.stuck_orders, 'stuck order')}")
        if self.fills_missing_commission:
            out.append(f"{counted(self.fills_missing_commission, 'fill')} with no commission")
        if self.orders_sent and self.reject_rate >= settings.max_reject_rate:
            out.append(f"rejection rate {self.reject_rate:.1%}")
        return out

    def as_dict(self) -> dict[str, Any]:
        out = asdict(self)
        out["session_date"] = self.session_date.isoformat()
        out["reject_rate"] = self.reject_rate
        return out


def compute_gate_day(
    state: SqliteState,
    portfolio_id: str,
    day: date,
    *,
    settings: StageGateSettings | None = None,
    drift: DriftSource | None = None,
    model: ModelBook | None = None,
    stage: LiveStage | None = None,
    clock: Clock = SYSTEM_CLOCK,
    fx_loader: FxLoader | None = None,
    routes: Mapping[str, OrderRoute] | None = None,
) -> GateDay:
    """The gate metrics of ``portfolio_id`` for the session ``day``, read
    from the ledger. Writes nothing. ``fx_loader`` converts a deposit or
    withdrawal in another currency for the book return. ``routes`` says
    what each portfolio's broker sends for an order that leaves the time in
    force open (as shipped when left out)."""
    settings = settings or StageGateSettings()
    route = (routes if routes is not None else order_routes(state)).get(portfolio_id, PLAIN_ROUTE)
    d = day.isoformat()
    orders = state.sql(
        "SELECT client_id, status, COALESCE(state, status) AS fine FROM orders"
        " WHERE portfolio_id = ? AND substr(created_at, 1, 10) = ?",
        [portfolio_id, d],
    )
    fine = [r["fine"] for r in orders]
    filled = sum(1 for r in orders if r["status"] in ("filled", "partially_filled"))
    fills = state.sql(
        "SELECT broker_exec_id, fee_currency FROM fills WHERE portfolio_id = ?"
        " AND substr(filled_at, 1, 10) = ?",
        [portfolio_id, d],
    )
    missing = sum(1 for f in fills if f["broker_exec_id"] and f["fee_currency"] is None)
    gaps = tca_gaps(state, portfolio_id, day, day)
    gate = GateDay(
        portfolio_id=portfolio_id,
        session_date=day,
        stage=stage or get_stage(state, portfolio_id),
        orders_sent=len(orders),
        orders_filled=filled,
        orders_rejected=sum(1 for s in fine if s == "rejected"),
        orders_refused=_refused(state, portfolio_id, day),
        stuck_orders=len(
            unfinished_orders(state, portfolio_id, day, clock.now(), route.time_in_force)
        ),
        fills=len(fills),
        fills_missing_commission=missing,
        tca_orders=len(gaps),
        tca_gap_bps=float(np.mean(gaps)) if gaps else None,
        live_return=_book_return(state, portfolio_id, day, fx_loader=fx_loader),
        model_return=(model or ShadowModelBook()).session_return(state, portfolio_id, day),
        drift_items=(drift or ReconcileReportDrift()).unexplained(state, portfolio_id, day),
        computed_at=iso_now(clock),
    )
    return _with_clean(gate, settings)


def record_gate_day(state: SqliteState, gate: GateDay) -> None:
    """Upsert one session's row (a rerun replaces it)."""
    row = gate.as_dict()
    row.pop("reject_rate")
    row["clean"] = int(gate.clean)
    cols = list(row)
    state.execute(
        f"INSERT INTO {TABLE} ({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)})"
        " ON CONFLICT (portfolio_id, session_date) DO UPDATE SET "
        + ", ".join(
            f"{c} = excluded.{c}" for c in cols if c not in ("portfolio_id", "session_date")
        ),
        [row[c] for c in cols],
    )


def gate_days(
    state: SqliteState,
    portfolio_id: str,
    *,
    stage: LiveStage | None = None,
    since: date | None = None,
    limit: int | None = None,
) -> list[GateDay]:
    """Stored sessions, oldest first (the newest ``limit`` when given)."""
    if not stages_enabled(state):
        return []
    clauses = ["portfolio_id = ?"]
    params: list[Any] = [portfolio_id]
    if stage is not None:
        clauses.append("stage = ?")
        params.append(stage)
    if since is not None:
        clauses.append("session_date >= ?")
        params.append(since.isoformat())
    sql = f"SELECT * FROM {TABLE} WHERE {' AND '.join(clauses)} ORDER BY session_date DESC"
    if limit is not None:
        sql += " LIMIT ?"
        params.append(limit)
    rows = state.sql(sql, params)
    return [_gate_day(r) for r in reversed(rows)]


def live_portfolios(state: SqliteState) -> list[str]:
    """Active portfolios in ``broker_paper`` or higher."""
    if not stages_enabled(state):
        return []
    rows = state.sql(
        "SELECT id FROM portfolios WHERE status = 'active' AND live_stage <> 'sim_paper'"
        " ORDER BY id"
    )
    return [r["id"] for r in rows]


@dataclass(frozen=True)
class GateDaysRun:
    day: date
    recorded: tuple[GateDay, ...] = ()
    #: Portfolios whose last week was not clean (alerted).
    dirty_weeks: tuple[str, ...] = ()


def record_gate_days(
    state: SqliteState,
    day: date,
    *,
    settings: StageGateSettings | None = None,
    drift: DriftSource | None = None,
    model: ModelBook | None = None,
    alert: Callable[[str, Sequence[GateDay]], None] | None = None,
    clock: Clock = SYSTEM_CLOCK,
    fx_loader: FxLoader | None = None,
    routes: Mapping[str, OrderRoute] | None = None,
) -> GateDaysRun:
    """Compute and store ``day`` for every live portfolio, then alert the
    owner of each one whose last week was not clean. Only alerts: the
    stage and the allocation stay as the owner set them."""
    settings = settings or StageGateSettings()
    recorded: list[GateDay] = []
    dirty: list[str] = []
    for portfolio_id in live_portfolios(state):
        try:
            gate = compute_gate_day(
                state,
                portfolio_id,
                day,
                settings=settings,
                drift=drift,
                model=model,
                clock=clock,
                fx_loader=fx_loader,
                routes=routes,
            )
            with state.transaction():
                record_gate_day(state, gate)
        except Exception as exc:  # one portfolio never stops the others
            _log.error("live.gate_day_failed", portfolio_id=portfolio_id, error=str(exc))
            continue
        recorded.append(gate)
        week = gate_days(state, portfolio_id, stage=gate.stage, limit=settings.week_sessions)
        if len(week) >= settings.week_sessions and not all(g.clean for g in week):
            dirty.append(portfolio_id)
            (alert or notify_dirty_week)(portfolio_id, week)
    return GateDaysRun(day=day, recorded=tuple(recorded), dirty_weeks=tuple(dirty))


def notify_dirty_week(portfolio_id: str, week: Sequence[GateDay]) -> None:
    """The default alert: a log line. The job passes :func:`owner_alert`."""
    _log.warning(
        "live.dirty_week",
        portfolio_id=portfolio_id,
        sessions=[g.session_date.isoformat() for g in week],
    )


def owner_alert(state: SqliteState) -> Callable[[str, Sequence[GateDay]], None]:
    """A normal-urgency push to the owner: which portfolio had a week that
    was not clean. No amounts or tickers leave the server."""
    from stonks.notify.events import Audience, Event
    from stonks.notify.router import configured_router

    def send(portfolio_id: str, week: Sequence[GateDay]) -> None:
        rows = state.sql("SELECT name FROM portfolios WHERE id = ?", [portfolio_id])
        name = rows[0]["name"] if rows else portfolio_id
        dirty = sum(1 for g in week if not g.clean)
        last = week[-1].session_date.isoformat() if week else ""
        try:
            configured_router(state).publish(
                Event(
                    category="risk",
                    level="warning",
                    urgency="normal",
                    title="Real-money week not clean",
                    body=f"{dirty} of the last {len(week)} sessions in {name} were not clean",
                    audience=Audience.owner_of(portfolio_id),
                    dedupe_key=f"live_week:{portfolio_id}:{last}",
                    deep_link=f"/profile/live/{portfolio_id}",
                    portfolio_id=portfolio_id,
                )
            )
        except Exception as exc:
            _log.error("live.dirty_week_notify_failed", portfolio_id=portfolio_id, error=str(exc))

    return send


# ---- gate reports -----------------------------------------------------------------


@dataclass(frozen=True)
class GateCheck:
    name: str
    #: ``None``: the data does not exist yet (not blocking).
    passed: bool | None
    detail: str
    value: Any = None
    required: Any = None


@dataclass(frozen=True)
class GateFacts:
    """What the service layer knows and the ledger does not: whether the
    portfolio trades at a broker, and its allocation and account profile."""

    broker_linked: bool = False
    allocation_set: bool = False
    profile_set: bool = False
    #: Protective stops are on for the whole book (REQ-EXEC-DOWN-2).
    stops_on: bool = False
    #: Whether the portfolio's broker can hold one (REQ-EXEC-DOWN-10).
    #: ``None``: no broker is linked, so nothing holds a stop.
    stop_support: StopSupport | None = None
    #: The portfolio's broker: whether it has a test account, and which
    #: order types its check-only mode takes (REQ-LEAD-COIN-18).
    route: BrokerRoute = field(default_factory=BrokerRoute)
    #: Checks the service layer ran itself and every promotion needs, such
    #: as the replay of recent sessions (roadmap 23.15).
    extra_checks: tuple[GateCheck, ...] = ()
    #: The market taxes of what the portfolio traded, for its yearly cost.
    market_taxes: MarketTaxSettings = field(default_factory=MarketTaxSettings)


@dataclass(frozen=True)
class GateInput:
    """What every gate reads."""

    state: SqliteState
    portfolio_id: str
    metrics: Mapping[str, Any]
    facts: GateFacts
    settings: StageGateSettings
    today: date


@dataclass(frozen=True)
class GateReport:
    portfolio_id: str
    from_stage: LiveStage
    #: The stage a promotion would lead to (``None`` at the top).
    target: LiveStage | None
    passed: bool
    checks: tuple[GateCheck, ...]
    metrics: Mapping[str, Any] = field(default_factory=dict[str, Any])
    computed_at: str = ""
    #: What the stage's broker does not model, read with the metrics
    #: (IBKR paper, REQ-EXEC-STAGE-10). Empty away from ``broker_paper``.
    notes: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "portfolio_id": self.portfolio_id,
            "from_stage": self.from_stage,
            "target": self.target,
            "passed": self.passed,
            "checks": [asdict(c) for c in self.checks],
            "metrics": dict(self.metrics),
            "computed_at": self.computed_at,
            "notes": list(self.notes),
        }


def stage_since(state: SqliteState, portfolio_id: str) -> date | None:
    """The day the portfolio entered its current stage (``None``: never moved)."""
    history = stage_history(state, portfolio_id, limit=1)
    return date.fromisoformat(history[0].created_at[:10]) if history else None


def stage_metrics(
    state: SqliteState,
    portfolio_id: str,
    stage: LiveStage,
    settings: StageGateSettings,
    *,
    since: date | None = None,
) -> dict[str, Any]:
    """The five numbers over the sessions recorded in ``stage``."""
    days = gate_days(state, portfolio_id, stage=stage, since=since)
    streak = 0
    for g in reversed(days):
        if not g.clean:
            break
        streak += 1
    sent = sum(g.orders_sent for g in days)
    rejected = sum(g.orders_rejected for g in days)
    diffs = [d for g in days if (d := g.tracking_diff) is not None]
    start = days[0].session_date if days else since
    gaps = tca_gaps(state, portfolio_id, start, days[-1].session_date) if days and start else []
    low, high = mean_ci(gaps)
    drift_known = [g.drift_items for g in days if g.drift_items is not None]
    uptime = window_uptime(state, portfolio_id, since=since)
    return {
        "stage": stage,
        "sessions": len(days),
        "clean_sessions": sum(1 for g in days if g.clean),
        "clean_streak": streak,
        "orders_sent": sent,
        "orders_filled": sum(g.orders_filled for g in days),
        "orders_rejected": rejected,
        "orders_refused": sum(g.orders_refused for g in days),
        "reject_rate": rejected / sent if sent else 0.0,
        "stuck_orders": sum(g.stuck_orders for g in days),
        "fills": sum(g.fills for g in days),
        "fills_missing_commission": sum(g.fills_missing_commission for g in days),
        "drift_items": sum(drift_known) if drift_known else None,
        "drift_sessions_known": len(drift_known),
        "tca_orders": len(gaps),
        "tca_gap_bps": float(np.mean(gaps)) if gaps else None,
        "tca_gap_ci_low": low,
        "tca_gap_ci_high": high,
        "tracking_sessions": len(diffs),
        "tracking_error": (
            float(np.std(diffs, ddof=1) * math.sqrt(_TRADING_DAYS)) if len(diffs) >= 2 else None
        ),
        "submit_windows": uptime.windows,
        "submit_windows_up": uptime.up,
        "uptime": uptime.share,
        "first_session": days[0].session_date.isoformat() if days else None,
        "last_session": days[-1].session_date.isoformat() if days else None,
    }


def gate_report(
    state: SqliteState,
    portfolio_id: str,
    *,
    facts: GateFacts | None = None,
    settings: StageGateSettings | None = None,
    clock: Clock = SYSTEM_CLOCK,
) -> GateReport:
    """What a promotion of ``portfolio_id`` to its next stage needs, checked
    now. ``passed`` is true when no check failed (``unavailable`` ones do
    not block)."""
    settings = settings or StageGateSettings()
    facts = facts or GateFacts()
    current = get_stage(state, portfolio_id)
    target = next_stage(current, test_account=facts.route.test_account)
    metrics = stage_metrics(
        state, portfolio_id, current, settings, since=stage_since(state, portfolio_id)
    )
    if target is None:
        checks: list[GateCheck] = [
            GateCheck("top_stage", False, "live_scale is the last stage: raise the allocation")
        ]
    else:
        checks = _GATES[target](
            GateInput(state, portfolio_id, metrics, facts, settings, clock.now().date())
        )
        checks += list(facts.extra_checks)
        weak_gap = preopen_from_lake_check(state, portfolio_id)
        if weak_gap is not None:
            checks.append(weak_gap)
        if current == PAPER_STAGE:
            titles = unsupported_paper_algos(state, portfolio_id)
            if titles:
                checks.append(GateCheck("algos_in_paper", None, unexercised_algo_note(titles)))
    notes = PAPER_SIMULATOR_LIMITS if PAPER_STAGE in (current, target) else ()
    return GateReport(
        portfolio_id=portfolio_id,
        from_stage=current,
        target=target,
        passed=all(c.passed is not False for c in checks),
        checks=tuple(checks),
        metrics=metrics,
        computed_at=iso_now(clock),
        notes=notes,
    )


def _gate_gateway_readonly(g: GateInput) -> list[GateCheck]:
    """Gate 1 (sim_paper to gateway_readonly): a broker, subscriptions that
    finished their paper days, active strategies. A portfolio a fixed mix
    plan runs has no follow: the plan's own paper days count instead, and
    it needs no lab test because it claims no edge (REQ-LEAD-PLAN-3)."""
    settings, facts = g.settings, g.facts
    plan = mix_plan_running(g.state, g.portfolio_id)
    if plan is not None:
        return _mix_plan_checks(plan, facts.broker_linked, settings.min_paper_days)
    subs = traded_follows(g.state, g.portfolio_id, today=g.today)
    short = sorted(f.strategy_id for f in subs if f.paper_days < settings.min_paper_days)
    inactive = sorted(f.strategy_id for f in subs if f.status != "active")
    fewest = min((f.paper_days for f in subs), default=0)
    return [
        GateCheck(
            "broker_linked",
            facts.broker_linked,
            "the portfolio trades at a broker"
            if facts.broker_linked
            else "link the portfolio to a broker connection first",
        ),
        GateCheck(
            "subscriptions",
            bool(subs),
            f"{counted(len(subs), 'subscription')}" if subs else "no subscription to trade",
            value=len(subs),
            required=1,
        ),
        GateCheck(
            "paper_days",
            bool(subs) and not short,
            "every subscription finished its paper days"
            if subs and not short
            else f"short of paper days: {', '.join(short) or 'none subscribed'}",
            value=fewest,
            required=settings.min_paper_days,
        ),
        GateCheck(
            "strategies_active",
            not inactive,
            "every subscribed strategy is active"
            if not inactive
            else f"not active: {', '.join(inactive)}",
        ),
    ]


def _mix_plan_checks(plan: MixPlan, broker_linked: bool, need: int) -> list[GateCheck]:
    runs = plan.acts and plan.status == "active"
    return [
        GateCheck(
            "broker_linked",
            broker_linked,
            "the portfolio trades at a broker"
            if broker_linked
            else "link the portfolio to a broker connection first",
        ),
        GateCheck(
            "subscriptions",
            runs,
            "a fixed mix plan runs this portfolio"
            if runs
            else "the plan of this portfolio is paused"
            if plan.acts
            else "the plan of this portfolio only reminds you, so let it buy on paper first",
            value=1 if runs else 0,
            required=1,
        ),
        GateCheck(
            "paper_days",
            plan.paper_days >= need,
            f"the plan held its mix on paper for {counted(plan.paper_days, 'session')}",
            value=plan.paper_days,
            required=need,
        ),
        GateCheck(
            "strategies_active",
            True,
            "a fixed mix claims no edge, so it needs no lab test",
        ),
    ]


def buyable_check(found: Mapping[str, Sequence[Any]] | None) -> GateCheck:
    """REQ-LEAD-START-3: no strategy the portfolio follows can choose an
    instrument the account may not buy. ``found`` maps each strategy to
    the :class:`~stonks.accounts.rules.buyable.Unbuyable` instruments it
    can choose (``None``: there is no account profile to ask, which its own
    check already blocks). The report names each instrument, the
    strategies that can choose it and why the account may not buy it."""
    if found is None:
        return GateCheck(
            "instruments_buyable", None, "set the account profile to check what it may buy"
        )
    by_ticker: dict[str, tuple[list[str], str]] = {}
    for strategy_id in sorted(found):
        for item in found[strategy_id]:
            ids, _ = by_ticker.setdefault(item.ticker, ([], item.reason))
            ids.append(strategy_id)
    if not by_ticker:
        return GateCheck(
            "instruments_buyable",
            True,
            "the account may buy every instrument the strategies can choose",
            value=0,
            required=0,
        )
    named = [
        f"{ticker} ({', '.join(ids)}): {reason}"
        for ticker, (ids, reason) in sorted(by_ticker.items())
    ]
    return GateCheck(
        "instruments_buyable",
        False,
        f"the account may not buy {counted(len(by_ticker), 'instrument')} the strategies can"
        f" choose: {'; '.join(named)}",
        value=sorted(by_ticker),
        required=0,
    )


def _gate_exchange_practice(g: GateInput) -> list[GateCheck]:
    """Gate 2 at an exchange with no test account (REQ-LEAD-COIN-18): all
    that ``broker_paper`` asks, and the amount to trade, which is the cash
    practice starts from."""
    from stonks.production.live.allocation import get_allocation

    found = get_allocation(g.state, g.portfolio_id)
    needed = g.facts.route.currency
    if found is None or found.amount <= 0:
        cash = GateCheck(
            "practice_cash", False, "set the allocation first: practice starts with it"
        )
    elif needed is not None and found.currency.upper() != needed.upper():
        cash = GateCheck(
            "practice_cash",
            False,
            f"set the allocation in {needed}, the currency traded at {g.facts.route.name}",
            value=found.currency,
            required=needed,
        )
    else:
        cash = GateCheck(
            "practice_cash", True, f"practice starts with {found.amount:g} {found.currency}"
        )
    return [*_gate_broker_paper(g), cash]


def _gate_broker_paper(g: GateInput) -> list[GateCheck]:
    """Gate 2 (gateway_readonly to broker_paper, REQ-EXEC-STAGE-14): the
    gateway was connected for enough sessions, every one reconciled
    cleanly against it, and nothing was sent."""
    metrics, facts, settings = g.metrics, g.facts, g.settings
    need = settings.min_gateway_readonly_sessions
    known = int(metrics["drift_sessions_known"])
    sessions = int(metrics["sessions"])
    sent = int(metrics["orders_sent"])
    return [
        GateCheck(
            "broker_linked",
            facts.broker_linked,
            "the portfolio trades at a broker"
            if facts.broker_linked
            else "link the portfolio to a broker connection first",
        ),
        _sessions(metrics, need),
        _clean(metrics, need),
        GateCheck(
            "reconciliation",
            sessions > 0 and known >= sessions,
            f"reconciled {known} of {counted(sessions, 'session')} against the gateway"
            if sessions
            else "no session reconciled against the gateway yet",
            value=known,
            required=max(sessions, 1),
        ),
        GateCheck(
            "read_only_kept",
            sent == 0,
            "no order was sent at the read-only stage"
            if sent == 0
            else f"{counted(sent, 'order')} sent at the read-only stage",
            value=sent,
            required=0,
        ),
        _uptime(metrics, settings),
    ]


#: The audit action of an opening order IBKR paper would not take at the
#: opening auction, sent as a day order instead (REQ-EXEC-BRK-19).
AUCTION_FALLBACK_ACTION = "broker.auction_fallback"


def _auction_path(g: GateInput) -> GateCheck:
    """Whether broker paper proved the opening-auction path (REQ-EXEC-BRK-19).
    Never blocking: IBKR paper does not always simulate the auction, and the
    report says so instead."""
    since = stage_since(g.state, g.portfolio_id)
    start = since.isoformat() if since else "0000"
    fallbacks = 0
    if _table_exists(g.state, "audit_log"):
        rows = g.state.sql(
            "SELECT COUNT(*) AS n FROM audit_log WHERE action = ? AND portfolio_id = ?"
            " AND created_at >= ?",
            [AUCTION_FALLBACK_ACTION, g.portfolio_id, start],
        )
        fallbacks = int(rows[0]["n"]) if rows else 0
    if fallbacks:
        return GateCheck(
            "opening_auction",
            None,
            f"IBKR paper could not prove the opening-auction path: "
            f"{counted(fallbacks, 'opening order')} went out as day orders instead",
            value=fallbacks,
        )
    # tick orders carry no time in force; the IBKR adapter sends them at the
    # opening auction ([brokers.ibkr.orders] default_time_in_force = "opg")
    rows = g.state.sql(
        "SELECT COUNT(*) AS n FROM orders WHERE portfolio_id = ? AND created_at >= ?"
        " AND status = 'filled' AND COALESCE(time_in_force, 'opg') = 'opg'"
        " AND order_type IN ('market', 'limit')",
        [g.portfolio_id, start],
    )
    filled = int(rows[0]["n"]) if rows else 0
    if not filled:
        return GateCheck(
            "opening_auction", None, "no opening-auction order filled at the broker yet"
        )
    return GateCheck(
        "opening_auction",
        True,
        f"{counted(filled, 'opening-auction order')} filled at the broker",
        value=filled,
    )


#: The warning of :func:`preopen_from_lake_check` (one fixed sentence, so
#: the console can translate it; the count is the check's value).
PREOPEN_FROM_LAKE_NOTE = (
    "this broker gives no pre-open quotes, so the overnight move was measured"
    " against the last stored price: a gap at the open can still pass"
)


def preopen_from_lake_check(state: SqliteState, portfolio_id: str) -> GateCheck | None:
    """A warning, never blocking, when a pre-open gap check of this stage
    used a stored bar because the broker gave no quote (eToro, Alpaca).
    ``None`` while every check had a broker quote."""
    from stonks.production.live.gap import PREOPEN_FROM_LAKE_ACTION

    if not _table_exists(state, "audit_log"):
        return None
    since = stage_since(state, portfolio_id)
    rows = state.sql(
        "SELECT COUNT(*) AS n FROM audit_log WHERE action = ? AND portfolio_id = ?"
        " AND created_at >= ?",
        [PREOPEN_FROM_LAKE_ACTION, portfolio_id, since.isoformat() if since else "0000"],
    )
    runs = int(rows[0]["n"]) if rows else 0
    if not runs:
        return None
    return GateCheck(
        "preopen_quotes",
        None,
        PREOPEN_FROM_LAKE_NOTE,
        value=runs,
    )


def _practice_path(g: GateInput) -> GateCheck:
    """The portfolio practised where its broker lets it: the practice stage
    never stands in for a test account the broker has."""
    route, stage = g.facts.route, g.metrics["stage"]
    needed = "broker_paper" if route.test_account else PRACTICE
    ok = stage == needed
    return GateCheck(
        "practice_path",
        ok,
        (
            f"practised at the test account of {route.name}"
            if route.test_account
            else f"practised in Stonks, as {route.name} has no test account"
        )
        if ok
        else f"{route.name} {'has a' if route.test_account else 'has no'} test account: move"
        f" down and practise in {needed}",
        value=stage,
        required=needed,
    )


def _order_checks(g: GateInput) -> GateCheck:
    """Each order type passed the exchange's check-only mode in this stay
    at the stage (REQ-LEAD-COIN-18). An exchange without one is said so,
    and its first real orders are the first proof."""
    from datetime import timedelta

    from stonks.production.live.order_checks import latest_order_checks

    route, max_age = g.facts.route, g.settings.order_check_max_age_days
    if not route.checked_orders:
        return GateCheck(
            "order_checks",
            None,
            f"{route.name} has no check-only mode: the first real orders are the first proof",
        )
    since = max(stage_since(g.state, g.portfolio_id) or date.min, g.today - timedelta(days=max_age))
    found = latest_order_checks(g.state, g.portfolio_id, since=since)
    passed = [k for k in route.checked_orders if k in found and found[k].passed]
    refused = [
        f"{k} was refused: {found[k].detail}"
        for k in route.checked_orders
        if k in found and not found[k].passed
    ]
    missing = [k for k in route.checked_orders if k not in found]
    said = refused + (
        [f"not checked in the last {max_age} days: {', '.join(missing)}"] if missing else []
    )
    return GateCheck(
        "order_checks",
        not said,
        "; ".join(said) or f"{route.name} checked every order type and would take it",
        value=passed,
        required=list(route.checked_orders),
    )


def _gate_live_small(g: GateInput) -> list[GateCheck]:
    metrics, facts, settings = g.metrics, g.facts, g.settings
    return [
        _practice_path(g),
        # an exchange has no opening auction, and orders that never left
        # Stonks prove only so much, so its check-only mode is asked instead
        _auction_path(g) if facts.route.test_account else _order_checks(g),
        _sessions(metrics, settings.min_broker_paper_sessions),
        _clean(metrics, settings.broker_paper_clean_sessions),
        _drift_known(metrics),
        GateCheck(
            "allocation_set",
            facts.allocation_set,
            "the owner set the amount to trade"
            if facts.allocation_set
            else "set the allocation by hand first",
        ),
        GateCheck(
            "account_profile_set",
            facts.profile_set,
            "the account profile is set" if facts.profile_set else "set the account profile first",
        ),
        _protective_stops(g),
        _drill(g.state, g.portfolio_id, g.today, settings.drill_max_age_days),
        *rehearsal_checks(g.state, g.portfolio_id, g.today, settings),
        _uptime(metrics, settings),
        _tracking(metrics, settings),
        *amount_checks(
            g.state,
            g.portfolio_id,
            since=stage_since(g.state, g.portfolio_id),
            sessions=int(metrics["sessions"]),
            settings=settings,
            taxes=g.facts.market_taxes,
        ),
        separate_account_check(),
    ]


def _downtime_drill(g: GateInput) -> GateCheck:
    return rehearsal_checks(g.state, g.portfolio_id, g.today, g.settings)[-1]


def rehearsal_checks(
    state: SqliteState, portfolio_id: str, today: date, settings: StageGateSettings
) -> list[GateCheck]:
    """Each rehearsal of design section 1 passed at the broker within
    ``rehearsal_max_age_days`` (REQ-EXEC-STAGE-7), then the time-off drill
    on any of the owner's portfolios within ``downtime_drill_max_age_days``
    (REQ-EXEC-DOWN-8), last."""
    from stonks.production.live.rehearsals import GATE_REHEARSALS, owner_portfolios

    checks = [
        _rehearsal(
            state, portfolio_id, [portfolio_id], kind, today, settings.rehearsal_max_age_days
        )
        for kind in GATE_REHEARSALS
    ]
    checks.append(
        _rehearsal(
            state,
            portfolio_id,
            owner_portfolios(state, portfolio_id),
            "downtime",
            today,
            settings.downtime_drill_max_age_days,
        )
    )
    return checks


def _rehearsal(
    state: SqliteState,
    portfolio_id: str,
    portfolio_ids: list[str],
    kind: str,
    today: date,
    max_age_days: int,
) -> GateCheck:
    from stonks.production.live.rehearsals import KIND_TITLES, latest_rehearsal

    name = f"rehearsal_{kind}"
    title = KIND_TITLES[kind]
    run = f"rehearse it, then run `stonks live rehearsal record {portfolio_id} --kind {kind}`"
    latest = latest_rehearsal(state, portfolio_ids, kind)
    if latest is None:
        return GateCheck(name, False, f"no {title} yet: {run}", required=max_age_days)
    age = (today - latest.ran_at.astimezone(UTC).date()).days
    if not latest.passed:
        failed = ", ".join(c.name for c in latest.checks if not c.ok) or "no check"
        return GateCheck(
            name,
            False,
            f"last {title} failed {counted(age, 'day')} ago ({failed}): fix it and {run}",
            value=age,
            required=max_age_days,
        )
    ok = age <= max_age_days
    return GateCheck(
        name,
        ok,
        f"last {title} passed {counted(age, 'day')} ago"
        if ok
        else f"last {title} passed {counted(age, 'day')} ago, older than {max_age_days} days: {run}",
        value=age,
        required=max_age_days,
    )


def _protective_stops(g: GateInput) -> GateCheck:
    """Real money needs protective stops that are on and that the broker can
    hold (REQ-EXEC-DOWN-10), or the owner's written word that its positions
    have none while Stonks is off (owner decision EXEC12, REQ-EXEC-DOWN-2).
    The detail says which, and names a broker that cannot hold one."""
    from stonks.production.live.stop_choice import stop_risk_acceptance

    def verdict(passed: bool, detail: str, value: str) -> GateCheck:
        return GateCheck("protective_stops", passed, detail, value=value, required="on")

    support = g.facts.stop_support
    cannot = support.sentence if support is not None else None
    if g.facts.stops_on and support is not None and support.holds:
        return verdict(True, "protective stops are on", "on")
    accepted = stop_risk_acceptance(g.state, g.portfolio_id)
    if accepted is not None:
        return verdict(
            True,
            (f"{cannot}. The" if cannot else "protective stops are off: the")
            + f" owner accepted in writing on {accepted.accepted_at[:10]} that positions have"
            " no stop while Stonks is off",
            "risk_accepted",
        )
    if cannot is not None:
        return verdict(
            False,
            f"{cannot}. Accept in writing that positions have no stop while Stonks is off, or"
            " use a broker where Stonks can place one",
            "broker_cannot",
        )
    if g.facts.stops_on:
        return verdict(
            False, "protective stops are on, but no broker is linked to hold them", "no_broker"
        )
    return verdict(
        False,
        "turn protective stops on, or accept in writing that positions have no stop while"
        " Stonks is off",
        "off",
    )


def _gate_live_scale(g: GateInput) -> list[GateCheck]:
    metrics, settings = g.metrics, g.settings
    fills = int(metrics["orders_filled"])
    low = metrics["tca_gap_ci_low"]
    return [
        _sessions(metrics, settings.min_live_small_sessions),
        _clean(metrics, settings.live_small_clean_sessions),
        _drift_known(metrics),
        GateCheck(
            "filled_orders",
            fills >= settings.min_live_fills,
            f"{counted(fills, 'filled live order')}",
            value=fills,
            required=settings.min_live_fills,
        ),
        GateCheck(
            "tca_gap",
            None if low is None else low <= 0,
            "no TCA gap interval yet (needs two orders with a cost estimate)"
            if low is None
            else (
                f"95% interval {low:.1f} to {metrics['tca_gap_ci_high']:.1f} bps"
                + (" includes zero or sits below it" if low <= 0 else ": the model is too cheap")
            ),
            value=metrics["tca_gap_bps"],
            required="interval low <= 0",
        ),
        _protective_stops(g),
        _drill(g.state, g.portfolio_id, g.today, settings.drill_max_age_days),
        _downtime_drill(g),
        _uptime(metrics, settings),
        _tracking(metrics, settings),
    ]


_GATES: dict[LiveStage, Callable[[GateInput], list[GateCheck]]] = {
    "gateway_readonly": _gate_gateway_readonly,
    "broker_paper": _gate_broker_paper,
    PRACTICE: _gate_exchange_practice,
    "live_small": _gate_live_small,
    "live_scale": _gate_live_scale,
}
assert set(_GATES) == set(STAGES[1:])


def _sessions(metrics: Mapping[str, Any], need: int) -> GateCheck:
    n = int(metrics["sessions"])
    return GateCheck(
        "sessions",
        n >= need,
        f"{counted(n, 'session')} recorded in {metrics['stage']}",
        value=n,
        required=need,
    )


def _clean(metrics: Mapping[str, Any], need: int) -> GateCheck:
    streak = int(metrics["clean_streak"])
    return GateCheck(
        "clean_sessions",
        streak >= need,
        f"clean for the last {counted(streak, 'session')}",
        value=streak,
        required=need,
    )


def _drift_known(metrics: Mapping[str, Any]) -> GateCheck:
    known = int(metrics["drift_sessions_known"])
    if known == 0:
        return GateCheck(
            "reconciliation",
            None,
            "unavailable: no reconcile report yet (roadmap 19.5)",
        )
    return GateCheck(
        "reconciliation",
        known >= int(metrics["sessions"]),
        f"reconciled {known} of {counted(metrics['sessions'], 'session')}",
        value=known,
        required=metrics["sessions"],
    )


def _drill(state: SqliteState, portfolio_id: str, today: date, max_age_days: int) -> GateCheck:
    """The latest kill switch drill for the portfolio, or a global one,
    passed and ran in the last ``max_age_days`` days (``[production.live.stages]
    drill_max_age_days``). Without one, or when the latest failed, the gate
    is blocked."""
    from stonks.production.drills import latest_drill

    run = "run `stonks halts drill`"
    if not _table_exists(state, "kill_switch_drills"):
        return GateCheck(
            "kill_switch_drill",
            False,
            f"no drills table: run `stonks db init`, then {run}",
            required=max_age_days,
        )
    latest = latest_drill(state, portfolio_id)
    if latest is None:
        return GateCheck(
            "kill_switch_drill",
            False,
            f"no passing Stop trading drill yet: {run}",
            required=max_age_days,
        )
    age = (today - latest.ran_at.astimezone(UTC).date()).days
    if not latest.passed:
        return GateCheck(
            "kill_switch_drill",
            False,
            f"last Stop trading drill failed {counted(age, 'day')} ago: fix it and {run}",
            value=age,
            required=max_age_days,
        )
    ok = age <= max_age_days
    return GateCheck(
        "kill_switch_drill",
        ok,
        f"last passing drill {counted(age, 'day')} ago"
        if ok
        else f"last passing drill {counted(age, 'day')} ago, older than {max_age_days} days: {run}",
        value=age,
        required=max_age_days,
    )


def _uptime(metrics: Mapping[str, Any], settings: StageGateSettings) -> GateCheck:
    """The share of the stage's submit windows with the gateway up
    (REQ-EXEC-STAGE-6). No window checked yet does not block."""
    windows = int(metrics["submit_windows"])
    up = int(metrics["submit_windows_up"])
    need = settings.min_window_uptime
    if not windows:
        return GateCheck(
            "uptime", None, "no submit window checked by the broker health job yet", required=need
        )
    share = up / windows
    return GateCheck(
        "uptime",
        share >= need,
        f"the gateway was up in {up} of {windows} submit windows ({share:.0%})",
        value=share,
        required=need,
    )


def drill_check(state: SqliteState, portfolio_id: str, today: date, max_age_days: int) -> GateCheck:
    """The kill switch drill check every gate past broker paper runs."""
    return _drill(state, portfolio_id, today, max_age_days)


def _tracking(metrics: Mapping[str, Any], settings: StageGateSettings) -> GateCheck:
    te = metrics["tracking_error"]
    limit = settings.max_tracking_error
    if te is None:
        return GateCheck(
            "tracking_error", None, "no test book returns to compare yet", required=limit
        )
    if limit is None:
        return GateCheck("tracking_error", None, f"{te:.2%} a year (reported only)", value=te)
    return GateCheck("tracking_error", te <= limit, f"{te:.2%} a year", value=te, required=limit)


# ---- internals --------------------------------------------------------------------


def _with_clean(gate: GateDay, settings: StageGateSettings) -> GateDay:
    from dataclasses import replace

    return replace(gate, clean=not gate.dirty_reasons(settings))


def _gate_day(row: Any) -> GateDay:
    return GateDay(
        portfolio_id=row["portfolio_id"],
        session_date=date.fromisoformat(row["session_date"]),
        stage=row["stage"],
        orders_sent=int(row["orders_sent"]),
        orders_filled=int(row["orders_filled"]),
        orders_rejected=int(row["orders_rejected"]),
        orders_refused=int(row["orders_refused"]),
        stuck_orders=int(row["stuck_orders"]),
        fills=int(row["fills"]),
        fills_missing_commission=int(row["fills_missing_commission"]),
        tca_orders=int(row["tca_orders"]),
        tca_gap_bps=row["tca_gap_bps"],
        live_return=row["live_return"],
        model_return=row["model_return"],
        drift_items=row["drift_items"],
        clean=bool(row["clean"]),
        computed_at=row["computed_at"],
    )


def _table_exists(state: SqliteState, name: str) -> bool:
    rows = state.sql("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", [name])
    return bool(rows)


def _period_return(rows: Sequence[Any], day: date) -> float | None:
    """The return into ``day`` from the two newest rows (newest first)."""
    if len(rows) < 2 or rows[0]["as_of"] != day.isoformat():
        return None
    now, before = float(rows[0]["total_value"]), float(rows[1]["total_value"])
    return now / before - 1.0 if before > 0 else None


def _book_return(
    state: SqliteState, portfolio_id: str, day: date, *, fx_loader: FxLoader | None = None
) -> float | None:
    """The book's return into ``day`` from its last snapshot of each day,
    with deposits and withdrawals taken out (``production.risk_curve``)."""
    rows = state.sql(
        "SELECT as_of, total_value FROM portfolio_snapshots s WHERE portfolio_id = ?"
        " AND as_of <= ? AND id = (SELECT MAX(id) FROM portfolio_snapshots"
        " WHERE portfolio_id = s.portfolio_id AND as_of = s.as_of)"
        " ORDER BY as_of DESC LIMIT 2",
        [portfolio_id, day.isoformat()],
    )
    if len(rows) < 2 or rows[0]["as_of"] != day.isoformat():
        return None
    from stonks.production.risk_curve import adjusted_curve

    # a deposit or withdrawal between the two snapshots is not a return
    points = [(date.fromisoformat(r["as_of"]), float(r["total_value"])) for r in reversed(rows)]
    (_, before), (_, now) = adjusted_curve(state, portfolio_id, points, fx_loader=fx_loader)
    return now / before - 1.0 if before > 0 else None


@dataclass(frozen=True)
class OrderGap:
    """One filled order's realised cost over the estimate."""

    gap_bps: float
    strategy_id: str | None
    #: The kind of order, an algo by name (``production.order_kinds``).
    kind: str


def order_gaps(
    state: SqliteState,
    portfolio_id: str,
    start: date,
    end: date,
    *,
    default_broker: str = "simulated",
) -> list[OrderGap]:
    """Realised shortfall minus the estimate, per filled order decided in
    ``[start, end]``, in bps, oldest first."""
    from stonks.production.tca import load_order_tca

    out: list[OrderGap] = []
    for row in load_order_tca(
        state, portfolio_id, since=start, until=end, default_broker=default_broker
    ):
        realised, expected = row.shortfall.total_bps, row.shortfall.expected_bps
        if realised is None or expected is None or row.shortfall.filled_notional <= 0:
            continue
        if math.isfinite(realised - expected):
            out.append(OrderGap(realised - expected, row.strategy_id, row.kind_key))
    return out


def tca_gaps(state: SqliteState, portfolio_id: str, start: date, end: date) -> list[float]:
    """The :func:`order_gaps` as plain numbers."""
    return [g.gap_bps for g in order_gaps(state, portfolio_id, start, end)]


def mean_ci(values: Sequence[float]) -> tuple[float | None, float | None]:
    """A bootstrap 95% interval of the mean (fixed seed, so a report is
    reproducible). ``None`` with fewer than two values."""
    if len(values) < 2:
        return None, None
    data = np.asarray(values, dtype=float)
    rng = np.random.default_rng(0)
    means = rng.choice(data, size=(_BOOTSTRAP_DRAWS, data.size), replace=True).mean(axis=1)
    return float(np.percentile(means, 2.5)), float(np.percentile(means, 97.5))


def _refused(state: SqliteState, portfolio_id: str, day: date) -> int:
    """Orders our own rules dropped in the session's ticks (risk
    adjustments to zero). Not failures: counted apart from rejections."""
    rows = state.sql(
        "SELECT summary_json FROM tick_runs WHERE id LIKE ? AND status <> 'running'",
        [f"tick_{day.isoformat()}_%"],
    )
    count = 0
    for r in rows:
        try:
            summary = json.loads(r["summary_json"] or "{}")
        except ValueError:
            continue
        if summary.get("dry_run"):
            continue
        book = summary.get("portfolios", {}).get(portfolio_id)
        if book is None and summary.get("portfolio_id") == portfolio_id:
            book = summary
        for adj in (book or {}).get("risk_adjustments", []):
            if isinstance(adj, dict) and float(adj.get("adjusted_quantity") or 0) <= 0:
                count += 1
    return count
