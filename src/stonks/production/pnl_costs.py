"""Fees, financing and slippage apart from market P&L (REQ-PORT-PNL-15, P22).

A book's value change over a window already has every cost taken out:
fees and financing leave the cash, and slippage sits in the fill prices.
The split adds them back to show the market P&L, what the positions
earned before trading cost anything:

    market = value change + fees + financing + slippage

Positive numbers are costs. ``fees`` sums the ledger's fill fees,
``financing`` the borrow fees and debit interest charged
(``financing_charges``), and ``slippage`` the impact part of each order's
implementation shortfall (fill price against the arrival price, see
:mod:`stonks.production.tca`). An order without an arrival price adds no
slippage.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from stonks.production.ledger import ledger_filter
from stonks.production.tca import load_order_tca
from stonks.store.state import SqliteState


@dataclass(frozen=True)
class PnlCostSplit:
    #: The value change before the three costs (``None`` when no change is known).
    market: float | None
    fees: float
    financing: float
    slippage: float
    #: The value change after costs (``None`` when not known).
    total: float | None

    @property
    def costs(self) -> float:
        return self.fees + self.financing + self.slippage


def cost_split(
    state: SqliteState,
    portfolio_id: str,
    *,
    since: date | None,
    value_change: float | None,
) -> PnlCostSplit:
    """The costs of ``portfolio_id`` from ``since`` (inclusive; ``None``:
    since inception) and the market P&L behind ``value_change``, the book's
    change over the same window with deposits and withdrawals taken out."""
    fees = _fees(state, portfolio_id, since)
    financing = _financing(state, portfolio_id, since)
    slippage = sum(
        o.shortfall.impact_cost
        for o in load_order_tca(state, portfolio_id, since=since)
        if o.shortfall.impact_cost is not None
    )
    costs = fees + financing + slippage
    return PnlCostSplit(
        market=None if value_change is None else value_change + costs,
        fees=fees,
        financing=financing,
        slippage=float(slippage),
        total=value_change,
    )


def _fees(state: SqliteState, portfolio_id: str, since: date | None) -> float:
    where, params = ledger_filter(state, "fills", portfolio_id)
    if since is not None:
        where += " AND substr(filled_at, 1, 10) >= ?"
        params.append(since.isoformat())
    row = state.sql(f"SELECT COALESCE(SUM(fee), 0) FROM fills WHERE {where}", params)
    return float(row[0][0])


def _financing(state: SqliteState, portfolio_id: str, since: date | None) -> float:
    if not state.sql(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'financing_charges'"
    ):
        return 0.0
    row = state.sql(
        "SELECT COALESCE(SUM(amount), 0) FROM financing_charges"
        " WHERE portfolio_id = ? AND as_of >= ?",
        [portfolio_id, since.isoformat() if since else ""],
    )
    # Charges are stored as cash changes (negative); a cost is positive.
    return -float(row[0][0])
