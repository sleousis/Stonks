"""What the chosen live amount costs, shown before ``live_small``
(REQ-LEAD-START-6).

Broker paper trades a paper book. Real money trades the amount the owner
set for the portfolio (``production.live.allocation``). Each broker-paper
fill is scaled to that amount, rounded down to what the broker trades, and
priced with the commission schedule. Crypto trades in fractions, and so does
an instrument the broker already filled a fraction of; anything else counts
in whole shares:

- the **expected yearly cost** is the commission and the market taxes of the
  scaled fills per broker-paper session times 252, as a share of the amount;
- the **orders that round to zero** are the fills whose scaled size is
  below what the broker trades (one share): at that amount they would not
  trade at all.

Both only warn (``passed`` is ``None``), above
``warn_yearly_cost_share`` and ``warn_zero_share_orders``. A small amount
pays minimum commissions on every order, which is what this shows.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING

from stonks.backtest.market_taxes import MarketTaxSettings
from stonks.portfolio.lots import LOT_PROFILES, InstrumentLot, LotRule
from stonks.production.live.settings import StageGateSettings
from stonks.store.state import SqliteState

if TYPE_CHECKING:
    from stonks.production.live.gates import GateCheck

#: Sessions in a year.
SESSIONS_PER_YEAR = 252
_CRYPTO_SUFFIX = ".CC"
_NO_TAXES = MarketTaxSettings()


@dataclass(frozen=True)
class PaperFill:
    ticker: str
    quantity: float
    price: float


@dataclass(frozen=True)
class AmountCosts:
    amount: float
    fills: int
    zero_orders: int
    yearly_cost: float

    @property
    def yearly_cost_share(self) -> float:
        return self.yearly_cost / self.amount if self.amount > 0 else math.inf

    @property
    def zero_share(self) -> float:
        return self.zero_orders / self.fills if self.fills else 0.0


def _lots(fills: Sequence[PaperFill]) -> LotRule:
    """What the broker trades each filled instrument in, as its own fills
    show. Read from the ledger, so no broker is asked."""
    parts = {
        f.ticker
        for f in fills
        if f.ticker.endswith(_CRYPTO_SUFFIX) or abs(f.quantity - round(f.quantity)) > 1e-9
    }
    return LotRule(
        LOT_PROFILES["whole"], instruments={t: InstrumentLot(fractional=True) for t in parts}
    )


def amount_costs(
    fills: Sequence[PaperFill],
    *,
    paper_value: float,
    amount: float,
    sessions: int,
    schedule: str,
    taxes: MarketTaxSettings = _NO_TAXES,
) -> AmountCosts:
    """The fills of ``sessions`` broker-paper sessions in a book worth
    ``paper_value``, scaled to ``amount``."""
    from stonks.backtest.commissions import CommissionSettings, commission_fee
    from stonks.backtest.costs import Trade

    scale = amount / paper_value if paper_value > 0 else 0.0
    rates = CommissionSettings()
    lots = _lots(fills)
    zero = 0
    total = 0.0
    for f in fills:
        shares = lots.quantity(f.ticker, None, abs(f.quantity) * scale, f.price)
        if shares <= 0:
            zero += 1
            continue
        side = "buy" if f.quantity > 0 else "sell"
        trade = Trade(ticker=f.ticker, side=side, quantity=shares, price=f.price)
        total += commission_fee(schedule, trade, f.price, rates)
        total += shares * f.price * taxes.bps(f.ticker, side) / 10_000.0
    yearly = total / sessions * SESSIONS_PER_YEAR if sessions > 0 else 0.0
    return AmountCosts(amount=amount, fills=len(fills), zero_orders=zero, yearly_cost=yearly)


def _paper_fills(state: SqliteState, portfolio_id: str, since: date | None) -> list[PaperFill]:
    rows = state.sql(
        "SELECT ticker, quantity, price FROM fills WHERE portfolio_id = ?"
        " AND substr(filled_at, 1, 10) >= ? ORDER BY id",
        [portfolio_id, since.isoformat() if since else "0000"],
    )
    return [PaperFill(str(r["ticker"]), float(r["quantity"]), float(r["price"])) for r in rows]


def _paper_value(state: SqliteState, portfolio_id: str) -> float | None:
    rows = state.sql(
        "SELECT total_value FROM portfolio_snapshots WHERE portfolio_id = ?"
        " ORDER BY as_of DESC, id DESC LIMIT 1",
        [portfolio_id],
    )
    return float(rows[0]["total_value"]) if rows else None


def amount_checks(
    state: SqliteState,
    portfolio_id: str,
    *,
    since: date | None,
    sessions: int,
    settings: StageGateSettings,
    taxes: MarketTaxSettings = _NO_TAXES,
) -> list[GateCheck]:
    """The two warnings of the gate to ``live_small``. Never blocking."""
    from stonks.production.live.allocation import get_allocation
    from stonks.production.live.gates import GateCheck

    allocation = get_allocation(state, portfolio_id)
    fills = _paper_fills(state, portfolio_id, since)
    value = _paper_value(state, portfolio_id)
    reason = None
    if allocation is None or allocation.amount <= 0:
        reason = "set the amount to trade to see what it costs a year"
    elif not fills or not value or sessions <= 0:
        reason = "no broker-paper order filled yet to work out what the amount costs"
    if reason is not None or allocation is None:
        text = reason or ""
        return [
            GateCheck("amount_yearly_cost", None, text),
            GateCheck("amount_whole_shares", None, text),
        ]
    assert value is not None
    costs = amount_costs(
        fills,
        paper_value=value,
        amount=allocation.amount,
        sessions=sessions,
        schedule=settings.cost_schedule,
        taxes=taxes,
    )
    cur = allocation.currency
    cost_warn = costs.yearly_cost_share > settings.warn_yearly_cost_share
    zero_warn = costs.zero_share > settings.warn_zero_share_orders
    cost_text = (
        f"at {allocation.amount:,.0f} {cur} the orders would cost about "
        f"{costs.yearly_cost:,.0f} {cur} a year, {costs.yearly_cost_share:.1%} of the amount"
    )
    zero_text = (
        f"at {allocation.amount:,.0f} {cur}, {costs.zero_orders} of {costs.fills} broker-paper"
        f" orders ({costs.zero_share:.0%}) would be too small to trade"
    )
    return [
        GateCheck(
            "amount_yearly_cost",
            None if cost_warn else True,
            ("warning: " if cost_warn else "")
            + cost_text
            + (f", above {settings.warn_yearly_cost_share:.0%}" if cost_warn else ""),
            value=round(costs.yearly_cost_share, 6),
            required=settings.warn_yearly_cost_share,
        ),
        GateCheck(
            "amount_whole_shares",
            None if zero_warn else True,
            ("warning: " if zero_warn else "")
            + zero_text
            + (f", above {settings.warn_zero_share_orders:.0%}" if zero_warn else ""),
            value=round(costs.zero_share, 6),
            required=settings.warn_zero_share_orders,
        ),
    ]
