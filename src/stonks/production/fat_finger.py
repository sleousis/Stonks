"""The fat-finger confirmation for manual orders (REQ-PORT-PRE-14).

A manual order that opens or grows a position is **large** when its
notional is above ``equity_share`` (10%) of the portfolio's equity, or more
than ``median_multiple`` (5) times the trader's median manual order (once
they placed ``min_history`` of them). A large order is not refused: it
needs a second confirmation, the amount typed back in the portfolio
currency (owner decision PORT12). Settings: ``[production.fat_finger]``.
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
]


class FatFingerSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    #: An opening order worth more than this share of equity is large;
    #: ``None`` turns the test off.
    equity_share: float | None = Field(default=0.10, gt=0.0, le=1.0)
    #: An opening order worth more than this many times the trader's median
    #: manual order is large; ``None`` turns the test off.
    median_multiple: float | None = Field(default=5.0, gt=1.0)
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


def large_order(
    notional: float, *, equity: float, history: Sequence[float], settings: FatFingerSettings
) -> LargeOrder | None:
    """``LargeOrder`` when ``notional`` trips either test, else ``None``."""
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
    if not reasons:
        return None
    return LargeOrder(notional=notional, equity=equity, median=median, reasons=tuple(reasons))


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
