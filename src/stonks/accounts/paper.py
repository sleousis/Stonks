"""Paper trading for the auto gate (decision 2026-09-26): the paper-day
count and the paper accounts of broker portfolios.

**Paper days** come from ``portfolio_runs`` (written by the tick), the one
source for the auto gate, the subscriptions view, the first live stage gate
and the path to real money: the distinct trading
days (``as_of``) of runs that traded the subscription in paper mode and
finished without an error or a risk breach, counted after its last breach
and after ``subscriptions.paper_since`` (set when it switched to notify).
Only weekdays up to today count, and a run halted ``all`` traded nothing,
so a weekend, a future ``--as-of`` or a fully halted day is no paper day
(BE-27).

**Paper accounts.** A paper subscription of a broker portfolio must never
reach the real account, yet it needs a book of its own to trade for the 20
days. It trades a simulated account: a portfolio row with ``paper_of`` set
to the broker portfolio, same owner, created by the tick on first use and
left out of portfolio lists.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime

from stonks.accounts.audit import iso_now
from stonks.accounts.models import Portfolio
from stonks.store.state import SqliteState

#: Run statuses that count as a completed paper day.
_COUNTED = ("ok", "noop", "partial")


def paper_days_of(
    state: SqliteState, since: Mapping[str, str | None], *, today: date | None = None
) -> dict[str, int]:
    """Completed paper days (see the module doc) of each subscription id in
    ``since``. Its value is the subscription's ``paper_since``: only runs
    started after that ISO timestamp count (``None``: every run).

    A follow only ever trades in its own portfolio or the paper account
    beside it, so only their runs are read: a run of any other portfolio
    costs nothing here."""
    if not since:
        return {}
    today = today or datetime.now(UTC).date()
    subs = ", ".join("(?, ?)" for _ in since)
    marks = ", ".join("?" for _ in _COUNTED)
    rows = state.sql(
        f"WITH subs(id, since) AS (VALUES {subs}),"
        " books AS (SELECT s.id, s.since, p.id AS book FROM subs s"
        "  JOIN subscriptions f ON f.id = s.id"
        "  JOIN portfolios p ON p.id = f.portfolio_id OR p.paper_of = f.portfolio_id),"
        # CROSS JOIN keeps the order, so the runs come from the portfolio index
        " runs AS (SELECT b.id, r.as_of, r.status, r.risk_breached, r.halted"
        "  FROM books b CROSS JOIN portfolio_runs r ON r.portfolio_id = b.book"
        "  CROSS JOIN json_each(r.paper_subscriptions_json) j ON j.value = b.id"
        "  WHERE b.since IS NULL OR r.started_at > b.since),"
        " breach AS (SELECT id, MAX(as_of) AS as_of FROM runs WHERE risk_breached = 1 GROUP BY id)"
        " SELECT r.id, COUNT(DISTINCT r.as_of) AS n FROM runs r"
        " LEFT JOIN breach b ON b.id = r.id"
        f" WHERE r.risk_breached = 0 AND r.status IN ({marks})"
        " AND COALESCE(r.halted, '') != 'all'"
        " AND r.as_of <= ? AND CAST(strftime('%w', r.as_of) AS INTEGER) BETWEEN 1 AND 5"
        " AND r.as_of > COALESCE(b.as_of, '') GROUP BY r.id",
        [*(v for pair in since.items() for v in pair), *_COUNTED, today.isoformat()],
    )
    return dict.fromkeys(since, 0) | {str(r["id"]): int(r["n"]) for r in rows}


def paper_days_completed(
    state: SqliteState,
    subscription_id: str,
    since: str | None = None,
    *,
    today: date | None = None,
) -> int:
    """:func:`paper_days_of` for one subscription."""
    return paper_days_of(state, {subscription_id: since}, today=today)[subscription_id]


@dataclass(frozen=True)
class TradedFollow:
    """An enabled follow that trades in a portfolio (paper, approve, auto)."""

    strategy_id: str
    #: The strategy's status (``None``: it is gone).
    status: str | None
    paper_days: int


def traded_follows(
    state: SqliteState, portfolio_id: str, *, today: date | None = None
) -> list[TradedFollow]:
    """The follows the live stage gates look at, with their paper days."""
    rows = state.sql(
        "SELECT s.id, s.strategy_id, s.paper_since, st.status FROM subscriptions s"
        " LEFT JOIN strategies st ON st.id = s.strategy_id"
        " WHERE s.portfolio_id = ? AND s.enabled = 1 AND s.mode IN ('paper', 'approve', 'auto')",
        [portfolio_id],
    )
    days = paper_days_of(state, {r["id"]: r["paper_since"] for r in rows}, today=today)
    return [TradedFollow(r["strategy_id"], r["status"], days[r["id"]]) for r in rows]


def paper_account_id(portfolio_id: str) -> str:
    return f"{portfolio_id}_paper"


def ensure_paper_account(
    state: SqliteState, portfolio: Portfolio, *, create: bool = True
) -> Portfolio:
    """The simulated paper account of broker portfolio ``portfolio``,
    created on first use with the same owner, cash, universe, risk policy
    and construction. Call inside or outside a transaction. ``create=False``
    (a dry run) writes nothing: a missing account is returned as it would be
    created, without its row (BE-52)."""
    account_id = paper_account_id(portfolio.id)
    rows = state.sql("SELECT * FROM portfolios WHERE id = ?", [account_id])
    if not rows and not create:
        return replace(
            portfolio,
            id=account_id,
            name=f"{portfolio.name} (paper)",
            kind="simulated",
            broker_connection_id=None,
            external_account_id=None,
        )
    if not rows:
        name = f"{portfolio.name} (paper)"
        taken = state.sql(
            "SELECT 1 FROM portfolios WHERE owner_id = ? AND name = ?", [portfolio.owner_id, name]
        )
        if taken:
            name = f"{portfolio.name} (paper {portfolio.id})"
        state.execute(
            "INSERT INTO portfolios (id, owner_id, name, kind, base_currency, initial_cash,"
            " allow_short, universe, risk_policy_json, construction_json, status, created_at,"
            " paper_of) SELECT ?, owner_id, ?, 'simulated', base_currency, initial_cash,"
            " allow_short, universe, risk_policy_json, construction_json, 'active', ?, id"
            " FROM portfolios WHERE id = ?",
            [account_id, name, iso_now(), portfolio.id],
        )
        rows = state.sql("SELECT * FROM portfolios WHERE id = ?", [account_id])
    return Portfolio.from_row(rows[0])
