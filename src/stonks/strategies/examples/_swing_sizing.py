"""Position sizing of the ``investments_swing`` playbook engine
(docs/strategies/investments-swing.md, design section 4.3).

:func:`size_order` sizes one new entry from its structural stop (R-1721-1:
set the invalidation first, then size; never move a stop to make room):

``shares = floor(B / (max_entry - stop + per_share_cost))`` with
``B = min(risk_per_trade, max_trade_risk) * equity_ref * multiplier``.

- The trade's planned loss is the entry-to-stop distance times shares,
  plus estimated costs (R-2998-1, R-3003-1, R-1849-1, R-1895-1). The cost
  per share is ``rr_cost_bps`` of the maximum entry and of the stop (one
  side each).
- ``max_trade_risk`` (2%) is Elder's ceiling, never the routine risk; the
  owner's 1% ``risk_per_trade`` stays below it (R-2998-1, R-3418-1).
- ``equity_ref=current`` (the default) sizes on today's equity: "use
  today's capital, not a prior account high" (R-554-1, for every method).
  ``month_min`` sizes on the lower of the month's starting equity and
  today's, a stricter option; it reads the in-run ledger, so it acts in
  backtests only (``risk_memory``).
- Then the weight cap (``max_position_weight``, R-3781-1 softened by
  R-3911-1), the cash (R-1721-1 capital) and ``liquidity_cap`` of the 20
  day dollar volume (R-1721-1, R-3970-1, R-714-1) bound the count.
- The regime and stress multiplier scales the risk budget only
  (R-554-1, R-1023-1). Volatility changes size, never the stop
  (R-4411-1).
- With the classic values (``equity_ref=current``, no costs, no liquidity
  cap) it equals the classic ``position_shares`` capped by cash.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

from stonks.strategies.examples._swing_data import Spec
from stonks.strategies.examples._swing_types import Plan

__all__ = ["size_order", "sizing_classic_values", "sizing_params"]

SPEC = Spec(
    (
        "equity_ref",
        "categorical",
        "current",
        "current",
        ["current", "month_min"],
        "Size on today's equity (R-554-1), or on the lower of month-start and today's "
        "(stricter; backtests only, see risk_memory).",
    ),
    (
        "max_trade_risk",
        "float",
        0.02,
        0.02,
        (0.005, 0.05),
        "Ceiling on the risk of one trade (Elder's 2%, never routine risk).",
    ),
    (
        "liquidity_cap",
        "float",
        0.02,
        0.0,
        (0.0, 0.2),
        "Most of the 20 day dollar volume one entry may buy; 0 disables it.",
    ),
)


def sizing_params() -> list[Any]:
    return SPEC.list()


def sizing_classic_values() -> dict[str, Any]:
    return SPEC.classic_values()


def _ok(*values: float) -> bool:
    return all(isinstance(v, int | float) and math.isfinite(v) for v in values)


def size_order(
    plan: Plan,
    equity: float,
    month_start_equity: float,
    multiplier: float,
    price: float,
    cash: float,
    adv_dollars: float | None,
    params: Mapping[str, Any],
) -> int:
    """Whole shares for ``plan`` (module doc); 0 when any input rules a
    buy out."""
    risk_pct = min(
        float(params.get("risk_per_trade", 0.01)), float(SPEC.get(params, "max_trade_risk"))
    )
    weight = float(params.get("max_position_weight", 0.20))
    bps = float(params.get("rr_cost_bps", 0.0))
    entry, stop = float(plan.max_entry), float(plan.stop)
    if not _ok(equity, multiplier, price, cash, entry, stop, risk_pct, weight):
        return 0
    if equity <= 0 or multiplier <= 0 or price <= 0:
        return 0
    ref = equity
    month_min = str(SPEC.get(params, "equity_ref")) == "month_min"
    if month_min and _ok(month_start_equity) and month_start_equity > 0:
        ref = min(month_start_equity, equity)
    per_share = entry - stop + (entry + stop) * bps / 1e4
    if per_share <= 0:
        return 0
    # the classic order of operations, so the classic values match bit for bit
    shares = math.floor(ref * risk_pct * multiplier / per_share)
    shares = min(shares, math.floor(equity * weight / price))
    shares = min(shares, math.floor(cash / price)) if cash > 0 else 0
    cap = float(SPEC.get(params, "liquidity_cap"))
    if cap > 0 and adv_dollars is not None and _ok(adv_dollars) and adv_dollars > 0:
        shares = min(shares, math.floor(adv_dollars * cap / price))
    return max(0, shares)
