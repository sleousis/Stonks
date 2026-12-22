"""A paper follow of a strategy that lost its approval opens nothing new
(REQ-EXEC-X-11, REQ-PORT-CC-9).

Two kinds of strategy are ``shadow`` (On trial):

- one that was never approved: following it on paper is the trial itself
  (the starter set, a fresh lab result), so it trades;
- one that was approved and then moved back, by a person or by the quit
  rule: the follows that were running on paper stop opening positions from
  the next run. Their exits go on, so the book leaves by its own rules.

A paper follow a person starts after the move is a new trial and trades. A
new start is a new follow, or a switch to alerts only and back, which sets
``paper_since``. Approve and auto follows are paused by the status change
itself (``SubscriptionRepository``), and the tick ends the follows of a
retired strategy.
"""

from __future__ import annotations

from collections.abc import Iterable

from stonks.store.state import SqliteState

#: The gate name decisions and logs carry.
GATE = "strategy_demoted"


def demoted_strategies(state: SqliteState, subscription_ids: Iterable[str]) -> set[str]:
    """The strategies of these paper follows that left ``active`` after the
    follow started on paper and are On trial now."""
    ids = sorted(set(subscription_ids))
    if not ids:
        return set()
    marks = ", ".join("?" * len(ids))
    rows = state.sql(
        "SELECT DISTINCT s.strategy_id FROM subscriptions s"
        " JOIN strategies st ON st.id = s.strategy_id"
        f" WHERE s.id IN ({marks}) AND s.mode = 'paper' AND st.status = 'shadow'"
        " AND EXISTS (SELECT 1 FROM status_changes c WHERE c.strategy_id = s.strategy_id"
        "  AND c.kind = 'status' AND c.from_status = 'active'"
        "  AND julianday(c.created_at)"
        "   >= MAX(julianday(s.created_at), COALESCE(julianday(s.paper_since), 0)))",
        ids,
    )
    return {str(r["strategy_id"]) for r in rows}


def demoted_in_portfolio(state: SqliteState, portfolio_id: str) -> set[str]:
    """:func:`demoted_strategies` of the portfolio's running paper follows
    (the intraday engine, whose books name a portfolio)."""
    rows = state.sql(
        "SELECT id FROM subscriptions WHERE portfolio_id = ? AND mode = 'paper' AND enabled = 1",
        [portfolio_id],
    )
    return demoted_strategies(state, [str(r["id"]) for r in rows])
