"""The ``Broker`` of an eToro account, over eToro's official public API.

What it does, and refuses, follows ``docs/design/etoro.md``:

- **Market orders only.** eToro's public API has no resting limit or stop
  order, so anything else is refused before it is sent.
- **Opens are long, unleveraged, in the real asset.** A buy opens a
  position with ``leverage`` 1 and ``settlementType`` ``real``, sized in
  units. An instrument eToro trades only as a CFD is refused, as is a
  fractional quantity where only whole units are allowed and a size above
  eToro's maximum per order. An instrument sized by amount only is bought
  for ``quantity * ask`` USD (USD instruments only).
- **A sell closes positions.** eToro closes positions, not quantities: a
  sell closes the oldest plain positions of the instrument (long, leverage
  1, real, outside copies) until the quantity is reached, the last one in
  part. Selling more than those hold is refused, so it never shorts.
- **Idempotent by client id.** An open's ``x-request-id`` is a fixed UUID
  made from the client id. eToro dedupes on it and finds the order by it
  (``referenceId``), so a fresh process can reconcile it. A close carries
  no reference Stonks can search, so its eToro order ids are kept on the
  Stonks order (``broker_order_id`` ``close:<id>,<id>``) through
  reconciliation, and read back from the ledger later.
- **A close with an unclear result stays unknown.** The planned legs are
  written to the order's ledger row before the first one is posted. A leg
  whose answer never came keeps the order ``unknown`` until the account
  settles it: a waiting close order on its position gives the leg its id,
  a position that shrank or went (with the closed trade in the history)
  books the fill, and a position untouched past :data:`UNCLEAR_LEG_GRACE`
  means the leg never reached eToro.

Capabilities: ``OrderStateSource``, ``OrderCanceller``, ``AccountReader``,
``OpenOrderSource`` and ``LotSource`` (:meth:`EtoroBroker.lot_specs`: how
each instrument trades, so a book is sized in the fractions eToro accepts,
REQ-LEAD-BUY-7). ``stop_support`` says no: Stonks places no protective stop
at eToro, so the going-live check asks for the owner's written word
(REQ-EXEC-DOWN-10). ``real_money`` is true for a real account, so the
stage guard holds opening orders below the Real money stages.
"""

from __future__ import annotations

import math
import threading
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, cast

from stonks.connections.base import (
    ProviderAuthError,
    ProviderError,
    ProviderUnavailable,
)
from stonks.core.types import Fill, Order, OrderSide, Portfolio
from stonks.execution.brokers.base import (
    LOOKUP_PLACES,
    QTY_EPSILON,
    BrokerError,
    BrokerOpenOrder,
    BrokerOrderState,
    BrokerUnavailableError,
    LiveAccountState,
    OrderOutcomeUnknownError,
    OrderRejectedError,
    OrderState,
    StopSupport,
    UnsupportedTickerError,
)
from stonks.execution.brokers.etoro._json import integer, num, obj, rows
from stonks.execution.brokers.etoro.account import Env, EtoroAccount, EtoroPosition
from stonks.execution.brokers.etoro.client import OutcomeUnknown
from stonks.execution.brokers.etoro.instruments import EtoroInstrument, InstrumentCatalog
from stonks.execution.brokers.etoro.prices import quote_of, usd_rates
from stonks.logging import get_logger
from stonks.portfolio.lots import InstrumentLot

_log = get_logger("stonks.execution.brokers.etoro")

#: Client ids become request ids in this namespace, so the same order always
#: carries the same ``x-request-id``.
REQUEST_NAMESPACE = uuid.UUID("7f1c1f0e-6f3a-4d1f-9a55-2d9c9e4b6a01")
CLOSE_PREFIX = "close:"
#: A close leg with no answer and no trace in the account after this long
#: never reached eToro (an order eToro takes shows as a waiting close, or
#: changes the position).
UNCLEAR_LEG_GRACE = timedelta(minutes=15)
#: Clock slack when matching a closed trade in the history to a leg.
_HISTORY_SLACK = timedelta(minutes=5)

#: eToro order status ids (``orders:lookup``) -> the order state machine.
#: PartiallyFilled and the partly filled cancels and rejects executed what
#: they could and will not fill more: ``cancelled``, with the fill booked.
STATUS_STATES: dict[int, OrderState] = {
    1: "submitted",
    2: "accepted",
    3: "filled",
    4: "rejected",
    5: "cancelled",
    6: "pending_cancel",
    7: "cancelled",
    8: "expired",
    9: "cancelled",
    10: "cancelled",
    11: "accepted",
    12: "accepted",
}
_WORKING = frozenset({"submitted", "accepted", "pending_cancel", "partially_filled"})
_COARSE: dict[OrderState, str] = {
    "submitted": "pending",
    "accepted": "pending",
    "pending_cancel": "pending",
    "partially_filled": "partially_filled",
    "filled": "filled",
    "rejected": "rejected",
    "cancelled": "cancelled",
    "expired": "cancelled",
    "unknown": "pending",
}


def request_id(client_id: str, leg: str = "") -> str:
    """The fixed ``x-request-id`` of an order (and of one close leg)."""
    return str(uuid.uuid5(REQUEST_NAMESPACE, f"{client_id}:{leg}" if leg else client_id))


@dataclass(frozen=True)
class _Leg:
    """A close leg whose eToro order id is not known: planned, or posted
    with no answer."""

    position_id: int
    #: Units this leg closes.
    units: float
    #: The position's units when the leg was planned.
    held: float
    planned_at: datetime

    def token(self) -> str:
        return (
            f"?{self.position_id}:{self.units:.10g}:{self.held:.10g}"
            f":{int(self.planned_at.timestamp())}"
        )


@dataclass
class _Sent:
    """What this process sent for one client id."""

    kind: Literal["open", "close"]
    ticker: str
    side: OrderSide
    quantity: float
    order_ids: list[int] = field(default_factory=list[int])
    #: Units of close legs eToro refused.
    refused_units: float = 0.0
    #: What eToro said about the last refused leg.
    refused_words: str | None = None
    #: Close legs with no eToro order id yet: the order stays unknown.
    unclear: list[_Leg] = field(default_factory=list[_Leg])
    #: Close legs the account shows executed, with no order id:
    #: ``(position id, units, price)``, the price in the major unit.
    settled: list[tuple[int, float, float]] = field(default_factory=list[tuple[int, float, float]])

    def close_ref(self) -> str:
        """The ``broker_order_id`` of a close: eToro ids, then settled and
        unclear legs."""
        parts = [str(i) for i in self.order_ids]
        parts += [f"={pid}:{units:.10g}:{price:.10g}" for pid, units, price in self.settled]
        parts += [leg.token() for leg in self.unclear]
        return CLOSE_PREFIX + ",".join(parts)


@dataclass(frozen=True)
class _Eligibility:
    instrument_id: int
    allow_open: bool
    allow_partial_close: bool
    real_long: bool
    whole_units: bool
    amount_only: bool
    min_exposure: float | None
    max_units: float | None


@dataclass(frozen=True)
class PlanInstrument:
    """What a plan may do with one eToro instrument (REQ-LEAD-BUY-8)."""

    allowed: bool
    #: True only where the client owns part of the real share.
    fractional_share: bool
    #: Why it is refused, in plain words (``None`` when allowed).
    reason: str | None


class EtoroBroker:
    """Trades one eToro account (demo or real) for one portfolio."""

    #: ``MarketOrdersOnly``: eToro rests no limit or stop order.
    market_orders_only = True
    #: ``ProtectiveStopHolder``: eToro can keep a stop loss on a position,
    #: but Stonks does not set one yet (``docs/design/etoro.md``, gaps).
    stop_support = StopSupport(
        "eToro",
        holds=False,
        why_not="it can only send market orders there, and a stop has to wait at the broker"
        " until the price reaches it",
    )
    #: ``OrderLookupScope``: eToro finds an order by its reference id
    #: whatever its status, with its executions (REQ-LEAD-BRK-4).
    order_lookup_covers = frozenset(LOOKUP_PLACES)

    def __init__(
        self,
        account: EtoroAccount,
        catalog: InstrumentCatalog,
        *,
        account_id: str,
        state: Any = None,
        clock: Any = None,
    ) -> None:
        self._account = account
        self._client = account.client
        self._paths = account.paths
        self._catalog = catalog
        self.account_id = account_id
        self._state = state
        self._clock = clock or (lambda: datetime.now(UTC))
        self._sent: dict[str, _Sent] = {}
        self._eligibility: dict[int, _Eligibility] = {}
        self._lock = threading.Lock()
        self._opens_refused: str | None = None

    @property
    def env(self) -> Env:
        return self._account.env

    @property
    def real_money(self) -> bool:
        """A real account trades real money (the stage guard reads it)."""
        return self.env == "real"

    def __repr__(self) -> str:
        return f"EtoroBroker(env={self.env!r})"

    def refuse_opens(self, reason: str) -> None:
        """Refuse every opening order with ``reason``. Closes still go out,
        so a book can always wind down (P28)."""
        self._opens_refused = reason

    # ---- Broker protocol -----------------------------------------------------------------

    def fetch_portfolio(self) -> Portfolio:
        snap = self._read("portfolio", self._account.snapshot)
        found = self._instruments([p.instrument_id for p in snap.positions])
        positions: dict[str, float] = {}
        for p in snap.positions:
            ticker = found[p.instrument_id].ticker if p.instrument_id in found else None
            if ticker is None:
                continue
            positions[ticker] = positions.get(ticker, 0.0) + p.signed_units
        return Portfolio(
            cash=snap.available_cash,
            positions={t: q for t, q in positions.items() if abs(q) > QTY_EPSILON},
        )

    def place_order(self, order: Order) -> Fill | None:
        self._check_static(order)
        with self._lock:
            if order.client_id in self._sent:
                return None  # a repeat is a no-op, as the Broker contract asks
        if order.side == "sell":
            earlier = self._from_ledger(order.client_id)
            if earlier is not None and earlier.kind == "close":
                with self._lock:  # an earlier process planned or sent this close
                    self._sent.setdefault(order.client_id, earlier)
                return None
        inst = self._resolve(order.ticker)
        if order.side == "buy":
            self._open(order, inst)
        else:
            self._close(order, inst)
        return None

    def reconcile(self) -> list[Fill]:
        """Fills come through ``get_order_state`` (the order-state path)."""
        return []

    # ---- OrderStateSource ----------------------------------------------------------------

    def get_order_state(self, client_id: str) -> BrokerOrderState | None:
        with self._lock:
            sent = self._sent.get(client_id)
        if sent is None:
            sent = self._from_ledger(client_id)
        if sent is not None and sent.kind == "close":
            return self._close_state(client_id, sent)
        if sent is not None and sent.order_ids:
            info = self._lookup({"orderId": sent.order_ids[0]})
        else:
            info = self._lookup({"referenceId": request_id(client_id)})
        if info is None:
            return None
        return self._open_state(client_id, info, sent)

    # ---- OrderCanceller ------------------------------------------------------------------

    def cancel_order(self, client_id: str) -> bool:
        with self._lock:
            sent = self._sent.get(client_id)
        if sent is None:
            sent = self._from_ledger(client_id)
        if sent is None:
            info = self._lookup({"referenceId": request_id(client_id)})
            if info is None:
                return False
            sent = _Sent("open", "", "buy", 0.0, [integer(info.get("orderId"), default=0)])
        if sent.kind == "close" and sent.unclear:
            self._settle_unclear(sent)  # a waiting close found here can be cancelled
        requested = False
        for order_id in sent.order_ids:
            path = (
                self._paths.cancel_close(order_id)
                if sent.kind == "close"
                else self._paths.cancel_open(order_id)
            )
            try:
                self._client.delete("cancel", path, request_id=str(uuid.uuid4()))
            except ProviderError as exc:
                if exc.status in (400, 404, 409):  # already done, or unknown there
                    continue
                raise _broker_error("cancel", exc) from None
            requested = True
        _log.info("etoro.cancel", client_id=client_id, requested=requested)
        return requested

    # ---- AccountReader -------------------------------------------------------------------

    def fetch_account(self) -> LiveAccountState:
        snap = self._read("portfolio", self._account.snapshot)
        cash = snap.available_cash
        return LiveAccountState(
            equity=snap.equity,
            cash=cash,
            settled_cash=cash,
            available_funds=cash,
            buying_power=cash,
            currency="USD",
            account_type="cash",
            account_id=self.account_id,
        )

    # ---- OpenOrderSource -----------------------------------------------------------------

    def open_orders(self) -> Sequence[BrokerOpenOrder]:
        snap = self._read("portfolio", self._account.snapshot)
        ids = [o.instrument_id for o in snap.pending_open] + [
            o.instrument_id for o in snap.pending_close
        ]
        found = self._instruments(ids)
        owners = self._owners()
        out: list[BrokerOpenOrder] = []
        for o in snap.pending_open:
            inst = found.get(o.instrument_id)
            out.append(
                BrokerOpenOrder(
                    broker_order_id=str(o.order_id),
                    client_id=owners.get(("open", o.order_id)),
                    ticker=(inst.ticker if inst else None) or f"etoro:{o.instrument_id}",
                    side="buy" if o.is_buy else "sell",
                    quantity=o.units or 0.0,
                    state="accepted",
                )
            )
        for c in snap.pending_close:
            inst = found.get(c.instrument_id)
            out.append(
                BrokerOpenOrder(
                    broker_order_id=f"{CLOSE_PREFIX}{c.order_id}",
                    client_id=owners.get(("close", c.order_id)),
                    ticker=(inst.ticker if inst else None) or f"etoro:{c.instrument_id}",
                    side="sell",
                    quantity=c.units or 0.0,
                    state="accepted",
                )
            )
        return out

    def close(self) -> None:
        self._client.close()

    # ---- lots (REQ-LEAD-BUY-7) -----------------------------------------------------------

    def lot_specs(self, tickers: Sequence[str]) -> dict[str, InstrumentLot]:
        """How each of ``tickers`` trades here, from eToro's eligibility
        rules: fractions or whole units, and the minimum position as the
        smallest order (USD). A ticker eToro does not list, or whose rules
        cannot be read now, is left out, so sizing uses whole shares."""
        out: dict[str, InstrumentLot] = {}
        for ticker in tickers:
            try:
                rules = self._rules(self._resolve(ticker))
            except Exception as exc:  # one instrument never stops the others
                _log.info("etoro.lot_spec_unknown", ticker=ticker, error=type(exc).__name__)
                continue
            out[ticker] = InstrumentLot(
                fractional=not rules.whole_units,
                step=1.0 if rules.whole_units else None,
                min_notional=rules.min_exposure if rules.min_exposure else None,
            )
        return out

    def plan_instruments(self, tickers: Sequence[str]) -> dict[str, PlanInstrument]:
        """Whether a plan may hold each of ``tickers`` here (REQ-LEAD-BUY-8).
        An instrument eToro offers only as a derivative (a CFD, or with
        leverage) is refused when the plan is made, as is one eToro does
        not list or whose rules cannot be read now. ``fractional_share`` is
        true only where the client owns part of the real share."""
        out: dict[str, PlanInstrument] = {}
        for ticker in tickers:
            try:
                rules = self._rules(self._resolve(ticker))
            except Exception as exc:  # one instrument never stops the others
                _log.info("etoro.plan_instrument_unknown", ticker=ticker,
                          error=type(exc).__name__)  # fmt: skip
                out[ticker] = PlanInstrument(
                    False, False, "eToro's rules for it cannot be read now, try again later"
                )
                continue
            if not rules.real_long:
                out[ticker] = PlanInstrument(
                    False, False, "eToro offers it only as a derivative, not as the real share"
                )
                continue
            out[ticker] = PlanInstrument(True, not rules.whole_units, None)
        return out

    # ---- opens ---------------------------------------------------------------------------

    def _open(self, order: Order, inst: EtoroInstrument) -> None:
        if self._opens_refused is not None and order.position_effect != "close":
            raise OrderRejectedError(self._opens_refused, reason="real_money_off")
        if order.position_effect == "close":
            raise OrderRejectedError(
                "eToro shorts are CFDs, which Stonks does not open: there is no short to cover",
                reason="short_off",
            )
        rules = self._rules(inst)
        if not rules.allow_open:
            raise OrderRejectedError(
                f"eToro does not allow opening {order.ticker} now", reason="not_offered"
            )
        if not rules.real_long:
            raise OrderRejectedError(
                f"eToro offers {order.ticker} only as a CFD or with leverage, which Stonks"
                " does not trade",
                reason="not_offered",
            )
        units = order.quantity
        if rules.whole_units and not _whole(units):
            raise OrderRejectedError(
                f"eToro trades {order.ticker} in whole units only", reason="whole_shares"
            )
        if rules.max_units is not None and units > rules.max_units + QTY_EPSILON:
            raise OrderRejectedError(
                f"{units:g} units is above eToro's {rules.max_units:g} per order",
                reason="too_large",
            )
        body: dict[str, Any] = {
            "action": "open",
            "transaction": "buy",
            "instrumentId": inst.id,
            "orderType": "mkt",
            "leverage": 1,
            "settlementType": "real",
        }
        if rules.amount_only:
            body["amount"] = self._amount_for(order, inst, rules)
            body["orderCurrency"] = "usd"
        else:
            body["units"] = units
        rid = request_id(order.client_id)
        # a repeat after a lost answer: eToro may have it already
        known = self._lookup({"referenceId": rid})
        if known is not None:
            self._remember(order, "open", [integer(known.get("orderId"), default=0)])
            return
        try:
            answer = self._client.post("open order", self._paths.open, body, request_id=rid)
        except OutcomeUnknown as exc:
            raise OrderOutcomeUnknownError(order.client_id, str(exc)) from None
        except ProviderError as exc:
            raise _order_error("open order", exc) from None
        order_id = integer(obj(answer).get("orderId"), default=0)
        self._remember(order, "open", [order_id] if order_id else [])
        _log.info("etoro.order.open", client_id=order.client_id, env=self.env,
                  instrument_id=inst.id, order_id=order_id)  # fmt: skip

    def _amount_for(self, order: Order, inst: EtoroInstrument, rules: _Eligibility) -> float:
        """Units to USD for an instrument eToro sizes by amount only, at
        eToro's ask. Only USD instruments: eToro takes amounts in USD."""
        if not (order.ticker.endswith(".US") or order.ticker.endswith("-USD.CC")):
            raise OrderRejectedError(
                f"eToro sizes {order.ticker} by amount only, which Stonks converts for USD"
                " instruments only",
                reason="not_offered",
            )
        ask = self._ask(inst.id)
        amount = round(order.quantity * ask, 2)
        if rules.min_exposure is not None and amount < rules.min_exposure:
            raise OrderRejectedError(
                f"{amount:.2f} USD is below eToro's minimum of {rules.min_exposure:g} USD",
                reason="too_small",
            )
        return amount

    def _ask(self, instrument_id: int) -> float:
        data = self._read(
            "rates", lambda: self._client.get("rates", self._paths.rates,
                                              {"instrumentIds": str(instrument_id)})
        )  # fmt: skip
        for row in rows(obj(data).get("results")):
            if integer(row.get("instrumentId")) == instrument_id:
                ask = num(row.get("ask"))
                if ask is not None and ask > 0:
                    return ask
        raise OrderRejectedError(
            "eToro sent no price to size the order by amount", reason="no_price"
        )

    # ---- closes --------------------------------------------------------------------------

    def _close(self, order: Order, inst: EtoroInstrument) -> None:
        if order.position_effect == "open":
            raise OrderRejectedError(
                "Stonks does not open short positions at eToro (they are CFDs)", reason="short_off"
            )
        snap = self._read("portfolio", self._account.snapshot)
        held = sorted(
            (p for p in snap.positions if p.instrument_id == inst.id and p.plain),
            key=lambda p: (p.opened_at or datetime.min.replace(tzinfo=UTC), p.position_id),
        )
        total = sum(p.units for p in held)
        if order.quantity > total + QTY_EPSILON:
            raise OrderRejectedError(
                f"cannot sell {order.quantity:g} {order.ticker}: the account holds {total:g}"
                " in plain positions, and Stonks never sells short at eToro",
                reason="not_enough_shares",
            )
        plan = _close_plan(held, order.quantity)
        if (
            any(units is not None for _, units in plan)
            and not self._rules(inst).allow_partial_close
        ):
            raise OrderRejectedError(
                f"eToro does not allow closing part of a {order.ticker} position",
                reason="whole_position",
            )
        planned_at = self._clock()
        legs = [
            _Leg(p.position_id, p.units if units is None else units, p.units, planned_at)
            for p, units in plan
        ]
        sent = self._remember(order, "close", [])
        sent.unclear = list(legs)
        try:
            self._record_ref(order.client_id, sent.close_ref())
        except Exception as exc:
            with self._lock:
                self._sent.pop(order.client_id, None)
            _log.warning("etoro.close_plan_not_recorded", client_id=order.client_id,
                         error=type(exc).__name__)  # fmt: skip
            raise OrderRejectedError(
                "the close could not be recorded before sending, so nothing was sent",
                reason="not_recorded",
            ) from None
        for i, ((position, units), leg) in enumerate(zip(plan, legs, strict=True)):
            body = {"InstrumentId": inst.id, "UnitsToDeduct": units}
            try:
                answer = self._client.post(
                    "close position",
                    self._paths.close_position(position.position_id),
                    body,
                    request_id=request_id(order.client_id, str(position.position_id)),
                )
            except OutcomeUnknown as exc:
                # this leg may have gone out; the ones after it never did
                sent.unclear = [x for x in sent.unclear if x not in legs[i + 1 :]]
                self._record_ref_quietly(order.client_id, sent.close_ref())
                raise OrderOutcomeUnknownError(order.client_id, str(exc)) from None
            except ProviderError as exc:
                sent.unclear.remove(leg)
                if i == 0:  # nothing went out: a clean rejection
                    with self._lock:
                        self._sent.pop(order.client_id, None)
                    self._record_ref_quietly(order.client_id, None)
                    raise _order_error("close position", exc) from None
                _log.warning("etoro.close_leg_refused", client_id=order.client_id,
                             error=str(exc))  # fmt: skip
                sent.refused_units += leg.units
                sent.refused_words = str(exc)
                continue
            close = obj(obj(answer).get("orderForClose"))
            order_id = integer(close.get("orderID"), default=0)
            if order_id:
                sent.order_ids.append(order_id)
                sent.unclear.remove(leg)
            # no id in the answer: the leg stays unclear until the account settles it
        self._record_ref_quietly(order.client_id, sent.close_ref())
        _log.info("etoro.order.close", client_id=order.client_id, env=self.env,
                  instrument_id=inst.id, legs=len(sent.order_ids))  # fmt: skip

    def _settle_unclear(self, sent: _Sent) -> None:
        """Settle close legs with no eToro order id from the account: a
        waiting close order on the position gives the leg its id, a position
        that shrank or went books the fill at the closed trade's rate, and a
        position untouched past :data:`UNCLEAR_LEG_GRACE` means the leg
        never reached eToro. Anything else stays unclear."""
        snap = self._read("portfolio", self._account.snapshot)
        waiting = {c.position_id: c.order_id for c in snap.pending_close}
        held = {p.position_id: p.units for p in snap.positions}
        now = self._clock()
        history: list[dict[str, Any]] | None = None
        still: list[_Leg] = []
        for leg in sent.unclear:
            order_id = waiting.get(leg.position_id)
            if order_id:
                if order_id not in sent.order_ids:
                    sent.order_ids.append(order_id)
                continue
            gone = leg.held - held.get(leg.position_id, 0.0)
            if gone > QTY_EPSILON:
                if history is None:
                    since = min(x.planned_at for x in sent.unclear) - _HISTORY_SLACK
                    found: list[dict[str, Any]] = self._read(
                        "trade history", lambda s=since: self._account.history(s.date())
                    )
                    history = found
                price = _closed_price(history or [], leg, sent.ticker)
                if price is None:
                    still.append(leg)  # not in the history yet
                    continue
                sent.settled.append((leg.position_id, min(leg.units, gone), price))
                continue
            if now - leg.planned_at >= UNCLEAR_LEG_GRACE:
                _log.warning("etoro.close_leg_never_arrived", position_id=leg.position_id)
                sent.refused_units += leg.units
                continue
            still.append(leg)
        sent.unclear = still

    # ---- order states --------------------------------------------------------------------

    def _open_state(
        self, client_id: str, info: dict[str, Any], sent: _Sent | None
    ) -> BrokerOrderState:
        status = obj(info.get("status"))
        status_id = integer(status.get("id"), default=0)
        state = STATUS_STATES.get(status_id, "submitted")
        asset = obj(info.get("asset"))
        ticker = sent.ticker if sent else self._ticker_of(asset.get("instrumentId"))
        units = 0.0
        notional = 0.0
        for execution in rows(info.get("positionExecutions")):
            opening = obj(execution.get("openingData"))
            u = num(opening.get("units")) or 0.0
            units += u
            notional += u * _price(
                ticker,
                num(opening.get("avgPrice")) or 0.0,
                num(execution.get("initialExposureAccountCurrency")),
                u,
                num(opening.get("avgConversionRate")),
            )
        requested = sent.quantity if sent else (num(info.get("requestedUnits")) or units)
        if state == "cancelled" and units <= QTY_EPSILON and status_id == 10:
            state = "rejected"
        if state == "filled" and units < requested - QTY_EPSILON and units > QTY_EPSILON:
            requested = units  # an amount order: the units are what the amount bought
        return BrokerOrderState(
            client_id=client_id,
            broker_order_id=str(integer(info.get("orderId"), default=0) or ""),
            ticker=ticker,
            side="buy",
            status=_COARSE[state],  # type: ignore[arg-type]
            quantity=requested,
            filled_quantity=units,
            avg_fill_price=notional / units if units > QTY_EPSILON else None,
            updated_at=_time(info.get("lastUpdate")) or self._clock(),
            state=state,
            reason=_said(status) or _said(info),
        )

    def _close_state(self, client_id: str, sent: _Sent) -> BrokerOrderState:
        if sent.unclear:
            self._settle_unclear(sent)
        units = sum(u for _, u, _ in sent.settled)
        notional = sum(u * price for _, u, price in sent.settled)
        working = False
        rejected = 0
        said: str | None = sent.refused_words
        for order_id in sent.order_ids:
            try:
                info = obj(self._client.get("close order", f"{self._paths.close_info}/{order_id}"))
            except ProviderError as exc:
                if exc.status == 404:
                    working = True  # not listed yet
                    continue
                raise _broker_error("close order", exc) from None
            done = rows(info.get("positions"))
            filled = 0.0
            for p in done:
                u = num(p.get("units")) or 0.0
                filled += u
                notional += u * _price(
                    sent.ticker,
                    num(p.get("rate")) or 0.0,
                    num(p.get("amount")),
                    u,
                    num(p.get("conversionRate")),
                )
            units += filled
            if integer(info.get("errorCode"), default=0) != 0:
                rejected += 1
                said = _said(info) or said
            elif filled <= QTY_EPSILON and integer(info.get("statusID"), default=0) not in (7, 8):
                working = True
        state: OrderState
        if sent.unclear:
            state = "unknown"  # a leg may have executed: never settle it as rejected
        elif working:
            state = "partially_filled" if units > QTY_EPSILON else "accepted"
        elif units >= sent.quantity - QTY_EPSILON:
            state = "filled"
        elif units > QTY_EPSILON:
            state = "cancelled"  # the rest was refused or cancelled
        elif rejected or sent.refused_units > QTY_EPSILON or not (sent.order_ids or sent.settled):
            state = "rejected"
        else:
            state = "cancelled"
        return BrokerOrderState(
            client_id=client_id,
            broker_order_id=sent.close_ref(),
            ticker=sent.ticker,
            side="sell",
            status=_COARSE[state],  # type: ignore[arg-type]
            quantity=sent.quantity,
            filled_quantity=units,
            avg_fill_price=notional / units if units > QTY_EPSILON else None,
            updated_at=self._clock(),
            state=state,
            reason=said,
        )

    def _lookup(self, params: dict[str, Any]) -> dict[str, Any] | None:
        try:
            info = self._client.get("order lookup", self._paths.lookup, params)
        except ProviderError as exc:
            if exc.status == 404:
                return None
            raise _broker_error("order lookup", exc) from None
        found = obj(info)
        return found or None

    # ---- plumbing ------------------------------------------------------------------------

    def _check_static(self, order: Order) -> None:
        if not order.client_id:
            raise OrderRejectedError("an eToro order needs a client id", reason="incomplete")
        if order.order_type != "market":
            raise OrderRejectedError(
                f"eToro takes market orders only through Stonks (not {order.order_type})",
                reason="order_type",
            )
        if order.outside_rth:
            raise OrderRejectedError(
                "orders outside regular hours are refused", reason="order_type"
            )
        if order.quantity <= 0 or not math.isfinite(order.quantity):
            raise OrderRejectedError("the quantity must be positive", reason="incomplete")

    def _resolve(self, ticker: str) -> EtoroInstrument:
        try:
            return self._read("instrument", lambda: self._catalog.resolve(self._client, ticker))
        except UnsupportedTickerError as exc:
            raise OrderRejectedError(str(exc), reason="not_offered") from None

    def _instruments(self, ids: list[int]) -> dict[int, EtoroInstrument]:
        if not ids:
            return {}
        return self._read("instruments", lambda: self._catalog.by_ids(self._client, ids))

    def _ticker_of(self, instrument_id: object) -> str:
        iid = integer(instrument_id)
        if iid < 0:
            return "etoro:unknown"
        inst = self._instruments([iid]).get(iid)
        return (inst.ticker if inst else None) or f"etoro:{iid}"

    def _rules(self, inst: EtoroInstrument) -> _Eligibility:
        with self._lock:
            known = self._eligibility.get(inst.id)
        if known is not None:
            return known
        data = self._read(
            "eligibility",
            lambda: self._client.post_read(
                "eligibility", self._paths.eligibility,
                {"instrumentIds": [inst.id], "currency": "USD"},
            ),
        )  # fmt: skip
        found = rows(obj(data).get("eligibilities"))
        row = next((r for r in found if integer(r.get("instrumentId")) == inst.id), None)
        if row is None:
            raise OrderRejectedError(
                f"eToro sent no trading rules for {inst.symbol}", reason="not_offered"
            )
        configs = rows(row.get("leverageConfigs"))
        rules = _Eligibility(
            instrument_id=inst.id,
            allow_open=bool(row.get("allowOpenPosition", False)),
            allow_partial_close=bool(row.get("allowPartialClosePosition", True)),
            real_long=any(
                c.get("settlementType") == "real"
                and c.get("direction") == "long"
                and 1 in _leverages(c.get("leverageValues"))
                for c in configs
            ),
            whole_units=row.get("unitsQuantityType") == "whole",
            amount_only=row.get("allowedOrderQuantityType") == "amountOnly",
            min_exposure=num(row.get("minPositionExposure")),
            max_units=num(row.get("maxUnitsPerOrder")),
        )
        with self._lock:
            self._eligibility[inst.id] = rules
        return rules

    def _remember(self, order: Order, kind: Literal["open", "close"], ids: list[int]) -> _Sent:
        sent = _Sent(kind, order.ticker, order.side, order.quantity, list(ids))
        with self._lock:
            self._sent[order.client_id] = sent
        return sent

    def _from_ledger(self, client_id: str) -> _Sent | None:
        """What an earlier process sent, from the order's ledger row."""
        if self._state is None:
            return None
        try:
            rows = self._state.sql(
                "SELECT ticker, side, quantity, broker_order_id FROM orders WHERE client_id = ?",
                [client_id],
            )
        except Exception as exc:  # the ledger is a hint: never fail a lookup on it
            _log.warning("etoro.ledger_read_failed", error=type(exc).__name__)
            return None
        if not rows:
            return None
        row = rows[0]
        ref = str(row["broker_order_id"] or "")
        if ref.startswith(CLOSE_PREFIX):
            return _parse_close(ref, row["ticker"], float(row["quantity"]))
        if row["side"] == "sell":
            return None  # a close whose ids were never recorded
        ids = [int(ref)] if ref.isdigit() else []
        return _Sent("open", row["ticker"], "buy", float(row["quantity"]), ids)

    def _record_ref(self, client_id: str, ref: str | None) -> None:
        """Write a close's legs to its ledger row (no ledger: nothing)."""
        if self._state is None:
            return
        self._state.execute(
            "UPDATE orders SET broker_order_id = ? WHERE client_id = ?", [ref, client_id]
        )

    def _record_ref_quietly(self, client_id: str, ref: str | None) -> None:
        """:meth:`_record_ref` after a post: reconciliation writes the same
        legs again, so a failed write only logs."""
        try:
            self._record_ref(client_id, ref)
        except Exception as exc:
            _log.warning("etoro.close_legs_not_recorded", client_id=client_id,
                         error=type(exc).__name__)  # fmt: skip

    def _owners(self) -> dict[tuple[str, int], str]:
        """eToro order ids -> our client ids, for working orders."""
        out: dict[tuple[str, int], str] = {}
        with self._lock:
            for cid, sent in self._sent.items():
                for oid in sent.order_ids:
                    out[(sent.kind, oid)] = cid
        if self._state is None:
            return out
        try:
            rows = self._state.sql(
                "SELECT client_id, side, broker_order_id FROM orders"
                " WHERE broker_order_id IS NOT NULL AND status IN ('pending', 'partially_filled')"
            )
        except Exception as exc:
            _log.warning("etoro.ledger_read_failed", error=type(exc).__name__)
            return out
        for row in rows:
            ref = str(row["broker_order_id"])
            if ref.startswith(CLOSE_PREFIX):
                for part in ref[len(CLOSE_PREFIX) :].split(","):
                    if part.strip().isdigit():
                        out.setdefault(("close", int(part)), row["client_id"])
            elif ref.isdigit() and row["side"] == "buy":
                out.setdefault(("open", int(ref)), row["client_id"])
        return out

    def _read(self, op: str, fn: Any) -> Any:
        try:
            return fn()
        except ProviderError as exc:
            raise _broker_error(op, exc) from None


def _close_plan(
    held: list[EtoroPosition], quantity: float
) -> list[tuple[EtoroPosition, float | None]]:
    """The positions a sell closes, oldest first: ``None`` units close a
    position in full."""
    plan: list[tuple[EtoroPosition, float | None]] = []
    left = quantity
    for position in held:
        if left <= QTY_EPSILON:
            break
        if position.units <= left + QTY_EPSILON:
            plan.append((position, None))
            left -= position.units
        else:
            plan.append((position, round(left, 8)))
            left = 0.0
    return plan


def _parse_close(ref: str, ticker: str, quantity: float) -> _Sent:
    """A close's ``broker_order_id``: ``<id>`` an eToro close order,
    ``=<position>:<units>:<price>`` a leg settled from the account and
    ``?<position>:<units>:<held>:<epoch>`` a leg with no id yet."""
    sent = _Sent("close", ticker, "sell", quantity)
    for raw in ref[len(CLOSE_PREFIX) :].split(","):
        part = raw.strip()
        try:
            if part.isdigit():
                sent.order_ids.append(int(part))
            elif part.startswith("="):
                pid, units, price = part[1:].split(":")
                sent.settled.append((int(pid), float(units), float(price)))
            elif part.startswith("?"):
                pid, units, held, epoch = part[1:].split(":")
                sent.unclear.append(
                    _Leg(int(pid), float(units), float(held),
                         datetime.fromtimestamp(int(epoch), UTC))
                )  # fmt: skip
        except ValueError:
            _log.warning("etoro.close_ref_unreadable", part=part)
    return sent


def _price(
    ticker: str, rate: float, exposure: float | None, units: float, told: float | None
) -> float:
    """An eToro ``rate`` of ``ticker`` as the ledger keeps prices: in the
    major unit (a London rate in pence becomes pounds)."""
    return rate * quote_of(ticker, usd_rates(exposure, units, rate, told)).scale


def _closed_price(history: list[dict[str, Any]], leg: _Leg, ticker: str) -> float | None:
    """The price of the newest closed trade of the leg's position since the
    leg was planned."""
    best: tuple[datetime, float] | None = None
    for row in history:
        if integer(row.get("positionId", row.get("positionID"))) != leg.position_id:
            continue
        closed = _time(row.get("closeTimestamp"))
        rate = num(row.get("closeRate"))
        if closed is None or rate is None or closed < leg.planned_at - _HISTORY_SLACK:
            continue
        if best is None or closed > best[0]:
            opened = usd_rates(
                num(row.get("investment")), num(row.get("units")), num(row.get("openRate"))
            )
            best = (closed, rate * quote_of(ticker, opened).scale)
    return best[1] if best else None


def _broker_error(op: str, exc: ProviderError) -> BrokerError:
    if isinstance(exc, ProviderUnavailable):  # includes rate limits and outcome unknown
        return BrokerUnavailableError(f"eToro {op}: {exc}")
    if isinstance(exc, ProviderAuthError):
        return BrokerError(f"eToro {op}: the keys were refused or lack permission ({exc})")
    return BrokerError(f"eToro {op}: {exc}")


def _order_error(op: str, exc: ProviderError) -> BrokerError:
    """eToro answering an order with a 4xx refused it: nothing went out."""
    if isinstance(exc, ProviderUnavailable | ProviderAuthError):
        return _broker_error(op, exc)
    if exc.status is not None and 400 <= exc.status < 500:
        return OrderRejectedError(f"eToro refused the order: {exc}")
    return _broker_error(op, exc)


def _said(info: dict[str, Any]) -> str | None:
    """eToro's words for a failed order. It publishes no list of its error
    codes, only this text (the order information reference, 2026-12-25)."""
    text = info.get("errorMessage")
    return text if isinstance(text, str) and text.strip() else None


def _whole(units: float) -> bool:
    return abs(units - round(units)) <= QTY_EPSILON


def _leverages(value: object) -> list[int]:
    if not isinstance(value, list):
        return []
    return [integer(v) for v in cast(list[object], value)]


def _time(value: Any) -> datetime | None:
    from stonks.execution.brokers.etoro.account import parse_time

    return parse_time(value)


__all__ = ["CLOSE_PREFIX", "STATUS_STATES", "EtoroBroker", "PlanInstrument", "request_id"]
