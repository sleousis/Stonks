"""One-time overrides of a blocked manual order (REQ-PORT-PRE-11).

A manual order a pre-trade limit blocks can go through once when the
portfolio's own trader grants an override for it: the portfolio, the instrument, the side, the
largest quantity, the one rule to waive and a reason. The person then
places the order with the override's id. The order still runs every other
rule, every halt and the kill switch. Only the named rule is left out, for
that one order, and the limit itself never changes (RTS 6 Art. 15(6)).

An override expires (one hour by default) and is used at most once. The
grant and the use each write an ``audit_log`` row, and the row in
``order_overrides`` is never deleted (migration 091). Who may grant one is
the caller's job: the API needs ``risk.override``, the portfolio's owner in
a signed-in browser with a fresh second factor.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from stonks.accounts.audit import AuditLog
from stonks.accounts.timezones import owner_zone_name
from stonks.core.zones import clock_text
from stonks.store.state import SqliteState

__all__ = [
    "OVERRIDABLE_RULES",
    "OrderOverride",
    "OverrideRefused",
    "grant_override",
    "list_overrides",
    "usable_override",
    "use_override",
]

#: The pre-trade limits an override may waive: size, price and
#: concentration limits. Cash, halts, the circuit breaker, the account
#: rules (settlement, pattern day trading) and the required live caps can
#: never be waived.
OVERRIDABLE_RULES: frozenset[str] = frozenset(
    {
        "live_notional_caps",
        "live_share_caps",
        "price_band",
        "max_orders_per_run",
        "max_open_positions",
        "max_weight_per_ticker",
        "max_weight_per_asset_class",
        "risk_per_position",
        "sector_cap",
        "liquidity",
    }
)


class OverrideRefused(Exception):
    """The override cannot be granted or used."""


@dataclass(frozen=True)
class OrderOverride:
    id: str
    portfolio_id: str
    ticker: str
    side: str
    max_quantity: float
    rule: str
    reason: str
    granted_by: str
    granted_at: datetime
    expires_at: datetime
    used_at: datetime | None = None
    used_by_order: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "rule": self.rule,
            "reason": self.reason,
            "granted_by": self.granted_by,
        }


def grant_override(
    state: SqliteState,
    *,
    portfolio_id: str,
    ticker: str,
    side: str,
    max_quantity: float,
    rule: str,
    reason: str,
    actor: str,
    now: datetime,
    ttl: timedelta = timedelta(hours=1),
) -> OrderOverride:
    """Record a one-time override and its audit row."""
    if rule not in OVERRIDABLE_RULES:
        allowed = ", ".join(sorted(OVERRIDABLE_RULES))
        raise OverrideRefused(f"{rule} cannot be overridden, only {allowed}")
    if side not in ("buy", "sell"):
        raise OverrideRefused("side is buy or sell")
    if not max_quantity > 0:
        raise OverrideRefused("the quantity must be positive")
    if len(reason.strip()) < 3:
        raise OverrideRefused("give a reason")
    if not state.sql("SELECT 1 FROM portfolios WHERE id = ?", [portfolio_id]):
        raise OverrideRefused(f"no portfolio {portfolio_id}")
    granted = OrderOverride(
        id=f"ovr_{uuid.uuid4().hex[:16]}",
        portfolio_id=portfolio_id,
        ticker=ticker.upper(),
        side=side,
        max_quantity=float(max_quantity),
        rule=rule,
        reason=reason.strip(),
        granted_by=actor,
        granted_at=now,
        expires_at=now + ttl,
    )
    with state.transaction():
        state.execute(
            "INSERT INTO order_overrides (id, portfolio_id, ticker, side, max_quantity, rule,"
            " reason, granted_by, granted_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                granted.id,
                granted.portfolio_id,
                granted.ticker,
                granted.side,
                granted.max_quantity,
                granted.rule,
                granted.reason,
                granted.granted_by,
                granted.granted_at.isoformat(),
                granted.expires_at.isoformat(),
            ],
        )
        AuditLog(state).record(
            actor,
            "order.override.grant",
            "order_override",
            granted.id,
            portfolio_id=portfolio_id,
            details={
                "ticker": granted.ticker,
                "side": side,
                "max_quantity": granted.max_quantity,
                "rule": rule,
                "reason": granted.reason,
                "expires_at": granted.expires_at.isoformat(),
            },
        )
    return granted


def _row(row: Any) -> OrderOverride:
    return OrderOverride(
        id=row["id"],
        portfolio_id=row["portfolio_id"],
        ticker=row["ticker"],
        side=row["side"],
        max_quantity=float(row["max_quantity"]),
        rule=row["rule"],
        reason=row["reason"],
        granted_by=row["granted_by"],
        granted_at=datetime.fromisoformat(row["granted_at"]),
        expires_at=datetime.fromisoformat(row["expires_at"]),
        used_at=datetime.fromisoformat(row["used_at"]) if row["used_at"] else None,
        used_by_order=row["used_by_order"],
    )


def list_overrides(state: SqliteState, portfolio_id: str, limit: int = 50) -> list[OrderOverride]:
    """The portfolio's overrides, newest first."""
    rows = state.sql(
        "SELECT * FROM order_overrides WHERE portfolio_id = ?"
        " ORDER BY granted_at DESC, rowid DESC LIMIT ?",
        [portfolio_id, limit],
    )
    return [_row(r) for r in rows]


def usable_override(
    state: SqliteState,
    override_id: str,
    *,
    portfolio_id: str,
    ticker: str,
    side: str,
    quantity: float,
    now: datetime,
) -> OrderOverride:
    """The override, when it fits this order now. Raises
    :class:`OverrideRefused` with the reason otherwise."""
    rows = state.sql("SELECT * FROM order_overrides WHERE id = ?", [override_id])
    if not rows or rows[0]["portfolio_id"] != portfolio_id:
        raise OverrideRefused(f"no override {override_id} for this portfolio")
    found = _row(rows[0])
    if found.used_at is not None:
        raise OverrideRefused(f"override {override_id} was already used")
    if now >= found.expires_at:
        at = clock_text(found.expires_at, owner_zone_name(state, portfolio_id))
        raise OverrideRefused(f"override {override_id} expired at {at}")
    if (found.ticker, found.side) != (ticker.upper(), side):
        raise OverrideRefused(
            f"override {override_id} is for a {found.side} of {found.ticker}, not this order"
        )
    if quantity > found.max_quantity + 1e-9:
        raise OverrideRefused(
            f"override {override_id} covers at most {found.max_quantity:g}, not {quantity:g}"
        )
    return found


def use_override(
    state: SqliteState, found: OrderOverride, client_id: str, actor: str, now: datetime
) -> None:
    """Mark the override used by ``client_id``, once, with its audit row.
    Raises :class:`OverrideRefused` when another order used it first."""
    with state.transaction():
        cur = state.execute(
            "UPDATE order_overrides SET used_at = ?, used_by_order = ?"
            " WHERE id = ? AND used_at IS NULL",
            [now.isoformat(), client_id, found.id],
        )
        if cur.rowcount != 1:
            raise OverrideRefused(f"override {found.id} was already used")
        AuditLog(state).record(
            actor,
            "order.override.use",
            "order_override",
            found.id,
            portfolio_id=found.portfolio_id,
            details={"order": client_id, "rule": found.rule, "granted_by": found.granted_by},
        )
