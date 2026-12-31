"""One owner per portfolio (REQ-LEAD-PLAN-9).

A portfolio is run by a fixed mix plan or by followed strategies, never
both: two owners of one book would sell each other's holdings. A plan on a
followed strategy only adds money, so it may sit beside the follows.
"""

from __future__ import annotations

from stonks.store.state import SqliteState

__all__ = ["MIX_OWNS_IT", "active_plans", "follows_trading", "mix_plan_on", "plan_portfolios"]

#: The refusal when a strategy would trade in a portfolio a mix plan runs.
MIX_OWNS_IT = (
    "a fixed mix plan runs this portfolio ({plan}), and a portfolio is run by a plan or by"
    " followed strategies, never both. Follow the strategy in another portfolio, or end the"
    " plan first"
)

_TRADING_MODES = ("paper", "approve", "auto")


def mix_plan_on(
    state: SqliteState, portfolio_id: str, *, other_than: str | None = None
) -> str | None:
    """The id of a fixed mix plan that has not ended on ``portfolio_id``."""
    rows = state.sql(
        "SELECT id FROM invest_plans WHERE portfolio_id = ? AND status != 'ended'"
        " AND json_extract(terms_json, '$.target.kind') = 'mix' AND id != ? LIMIT 1",
        [portfolio_id, other_than or ""],
    )
    return str(rows[0]["id"]) if rows else None


def plan_portfolios(state: SqliteState) -> frozenset[str]:
    """The portfolios a plan bought into on paper, by any version of its
    terms and ended plans included: what it bought stays there and is still
    valued, split and paid dividends by the trading run. For a portfolio at
    a broker the paper book is the paper account beside it."""
    rows = state.sql(
        "SELECT DISTINCT p.portfolio_id FROM invest_plans p"
        " JOIN invest_plan_versions v ON v.plan_id = p.id"
        " WHERE json_extract(v.terms_json, '$.acts') != 'remind'"
        " AND json_extract(v.terms_json, '$.book') = 'paper'"
    )
    return frozenset(str(r["portfolio_id"]) for r in rows)


def active_plans(state: SqliteState, portfolio_id: str) -> frozenset[str]:
    """The plans of ``portfolio_id`` that may buy now: not paused, not ended."""
    rows = state.sql(
        "SELECT id FROM invest_plans WHERE portfolio_id = ? AND status = 'active'",
        [portfolio_id],
    )
    return frozenset(str(r["id"]) for r in rows)


def follows_trading(state: SqliteState, portfolio_id: str) -> list[str]:
    """The strategies that trade in ``portfolio_id`` (paper, approve or auto)."""
    marks = ",".join("?" for _ in _TRADING_MODES)
    rows = state.sql(
        f"SELECT strategy_id FROM subscriptions WHERE portfolio_id = ? AND enabled = 1"
        f" AND mode IN ({marks}) ORDER BY created_at, id",
        [portfolio_id, *_TRADING_MODES],
    )
    return [str(r["strategy_id"]) for r in rows]
