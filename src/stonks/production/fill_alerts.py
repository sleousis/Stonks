"""Fill alerts: a push per filled order on a real-money portfolio.

Owner decisions EXEC9 and NOTIF3 (REQ-EXEC-OPS-7, REQ-NOTIF-TRADE-6):

- An order of a real-money portfolio (``production.live.real_money``) that
  gained a fill tells the portfolio's owner once, deduped per order
  (``fill:<client_id>``). A partial fill notifies; the rest of that order
  does not again.
- The alert is in its own ``fill`` category, so a person can turn fill
  alerts off without losing rejections or halts. It is normal urgency, so
  it waits out quiet hours.
- It names the portfolio with its LIVE stamp, the side and the ticker,
  never a quantity, a price or an amount.
- Paper fills send nothing: they show only in the daily summary.

Called after a reconcile booked fills (``execution.reconcile``). A failure
is logged and never undoes or stops the reconcile.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

from stonks.core.options import is_option_id
from stonks.logging import get_logger
from stonks.notify.events import Audience, Event
from stonks.production.ledger import ledger_filter
from stonks.store.state import SqliteState

_log = get_logger("stonks.production.fill_alerts")

Publish = Callable[[Event], Any]


def _iso(ts: datetime) -> str:
    return ts.astimezone(UTC).isoformat(timespec="seconds")


def _publisher(state: SqliteState) -> Publish:
    from stonks.notify.router import configured_router

    return configured_router(state).publish


def _real_money(state: SqliteState, portfolio_id: str) -> bool:
    from stonks.notify.router import portfolio_is_real_money

    return portfolio_is_real_money(state, portfolio_id)


def fill_event(
    portfolio_id: str,
    name: str,
    client_id: str,
    side: str,
    ticker: str,
    *,
    partial: bool,
    ticket_id: str | None = None,
) -> Event:
    """The alert for one filled order. No quantity, price or amount. The link
    opens the order, or its ticket on Approvals when ``ticket_id`` is given."""
    verb = "partly filled" if partial else "filled"
    return Event(
        category="fill",
        level="info",
        urgency="normal",
        title=f"LIVE {name}: order {verb}",
        body=f"{side.capitalize()} {ticker} {verb}.",
        audience=Audience.owner_of(portfolio_id),
        dedupe_key=f"fill:{client_id}",
        deep_link=(
            f"/orders/approvals?ticket={quote(ticket_id, safe='')}"
            if ticket_id
            else f"/orders/{quote(client_id, safe='')}"
        ),
        portfolio_id=portfolio_id,
    )


def _option_ticket(state: SqliteState, client_id: str, ticker: str) -> str | None:
    """The ticket of an option order (REQ-ADV-OPTLIVE-18), if it has one."""
    from stonks.production.tickets import tickets_recorded

    if is_option_id(ticker) and tickets_recorded(state):
        rows = state.sql("SELECT id FROM order_tickets WHERE client_id = ?", [client_id])
        if rows:
            return str(rows[0]["id"])
    return None


def notify_live_fills(
    state: SqliteState,
    portfolio_id: str,
    *,
    since: datetime,
    publish: Publish | None = None,
) -> int:
    """Publish one fill alert per order of ``portfolio_id`` with a fill at or
    after ``since``, when the portfolio trades real money. Returns how many
    events were handed to the router (the router drops repeats). Never
    raises."""
    try:
        if not _real_money(state, portfolio_id):
            return 0
        where, params = ledger_filter(state, "orders", portfolio_id, alias="o")
        rows = state.sql(
            "SELECT o.client_id, o.ticker, o.side, o.status FROM orders o"
            f" WHERE {where} AND o.status IN ('filled', 'partially_filled')"
            " AND EXISTS (SELECT 1 FROM fills f WHERE f.order_client_id = o.client_id"
            " AND f.filled_at >= ?) ORDER BY o.client_id",
            [*params, _iso(since)],
        )
        if not rows:
            return 0
        named = state.sql("SELECT name FROM portfolios WHERE id = ?", [portfolio_id])
        name = str(named[0]["name"]) if named else portfolio_id
        send = publish or _publisher(state)
        sent = 0
        for r in rows:
            send(
                fill_event(
                    portfolio_id,
                    name,
                    str(r["client_id"]),
                    str(r["side"]),
                    str(r["ticker"]),
                    partial=r["status"] == "partially_filled",
                    ticket_id=_option_ticket(state, str(r["client_id"]), str(r["ticker"])),
                )
            )
            sent += 1
        return sent
    except Exception as exc:  # alerting is a side channel
        _log.error("fill_alerts.failed", portfolio_id=portfolio_id, error=str(exc))
        return 0
