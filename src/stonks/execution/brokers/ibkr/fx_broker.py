"""Currency conversion right before a buy at IBKR (REQ-EXEC-SAFE-16).

The first live account is IBKR Ireland in EUR and buys US stocks. With the
portfolio's ``fx_policy = "convert"`` the factory gives the broker an
:class:`~stonks.execution.fx_conversion.FxFunding`, and each buy in another
currency than the base goes through :func:`fund_buy` first:

1. The buy's value at its limit (or decision price) is what it needs. The
   currency held (read once per session from IBKR's ``CashBalance``, then
   kept here as buys spend it and conversions add to it) goes first.
2. The rest, plus the buffer, is bought on IDEALPRO with a market order on
   the pair as the market quotes it (``EUR.USD``: sell EUR to get USD),
   sized at the pair's quote (the lake's rate when IBKR has none) and
   rounded up to a whole unit. Its ``orderRef`` is the buy's client id
   plus ``/fx``, so a buy sent again never converts twice.
3. The broker waits for the fill (``fill_wait_seconds``). A conversion
   that is refused or does not fill is cancelled and the buy is refused
   (``OrderRejectedError``): a buy is never sent without its money.

A plan date funds all its buys first with :func:`fund_batch`
(``IbkrBroker.prefund``): what the buys need is summed per currency and
converted once, with the ``orderRef`` of the batch plus ``/fx/<currency>``,
so the buys that follow find their money and convert nothing more
(REQ-LEAD-COST-3).

Each conversion is recorded (the audit log, never pruned). Conversions
stay out of the stock ledger: the broker leaves ``CASH`` contracts out of
positions, open orders and executions. IBKR's own statements hold them.

Only IBKR's official TWS API is used (``placeOrder`` on a ``CASH``
contract at ``IDEALPRO``).
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any

from stonks.core.types import Order
from stonks.execution.brokers.base import OrderRejectedError
from stonks.execution.brokers.ibkr.client import (
    CASH,
    IbAction,
    IbApiError,
    IbContractQuery,
    IbOrderRequest,
    IbSnapshot,
)
from stonks.execution.fx_conversion import (
    FxFunding,
    needs_by_currency,
    pair_for,
    plan_conversion,
)
from stonks.logging import get_logger

if TYPE_CHECKING:
    from stonks.execution.brokers.ibkr.broker import IbkrBroker
    from stonks.execution.brokers.ibkr.client import IbContract, IbTrade

_log = get_logger("stonks.execution.brokers.ibkr.fx")

#: Appended to a buy's client id for the ``orderRef`` of its conversion.
FX_SUFFIX = "/fx"
#: IBKR's interbank FX venue.
FX_EXCHANGE = "IDEALPRO"
#: Seconds between looks at a conversion that has not filled yet.
POLL_SECONDS = 0.5
#: How often the broker's commission report of a conversion is looked for.
PAID_LOOKS = 4
_FAILED = frozenset({"Cancelled", "ApiCancelled", "Inactive"})


def fund_buy(broker: IbkrBroker, order: Order, currency: str, account: str) -> None:
    """Make sure ``currency`` is there for ``order`` (a buy), converting
    from the base currency when it is not. Raises ``OrderRejectedError``
    when the money cannot be made ready: the buy must not go out."""
    funding = broker.fx_funding
    if funding is None or order.side != "buy":
        return
    base = funding.base_currency.upper()
    foreign = currency.upper()
    if foreign == base:
        return
    price = order.limit_price or order.decision_price
    if price is None:
        raise OrderRejectedError(
            f"the buy of {order.ticker} has no price to size the {base} to {foreign} conversion",
            reason="no_price",
        )
    need = order.quantity * price
    held = broker.fx_cash.get(foreign)
    if held is None:
        held = max(broker.fetch_account().cash_by_currency.get(foreign, 0.0), 0.0)
    if held < need:
        ref = broker.broker_ref(order.client_id + FX_SUFFIX)
        earlier = broker.find_trade(ref)
        if earlier is not None:
            if earlier.status != "Filled":
                raise OrderRejectedError(
                    f"the {base} to {foreign} conversion for {order.ticker} did not fill earlier",
                    reason="currency",
                )
            _log.info("ibkr.fx.already_converted", client_id=order.client_id)
            held = need
        else:
            held += _convert(
                broker,
                funding,
                order.client_id + FX_SUFFIX,
                order.ticker,
                ref,
                base,
                foreign,
                need - held,
                account,
            )
    broker.fx_cash[foreign] = held - need


def fund_batch(broker: IbkrBroker, orders: Sequence[Order], group_id: str, account: str) -> None:
    """Make the money for every buy in ``orders`` ready with at most one
    conversion per currency (REQ-LEAD-COST-3). What is held goes first.
    The buys sent after it spend what this made ready and convert nothing
    more. Raises ``OrderRejectedError`` when a buy has no price or a
    conversion cannot be made: none of the buys should go out then."""
    funding = broker.fx_funding
    if funding is None:
        return
    base = funding.base_currency.upper()
    needs: list[tuple[str, float]] = []
    for order in orders:
        if order.side != "buy":
            continue
        price = order.limit_price or order.decision_price
        if price is None:
            raise OrderRejectedError(
                f"the buy of {order.ticker} has no price to size the date's conversion",
                reason="no_price",
            )
        currency = broker.resolver.resolve(order.ticker).contract.currency
        needs.append((currency, order.quantity * price))
    for foreign, need in needs_by_currency(needs, base=base).items():
        held = broker.fx_cash.get(foreign)
        if held is None:
            held = max(broker.fetch_account().cash_by_currency.get(foreign, 0.0), 0.0)
        if held < need:
            key = f"{group_id}{FX_SUFFIX}/{foreign}"
            ref = broker.broker_ref(key)
            earlier = broker.find_trade(ref)
            if earlier is not None:
                if earlier.status != "Filled":
                    raise OrderRejectedError(
                        f"the {base} to {foreign} conversion for {group_id} did not fill earlier",
                        reason="currency",
                    )
                _log.info("ibkr.fx.batch_already_converted", group_id=group_id)
                held = need
            else:
                held += _convert(
                    broker,
                    funding,
                    key,
                    f"the buys of {group_id}",
                    ref,
                    base,
                    foreign,
                    need - held,
                    account,
                )
        broker.fx_cash[foreign] = held


def _convert(
    broker: IbkrBroker,
    funding: FxFunding,
    client_id: str,
    label: str,
    ref: str,
    base: str,
    foreign: str,
    shortfall: float,
    account: str,
) -> float:
    """Convert ``shortfall`` (plus the buffer) into ``foreign`` for
    ``label`` (a ticker, or a batch of buys). ``client_id`` is the id the
    conversion is known by. Returns the amount converted."""
    first, second = pair_for(base, foreign)
    contract = _pair_contract(broker, first, second)
    quote = _pair_price(broker, funding, contract, first, second)
    if quote is None:
        raise OrderRejectedError(
            f"no {first}.{second} rate to size the conversion for {label}", reason="currency"
        )
    rate = quote if first == foreign else 1.0 / quote  # base per unit of foreign
    plan = plan_conversion(
        shortfall, base=base, foreign=foreign, rate=rate, settings=funding.settings
    )
    action: IbAction = "BUY" if first == foreign else "SELL"
    quantity = math.ceil(plan.foreign_amount if first == foreign else plan.base_amount)
    request = IbOrderRequest(
        action=action,
        total_quantity=quantity,
        order_type="MKT",
        tif="DAY",
        order_ref=ref,
        account=account,
    )
    broker.remember_ref(ref, client_id)
    facts = {
        "client_id": client_id.removesuffix(FX_SUFFIX),
        "ticker": label,
        "pair": f"{first}.{second}",
        "action": action,
        "quantity": quantity,
        "sell_currency": base,
        "buy_currency": foreign,
        "foreign_amount": plan.foreign_amount,
        "base_amount": plan.base_amount,
        "rate": rate,
        "estimated_cost": plan.cost,
        "broker_ref": ref,
    }
    try:
        broker.client.place_order(contract, request)
    except (IbApiError, ConnectionError, TimeoutError) as exc:
        _record(funding, facts, "refused", str(exc))
        raise OrderRejectedError(
            f"the {base} to {foreign} conversion for {label} was not placed: {exc}",
            reason="currency",
        ) from exc
    trade = _await_fill(broker, ref, funding.settings.fill_wait_seconds)
    if trade is None or trade.status != "Filled":
        _cancel(broker, ref, trade)
        _record(funding, facts, "unfilled", trade.status if trade is not None else "not found")
        raise OrderRejectedError(
            f"the {base} to {foreign} conversion for {label} did not fill; the buy is not sent",
            reason="currency",
        )
    _record(funding, facts | _paid(broker, ref), "filled", None)
    _log.info(
        "ibkr.fx.converted",
        client_id=facts["client_id"],
        pair=facts["pair"],
        action=action,
        quantity=quantity,
    )
    return plan.foreign_amount


def _paid(broker: IbkrBroker, ref: str) -> dict[str, Any]:
    """What the conversion really cost, from the broker's own commission
    reports (REQ-LEAD-COST-4). A report that did not come yet is left out:
    never the estimate in its place."""
    for look in range(PAID_LOOKS):
        if look:
            broker.sleep(POLL_SECONDS)
        try:
            fills = [e for e in broker.client.executions() if e.order_ref == ref]
        except Exception as exc:  # the conversion is done either way
            _log.warning("ibkr.fx.cost_unread", broker_ref=ref, error=str(exc))
            return {}
        paid = [e.commission for e in fills if e.commission is not None]
        units = {e.commission_currency for e in fills}
        if fills and len(paid) == len(fills) and len(units) == 1:
            return {"commission": sum(paid), "commission_currency": next(iter(units))}
    return {}


def _pair_contract(broker: IbkrBroker, first: str, second: str) -> IbContract:
    query = IbContractQuery(symbol=first, currency=second, sec_type=CASH, exchange=FX_EXCHANGE)
    try:
        found = broker.guarded("FX pair", lambda: broker.client.contract_details(query))
    except Exception as exc:
        raise OrderRejectedError(
            f"IBKR has no {first}.{second} pair: {exc}", reason="currency"
        ) from exc
    pairs = [d.contract for d in found if d.contract.is_currency]
    if not pairs:
        raise OrderRejectedError(f"IBKR has no {first}.{second} pair", reason="currency")
    return pairs[0]


def _pair_price(
    broker: IbkrBroker, funding: FxFunding, contract: IbContract, first: str, second: str
) -> float | None:
    """Units of ``second`` per ``first``: IBKR's mid (or last), else the
    fallback rate."""
    snaps: Sequence[IbSnapshot]
    try:
        snaps = broker.guarded("FX quote", lambda: broker.client.snapshots([contract]))
    except Exception as exc:
        _log.warning("ibkr.fx.quote_unavailable", pair=f"{first}.{second}", error=str(exc))
        snaps = ()
    for s in snaps:
        if s.bid and s.ask and 0 < s.bid <= s.ask and s.ask < 1e300:
            return (s.bid + s.ask) / 2.0
        if s.last and 0 < s.last < 1e300:
            return s.last
    if funding.fallback_rate is not None:
        rate = funding.fallback_rate(first, second)
        if rate is not None and math.isfinite(rate) and rate > 0:
            return rate
    return None


def _await_fill(broker: IbkrBroker, ref: str, wait_seconds: float) -> IbTrade | None:
    looks = max(int(math.ceil(wait_seconds / POLL_SECONDS)), 0)
    trade = broker.find_trade(ref)
    for _ in range(looks):
        if trade is not None and (trade.status == "Filled" or trade.status in _FAILED):
            break
        broker.sleep(POLL_SECONDS)
        trade = broker.find_trade(ref)
    return trade


def _cancel(broker: IbkrBroker, ref: str, trade: IbTrade | None) -> None:
    if trade is None or trade.status in _FAILED or trade.status == "Filled":
        return
    try:
        broker.client.cancel_order(trade.order_id)
        broker.note_cancel(ref)
    except Exception as exc:  # the buy is refused either way
        _log.warning("ibkr.fx.cancel_failed", broker_ref=ref, error=str(exc))


def _record(funding: FxFunding, facts: dict[str, Any], status: str, detail: str | None) -> None:
    if funding.record is None:
        return
    try:
        funding.record({**facts, "status": status, "detail": detail})
    except Exception as exc:  # the record never changes what happens to the order
        _log.warning("ibkr.fx.unrecorded", client_id=facts["client_id"], error=str(exc))
