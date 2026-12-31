"""Suggested orders: an order draft as the card the chat shows (design 6.9,
CHAT-GENUI-11). Built from the stored draft and portfolio, never from the
model's words, so the card's figures are the server's.

The draft row is linked to its chat (turn, assistant message, user message)
when the card is made, so Approvals can quote the request and open the chat.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any

from stonks.core.clock import SYSTEM_CLOCK
from stonks.production.live.stamp import book_stamp
from stonks.production.order_drafts import expire_drafts
from stonks.store.state import SqliteState

#: Draft statuses as the card names them.
CARD_STATUS = {
    "pending": "pending",
    "needs_recheck": "needs_recheck",
    "placed": "approved",
    "rejected": "rejected",
    "expired": "expired",
    "cancelled": "withdrawn",
    "withdrawn": "withdrawn",
    "voided": "voided",
}


#: The card's risk line when the pre-trade checks could not run: a red
#: line that says so, never a pass (CHAT-GENUI-8, CHAT-GENUI-9).
NOT_CHECKED: dict[str, Any] = {
    "passed": False,
    "checks": [
        {
            "name": "risk_checks",
            "ok": False,
            "reason": "The risk checks could not run now. They run again when you approve.",
        }
    ],
}


#: Session phases a card warns about (CHAT-MKT-6).
SESSION_WARNINGS = ("opening_auction", "close")


def _halt(value: str | None) -> str:
    """The exchange halt status kept on the draft (CHAT-MKT-5): unknown
    unless a halt feed answered."""
    return value if value in ("halted", "none") else "unknown"


def _first_execution(iso: str | None, ticker: str, user_zone: str | None) -> dict[str, Any] | None:
    """When a draft made outside the session can first execute (CHAT-MKT-1)."""
    if not iso:
        return None
    from stonks.production.trading_moments import describe_open
    from stonks.scheduling.calendar import exchange_zone

    opens = datetime.fromisoformat(iso)
    return describe_open(opens, exchange_zone(ticker), user_zone).as_card()


def _ms(iso: str | None) -> int | None:
    return int(datetime.fromisoformat(iso).timestamp() * 1000) if iso else None


def link(
    state: SqliteState,
    draft_id: str,
    *,
    conversation_id: str,
    turn_id: str,
    message_id: int | None,
    user_message_id: int | None,
) -> None:
    state.execute(
        "UPDATE order_drafts SET conversation_id = ?, turn_id = ?, message_id = ?,"
        " user_message_id = ? WHERE id = ?",
        [conversation_id, turn_id, message_id, user_message_id, draft_id],
    )


def card(
    state: SqliteState,
    draft_id: str,
    *,
    settings: Any,
    tool_call_id: str,
    max_order_notional: float | None,
    max_day_notional: float | None,
    risk: dict[str, Any] | None = None,
    sources: list[str] | None = None,
    user_zone: str | None = None,
    submit_window: Callable[[datetime], datetime | None] | None = None,
) -> dict[str, Any] | None:
    """The card of one stored draft. ``risk`` is the pre-trade check result
    (CHAT-GENUI-8): every rule run as a preview, nothing placed. Without it
    the card says the checks have not run, never that they passed.
    ``settings`` are the app's: the card's PAPER or LIVE is the portfolio's
    own stamp, which also counts a live system broker.
    ``submit_window`` says when a live book's submit window opens next after
    a moment (CHAT-MKT-9)."""
    rows = state.sql(
        "SELECT d.*, p.name AS portfolio_name, p.base_currency AS pf_currency"
        " FROM order_drafts d"
        " JOIN portfolios p ON p.id = d.portfolio_id WHERE d.id = ?",
        [draft_id],
    )
    if not rows:
        return None
    d = rows[0]
    used = state.sql(
        "SELECT COALESCE(SUM(COALESCE(cap_notional, notional)), 0) FROM order_drafts"
        " WHERE owner_id = ? AND source = 'assistant' AND status IN ('pending', 'placed')"
        " AND substr(created_at, 1, 10) = substr(?, 1, 10)",
        [d["owner_id"], d["created_at"]],
    )[0][0]
    halted = state.sql(
        "SELECT 1 FROM risk_halts WHERE cleared_at IS NULL AND (scope = 'global'"
        " OR (scope = 'portfolio' AND portfolio_id = ?) OR (scope = 'user' AND user_id = ?))"
        " LIMIT 1",
        [d["portfolio_id"], d["owner_id"]],
    )
    running = state.sql("SELECT 1 FROM tick_runs WHERE status = 'running' LIMIT 1")
    made = datetime.fromisoformat(d["created_at"])
    stamp = book_stamp(state, settings, d["portfolio_id"])
    opens_at = submit_window(made) if submit_window is not None and stamp.live else None
    limit = d["limit_price"]
    last = float(d["reference_price"])
    base = d["base_currency"] or d["pf_currency"] or "USD"
    return {
        "draftId": d["id"],
        "toolCallId": tool_call_id,
        "stamp": stamp.label,
        "side": d["side"],
        "quantity": d["quantity"],
        "ticker": d["ticker"],
        "instrumentName": None,
        "orderType": d["order_type"],
        "limit": limit,
        "lastClose": last,
        "distancePct": round((limit / last - 1) * 100, 2) if limit and last else None,
        "quoteAsOf": _ms(d["created_at"]),
        "notional": d["notional"],
        "instrumentCurrency": d["instrument_currency"] or base,
        "baseCurrency": base,
        "convertedNotional": d["converted_notional"],
        "fxRateDate": d["fx_rate_date"],
        "capCurrency": d["cap_currency"] or base,
        "maxOrderNotional": max_order_notional,
        "remainingDayNotional": (
            max(0.0, max_day_notional - float(used)) if max_day_notional is not None else None
        ),
        "portfolioId": d["portfolio_id"],
        "portfolioName": d["portfolio_name"],
        "expiresAt": _ms(d["expires_at"]),
        "firstExecution": _first_execution(d["first_execution_at"], d["ticker"], user_zone),
        # the full check runs again on approval; the card shows the draft-time result
        "risk": risk if risk is not None else NOT_CHECKED,
        "haltStatus": "halted" if halted else _halt(d["halt_status"]),
        "sessionWarning": d["session_note"] if d["session_note"] in SESSION_WARNINGS else None,
        "waitingForTradingRun": bool(running),
        "submitWindowOpensAt": int(opens_at.timestamp() * 1000) if opens_at else None,
        "status": CARD_STATUS.get(d["status"], "pending"),
        **({"voidReason": d["void_reason"]} if d["void_reason"] else {}),
        "sources": list(sources) if sources else [tool_call_id],
    }


#: An order's status as the card names it once the draft was placed.
ORDER_STATUS = {
    "pending": "submitted",
    "partially_filled": "working",
    "filled": "filled",
    "cancelled": "cancelled",
    "rejected": "rejected",
}


def live_statuses(state: SqliteState, owner_id: str, conversation_id: str) -> list[dict[str, Any]]:
    """Every suggested order of one chat with the status its card shows now:
    the draft's, or once placed its order's (CHAT-GENUI-19). Expiry is
    applied first, so a draft past its time reads expired without anyone
    acting on it."""
    expire_drafts(state)
    rows = state.sql(
        "SELECT d.id, d.status, d.client_id, o.status AS order_status FROM order_drafts d"
        " LEFT JOIN orders o ON o.client_id = d.client_id"
        " WHERE d.owner_id = ? AND d.conversation_id = ? ORDER BY d.created_at",
        [owner_id, conversation_id],
    )
    out: list[dict[str, Any]] = []
    for r in rows:
        status = CARD_STATUS.get(r["status"], r["status"])
        if r["status"] == "placed" and r["order_status"]:
            status = ORDER_STATUS.get(r["order_status"], status)
        out.append({"draftId": r["id"], "status": status})
    return out


def status_event(draft_id: str, status: str, *, reason: str | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {
        "draftId": draft_id,
        "status": CARD_STATUS.get(status, status),
        "at": int(SYSTEM_CLOCK.now().timestamp() * 1000),
    }
    if reason:
        out["reason"] = reason
    return out
