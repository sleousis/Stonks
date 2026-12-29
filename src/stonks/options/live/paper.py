"""The paper broker of a daily options strategy (REQ-LEAD-OPT-1).

:class:`PaperOptionBroker` stands where a real broker stands on the live
path: the same tickets, the same submit gate and the same reconciliation
run against it. It trades one simulated portfolio on one day's stored
option chain:

- **Account.** Cash and positions are the portfolio's ledger replayed
  (``book.py``), so nothing is kept between runs.
- **Fills.** An order decided after one close meets the next day's chain
  (P12). It rests at its limit for that day. It fills whole, at its limit,
  only when the closing quotes would have filled it: a buy when the ask
  side is at or under the limit. A better closing price is not credited.
  With no two-sided quote on a leg nothing fills. Fees are the backtest's.
- **Cash.** An order that needs more cash than the book has is rejected.
- **Expiry.** An option in the money by a cent at its expiry's close is
  assigned (a short) or exercised (a long), any other expires. A short
  American option is also assigned early by the backtest's rule.

It has no memory of an order from an earlier process. Reconciliation then
calls such an order never received, and nothing was traded for it.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, time

from stonks.backtest.options_broker import OptionFillSettings
from stonks.backtest.options_engine import OptionMarketData, next_dividends
from stonks.backtest.options_ledger import OptionLedger
from stonks.core.combos import ComboLeg, ComboOrder
from stonks.core.options import is_option_id, parse_contract_id
from stonks.core.types import Fill, Order, Portfolio
from stonks.execution.brokers.base import (
    LOOKUP_PLACES,
    BrokerOrderState,
    MarginPreview,
    OrderRejectedError,
    Quote,
)
from stonks.ingest.option_schemas import OptionQuoteRow
from stonks.logging import get_logger
from stonks.options.assignment import AssignmentModel, ExtrinsicAssignmentModel
from stonks.options.chain import OptionQuote
from stonks.options.live.book import replay
from stonks.options.live.events import OptionEvent
from stonks.options.live.risk import live_view
from stonks.options.risk import reg_t_requirement
from stonks.store.state import SqliteState

_log = get_logger("stonks.options.live.paper")

#: Fills and events carry the end of the trading day.
CLOSE = time(21, 0)


class PaperOptionBroker:
    #: It holds every order it was ever given, so one it does not know was
    #: never received (REQ-LEAD-BRK-4).
    order_lookup_covers = frozenset(LOOKUP_PLACES)

    def __init__(
        self,
        state: SqliteState,
        portfolio_id: str,
        *,
        initial_cash: float,
        data: OptionMarketData,
        as_of: date,
        fills: OptionFillSettings | None = None,
        assignment: AssignmentModel | None = None,
        withholding: float = 0.0,
    ) -> None:
        self._state = state
        self._pid = portfolio_id
        self._initial_cash = initial_cash
        self._data = data
        self._as_of = as_of
        self._fees = fills or OptionFillSettings()
        self._assignment = assignment or ExtrinsicAssignmentModel()
        self._withholding = withholding
        self._orders: dict[str, BrokerOrderState] = {}
        self._chain: dict[str, OptionQuote] = {}
        for (_, day), snap in data.chains.items():
            if day == as_of:
                self._chain.update(snap.by_id())

    # ---- the account ---------------------------------------------------------------

    def ledger(self) -> OptionLedger:
        return replay(
            self._state,
            self._pid,
            self._initial_cash,
            actions=self._data.actions,
            until=self._as_of,
            withholding=self._withholding,
        )

    def fetch_portfolio(self) -> Portfolio:
        ledger = self.ledger()
        return Portfolio(cash=ledger.cash, positions=ledger.positions())

    def reconcile(self) -> list[Fill]:
        return []

    def close_on(self, ticker: str, day: date) -> float | None:
        """The last close of ``ticker`` up to ``day``."""
        known = [d for d in self._data.closes.get(ticker, {}) if d <= day]
        return self._data.closes[ticker][max(known)] if known else None

    def quotes(self, tickers: Sequence[str]) -> Mapping[str, Quote]:
        at = datetime.combine(self._as_of, CLOSE, tzinfo=UTC)
        out: dict[str, Quote] = {}
        for ticker in tickers:
            close = self.close_on(ticker, self._as_of)
            if close is not None:
                out[ticker] = Quote(ticker, close, None, None, at, False)
        return out

    # ---- orders --------------------------------------------------------------------

    def place_order(self, order: Order) -> Fill | None:
        """One leg on its own: an option, or the shares a covered strategy
        buys."""
        option = is_option_id(order.ticker)
        leg = ComboLeg(
            order.side,
            1.0,
            contract=parse_contract_id(order.ticker) if option else None,
            shares=None if option else order.ticker,
        )
        combo = ComboOrder(
            client_id=order.client_id,
            legs=(leg,),
            quantity=order.quantity,
            net_limit=None if order.limit_price is None else leg.sign * order.limit_price,
        )
        self._place(combo, [order.client_id], [order.limit_price])
        return None

    def place_combo(self, combo: ComboOrder) -> None:
        ids = [f"{combo.client_id}:{i}" for i in range(len(combo.legs))]
        marks = ", ".join("?" for _ in ids)
        rows = self._state.sql(
            f"SELECT client_id, limit_price FROM orders WHERE client_id IN ({marks})", ids
        )
        limits = {r["client_id"]: r["limit_price"] for r in rows}
        self._place(combo, ids, [limits.get(cid) for cid in ids])

    def _place(self, combo: ComboOrder, ids: Sequence[str], limits: Sequence[float | None]) -> None:
        if any(cid in self._orders for cid in ids):
            return
        prices = self._prices(combo, limits)
        fees = [
            leg.ratio
            * combo.quantity
            * (self._fees.fee_per_contract if leg.is_option else self._fees.fee_per_share)
            for leg in combo.legs
        ]
        if prices is not None:
            cost = sum(
                leg.sign
                * leg.ratio
                * combo.quantity
                * price
                * (leg.contract.multiplier if leg.contract is not None else 1.0)
                for leg, price in zip(combo.legs, prices, strict=True)
            ) + sum(fees)
            cash = self.fetch_portfolio().cash
            if cost > cash + 1e-6:
                raise OrderRejectedError(f"the order needs {cost:.2f} cash and {cash:.2f} is free")
        at = datetime.combine(self._as_of, CLOSE, tzinfo=UTC)
        for i, (cid, leg) in enumerate(zip(ids, combo.legs, strict=True)):
            quantity = leg.ratio * combo.quantity
            self._orders[cid] = BrokerOrderState(
                client_id=cid,
                broker_order_id=f"paper-{cid}",
                ticker=leg.instrument,
                side=leg.side,
                status="cancelled" if prices is None else "filled",
                quantity=quantity,
                filled_quantity=0.0 if prices is None else quantity,
                avg_fill_price=None if prices is None else prices[i],
                updated_at=at,
                state="expired" if prices is None else "filled",
                fee=0.0 if prices is None else fees[i],
            )

    def _prices(self, combo: ComboOrder, limits: Sequence[float | None]) -> list[float] | None:
        """What each leg fills at, or ``None`` when the day's close would
        not have filled the order."""
        touch: list[float] = []
        net = 0.0
        for leg in combo.legs:
            if leg.contract is not None:
                quote = self._chain.get(leg.instrument)
                if quote is None or not quote.two_sided:
                    return None
                price = float((quote.ask if leg.side == "buy" else quote.bid) or 0.0)
            else:
                close = self.close_on(leg.instrument, self._as_of)
                if close is None:
                    return None
                price = close * (1 + leg.sign * self._fees.share_slippage_bps / 10_000.0)
            touch.append(price)
            net += leg.sign * leg.ratio * price
        if combo.net_limit is not None and net > combo.net_limit + 1e-9:
            return None
        return [
            # an option rests at its limit: a better close is not credited
            float(limit) if limit is not None and leg.is_option else price
            for leg, price, limit in zip(combo.legs, touch, limits, strict=True)
        ]

    def get_order_state(self, client_id: str) -> BrokerOrderState | None:
        return self._orders.get(client_id)

    @property
    def filled_orders(self) -> int:
        """Orders (a combo counts once) that filled on this broker."""
        return len(
            {cid.rsplit(":", 1)[0] for cid, o in self._orders.items() if o.filled_quantity > 0}
        )

    # ---- options -------------------------------------------------------------------

    def option_quotes(self, contract_ids: Sequence[str], as_of: date) -> Mapping[str, OptionQuote]:
        return {c: self._chain[c] for c in contract_ids if c in self._chain}

    def option_chain(
        self, underlying: str, as_of: date, *, max_expiry_days: int, strike_band: float
    ) -> Sequence[OptionQuoteRow]:
        spot = self.close_on(underlying, as_of)
        out: list[OptionQuoteRow] = []
        for quote in self._chain.values():
            c = quote.contract
            if c.underlying != underlying or c.days_to_expiry(as_of) > max_expiry_days:
                continue
            if spot is not None and abs(c.strike - spot) > strike_band * spot:
                continue
            out.append(
                OptionQuoteRow(
                    underlying=c.underlying,
                    expiry=c.expiry,
                    strike=c.strike,
                    right=c.right,
                    multiplier=c.multiplier,
                    style=c.style,
                    settlement=c.settlement,
                    currency=c.currency,
                    as_of=as_of,
                    bid=quote.bid,
                    ask=quote.ask,
                    last=quote.last,
                    underlying_price=quote.underlying_price,
                )
            )
        return out

    def what_if_combo(self, combo: ComboOrder) -> MarginPreview:
        """The Reg T estimate and the paper fees of ``combo``."""
        positions = combo.signed_quantities()
        spots = {
            u: close
            for u in combo.underlyings
            if (close := self.close_on(u, self._as_of)) is not None
        }
        need = reg_t_requirement(positions, live_view(self._as_of, self._chain, spots))
        fees = sum(
            leg.ratio
            * combo.quantity
            * (self._fees.fee_per_contract if leg.is_option else self._fees.fee_per_share)
            for leg in combo.legs
        )
        return MarginPreview(
            client_id=combo.client_id,
            initial_margin_change=need,
            maintenance_margin_change=need,
            equity_with_loan_after=self.fetch_portfolio().cash - fees,
            commission=fees,
            commission_currency="USD",
        )

    def option_events(self) -> Sequence[OptionEvent]:
        """What the clearing house would do with the held options by the end
        of the day: expiries, exercises and assignments."""
        ledger = self.ledger()
        dividends = next_dividends(
            self._data.actions,
            sorted({c.underlying for c in ledger.contracts.values()}),
            self._as_of,
        )
        out: list[OptionEvent] = []
        for cid, qty in sorted(ledger.options.items()):
            contract = ledger.contracts[cid]
            if contract.expiry <= self._as_of:
                spot = self.close_on(contract.underlying, contract.expiry)
                if spot is None:
                    _log.warning("options.paper.no_spot", contract=cid)
                    continue
                if not contract.auto_exercises(spot):
                    kind = "expiry"
                else:
                    kind = "exercise" if qty > 0 else "assignment"
                day = contract.expiry
            else:
                spot = self.close_on(contract.underlying, self._as_of)
                quote = self._chain.get(cid)
                if qty >= 0 or spot is None or quote is None:
                    continue
                check = self._assignment.check(
                    contract, qty, self._as_of, spot, quote.mark, dividends.get(contract.underlying)
                )
                if not check.assign:
                    continue
                kind, day = "assignment", self._as_of
            out.append(
                OptionEvent(
                    event_id=f"paper:{cid}:{day.isoformat()}:{kind}",
                    kind=kind,
                    contract_id=cid,
                    quantity=qty,
                    occurred_on=day,
                    source="paper",
                )
            )
        return out
