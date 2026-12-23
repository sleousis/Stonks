"""draft_order never opens a short in v1 (CHAT-SAFE-31, CHAT-OOS-4).

A suggested sell may close what the portfolio holds and no more. The held
quantity is the portfolio's latest snapshot, the same book the manual order
check reads, less the sells already waiting as pending suggestions for the
same ticker, so two suggestions cannot add up to a short. Shorts come later
(product direction): until then a larger sell is refused with that reason.
Any error while reading refuses: fail closed.
"""

from __future__ import annotations

from typing import Any

from stonks.logging import get_logger

_log = get_logger("stonks.app.draft_no_short")

#: Below this a quantity counts as zero (float noise from splits).
_EPS = 1e-9


def short_refusal(
    state: Any, portfolio_id: str, ticker: str, side: str, quantity: float
) -> str | None:
    """Why a ``side`` suggestion of ``quantity`` would open a short, or None."""
    if side != "sell":
        return None
    symbol = ticker.strip().upper()
    try:
        from stonks.production.tick import _load_or_seed_portfolio

        held = float(_load_or_seed_portfolio(state, 0.0, portfolio_id).positions.get(symbol, 0))
        rows = state.sql(
            "SELECT COALESCE(SUM(quantity), 0) AS q FROM order_drafts WHERE portfolio_id = ?"
            " AND ticker = ? AND side = 'sell' AND status = 'pending'",
            [portfolio_id, symbol],
        )
        waiting = float(rows[0]["q"] or 0) if rows else 0.0
    except Exception as exc:
        _log.error("draft_no_short.read_failed", error=type(exc).__name__)
        return "Not drafted: the position could not be read, so nothing was drafted."
    free = max(0.0, held) - waiting
    if quantity <= free + _EPS:
        return None
    if held <= _EPS:
        have = f"the portfolio holds no {symbol}"
    elif waiting > _EPS:
        have = (
            f"the portfolio holds {held:g} {symbol} and suggested sells of {waiting:g}"
            " already wait for approval"
        )
    else:
        have = f"the portfolio holds {held:g} {symbol}"
    return (
        f"Not drafted: selling {quantity:g} would open a short, and {have}."
        " Suggested orders never open a short: sell at most what is held."
    )
