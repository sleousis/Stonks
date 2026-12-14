"""Test helpers for the auto gate: paper days (``portfolio_runs`` rows) and
a broker portfolio linked to a trading connection."""

from __future__ import annotations

from datetime import date, timedelta

from stonks.accounts.audit import iso_now
from stonks.accounts.consents import ConsentService
from stonks.production.portfolio_runs import PortfolioRun, record_run
from stonks.signup.settings import SignupSettings
from stonks.store.state import SqliteState

NOW = "2026-01-01T00:00:00+00:00"


def accept_documents(state: SqliteState, user_id: str) -> None:
    """Accept the current terms, privacy and risk notice as this person does
    once, so a new real-money step is open (REQ-ACCT-REG-5)."""
    versions = dict(SignupSettings().versions)
    ConsentService(state).accept(user_id, versions, versions, actor=f"user:{user_id}")


def seed_paper_days(
    state: SqliteState,
    subscription_id: str,
    n: int,
    *,
    start: date = date(2026, 1, 1),
    breached: bool = False,
    portfolio_id: str = "pf_default",
) -> None:
    """``n`` completed paper days of ``subscription_id``, one per weekday
    from ``start`` (weekends are not paper days, BE-27), by ticks that
    started now."""
    now = iso_now()
    days: list[date] = []
    day = start
    while len(days) < n:
        if day.weekday() < 5:
            days.append(day)
        day += timedelta(days=1)
    for day in days:
        record_run(
            state,
            PortfolioRun(
                tick_id=f"tick_{subscription_id}_{day.isoformat()}",
                portfolio_id=portfolio_id,
                as_of=day,
                mode="paper",
                status="ok",
                risk_breached=breached,
                paper_subscriptions=(subscription_id,),
                started_at=now,
                finished_at=now,
            ),
        )


def link_connection(
    state: SqliteState,
    portfolio_id: str,
    *,
    provider: str = "fake_trading",
    status: str = "active",
    external_account_id: str = "fake-acc-1",
    token: str | None = None,
) -> str:
    """Link ``portfolio_id`` to a new connection row of its owner (no
    credentials; the tick tests pass their own trader factory)."""
    owner = state.sql("SELECT owner_id FROM portfolios WHERE id = ?", [portfolio_id])[0][0]
    connection_id = f"con_{portfolio_id}"
    state.execute(
        "INSERT INTO broker_connections (id, user_id, provider, label, status, created_at,"
        " updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        [connection_id, owner, provider, token, status, NOW, NOW],
    )
    state.execute(
        "UPDATE portfolios SET broker_connection_id = ?, external_account_id = ? WHERE id = ?",
        [connection_id, external_account_id, portfolio_id],
    )
    return connection_id
