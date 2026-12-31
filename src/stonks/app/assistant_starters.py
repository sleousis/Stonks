"""Starter prompts for an empty chat, built from the person's own state
(CHAT-CONV-9).

Three or four questions, most pressing first: a stop or a loss in one of
the person's portfolios is asked about as a cause ("What drove the
drawdown in Growth?"), then an alert that fired, then the portfolio and
watchlist the person keeps, then a question to learn from. Every starter is
a read: none proposes buying, selling or drafting an order (ESMA paras
19-20), and a text that would read like one, say from a portfolio named
"Buy the dip", is dropped. Someone who cannot approve orders (a viewer)
gets no starter about approvals.

Each starter carries its English catalogue template and the values put in
it, so the console shows and sends it in the desk's language.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from stonks.core.clock import SYSTEM_CLOCK
from stonks.logging import get_logger
from stonks.store.state import SqliteState

_log = get_logger("stonks.app.assistant_starters")

#: At most this many starters, and at least ``MIN_STARTERS``.
MAX_STARTERS = 4
MIN_STARTERS = 3
#: An alert that fired within this many days still makes a starter.
ALERT_DAYS = 7
#: Words that would turn a starter into a trade nudge.
NUDGE = re.compile(r"\b(buy|buying|sell|selling|short|draft|order|orders)\b", re.IGNORECASE)
#: Halt kinds that are a loss, asked about as "what drove" it.
LOSS_KINDS = {
    "drawdown": "What drove the drawdown in {portfolio}?",
    "day_loss": "What drove today's loss in {portfolio}?",
    "week_loss": "What drove this week's loss in {portfolio}?",
    "month_loss": "What drove this month's loss in {portfolio}?",
}
STOPPED = "Why is trading stopped in {portfolio}?"
ALERT = "What moved {ticker} past my alert level?"
PORTFOLIO = "How is {portfolio} doing this month?"
WATCHLIST = "Which tickers in {watchlist} have stale prices?"
STRATEGIES = "Which of my strategies are on trial, and how are they doing?"
APPROVALS = "Explain the approval checks in plain words."
#: Questions that need nothing of the person's (CHAT-STATE-2): explain a
#: metric, look up an instrument, how the lab works, which markets have
#: prices. They fill up to three, and up to four for a person with no data
#: of their own, so a first question never lands on an empty read.
GENERIC: tuple[tuple[str, str, str], ...] = (
    ("learn_metric", "What does the Sharpe ratio tell me about a strategy?", "learn"),
    ("lookup", "Look up Microsoft: what is it and where does it trade?", "data"),
    ("learn_lab", "Explain how a strategy is tested before it trades.", "learn"),
    ("learn_data", "Which markets does Stonks have prices for?", "data"),
)


@dataclass(frozen=True)
class Starter:
    id: str
    template: str
    kind: str
    params: dict[str, str] = field(default_factory=dict[str, str])

    @property
    def text(self) -> str:
        return self.template.format(**self.params)


def build_starters(
    state: SqliteState,
    user_id: str,
    *,
    can_approve: bool,
    now: datetime | None = None,
) -> list[Starter]:
    """Three or four starters for this person, most pressing first. Each
    lookup fails alone: a broken table never empties the list."""
    at = now or SYSTEM_CLOCK.now()
    found: list[Starter] = []

    def add(read: Callable[[], list[Starter]], what: str) -> None:
        try:
            found.extend(read())
        except Exception as exc:  # one source failing never fails the starters
            _log.warning("assistant_starters.lookup_failed", source=what, error=str(exc))

    add(lambda: _halts(state, user_id), "halts")
    add(lambda: _alerts(state, user_id, at), "alerts")
    add(lambda: _portfolio(state, user_id), "portfolio")
    add(lambda: _watchlist(state, user_id), "watchlist")
    add(lambda: _strategies(state, user_id), "strategies")
    if can_approve:
        found.append(Starter("learn", APPROVALS, "learn"))
    found.extend(Starter(i, text, k) for i, text, k in GENERIC)
    out: list[Starter] = []
    seen: set[str] = set()
    for s in found:
        if s.id in seen or NUDGE.search(s.text):
            continue
        seen.add(s.id)
        out.append(s)
    # the person's own starters first, then generic ones up to three, or up
    # to four when nothing of the person's own is there yet (CHAT-STATE-2)
    own = [s for s in out if s.id not in {g[0] for g in GENERIC}]
    generic = [s for s in out if s not in own]
    first_use = all(s.id == "learn" for s in own)
    fill = MAX_STARTERS if first_use else MIN_STARTERS
    picked = own[:MAX_STARTERS]
    picked += generic[: max(0, fill - len(picked))]
    return picked


def _halts(state: SqliteState, user_id: str) -> list[Starter]:
    rows = state.sql(
        "SELECT h.kind, p.name FROM risk_halts h JOIN portfolios p ON p.id = h.portfolio_id"
        " WHERE h.cleared_at IS NULL AND h.scope = 'portfolio' AND p.owner_id = ?"
        " AND p.status != 'archived' ORDER BY h.tripped_at DESC LIMIT 1",
        [user_id],
    )
    if not rows:
        return []
    kind, name = str(rows[0]["kind"]), str(rows[0]["name"])
    return [Starter("halt", LOSS_KINDS.get(kind, STOPPED), "portfolio", {"portfolio": name})]


def _alerts(state: SqliteState, user_id: str, now: datetime) -> list[Starter]:
    since = (now - timedelta(days=ALERT_DAYS)).isoformat()
    rows = state.sql(
        "SELECT ticker FROM price_alert_events WHERE owner_id = ? AND created_at >= ?"
        " ORDER BY id DESC LIMIT 1",
        [user_id, since],
    )
    if not rows:
        return []
    return [Starter("alert", ALERT, "data", {"ticker": str(rows[0]["ticker"])})]


def _portfolio(state: SqliteState, user_id: str) -> list[Starter]:
    rows = state.sql(
        "SELECT name FROM portfolios WHERE owner_id = ? AND status != 'archived'"
        " ORDER BY created_at, name LIMIT 1",
        [user_id],
    )
    if not rows:
        return []
    return [Starter("portfolio", PORTFOLIO, "portfolio", {"portfolio": str(rows[0]["name"])})]


def _watchlist(state: SqliteState, user_id: str) -> list[Starter]:
    rows = state.sql(
        "SELECT name FROM watchlists WHERE owner_id = ? ORDER BY updated_at DESC LIMIT 1",
        [user_id],
    )
    if not rows:
        return []
    return [Starter("coverage", WATCHLIST, "data", {"watchlist": str(rows[0]["name"])})]


def _strategies(state: SqliteState, user_id: str) -> list[Starter]:
    rows = state.sql("SELECT 1 FROM subscriptions WHERE user_id = ? LIMIT 1", [user_id])
    return [Starter("strategies", STRATEGIES, "research")] if rows else []
