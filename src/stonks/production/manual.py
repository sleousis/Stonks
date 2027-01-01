"""Manual orders (roadmap 20.1): a person places, changes or cancels an
order on one of their portfolios, next to what the strategies do.

A manual order takes the same road as a tick's orders, minus the signal:

1. **Idempotent by client id.** The caller may name a key; the ledger id is
   ``manual:<portfolio>:<key>``. Placing the same key again returns the
   recorded order and places nothing. The same key for a different order
   is refused.
2. **Halts.** Every trade gate (the kill switch, breaker trips, the
   operational halt) is read for the portfolio, its owner and a paper
   account's broker portfolio. ``all`` refuses every order, ``buys``
   refuses orders that do not reduce a position. The gates run as a dry
   run: an order request never writes a breaker trip.
3. **Every risk rule** of the book's policy (``apply_risk``, the account
   rules and live safeguards included once they are registered rules),
   against the whole book at the latest closes. A rule that would drop the
   order refuses it. A rule that would shrink it refuses it too, unless the
   caller allowed a smaller order (``allow_reduce``): a person never gets a
   different order than the one they asked for by surprise.
4. **Execution.** A simulated book fills at once through the simulated
   broker at the latest close (a limit order only when that close is at or
   better than its limit, else it is recorded as rejected), and the fill,
   the order and a new ledger snapshot are written in one transaction. A
   book at a broker goes through the broker seam: the order row is
   committed ``pending`` before the submit and synced by client id after,
   exactly like the tick (``reconcile_order``).

   Strategy orders in a paper book fill at the next open, like a backtest
   (P21, ``production.paper_fills``). Manual orders keep the latest close on
   purpose: they have no backtest to match, the person sees and accepts the
   price on the ticket, and manual holdings stay out of every strategy's
   decisions, attribution and go-live evidence.

A trade plan (roadmap 23.4) may ride along: a stop and a target, checked
against the entry (the limit, else the latest close). They are kept in the
order's decision context. In a book at a broker, a filled entry with a stop
gets a protective stop order (:mod:`stonks.production.manual_stops`), and a
manual exit joins the working stop's OCA group. The ``manual_discipline``
rule sees today's manual trading through ``RiskContext.manual``.

Every manual order is recorded with ``origin = 'manual'``, no strategy, who
placed it and why (migration 027), and an ``audit_log`` row. The tick never
trades manual holdings (``ownership.manual_positions``).

A change is a cancel and a replace: the working order is cancelled at the
broker, then a new order (``<first id>.r<n>``, ``replaces_client_id`` set)
goes through the whole road again. Only orders still working can change,
so on a simulated book (which fills at once) nothing can. The broker's
fills are booked before the new size is worked out and again after the
cancel. A cancel the broker only acknowledged is looked at again for a few
seconds; when it shows later, sending the change again places it.
"""

from __future__ import annotations

import re
import time
import uuid
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime
from typing import Any, Literal

from stonks.accounts.audit import AuditLog
from stonks.backtest.costs import Trade
from stonks.config import RiskPolicy
from stonks.core.corporate_actions import CorporateActions
from stonks.core.progress import counted
from stonks.core.protocols import Broker
from stonks.core.types import Fill, Order, OrderSide, OrderStatus, Portfolio
from stonks.execution.brokers.base import (
    OrderCanceller,
    OrderStateSource,
    refuses_stops,
)
from stonks.execution.instrument_routes import route_refusal
from stonks.execution.order_state import unknown_orders
from stonks.execution.orders import classify_all
from stonks.execution.reconcile import NON_TERMINAL_STATUSES, reconcile_order, reconcile_orders
from stonks.execution.send import BUSY_WORDS, halt_holding, send_one
from stonks.fx import load_fx_rates
from stonks.fx.book import BookFx, load_book_fx
from stonks.logging import get_logger
from stonks.portfolio.lots import LotRule, book_lot_rule
from stonks.portfolio.pipeline import orders_to_book, orders_to_native
from stonks.production import send_lock as send_locks
from stonks.production.asked_price import ASKED_KEY, AskedPrice, asked_price
from stonks.production.corporate_actions import load_corporate_actions
from stonks.production.fat_finger import (
    FatFingerSettings,
    LargeOrder,
    confirms,
    large_order,
    manual_order_history,
    manual_quantity_history,
)
from stonks.production.financing import short_account
from stonks.production.hooks import GateContext, run_gates
from stonks.production.live.context import LiveContext
from stonks.production.live.downtime import real_money_hold
from stonks.production.live.paper_controls import paper_controls
from stonks.production.manual_history import manual_context
from stonks.production.manual_stops import sync_manual_stops, working_manual_stop
from stonks.production.not_trading import fetched_every_evening, find_not_trading
from stonks.production.order_overrides import (
    OrderOverride,
    OverrideRefused,
    usable_override,
    use_override,
)
from stonks.production.ownership import manual_positions, owned_positions, traded_tickers
from stonks.production.price_loss import (
    PriceEvidence,
    VendorWatch,
    stale_positions,
    watch_book,
)
from stonks.production.prices import load_prices
from stonks.production.risk import (
    RiskResult,
    apply_risk,
    build_risk_context,
    needs_risk_context,
)
from stonks.production.rules import RiskContext
from stonks.production.rules._common import settings_of
from stonks.production.rules.tradable_scope import outside_scope
from stonks.production.tca import expected_cost_bps
from stonks.production.tick import (
    TickSettings,
    _asset_classes,
    _load_or_seed_portfolio,
    _record_fill,
    _record_order,
    _snapshot_portfolio,
)
from stonks.production.trade_plan import (
    PlanError,
    PlanSize,
    check_plan,
    reward_risk,
    size_from_risk,
)
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState

_log = get_logger("stonks.production.manual")

MANUAL_ORIGIN = "manual"
ManualOrderType = Literal["market", "limit", "stop", "stop_limit"]
#: How long a manual order works at the broker (REQ-EXEC-MAN-13): the
#: session, or until cancelled (stops only).
ManualTimeInForce = Literal["day", "gtc"]
_STOPS = ("stop", "stop_limit")
_QTY_EPS = 1e-9
#: How long a change looks again at a cancel the broker only acknowledged
#: before it answers (seconds), and how often it looks.
CHANGE_CANCEL_WAIT_S = 5.0
_CANCEL_POLL_S = 0.25
#: The audit action that keeps a change open whose cancel showed too late.
_CHANGE_WAITING = "order.change_waiting"
#: The suffix a replacement order's client id carries (``.r1``, ``.r2``, ...).
_REPLACED = re.compile(r"\.r\d+$")


#: A ticket field a refusal can name, so the console shows it there.
RefusedField = Literal[
    "ticker", "quantity", "limit_price", "order_type", "trigger_price", "time_in_force"
]


class ManualOrderRefused(Exception):
    """The order was not placed. ``adjustments`` lists what the risk rules
    would have done (each ``RiskAdjustment.as_dict``)."""

    def __init__(
        self,
        message: str,
        *,
        adjustments: tuple[dict[str, Any], ...] = (),
        halt: dict[str, Any] | None = None,
        field: RefusedField | None = None,
    ) -> None:
        super().__init__(message)
        self.adjustments = adjustments
        #: The stored halt that refused it (``halts.halt_ref``), if one did.
        self.halt = halt
        #: The ticket field to fix, when one is to blame (REQ-EXEC-MAN-15).
        self.field = field


class LargeOrderUnconfirmed(ManualOrderRefused):
    """A large opening order (REQ-PORT-PRE-14) arrived without its amount
    typed back. ``large`` says how large and why."""

    def __init__(self, large: LargeOrder) -> None:
        super().__init__(
            f"this order is worth {large.notional:,.2f}: "
            + "; ".join(large.reasons)
            + ". Type the amount to confirm it."
        )
        self.large = large


class ManualOrderBusy(ManualOrderRefused):
    """Another send for the portfolio is running. Nothing was written, sent
    or cancelled, so the same call can be made again."""

    def __init__(self) -> None:
        super().__init__(f"{BUSY_WORDS}. Nothing was sent, so try again in a moment")


class ManualOrderNotFound(LookupError):
    """No such order in that portfolio."""


@dataclass(frozen=True)
class ManualOrder:
    portfolio_id: str
    ticker: str
    side: OrderSide
    quantity: float
    #: Why the person trades (recorded on the order and in the audit log).
    reason: str
    #: Who placed it (``user:<id>`` or ``service:<name>``).
    actor: str
    order_type: ManualOrderType = "market"
    limit_price: float | None = None
    #: The caller's idempotency key; a random one when ``None``.
    client_key: str | None = None
    #: Place a smaller order when a risk rule shrinks it (else refuse).
    allow_reduce: bool = False
    #: The client id of the order this one replaces (a change).
    replaces: str | None = None
    #: The trade plan (roadmap 23.4): a protective stop and a target.
    stop_price: float | None = None
    target_price: float | None = None
    #: The amount the person typed to confirm a large order (REQ-PORT-PRE-14).
    confirm_amount: float | None = None
    #: The trigger of a stop or stop-limit order (REQ-EXEC-MAN-13). Not the
    #: trade plan's protective ``stop_price``.
    trigger_price: float | None = None
    #: ``day`` or ``gtc`` (stops only). ``None``: the broker's default.
    time_in_force: ManualTimeInForce | None = None
    #: A one-time override that waives one rule (REQ-PORT-PRE-11).
    override_id: str | None = None
    #: What the person chose, when a change resends the price band's limit of
    #: a market order. ``None``: ``order_type`` and ``limit_price`` say it.
    asked: AskedPrice | None = None
    #: The broad fund a fixed mix plan may hold whole (REQ-PORT-RULE-5). Only
    #: the plans service sets it, for its own buy. No request can.
    whole_fund: str | None = None


@dataclass(frozen=True)
class ManualBook:
    """The portfolio a manual order trades in, as the tick would see it."""

    portfolio_id: str
    owner_id: str | None
    risk: RiskPolicy
    initial_cash: float
    allow_short: bool = False
    #: A paper account's broker portfolio (its halts stop this book too).
    parent_id: str | None = None
    #: The broker of a book that trades at one; ``None``: simulated fills
    #: on the Stonks ledger.
    broker: Broker | None = None
    #: The book trades real money (the manual discipline rule's stop check).
    live: bool = False
    #: The portfolio's currency, for a book at a broker (its cash is in it).
    #: ``None``: one unit, nothing converted, as in a simulated book.
    currency: str | None = None
    #: The fat-finger confirmation (REQ-PORT-PRE-14); ``None`` is off.
    fat_finger: FatFingerSettings | None = None
    #: The broker kind or provider orders go through, ``None`` for simulated
    #: fills, and the tickers pinned to an id there
    #: (:mod:`stonks.execution.instrument_routes`).
    route: str | None = None
    route_pins: frozenset[str] = frozenset()


@dataclass(frozen=True)
class ManualResult:
    client_id: str
    #: The ledger status, or ``preview`` for a dry run.
    status: OrderStatus | Literal["preview"]
    requested_quantity: float
    #: The quantity placed (after risk, when ``allow_reduce``).
    quantity: float
    #: The latest close the order was checked and priced at.
    reference_price: float
    #: The average fill price, when it filled.
    fill_price: float | None = None
    reason: str | None = None
    adjustments: tuple[dict[str, Any], ...] = ()
    #: The client id was placed before; nothing new was sent.
    duplicate: bool = False
    #: A halt that limits the book (its reason), even when the order passed.
    halt: str | None = None
    extra: Mapping[str, Any] = field(default_factory=dict)
    #: The trade plan checked with the order (roadmap 23.4).
    stop_price: float | None = None
    target_price: float | None = None
    #: The gain at the target over the loss at the stop.
    reward_risk: float | None = None
    #: The protective stop placed at the broker for this entry, if any.
    protective_stop: str | None = None
    #: Why the broker cannot hold the planned stop (REQ-EXEC-DOWN-10): the
    #: plan is only recorded then, as in a simulated book.
    stop_note: str | None = None
    #: Set when the order is large and needs its amount typed (PRE-14).
    large_order: LargeOrder | None = None
    #: A preview of a simulated book only: whether the order fills when it is
    #: placed. ``False`` is a limit the last close does not meet, with
    #: ``reason`` saying so. ``None``: the broker decides.
    fills_now: bool | None = None
    #: A preview only: the order as it would be sent, and what the live
    #: safeguards read from the broker (its account and quotes), for
    #: :mod:`stonks.production.manual_preview`.
    order: Order | None = None
    live_context: LiveContext | None = None


def manual_client_id(portfolio_id: str, key: str | None = None) -> str:
    """``manual:<portfolio>:<key>``, with a random key when none is given."""
    return f"manual:{portfolio_id}:{key or uuid.uuid4().hex[:16]}"


def _utcnow() -> datetime:
    return datetime.now(UTC)


# ---- place ---------------------------------------------------------------------------


def place_manual_order(
    state: SqliteState,
    lake: DuckDBLake,
    order: ManualOrder,
    book: ManualBook,
    tick: TickSettings,
    *,
    preview: bool = False,
    now: datetime | None = None,
    amount_confirmed: bool = False,
) -> ManualResult:
    """Check and place ``order`` (see the module doc). ``preview`` runs every
    check and returns what would be placed without writing or sending
    anything. ``amount_confirmed``: the preview of a change just accepted the
    typed amount for this many shares or more. Raises
    :class:`ManualOrderRefused` when a check fails."""
    now = now or _utcnow()
    as_of = now.date()
    tick = tick.with_market_taxes(lake, [order.ticker], as_of)
    client_id = (
        manual_client_id(book.portfolio_id, order.client_key)
        if order.replaces is None
        else _successor_id(state, order.replaces)
    )
    existing = _existing(state, client_id)
    if existing is not None:
        return _duplicate(existing, order, book.portfolio_id)
    if _tick_running(state):
        raise ManualOrderRefused("a tick is running now; try again when it has finished")
    if order.quantity <= 0:
        raise ManualOrderRefused("the quantity must be positive")
    if order.order_type == "limit" and (order.limit_price is None or order.limit_price <= 0):
        raise ManualOrderRefused("a limit order needs a positive limit price")
    _check_ticket(order)

    external = book.broker is not None
    if order.order_type in _STOPS and not external:
        raise ManualOrderRefused(
            "a stop order rests at a broker until it triggers, and a simulated book fills at "
            "once or not at all, so place a market or limit order here",
            field="order_type",
        )
    refused = refuses_stops(book.broker)
    if order.order_type in _STOPS and refused is not None:
        raise ManualOrderRefused(
            f"Stonks cannot place a stop order at {refused.broker}: {refused.why_not}. Choose another"
            " order type",
            field="order_type",
        )
    marker = 0
    actions = CorporateActions()
    if external:
        assert book.broker is not None
        # the account counts in today's shares, the ledger in those of each fill
        actions = load_corporate_actions(lake, traded_tickers(state, [book.portfolio_id]))
        if not isinstance(book.broker, OrderStateSource):
            raise ManualOrderRefused(
                "this book's broker cannot look orders up by client id, so a manual order "
                "could not be reconciled"
            )
        if not preview:
            reconcile_orders(book.broker, state, portfolio_id=book.portfolio_id)
            sync_manual_stops(state, book.broker, book.portfolio_id, actions, on=as_of)
        # 19.8: the reconciliation gate. While an order of the book is still
        # ``unknown`` at the broker, nothing new is sent (as in the tick).
        unresolved = unknown_orders(state, book.portfolio_id)
        if unresolved:
            raise ManualOrderRefused(
                f"{counted(len(unresolved), 'order')} of this book in an unknown state at the "
                "broker; wait until they are reconciled"
            )
        portfolio = book.broker.fetch_portfolio()
    else:
        marker = _snapshot_marker(state, book.portfolio_id)
        portfolio = _load_or_seed_portfolio(state, book.initial_cash, book.portfolio_id)

    _check_scope(order, book, portfolio, _asset_classes(lake, [order.ticker]))
    _check_trading(order, portfolio, lake, tick, now)
    held = [t for t, q in portfolio.positions.items() if abs(q) > _QTY_EPS]
    priced = load_prices(
        lake, [order.ticker], held, as_of, max_staleness_days=tick.max_price_staleness_days
    )
    price = priced.prices.get(order.ticker)
    # a position can always be closed, at the last price there is (P28)
    closes = _closes(order, portfolio)
    if price is None or price <= 0 or (order.ticker not in priced.fresh and not closes):
        raise _no_price(order.ticker, priced.last_dates.get(order.ticker), tick)
    vendor = (
        watch_book(lake, [order.ticker], tick.live.price_sources, now, state=state, as_of=as_of)
        if book.live
        else None
    )
    if vendor is not None and not closes and not vendor.gone:
        _check_source(order.ticker, vendor)
    lots = tick.lot_rule(external=external)
    if external:
        lots = book_lot_rule(lots, book.broker, [order.ticker])
    _check_lots(
        order,
        lots,
        _asset_classes(lake, [order.ticker]),
        float(price),
        held=float(portfolio.positions.get(order.ticker, 0.0)),
    )
    _check_trigger(order, float(price))

    plan = _check_plan(order, book, portfolio, float(price))

    proposed = Order(
        client_id=client_id,
        ticker=order.ticker,
        side=order.side,
        quantity=float(order.quantity),
        order_type=order.order_type,
        limit_price=order.limit_price if order.order_type in ("limit", "stop_limit") else None,
        stop_price=order.trigger_price if order.order_type in _STOPS else None,
        time_in_force=order.time_in_force,
        portfolio_id=book.portfolio_id,
    )
    if book.allow_short:
        legs = classify_all([proposed], portfolio.positions)
        if len(legs) > 1:
            raise ManualOrderRefused(
                "this order would close a position and open the other way; place the close "
                "and the new position as two orders"
            )
        proposed = legs[0]
        # the leg's id may carry a side token (``#short``): it names the order
        client_id = proposed.client_id

    if not preview:
        # the gates below write nothing, so time off is put on record here:
        # its owner can then confirm it at once, not only after the daily run
        try:
            real_money_hold(state, book.portfolio_id)
        except Exception as exc:  # the gate below still holds new entries
            _log.error("manual.downtime_unread", portfolio_id=book.portfolio_id, error=str(exc))
    verdict = run_gates(
        GateContext(
            state=state,
            as_of=as_of,
            portfolio_id=book.portfolio_id,
            owner_id=book.owner_id,
            dry_run=True,
            policy=book.risk,
            parent_portfolio_id=book.parent_id,
            fx_loader=lambda codes: load_fx_rates(lake, codes),
            prices=PriceEvidence(
                stale=stale_positions(
                    _own_holdings(state, book, held, actions, as_of),
                    priced.fresh,
                    priced.last_dates,
                ),
                vendor=vendor,
            ),
        ),
        _log,
    )
    halt_reason = verdict.reason if verdict is not None else None
    if verdict is not None and (verdict.halt == "all" or not _reduces(proposed, portfolio)):
        raise ManualOrderRefused(
            f"trading is halted for this portfolio: {verdict.reason}",
            halt=_blocking_halt(verdict, proposed, portfolio),
        )

    asset_classes = _asset_classes(lake, [order.ticker, *held])
    prices = dict(priced.prices)
    context = book_risk_context(
        state,
        lake,
        book,
        tick,
        portfolio,
        prices,
        asset_classes,
        as_of,
        universe=[order.ticker],
        volumes=priced.volumes,
    )
    plain = RiskContext(
        portfolio=portfolio,
        prices=prices,
        asset_classes=asset_classes,
        policy=book.risk,
        portfolio_id=book.portfolio_id,
        as_of=as_of,
        allow_short=book.allow_short,
    )
    if order.whole_fund is not None:
        context = replace(context or plain, whole_fund=order.whole_fund)
    if _discipline_on(book.risk):
        context = replace(
            context or plain,
            manual=manual_context(
                state,
                book.portfolio_id,
                now,
                live=book.live,
                has_stop=order.stop_price is not None and refused is None,
                cannot_hold_stop=None if refused is None else refused.sentence,
            ),
        )
    risk = apply_book_risk(
        [proposed], book, tick, portfolio, prices, asset_classes, priced.volumes, context
    )
    adjustments = tuple(a.as_dict() for a in risk.adjustments)
    override = None
    if order.override_id is not None:
        override = _override_for(state, order, book, now)
        if any(a["rule"] == override.rule for a in adjustments):
            # REQ-PORT-PRE-11: the named rule sits out this one run. Every
            # other rule still applies, and what it would have done is kept
            waived = tuple(a for a in adjustments if a["rule"] == override.rule)
            risk = apply_book_risk(
                [proposed], book, tick, portfolio, prices, asset_classes, priced.volumes,
                context, waive=(override.rule,),
            )  # fmt: skip
            adjustments = tuple(a.as_dict() for a in risk.adjustments)
            plan = {**plan, "override": {**override.as_dict(), "waived": list(waived)}}
        else:
            override = None  # not needed: it stays unused
    if not risk.orders:
        raise ManualOrderRefused(
            "the risk rules refuse this order: " + _explain(adjustments), adjustments=adjustments
        )
    allowed = risk.orders[0]
    if allowed.quantity < proposed.quantity - _QTY_EPS and not order.allow_reduce:
        raise ManualOrderRefused(
            f"the risk rules allow {allowed.quantity:g} of the {proposed.quantity:g} asked for: "
            f"{_explain(adjustments)}. Place the smaller order, or allow a reduced order.",
            adjustments=adjustments,
        )

    fx = context.fx if context is not None else None
    large = _large_order(state, order, book, allowed, float(price), portfolio, prices, fx)
    if (
        large is not None
        and not amount_confirmed
        and (not preview or order.replaces is not None)
        and not confirms(order.confirm_amount, large.notional)
    ):
        # a change is checked as a preview first: refuse it there, so the
        # original is never cancelled for a replacement that cannot go out
        raise LargeOrderUnconfirmed(large)

    decided = replace(
        allowed,
        decision_price=float(price),
        decided_at=now,
        decision_context={
            "trigger": MANUAL_ORIGIN,
            "reason": order.reason,
            "placed_by": order.actor,
            # the price band may turn a market order into a limit: keep what
            # the person chose (``production.asked_price``)
            ASKED_KEY: {
                "order_type": (order.asked or order).order_type,
                "limit_price": (order.asked or order).limit_price,
            },
            **plan,
        },
        expected_cost_bps=_expected_cost(tick, allowed, float(price), asset_classes, priced),
    )
    result = ManualResult(
        client_id=client_id,
        status="preview",
        requested_quantity=float(order.quantity),
        quantity=decided.quantity,
        reference_price=float(price),
        adjustments=adjustments,
        halt=halt_reason,
        stop_price=order.stop_price,
        target_price=order.target_price,
        reward_risk=plan.get("reward_risk"),
        stop_note=refused.sentence if refused is not None and order.stop_price else None,
        large_order=large,
    )
    if preview:
        unmet = (
            not external
            and decided.order_type == "limit"
            and not _marketable(decided, float(price))
        )
        return replace(
            result,
            fills_now=None if external else not unmet,
            reason=limit_unmet(decided.side, float(decided.limit_price or 0.0), float(price))
            if unmet
            else None,
            order=decided,
            live_context=context.live if context is not None else None,
        )

    def spend_override() -> None:
        if override is None:
            return
        try:
            use_override(state, override, client_id, order.actor, now)
        except OverrideRefused as exc:
            raise ManualOrderRefused(str(exc)) from None

    if external:
        assert book.broker is not None
        with _sole_sender(state, book.portfolio_id):
            # a stop pressed while this order waited for its turn holds it
            why = halt_holding(
                state, book.portfolio_id, decided, on=as_of, reduces=_reduces(decided, portfolio)
            )
            if why is not None:
                raise ManualOrderRefused(f"trading is halted for this portfolio: {why}")
            spend_override()
            decided = _join_stop_group(state, book.portfolio_id, decided, portfolio)
            placed = _place_at_broker(state, book, order, decided, result)
            if order.stop_price is None:
                return placed
            stops = sync_manual_stops(state, book.broker, book.portfolio_id, actions, on=as_of)
        mine = next((c for c in stops if c.startswith(f"{placed.client_id}:stop")), None)
        return replace(placed, protective_stop=mine)
    spend_override()
    return _fill_simulated(
        state, book, order, decided, result, portfolio, priced, asset_classes, tick, now, marker
    )


def _override_for(
    state: SqliteState, order: ManualOrder, book: ManualBook, now: datetime
) -> OrderOverride:
    assert order.override_id is not None
    try:
        return usable_override(
            state,
            order.override_id,
            portfolio_id=book.portfolio_id,
            ticker=order.ticker,
            side=order.side,
            quantity=order.quantity,
            now=now,
        )
    except OverrideRefused as exc:
        raise ManualOrderRefused(str(exc)) from None


def _check_ticket(order: ManualOrder) -> None:
    """The order type's prices and time in force fit together (REQ-EXEC-MAN-13)."""
    kind = order.order_type
    if kind in _STOPS and order.trigger_price is None:
        raise ManualOrderRefused(
            f"a {_kind(kind)} order needs a trigger price", field="trigger_price"
        )
    if kind not in _STOPS and order.trigger_price is not None:
        raise ManualOrderRefused(
            f"a {_kind(kind)} order takes no trigger price", field="trigger_price"
        )
    if kind == "stop" and order.limit_price is not None:
        raise ManualOrderRefused(
            "a stop order takes no limit price, so use a stop-limit order", field="limit_price"
        )
    if kind == "stop_limit" and order.limit_price is None:
        raise ManualOrderRefused("a stop-limit order needs a limit price", field="limit_price")
    if order.time_in_force == "gtc" and kind not in _STOPS:
        raise ManualOrderRefused(
            "good till cancelled is only for stop orders, and a market or limit order is a day order",
            field="time_in_force",
        )
    if kind == "stop_limit" and order.limit_price is not None and order.trigger_price is not None:
        buy = order.side == "buy"
        if (
            (order.limit_price < order.trigger_price)
            if buy
            else (order.limit_price > order.trigger_price)
        ):
            where = "at or above" if buy else "at or below"
            raise ManualOrderRefused(
                f"the limit of a stop-limit {order.side} goes {where} the trigger"
                f" {order.trigger_price:g}",
                field="limit_price",
            )


def _check_trigger(order: ManualOrder, price: float) -> None:
    """A stop that would trigger at once is refused: a buy stop triggers
    above the latest close, a sell stop below it."""
    trigger = order.trigger_price
    if order.order_type not in _STOPS or trigger is None:
        return
    if order.side == "buy" and trigger <= price:
        raise ManualOrderRefused(
            f"the trigger of a buy stop goes above the latest close {price:g}",
            field="trigger_price",
        )
    if order.side == "sell" and trigger >= price:
        raise ManualOrderRefused(
            f"the trigger of a sell stop goes below the latest close {price:g}",
            field="trigger_price",
        )


def _kind(order_type: str) -> str:
    return order_type.replace("_", "-")


def _check_scope(
    order: ManualOrder, book: ManualBook, portfolio: Portfolio, asset_classes: Mapping[str, str]
) -> None:
    """A ticker outside the book's asset classes or markets, or one its
    broker route or trading hours rule out, is refused at once, before its
    price is read (REQ-EXEC-MAN-16). An order that only closes a position
    passes: a book can always leave what it holds."""
    held = float(portfolio.positions.get(order.ticker, 0.0))
    left = held if order.side == "sell" else -held
    if order.quantity <= left + _QTY_EPS:
        return
    why = instrument_refusal(book.risk, order.ticker, asset_classes, book.route, book.route_pins)
    if why is not None:
        raise ManualOrderRefused(why, field="ticker")


def _check_trading(
    order: ManualOrder, portfolio: Portfolio, lake: DuckDBLake, tick: TickSettings, now: datetime
) -> None:
    """A name that no longer trades is never bought (REQ-LEAD-BRK-14). An
    order that only closes a position passes."""
    held = float(portfolio.positions.get(order.ticker, 0.0))
    if order.quantity <= (held if order.side == "sell" else -held) + _QTY_EPS:
        return
    day = now.date()
    daily = fetched_every_evening(lake, tick.fetched_daily, day)
    found = find_not_trading(lake, [order.ticker], day, daily=daily, now=now).get(order.ticker)
    if found is not None:
        raise ManualOrderRefused(f"{found.why}. Stonks buys no more of it", field="ticker")


def instrument_refusal(
    risk: RiskPolicy,
    ticker: str,
    asset_classes: Mapping[str, str],
    route: str | None,
    pinned: frozenset[str] = frozenset(),
) -> str | None:
    """Why a book may not open ``ticker``: its tradable scope, then its
    broker route and the exchange's hours. The one check of a manual order
    and of an order the assistant suggests (CHAT-SAFE-11)."""
    return outside_scope(
        ticker, asset_classes, settings_of(risk, "tradable_scope")
    ) or route_refusal(route, ticker, asset_classes.get(ticker), pinned=pinned)


def _no_price(ticker: str, last: date | None, tick: TickSettings) -> ManualOrderRefused:
    """No close fresh enough to trade at (REQ-EXEC-MAN-16): the refusal
    names the date of the last close, or says there is none."""
    window = tick.max_price_staleness_days
    if last is None:
        return ManualOrderRefused(
            f"no price for {ticker} in the lake: check the ticker", field="ticker"
        )
    return ManualOrderRefused(
        f"no recent close for {ticker} in the lake: the last close is from "
        f"{last.isoformat()}, older than {window} days",
        field="ticker",
    )


def _closes(order: ManualOrder, portfolio: Portfolio) -> bool:
    """The order only shrinks a position the book holds."""
    held = float(portfolio.positions.get(order.ticker, 0.0))
    room = held if order.side == "sell" else -held
    return room > _QTY_EPS and order.quantity <= room + _QTY_EPS


def _own_holdings(
    state: SqliteState,
    book: ManualBook,
    held: Sequence[str],
    actions: CorporateActions,
    on: date,
) -> list[str]:
    """The ``held`` tickers Stonks bought for the book. A broker account may
    hold names we have no prices for, and those never stop the book."""
    if book.broker is None:
        return list(held)
    ours = {
        t
        for owned in (
            owned_positions(state, book.portfolio_id, actions, on=on),
            manual_positions(state, book.portfolio_id, actions, on=on),
        )
        for t, q in owned.items()
        if abs(q) > _QTY_EPS
    }
    return [t for t in held if t in ours]


def _check_source(ticker: str, vendor: VendorWatch) -> None:
    """Real money opens only on its own source's bars (REQ-DATA-LOSS-2)."""
    if not vendor.held_back([ticker]):
        return
    raise ManualOrderRefused(
        f"the newest price of {ticker} is not from {vendor.name}, so real money does not open"
        " a position on it yet. You can still sell what you hold",
        field="ticker",
    )


def _check_lots(
    order: ManualOrder,
    rule: LotRule,
    asset_classes: Mapping[str, str],
    price: float,
    *,
    held: float = 0.0,
) -> None:
    """A broker that trades whole shares takes whole lots only, the same
    rule the tick sizes its orders with (REQ-EXEC-MAN-15). A broker that
    answers per instrument also sets the step and the smallest order
    (REQ-LEAD-BUY-7). Selling a whole long position is always allowed, so
    a fraction already held can be sold."""
    if order.side == "sell" and held > 0 and abs(order.quantity - held) <= 1e-9 * max(1.0, held):
        return
    asset_class = asset_classes.get(order.ticker)
    spec = rule.spec(order.ticker, asset_class)
    if spec.step is not None:
        steps = order.quantity / spec.step
        if abs(steps - round(steps)) > 1e-9:
            if not spec.fractional:
                unit = "whole shares" if spec.step == 1.0 else f"whole lots of {spec.step:g}"
                raise ManualOrderRefused(
                    f"{order.ticker} trades in {unit} here: enter a whole number",
                    field="quantity",
                )
            raise ManualOrderRefused(
                f"{order.ticker} trades in steps of {spec.step:g} here", field="quantity"
            )
    if rule.quantity(order.ticker, asset_class, order.quantity, price) <= 0:
        raise ManualOrderRefused(
            f"{order.ticker} is below the smallest order this broker takes", field="quantity"
        )


def _blocking_halt(verdict: Any, proposed: Order, portfolio: Any) -> dict[str, Any] | None:
    """The stored halt that refuses this order: a stop-all one, or for an
    order that opens or grows a position any (REQ-API-WRITE-7)."""
    halts = tuple(getattr(verdict, "halts", ()) or ())
    if _reduces(proposed, portfolio):
        halts = tuple(h for h in halts if h.get("halt") == "all")
    return dict(halts[0]) if halts else None


def book_risk_context(
    state: SqliteState,
    lake: DuckDBLake,
    book: ManualBook,
    tick: TickSettings,
    portfolio: Portfolio,
    prices: Mapping[str, float],
    asset_classes: Mapping[str, str],
    as_of: date,
    *,
    universe: Sequence[str],
    volumes: Mapping[str, float] | None,
    outside: Mapping[str, float] | None = None,
) -> RiskContext | None:
    """The risk context for orders a person places in ``book`` (a manual
    order or a confirmed rebalance plan): the policy's context when a rule
    needs one, and at a real broker the live context the live safeguards
    and the account rules read, as the tick builds them (19.8), with the
    book's FX rates when a ticker is in another currency (REQ-EXEC-SAFE-14).
    A simulated book gets the paper order controls (REQ-PORT-PRE-9).
    ``outside``: the part of the account ``portfolio`` leaves out because the
    book does not own it. The equity curve is the whole account's, so the
    drawdown rules add it back, as they do in the tick. A caller that passes
    the whole account has none."""
    context = None
    outside = dict(outside or {})
    if needs_risk_context(book.risk):
        context = build_risk_context(
            lake,
            state,
            portfolio,
            dict(prices),
            as_of,
            policy=book.risk,
            universe=list(universe),
            cost_model=tick.costs,
            volumes=dict(volumes) if volumes is not None else None,
            portfolio_id=book.portfolio_id,
        )
    if book.broker is None and not tick.paper_controls:
        return context
    context = context or RiskContext(
        portfolio=portfolio,
        prices=dict(prices),
        asset_classes=dict(asset_classes),
        policy=book.risk,
        portfolio_id=book.portfolio_id,
        as_of=as_of,
        allow_short=book.allow_short,
    )
    context = replace(context, outside_positions=outside)
    if book.broker is None:
        return replace(context, paper=paper_controls(state, book.portfolio_id, as_of))
    held = [t for t, q in portfolio.positions.items() if abs(q) > _QTY_EPS]
    tickers = sorted({*universe, *held})
    valued = sorted({*tickers, *outside})
    return replace(
        context,
        live=_live_context(state, lake, book, as_of, tickers, outside),
        fx=load_book_fx(lake, valued, book.currency, as_of) if book.currency else None,
    )


def apply_book_risk(
    orders: Sequence[Order],
    book: ManualBook,
    tick: TickSettings,
    portfolio: Portfolio,
    prices: Mapping[str, float],
    asset_classes: Mapping[str, str],
    volumes: Mapping[str, float] | None,
    context: RiskContext | None,
    waive: Sequence[str] = (),
) -> RiskResult:
    """Every risk rule of ``book``'s policy over ``orders``, with the tick's
    cost model (``apply_risk``). ``waive``: rules a one-time override leaves
    out of this one run (REQ-PORT-PRE-11). ``orders`` and ``prices`` are in
    each instrument's currency, and so are the orders that come back: with
    the context's FX view the rules work in the book's currency in between."""
    costs: dict[str, Any] = (
        {"cost_model": tick.costs}
        if tick.costs is not None
        else {"slippage_bps": tick.slippage_bps, "fee_per_trade": tick.fee_per_trade}
    )
    fx = context.fx if context is not None else None
    if fx is not None:
        orders, prices = orders_to_book(orders, fx), fx.convert_prices(prices)
    result = apply_risk(
        list(orders),
        portfolio,
        dict(prices),
        dict(asset_classes),
        book.risk,
        volumes=dict(volumes) if volumes is not None else None,
        context=context,
        allow_short=book.allow_short,
        waive=waive,
        **costs,
    )
    return result if fx is None else replace(result, orders=orders_to_native(result.orders, fx))


def _fill_simulated(
    state: SqliteState,
    book: ManualBook,
    order: ManualOrder,
    decided: Order,
    result: ManualResult,
    portfolio: Portfolio,
    priced: Any,
    asset_classes: Mapping[str, str],
    tick: TickSettings,
    now: datetime,
    marker: int,
) -> ManualResult:
    price = result.reference_price
    status: OrderStatus = "filled"
    reason: str | None = None
    fill: Fill | None = None
    arrival: float | None = None
    if decided.order_type == "limit" and not _marketable(decided, price):
        status = "rejected"
        reason = limit_unmet(decided.side, float(decided.limit_price or 0.0), price)
    else:
        broker = tick.simulated_costs.build_broker(portfolio)
        if book.allow_short:
            # A short book's paper account trades on margin, as in the tick
            # (roadmap 16.1): without it every short sale is refused.
            broker.enable_shorts(*short_account(book.risk))
        broker.set_asset_classes(dict(asset_classes))  # type: ignore[arg-type]
        # The moment itself, not its day: a day alone reads as midnight UTC,
        # hours before the person placed the order.
        broker.set_prices(priced.prices, as_of=now, volumes=priced.volumes)
        # The simulated broker fills market orders; a marketable limit
        # fills the same way at the close.
        fill = broker.place_order(replace(decided, order_type="market", limit_price=None))
        if fill is None:
            status = "rejected"
            reason = "not enough cash for this order at the latest close"
        else:
            if fill.quantity < decided.quantity - _QTY_EPS:
                reason = f"filled {fill.quantity:g} of {decided.quantity:g} requested"
                decided = replace(decided, quantity=fill.quantity)
            reference = broker.reference_price(decided.client_id)
            arrival = float(reference) if reference is not None else None
    with state.transaction():
        # The book was read outside this write lock: another order (the
        # same key twice, a double click) or a tick may have landed since.
        existing = _existing(state, decided.client_id)
        if existing is None and (
            _snapshot_marker(state, book.portfolio_id) != marker or _tick_running(state)
        ):
            raise ManualOrderRefused("the book changed while this order was checked; try again")
        if existing is not None:
            return _duplicate(existing, order, book.portfolio_id)
        _record_order(state, decided, status=status, reason=reason, portfolio_id=book.portfolio_id)
        _mark_manual(state, decided.client_id, order)
        if fill is not None:
            _record_fill(state, fill, portfolio_id=book.portfolio_id, arrival_price=arrival)
            _snapshot_portfolio(
                state, None, portfolio, priced.prices, now.date(), portfolio_id=book.portfolio_id
            )
        _audit(state, order, decided, status, book.portfolio_id)
    _log.info(
        "manual_order.placed",
        client_id=decided.client_id,
        portfolio_id=book.portfolio_id,
        ticker=decided.ticker,
        side=decided.side,
        quantity=decided.quantity,
        status=status,
    )
    return replace(
        result,
        status=status,
        quantity=decided.quantity,
        fill_price=fill.price if fill is not None else None,
        reason=reason,
    )


@contextmanager
def _sole_sender(state: SqliteState, portfolio_id: str) -> Iterator[None]:
    """Hold the portfolio's send lock, or raise :class:`ManualOrderBusy`."""
    with send_locks.send_lock(state, portfolio_id, wait=send_locks.SEND_WAIT_SECONDS) as taken:
        if not taken:
            raise ManualOrderBusy()
        yield


def _place_at_broker(
    state: SqliteState, book: ManualBook, order: ManualOrder, decided: Order, result: ManualResult
) -> ManualResult:
    """Sent through :func:`~stonks.execution.send.send_one`: the row is
    committed ``pending`` before the broker sees the order, then synced by
    client id."""
    broker = book.broker
    assert broker is not None and isinstance(broker, OrderStateSource)

    def record() -> None:
        _mark_manual(state, decided.client_id, order)
        _audit(state, order, decided, "pending", book.portfolio_id)

    sent = send_one(state, broker, decided, portfolio_id=book.portfolio_id, on_claim=record)
    if sent.outcome == "busy":
        raise ManualOrderBusy()
    if sent.outcome == "rejected":
        return replace(result, status="rejected", reason=sent.reason)
    if sent.outcome == "unknown":
        # It may or may not have reached the broker: the reconciliation gate
        # stays shut until the next reconcile settles it by client id
        # (19.8, as in the tick).
        return replace(
            result,
            status="pending",
            reason="the broker did not confirm the order; it is checked again at the next sync",
        )
    row = _existing(state, decided.client_id)
    assert row is not None
    if sent.outcome == "known":  # the same key a moment ago: a double click
        return _duplicate(row, order, book.portfolio_id)
    return replace(
        result,
        status=row["status"],
        reason=row["status_reason"],
        fill_price=_avg_fill(state, decided.client_id),
    )


def _live_context(
    state: SqliteState,
    lake: Any,
    book: ManualBook,
    as_of: date,
    tickers: list[str],
    outside: Mapping[str, float],
) -> LiveContext:
    """What the live safeguards see of ``book`` (never raises: a context that
    cannot be built is empty, and the rules then refuse to open)."""
    from stonks.production.live.context import build_live_context
    from stonks.production.rules._common import settings_of

    try:
        return build_live_context(
            state,
            book.portfolio_id,
            as_of,
            broker=book.broker,
            tickers=tickers,
            lake=lake,
            account_settings=settings_of(book.risk, "account_rules"),
            external_positions=outside,
            currency=book.currency,
        )
    except Exception as exc:
        _log.error(
            "manual_order.live_context_failed", portfolio_id=book.portfolio_id, error=str(exc)
        )
        return LiveContext(portfolio_id=book.portfolio_id)


# ---- sizing from risk (roadmap 23.4) -----------------------------------------------------


@dataclass(frozen=True)
class ManualPlan:
    """A whole-share size for a manual entry from a chosen risk."""

    ticker: str
    side: OrderSide
    entry_price: float
    #: The entry is the latest close (no entry price was given).
    entry_is_close: bool
    stop_price: float
    target_price: float | None
    #: The book's value at the latest closes and its cash.
    equity: float
    cash: float
    size: PlanSize


def plan_manual_order(
    state: SqliteState,
    lake: DuckDBLake,
    book: ManualBook,
    tick: TickSettings,
    *,
    ticker: str,
    side: OrderSide,
    stop_price: float,
    target_price: float | None = None,
    entry_price: float | None = None,
    risk_percent: float | None = None,
    risk_amount: float | None = None,
    now: datetime | None = None,
) -> ManualPlan:
    """Size a manual entry so its loss at ``stop_price`` fits the chosen
    risk (a percent of the book's value, or an amount), in whole shares and
    within the cash. Reads the book and places nothing. Raises
    :class:`ManualOrderRefused` when the plan does not make sense."""
    now = now or _utcnow()
    if book.broker is not None:
        portfolio = book.broker.fetch_portfolio()
    else:
        portfolio = _load_or_seed_portfolio(state, book.initial_cash, book.portfolio_id)
    held = [t for t, q in portfolio.positions.items() if abs(q) > _QTY_EPS]
    priced = load_prices(
        lake, [ticker], held, now.date(), max_staleness_days=tick.max_price_staleness_days
    )
    close = priced.prices.get(ticker)
    if entry_price is None and (close is None or ticker not in priced.fresh or close <= 0):
        raise ManualOrderRefused(f"no recent close for {ticker} in the lake; give the entry price")
    unmarked = [t for t in held if t not in priced.prices]
    if unmarked:
        raise ManualOrderRefused(
            f"no close for {', '.join(sorted(unmarked))}, so the book's value is unknown"
        )
    entry = float(entry_price if entry_price is not None else close)  # type: ignore[arg-type]
    equity = portfolio.total_value(dict(priced.prices))
    try:
        size = size_from_risk(
            side=side,
            entry=entry,
            stop=stop_price,
            equity=equity,
            risk_percent=risk_percent,
            risk_amount=risk_amount,
            cash=portfolio.cash,
            target=target_price,
        )
    except PlanError as exc:
        raise ManualOrderRefused(str(exc)) from None
    return ManualPlan(
        ticker=ticker,
        side=side,
        entry_price=entry,
        entry_is_close=entry_price is None,
        stop_price=stop_price,
        target_price=target_price,
        equity=equity,
        cash=portfolio.cash,
        size=size,
    )


# ---- cancel and change -----------------------------------------------------------------


@dataclass(frozen=True)
class CancelResult:
    client_id: str
    status: str
    cancelled: bool


def cancel_order(
    state: SqliteState,
    portfolio_id: str,
    client_id: str,
    *,
    broker: Broker | None,
    actor: str,
    reason: str,
) -> CancelResult:
    """Cancel one working order of ``portfolio_id`` (a manual one or a
    strategy's). Refused when it is no longer working or the book has no
    broker to cancel at (a simulated book fills at once)."""
    row = _order_row(state, portfolio_id, client_id)
    if row["status"] not in NON_TERMINAL_STATUSES:
        raise ManualOrderRefused(f"order {client_id} is {row['status']}; only a working order")
    if not isinstance(broker, OrderCanceller) or not isinstance(broker, OrderStateSource):
        raise ManualOrderRefused("this book's broker cannot cancel orders")
    accepted = broker.cancel_order(client_id)
    reconcile_order(broker, state, client_id, reject_unknown=False)
    with state.transaction():
        if accepted:
            state.execute(
                "UPDATE orders SET status_reason = ? WHERE client_id = ?",
                [f"cancelled by {actor}: {reason}", client_id],
            )
        AuditLog(state).record(
            actor,
            "order.cancel",
            "order",
            client_id,
            portfolio_id=portfolio_id,
            details={"reason": reason, "accepted": accepted},
        )
    status = str(_order_row(state, portfolio_id, client_id)["status"])
    _log.info("manual_order.cancel", client_id=client_id, accepted=accepted, status=status)
    return CancelResult(client_id=client_id, status=status, cancelled=accepted)


def change_manual_order(
    state: SqliteState,
    lake: DuckDBLake,
    client_id: str,
    book: ManualBook,
    tick: TickSettings,
    *,
    actor: str,
    reason: str,
    quantity: float | None = None,
    limit_price: float | None = None,
    allow_reduce: bool = False,
    confirm_amount: float | None = None,
    now: datetime | None = None,
    cancel_wait: float = CHANGE_CANCEL_WAIT_S,
    sleep: Callable[[float], None] = time.sleep,
) -> ManualResult:
    """Cancel the working manual order ``client_id`` and place its
    replacement with the new quantity or limit (every check again). The
    replacement is checked first, so a refusal keeps the original.

    The broker's fills are booked before the new size is worked out and
    again once the cancel shows, so a change never buys more than asked.
    A cancel the broker only acknowledged is looked at again for up to
    ``cancel_wait`` seconds. When it still has not shown, the change is
    refused and kept open: sending it again once the original shows
    cancelled places the replacement, so the trader is never left with
    no order."""
    row = _order_row(state, book.portfolio_id, client_id)
    if row["origin"] != MANUAL_ORIGIN:
        raise ManualOrderRefused("only a manual order can change; cancel a strategy's order")
    # The broker's fills first: a broker that reports executions (IBKR)
    # books them only here, and the new size counts them.
    if _tick_running(state):
        raise ManualOrderRefused("a tick is running now; try again when it has finished")
    _sync_book(state, book)
    row = _order_row(state, book.portfolio_id, client_id)
    resume = _change_left_waiting(state, row)
    if row["status"] not in NON_TERMINAL_STATUSES and not resume:
        raise ManualOrderRefused(f"order {client_id} is {row['status']}; only a working order")
    if quantity is None and limit_price is None:
        raise ManualOrderRefused("give a new quantity or a new limit price")
    if limit_price is not None and row["order_type"] not in ("limit", "stop_limit"):
        raise ManualOrderRefused("only a limit or stop-limit order has a limit price to change")
    filled = _filled_quantity(state, client_id)
    new_qty = float(quantity if quantity is not None else row["quantity"]) - filled
    if new_qty <= _QTY_EPS:
        raise ManualOrderRefused(f"{filled:g} already filled; the new quantity must be larger")

    # Only the quantity changes: what the person asked for stays as it was.
    asked = (
        asked_price(
            row["order_type"],
            row["limit_price"],
            ticker=row["ticker"],
            tick_id=row["tick_id"],
            context=row["decision_context_json"],
        )
        if limit_price is None
        else None
    )

    def replacement(qty: float) -> ManualOrder:
        return ManualOrder(
            portfolio_id=book.portfolio_id,
            ticker=row["ticker"],
            side=row["side"],
            quantity=qty,
            reason=reason,
            actor=actor,
            order_type=row["order_type"],
            limit_price=limit_price if limit_price is not None else row["limit_price"],
            allow_reduce=allow_reduce,
            replaces=client_id,
            confirm_amount=confirm_amount,
            trigger_price=row["stop_price"] if row["order_type"] in _STOPS else None,
            time_in_force=row["time_in_force"] if row["time_in_force"] in ("day", "gtc") else None,
            asked=asked,
        )

    # Every check runs on the replacement before anything is cancelled: a
    # refused replacement leaves the original working (raises here).
    place_manual_order(state, lake, replacement(new_qty), book, tick, preview=True, now=now)
    # One sender from the cancel to the replacement: with the portfolio busy
    # nothing is cancelled, so the original is never left without either.
    with _sole_sender(state, book.portfolio_id):
        return _replace_order(
            state, lake, row, book, tick, replacement, quantity=quantity, resume=resume,
            actor=actor, reason=reason, now=now, cancel_wait=cancel_wait, sleep=sleep,
        )  # fmt: skip


def _replace_order(
    state: SqliteState,
    lake: DuckDBLake,
    row: Any,
    book: ManualBook,
    tick: TickSettings,
    replacement: Callable[[float], ManualOrder],
    *,
    quantity: float | None,
    resume: bool,
    actor: str,
    reason: str,
    now: datetime | None,
    cancel_wait: float,
    sleep: Callable[[float], None],
) -> ManualResult:
    """Cancel the order in ``row`` (unless a change left it cancelled
    before, ``resume``) and place its checked ``replacement``."""
    client_id = str(row["client_id"])
    if not resume:
        cancelled = cancel_order(
            state, book.portfolio_id, client_id, broker=book.broker, actor=actor, reason=reason
        )
        if not cancelled.cancelled:
            raise ManualOrderRefused(
                f"the broker did not cancel {client_id} (it is {cancelled.status}); "
                "nothing replaced it"
            )
        status = _await_cancel(state, book, client_id, cancelled.status, cancel_wait, sleep)
        if status in NON_TERMINAL_STATUSES:
            # The cancel was only requested: the original can still fill, so a
            # replacement now could double the position. The change is kept
            # open: once the cancel shows, sending it again places it.
            _mark_change_waiting(state, book.portfolio_id, client_id, actor, reason)
            raise ManualOrderRefused(
                f"the cancel of {client_id} is not confirmed yet (it is {status}); "
                "send the change again once it shows cancelled"
            )
        # fills booked between the cancel and its confirmation count too
        _sync_book(state, book)
    filled = _filled_quantity(state, client_id)
    new_qty = float(quantity if quantity is not None else row["quantity"]) - filled
    if new_qty <= _QTY_EPS:
        raise ManualOrderRefused(f"{filled:g} filled before the cancel; nothing replaced it")
    # the preview took the typed amount for at least this many shares: fills
    # since then only make it smaller, and the original is gone already
    return place_manual_order(
        state, lake, replacement(new_qty), book, tick, now=now, amount_confirmed=True
    )


def _sync_book(state: SqliteState, book: ManualBook) -> None:
    """Book the broker's latest order states and fills for the book."""
    if isinstance(book.broker, OrderStateSource):
        reconcile_orders(book.broker, state, portfolio_id=book.portfolio_id)


def _await_cancel(
    state: SqliteState,
    book: ManualBook,
    client_id: str,
    status: str,
    wait: float,
    sleep: Callable[[float], None],
) -> str:
    """Look at a cancel the broker only acknowledged again, every
    ``_CANCEL_POLL_S`` for at most ``wait`` seconds in all (P49: bounded),
    and return the order's last status."""
    broker = book.broker
    if not isinstance(broker, OrderStateSource):
        return status
    waited = 0.0
    while status in NON_TERMINAL_STATUSES and waited + _CANCEL_POLL_S <= wait + 1e-9:
        sleep(_CANCEL_POLL_S)
        waited += _CANCEL_POLL_S
        reconcile_order(broker, state, client_id, reject_unknown=False)
        status = str(_order_row(state, book.portfolio_id, client_id)["status"])
    return status


def _mark_change_waiting(
    state: SqliteState, portfolio_id: str, client_id: str, actor: str, reason: str
) -> None:
    with state.transaction():
        AuditLog(state).record(
            actor,
            _CHANGE_WAITING,
            "order",
            client_id,
            portfolio_id=portfolio_id,
            details={"reason": reason},
        )


def _change_left_waiting(state: SqliteState, row: Any) -> bool:
    """True for an order a change cancelled whose replacement was never
    placed because the cancel showed too late."""
    if row["status"] != "cancelled":
        return False
    waiting = state.sql(
        "SELECT 1 FROM audit_log WHERE action = ? AND target_kind = 'order' AND target_id = ?"
        " LIMIT 1",
        [_CHANGE_WAITING, row["client_id"]],
    )
    if not waiting:
        return False
    replaced = state.sql(
        "SELECT 1 FROM orders WHERE replaces_client_id = ? LIMIT 1", [row["client_id"]]
    )
    return not replaced


# ---- helpers -----------------------------------------------------------------------


def _large_order(
    state: SqliteState,
    order: ManualOrder,
    book: ManualBook,
    allowed: Order,
    price: float,
    portfolio: Portfolio,
    prices: Mapping[str, float],
    fx: BookFx | None = None,
) -> LargeOrder | None:
    """The fat-finger test (REQ-PORT-PRE-14) on an opening order. With
    ``fx`` the amount and the equity are in the portfolio's currency."""
    settings = book.fat_finger
    if settings is None or _reduces(allowed, portfolio):
        return None
    # a market order is worth its price: the limit on it is the price band's
    own = None if order.order_type == "market" else allowed.limit_price or allowed.stop_price
    value = allowed.quantity * (own or price)
    if fx is not None:
        value *= fx.rate(allowed.ticker) or 1.0
        prices = fx.convert_prices(prices)
    equity = portfolio.total_value(dict(prices))
    history = manual_order_history(state, order.actor, settings.history_orders)
    return large_order(
        value,
        equity=equity,
        history=history,
        settings=settings,
        quantity=allowed.quantity,
        quantity_history=manual_quantity_history(state, order.actor, settings.history_orders),
    )


def _discipline_on(policy: RiskPolicy) -> bool:
    from stonks.production.rules._common import settings_of

    found = settings_of(policy, "manual_discipline")
    return bool(found is not None and found.active)


def _check_plan(
    order: ManualOrder, book: ManualBook, portfolio: Portfolio, price: float
) -> dict[str, Any]:
    """Check the ticket's stop and target against the entry (the limit,
    else the latest close) and return what the decision context keeps."""
    if order.stop_price is None and order.target_price is None:
        return {}
    held = float(portfolio.positions.get(order.ticker, 0.0))
    closes = (order.side == "sell" and held > _QTY_EPS) or (
        order.side == "buy" and held < -_QTY_EPS
    )
    if closes or (order.side == "sell" and not book.allow_short):
        raise ManualOrderRefused(
            "a stop and a target go with an entry; this order closes a position"
        )
    entry = (
        order.limit_price
        if order.order_type in ("limit", "stop_limit") and order.limit_price
        else order.trigger_price or price
    )
    try:
        check_plan(order.side, entry, stop=order.stop_price, target=order.target_price)
    except PlanError as exc:
        raise ManualOrderRefused(str(exc)) from None
    out: dict[str, Any] = {"entry_price": entry}
    if order.stop_price is not None:
        out["stop_price"] = order.stop_price
    if order.target_price is not None:
        out["target_price"] = order.target_price
    if order.stop_price is not None and order.target_price is not None:
        out["reward_risk"] = reward_risk(order.side, entry, order.stop_price, order.target_price)
    return out


def _join_stop_group(
    state: SqliteState, portfolio_id: str, order: Order, portfolio: Portfolio
) -> Order:
    """A manual exit joins the OCA group of the working manual stop on its
    ticker, so a fill of either shrinks the other at the broker."""
    if not _reduces(order, portfolio) or order.oca_group:
        return order
    stop = working_manual_stop(state, portfolio_id, order.ticker)
    if stop is None or stop["side"] != order.side or not stop["oca_group"]:
        return order
    return replace(order, oca_group=stop["oca_group"])


def _snapshot_marker(state: SqliteState, portfolio_id: str) -> int:
    """The newest snapshot id of the book (0 for none): it changes whenever
    anything writes the book's ledger."""
    row = state.sql(
        "SELECT COALESCE(MAX(id), 0) AS m FROM portfolio_snapshots WHERE portfolio_id = ?",
        [portfolio_id],
    )[0]
    return int(row["m"])


def _existing(state: SqliteState, client_id: str) -> Any | None:
    """The order ``client_id`` names, or the short book leg placed under it
    (``<client_id>#<side token>``, see ``execution.orders.retoken``)."""
    rows = state.sql(
        "SELECT * FROM orders WHERE client_id = ? OR substr(client_id, 1, ?) = ?"
        " ORDER BY client_id = ? DESC, created_at LIMIT 1",
        [client_id, len(client_id) + 1, f"{client_id}#", client_id],
    )
    return rows[0] if rows else None


def _order_row(state: SqliteState, portfolio_id: str, client_id: str) -> Any:
    rows = state.sql(
        "SELECT * FROM orders WHERE client_id = ? AND portfolio_id = ?", [client_id, portfolio_id]
    )
    if not rows:
        raise ManualOrderNotFound(f"no order {client_id!r} in portfolio {portfolio_id}")
    return rows[0]


#: What an order type is stored as once the price band has put a limit on it.
_SENT_AS = {"market": ("market", "limit")}


def _duplicate(row: Any, order: ManualOrder, portfolio_id: str) -> ManualResult:
    same = (
        row["portfolio_id"] == portfolio_id
        and row["origin"] == MANUAL_ORIGIN
        and row["ticker"] == order.ticker
        and row["side"] == order.side
        and row["order_type"] in _SENT_AS.get(order.order_type, (order.order_type,))
    )
    if not same:
        raise ManualOrderRefused(
            f"client id {row['client_id']!r} was already used for another order"
        )
    return ManualResult(
        client_id=row["client_id"],
        status=row["status"],
        requested_quantity=float(order.quantity),
        quantity=float(row["quantity"]),
        reference_price=float(row["decision_price"] or 0.0),
        reason=row["status_reason"],
        duplicate=True,
    )


def _successor_id(state: SqliteState, replaced: str) -> str:
    base = _REPLACED.sub("", replaced)
    rows = state.sql(
        "SELECT client_id FROM orders WHERE substr(client_id, 1, ?) = ?",
        [len(base) + 2, f"{base}.r"],
    )
    return f"{base}.r{len(rows) + 1}"


def _tick_running(state: SqliteState) -> bool:
    return bool(state.sql("SELECT 1 FROM tick_runs WHERE status = 'running' LIMIT 1"))


def _reduces(order: Order, portfolio: Portfolio) -> bool:
    """Whether ``order`` shrinks the position it trades (never flips it)."""
    held = float(portfolio.positions.get(order.ticker, 0.0))
    if order.side == "sell":
        return held > _QTY_EPS and order.quantity <= held + _QTY_EPS
    return held < -_QTY_EPS and order.quantity <= -held + _QTY_EPS


def limit_unmet(side: OrderSide, limit: float, close: float) -> str:
    """Why a paper limit order does not fill, in plain words. A paper book
    fills at the last close or not at all: no run visits a book that follows
    nothing, and nothing would check cash, halts and limits again later."""
    where = "below" if side == "buy" else "above"
    return (
        f"your limit of {limit:g} is {where} the last close of {close:g}, and a paper order "
        "fills at the last close or not at all"
    )


def _marketable(order: Order, price: float) -> bool:
    limit = order.limit_price
    assert limit is not None  # only limit orders are checked, and they carry a price
    return price <= limit if order.side == "buy" else price >= limit


def _explain(adjustments: tuple[dict[str, Any], ...]) -> str:
    reasons = [str(a.get("reason") or a.get("rule") or "") for a in adjustments]
    reasons = [r for r in reasons if r]
    return "; ".join(reasons) or "no rule gave a reason"


def _expected_cost(
    tick: TickSettings,
    order: Order,
    price: float,
    asset_classes: Mapping[str, str],
    priced: Any,
) -> float | None:
    try:
        return expected_cost_bps(
            tick.cost_model,
            Trade(
                ticker=order.ticker,
                side=order.side,
                quantity=order.quantity,
                price=price,
                asset_class=asset_classes.get(order.ticker, "equity"),  # type: ignore[arg-type]
                bar_volume=priced.volumes.get(order.ticker),
            ),
        )
    except Exception:  # pragma: no cover - the estimate is informative only
        return None


def _mark_manual(state: SqliteState, client_id: str, order: ManualOrder) -> None:
    state.execute(
        "UPDATE orders SET origin = ?, manual_reason = ?, placed_by = ?, replaces_client_id = ?"
        " WHERE client_id = ?",
        [MANUAL_ORIGIN, order.reason, order.actor, order.replaces, client_id],
    )


def _audit(
    state: SqliteState, order: ManualOrder, placed: Order, status: str, portfolio_id: str
) -> None:
    AuditLog(state).record(
        order.actor,
        "order.change" if order.replaces else "order.place",
        "order",
        placed.client_id,
        portfolio_id=portfolio_id,
        details={
            "ticker": placed.ticker,
            "side": placed.side,
            "quantity": placed.quantity,
            "order_type": placed.order_type,
            "limit_price": placed.limit_price,
            "reason": order.reason,
            "status": status,
            "replaces": order.replaces,
        },
    )


def _filled_quantity(state: SqliteState, client_id: str) -> float:
    rows = state.sql(
        "SELECT COALESCE(SUM(quantity), 0) AS q FROM fills WHERE order_client_id = ?", [client_id]
    )
    return float(rows[0]["q"])


def _avg_fill(state: SqliteState, client_id: str) -> float | None:
    rows = state.sql(
        "SELECT SUM(quantity) AS q, SUM(quantity * price) AS n FROM fills WHERE order_client_id = ?",
        [client_id],
    )
    q = rows[0]["q"]
    return float(rows[0]["n"]) / float(q) if q else None
