"""The fat-finger confirmation for manual orders (REQ-PORT-PRE-14).

A manual order that opens or grows a position is **large** when its
notional is above ``equity_share`` (10%) of the portfolio's equity, or more
than ``median_multiple`` (5) times the trader's median manual order (once
they placed ``min_history`` of them). A large order is not refused: it
needs a second confirmation, the amount typed back in the portfolio
currency (owner decision PORT12). Settings: ``[production.fat_finger]``.

The size in shares counts too (REQ-EXEC-MAN-14): an order for more than
``max_shares`` (500) shares, or more than ``median_multiple`` times the
trader's median manual order in shares, is large as well, and the reason
names the share count.
"""

from __future__ import annotations

import statistics
from collections.abc import Sequence
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict, Field

from stonks.store.state import SqliteState

__all__ = [
    "FatFingerSettings",
    "LargeOrder",
    "confirms",
    "large_order",
    "manual_order_history",
    "manual_quantity_history",
]


class FatFingerSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    #: An opening order worth more than this share of equity is large;
    #: ``None`` turns the test off.
    equity_share: float | None = Field(default=0.10, gt=0.0, le=1.0)
    #: An opening order worth more than this many times the trader's median
    #: manual order is large; ``None`` turns the test off.
    median_multiple: float | None = Field(default=5.0, gt=1.0)
    #: An opening order for more shares than this is large (REQ-EXEC-MAN-14);
    #: ``None`` turns the test off.
    max_shares: float | None = Field(default=500.0, gt=0.0)
    #: Manual orders on record before the median counts.
    min_history: int = Field(default=5, ge=1)
    #: The trader's most recent manual orders the median reads.
    history_orders: int = Field(default=50, ge=1)


@dataclass(frozen=True)
class LargeOrder:
    #: The order's value at its limit, else the latest close.
    notional: float
    equity: float
    #: The trader's median manual order, when there is a history.
    median: float | None
    #: Why it is large, one sentence each.
    reasons: tuple[str, ...]
    #: The order's size in shares, when the caller gave it (REQ-EXEC-MAN-14).
    quantity: float | None = None


def large_order(
    notional: float,
    *,
    equity: float,
    history: Sequence[float],
    settings: FatFingerSettings,
    quantity: float | None = None,
    quantity_history: Sequence[float] = (),
) -> LargeOrder | None:
    """``LargeOrder`` when ``notional`` or ``quantity`` trips a test, else
    ``None``. ``quantity_history`` holds the trader's recent manual orders
    in shares."""
    reasons: list[str] = []
    share = settings.equity_share
    if share is not None and equity > 0 and notional > share * equity:
        reasons.append(
            f"it is {notional / equity:.0%} of the portfolio, above {share:.0%} of its value"
        )
    median = statistics.median(history) if len(history) >= settings.min_history else None
    multiple = settings.median_multiple
    if multiple is not None and median is not None and 0 < median * multiple < notional:
        reasons.append(
            f"it is {notional / median:.1f} times your usual order, above "
            f"{multiple:g} times your median of {median:,.2f}"
        )
    if quantity is not None:
        reasons.extend(_share_reasons(quantity, quantity_history, settings))
    if not reasons:
        return None
    return LargeOrder(
        notional=notional,
        equity=equity,
        median=median,
        reasons=tuple(reasons),
        quantity=quantity,
    )


def _share_reasons(
    quantity: float, history: Sequence[float], settings: FatFingerSettings
) -> list[str]:
    """Why an order of ``quantity`` shares is large, naming the size."""
    out: list[str] = []
    cap = settings.max_shares
    if cap is not None and quantity > cap:
        out.append(f"it is {quantity:,.0f} shares, above the {cap:,.0f} share confirmation level")
    usual = statistics.median(history) if len(history) >= settings.min_history else None
    multiple = settings.median_multiple
    if multiple is not None and usual is not None and 0 < usual * multiple < quantity:
        out.append(
            f"it is {quantity:,.0f} shares, {quantity / usual:.1f} times your usual {usual:,.0f}"
        )
    return out


def confirms(typed: float | None, notional: float) -> bool:
    """The typed amount matches the order's (within half a percent, at least
    one unit, so a rounded or slightly moved price still confirms)."""
    if typed is None:
        return False
    return abs(typed - notional) <= max(1.0, 0.005 * notional)


def manual_order_history(state: SqliteState, actor: str, limit: int) -> list[float]:
    """The notionals of ``actor``'s latest manual orders (rejected ones left
    out), newest first."""
    rows = state.sql(
        "SELECT quantity * COALESCE(limit_price, decision_price) AS notional FROM orders"
        " WHERE origin = 'manual' AND placed_by = ? AND status <> 'rejected'"
        " AND COALESCE(limit_price, decision_price) IS NOT NULL"
        " ORDER BY created_at DESC, rowid DESC LIMIT ?",
        [actor, limit],
    )
    return [float(r["notional"]) for r in rows if r["notional"] is not None]


def manual_quantity_history(state: SqliteState, actor: str, limit: int) -> list[float]:
    """The share counts of ``actor``'s latest manual orders (rejected ones
    left out), newest first (REQ-EXEC-MAN-14)."""
    rows = state.sql(
        "SELECT quantity FROM orders"
        " WHERE origin = 'manual' AND placed_by = ? AND status <> 'rejected'"
        " ORDER BY created_at DESC, rowid DESC LIMIT ?",
        [actor, limit],
    )
    return [float(r["quantity"]) for r in rows if r["quantity"] is not None]
