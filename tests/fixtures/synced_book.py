"""Broker syncs written straight into the state: what an account held and
listed on each day, with no broker."""

from __future__ import annotations

import json
from datetime import date
from typing import Any

from stonks.store.state import SqliteState

STAMP = "2026-01-01T00:00:00+00:00"


def link(state: SqliteState, portfolio_id: str, *, provider: str = "etoro", currency="USD") -> str:
    """Make ``portfolio_id`` the account ``acct`` of a broker connection."""
    owner = state.sql("SELECT owner_id FROM portfolios WHERE id = ?", [portfolio_id])[0][0]
    connection = f"con_{portfolio_id}"
    state.execute(
        "INSERT INTO broker_connections (id, user_id, provider, label, status, next_sync_at,"
        " created_at, updated_at) VALUES (?, ?, ?, 'Broker', 'active', ?, ?, ?)",
        [connection, owner, provider, STAMP, STAMP, STAMP],
    )
    state.execute(
        "INSERT INTO broker_accounts (connection_id, external_account_id, name, institution,"
        " currency, first_seen_at, last_seen_at) VALUES (?, 'acct', 'A', 'B', ?, ?, ?)",
        [connection, currency, STAMP, STAMP],
    )
    state.execute(
        "UPDATE portfolios SET kind = 'broker', broker_connection_id = ?,"
        " external_account_id = 'acct' WHERE id = ?",
        [connection, portfolio_id],
    )
    return connection


def sync(
    state: SqliteState,
    portfolio_id: str,
    day: date,
    cash: float,
    held: dict[str, tuple[float, float]] | None = None,
    *,
    currency: str = "USD",
) -> None:
    """One sync: cash and ``held`` (ticker to shares and price)."""
    held = held or {}
    total = cash + sum(q * p for q, p in held.values())
    state.execute(
        "INSERT INTO portfolio_snapshots (tick_id, as_of, taken_at, cash, positions_json,"
        " total_value, portfolio_id, source) VALUES (NULL, ?, ?, ?, ?, ?, ?, 'sync')",
        [day.isoformat(), f"{day.isoformat()}T21:00:00+00:00", cash,
         json.dumps({t: q for t, (q, _) in held.items()}), total, portfolio_id],
    )  # fmt: skip
    snapshot = state.sql("SELECT max(id) FROM portfolio_snapshots")[0][0]
    for ticker, (shares, price) in held.items():
        state.execute(
            "INSERT INTO broker_positions (snapshot_id, portfolio_id, raw_symbol, ticker, quantity,"
            " price, market_value, currency) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [snapshot, portfolio_id, ticker.split(".")[0], ticker, shares, price, shares * price,
             currency],
        )  # fmt: skip


def listed(state: SqliteState, portfolio_id: str, kind: str, day: date, **over: Any) -> int:
    """One activity the broker lists."""
    row = {"ticker": None, "quantity": None, "price": None, "amount": None, "fee": None,
           "currency": "USD"} | over  # fmt: skip
    n = state.sql("SELECT count(*) FROM broker_activities")[0][0]
    state.execute(
        "INSERT INTO broker_activities (connection_id, portfolio_id, external_account_id,"
        " provider_activity_id, kind, raw_symbol, ticker, quantity, price, amount, fee, currency,"
        " trade_date, synced_at) VALUES (?, ?, 'acct', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [f"con_{portfolio_id}", portfolio_id, f"a{n}", kind, row["ticker"], row["ticker"],
         row["quantity"], row["price"], row["amount"], row["fee"], row["currency"],
         day.isoformat(), STAMP],
    )  # fmt: skip
    return int(state.sql("SELECT max(id) FROM broker_activities")[0][0])
