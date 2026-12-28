"""Tells the owner the day a holding stops trading (REQ-LEAD-BRK-14).

After every trading run the held names of each portfolio with real money
(:mod:`stonks.production.live.real_money`) and of each linked broker
account are checked with
:func:`~stonks.production.not_trading.find_not_trading`. A name that no
longer trades writes one ``holding.not_trading`` audit row and sends its
owner one high urgency alert. When the reason becomes clearer (a missing
price turns out to be a takeover) a second row and alert follow. The row
alone follows when the broker has taken the shares away by then. When its
prices come back, a ``holding.trades_again`` row and a normal alert close
the episode.

The rows are also what the reconcile check reads: once a name is known to
be delisted or taken over and the broker holds none of it any more, the
broker itself booked the end of the shares. That difference is then
explained (:func:`explain_gone_holdings`) and halts nothing. Stonks books
no cash and no new shares for it: both show when the broker reports them.

The alert names the ticker and never an amount. A failed send is logged.
"""

from __future__ import annotations

import json
from collections.abc import Collection, Mapping, Sequence
from dataclasses import replace
from datetime import date, datetime
from typing import TYPE_CHECKING
from urllib.parse import quote

from stonks.accounts.audit import AuditLog
from stonks.execution.drift import DriftItem
from stonks.logging import get_logger
from stonks.production.live.alerts import Publish, portfolio_name, send_alerts
from stonks.production.not_trading import NotTrading, NotTradingReason, find_not_trading
from stonks.production.price_check import held_by_portfolio
from stonks.store.state import SqliteState

if TYPE_CHECKING:  # pragma: no cover
    from stonks.store.lake import DuckDBLake

__all__ = [
    "STOPPED_ACTION",
    "TRADES_AGAIN_ACTION",
    "explain_gone_holdings",
    "recorded_not_trading",
    "watch_holdings",
]

_log = get_logger("stonks.production.live.holdings_watch")

STOPPED_ACTION = "holding.not_trading"
TRADES_AGAIN_ACTION = "holding.trades_again"
_ACTOR = "system:holdings"
_EPS = 1e-9
#: Reasons that end the shares for good, so the broker takes them away.
_ENDED: frozenset[NotTradingReason] = frozenset({"delisted", "taken_over"})


def watch_holdings(
    state: SqliteState,
    lake: DuckDBLake,
    as_of: date,
    *,
    daily: Collection[str] = (),
    now: datetime | None = None,
    publish: Publish | None = None,
) -> dict[str, list[str]]:
    """Check, record and alert (module doc). Returns the held names that no
    longer trade per portfolio."""
    watched = _watched_portfolios(state)
    if not watched:
        return {}
    held = held_by_portfolio(state)
    books = {pid: held.get(pid, []) for pid in watched}
    recorded = {pid: recorded_not_trading(state, pid) for pid in books}
    # a suspended name the broker has taken away since may turn out delisted
    left = {
        pid: [t for t, n in recorded[pid].items() if n.reason == "suspended" and t not in tickers]
        for pid, tickers in books.items()
    }
    every = {t for names in (*books.values(), *left.values()) for t in names}
    if not every:
        return {}
    found = find_not_trading(lake, every, as_of, daily=daily, now=now)
    out: dict[str, list[str]] = {}
    for pid, tickers in books.items():
        stopped = [found[t] for t in tickers if t in found]
        if stopped:
            out[pid] = [n.ticker for n in stopped]
        known = recorded[pid]
        for name in stopped:
            before = known.get(name.ticker)
            if before is None or before.reason != name.reason:
                _record_stopped(state, pid, name)
                _alert_stopped(state, pid, name, publish)
        for name in (found[t] for t in left[pid] if t in found):
            if name.reason in _ENDED:
                _record_stopped(state, pid, name)
        back = sorted(set(known) & set(tickers) - set(found))
        for ticker in _with_new_prices(lake, back, known, as_of):
            _record_back(state, pid, ticker, as_of, publish)
    return out


def recorded_not_trading(state: SqliteState, portfolio_id: str) -> dict[str, NotTrading]:
    """The names recorded as no longer trading in ``portfolio_id``: the
    newest row per ticker decides."""
    rows = state.sql(
        "SELECT action, target_id, details_json FROM audit_log"
        " WHERE portfolio_id = ? AND target_kind = 'holding' AND action IN (?, ?) ORDER BY id",
        [portfolio_id, STOPPED_ACTION, TRADES_AGAIN_ACTION],
    )
    out: dict[str, NotTrading] = {}
    for r in rows:
        ticker = str(r["target_id"])
        if r["action"] == TRADES_AGAIN_ACTION:
            out.pop(ticker, None)
            continue
        details = json.loads(r["details_json"] or "{}")
        last = details.get("last_price_date")
        out[ticker] = NotTrading(
            ticker, details["reason"], date.fromisoformat(last) if last else None
        )
    return out


def explain_gone_holdings(
    state: SqliteState, portfolio_id: str, items: Sequence[DriftItem]
) -> tuple[list[DriftItem], list[DriftItem]]:
    """``(what is still unexplained, what is explained)``: a position the
    broker no longer holds is explained when the name is recorded as
    delisted or taken over. Shares still there in part stay a difference."""
    gone = [i for i in items if i.kind == "position_qty" and abs(float(i.broker or 0.0)) <= _EPS]
    if not gone:
        return list(items), []
    known = recorded_not_trading(state, portfolio_id)
    explained = [
        replace(
            i,
            material=False,
            explained=True,
            detail=f"{known[i.key].why}. The broker closed the holding itself: its cash or new"
            " shares are in the account when the broker reports them",
        )
        for i in gone
        if i.key in known and known[i.key].reason in _ENDED
    ]
    keys = {i.key for i in explained}
    rest = [i for i in items if not (i.kind == "position_qty" and i.key in keys)]
    return rest, explained


def _watched_portfolios(state: SqliteState) -> list[str]:
    """The active portfolios with real money and the linked broker accounts.
    A state file from before accounts has none."""
    from stonks.notify.router import portfolio_is_real_money

    if not state.sql("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'portfolios'"):
        return []
    rows = state.sql("SELECT id, kind FROM portfolios WHERE status = 'active' ORDER BY id")
    return [
        str(r["id"])
        for r in rows
        if r["kind"] == "broker" or portfolio_is_real_money(state, str(r["id"]))
    ]


def _with_new_prices(
    lake: DuckDBLake, tickers: Sequence[str], known: Mapping[str, NotTrading], as_of: date
) -> list[str]:
    """Those with a price newer than the one they stopped at. A name that is
    only no longer provable (its market's prices are late) stays as it was."""
    from stonks.production.prices import load_prices

    if not tickers:
        return []
    last = load_prices(lake, tickers, [], as_of, max_staleness_days=0).last_dates
    out: list[str] = []
    for ticker in tickers:
        stopped, newest = known[ticker].last_price_date, last.get(ticker)
        if newest is not None and (stopped is None or newest > stopped):
            out.append(ticker)
    return out


def _record_stopped(state: SqliteState, portfolio_id: str, name: NotTrading) -> None:
    last = None if name.last_price_date is None else name.last_price_date.isoformat()
    AuditLog(state).record(
        _ACTOR,
        STOPPED_ACTION,
        "holding",
        name.ticker,
        portfolio_id=portfolio_id,
        details={"reason": name.reason, "last_price_date": last},
    )
    _log.warning("live.holding_not_trading", portfolio_id=portfolio_id, reason=name.reason)


def _alert_stopped(
    state: SqliteState, portfolio_id: str, name: NotTrading, publish: Publish | None
) -> None:
    from stonks.notify.events import Audience, Event

    after = (
        "Check it in your broker's own app."
        if name.reason == "suspended"
        else "The cash or new shares show here when your broker books them."
    )
    event = Event(
        category="risk",
        level="warning",
        urgency="high",
        title=f"No longer trading: {name.ticker}",
        body=f"{name.why}. {portfolio_name(state, portfolio_id)} keeps the holding at that price"
        f" and buys no more of it. {after}",
        audience=Audience.owner_of(portfolio_id),
        dedupe_key=f"not_trading:{portfolio_id}:{name.ticker}:{name.reason}:{name.last_price_date}",
        deep_link=f"/charts/{quote(name.ticker, safe='')}",
    )
    send_alerts(state, publish, [event])


def _record_back(
    state: SqliteState, portfolio_id: str, ticker: str, as_of: date, publish: Publish | None
) -> None:
    from stonks.notify.events import Audience, Event

    AuditLog(state).record(
        _ACTOR,
        TRADES_AGAIN_ACTION,
        "holding",
        ticker,
        portfolio_id=portfolio_id,
        details={"as_of": as_of.isoformat()},
    )
    event = Event(
        category="risk",
        level="info",
        urgency="normal",
        title=f"Trading again: {ticker}",
        body=f"{ticker} has a new price, so {portfolio_name(state, portfolio_id)} may buy it again.",
        audience=Audience.owner_of(portfolio_id),
        dedupe_key=f"trades_again:{portfolio_id}:{ticker}:{as_of.isoformat()}",
        deep_link=f"/charts/{quote(ticker, safe='')}",
    )
    send_alerts(state, publish, [event])
