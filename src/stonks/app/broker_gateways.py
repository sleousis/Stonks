"""GatewayHealthService: the IB Gateways the ``broker_health`` job checks
(roadmap 19.4), for the Health page.

Admins get one row per gateway listed under ``[brokers.ibkr.gateways]`` or
seen by the job: connected, logged in, on the right account, the last check
and the last good one, the next weekly login, how long it has been down,
and the auto subscriptions paused on its portfolios (REQ-EXEC-OPS-8).

Everyone gets one row per portfolio of their own that trades through a
gateway: the broker is connected, or unavailable since a time. Traders see
nothing else of a gateway. Portfolios follow the usual visibility rule: a
person sees the names and paused books of their own portfolios only, admins
included. Others' paused books count in ``paused_elsewhere`` without names.
"""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel

from stonks.accounts import Role
from stonks.app.context import AppContext
from stonks.app.serialize import UtcText
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.core.clock import SYSTEM_CLOCK
from stonks.execution.brokers.ibkr.efficiency import broker_day, order_efficiency
from stonks.production.broker_health import (
    GatewayStatus,
    gateway_statuses,
    next_weekly_login,
)
from stonks.store.state import SqliteState


class PausedBookView(BaseModel):
    subscription_id: str
    portfolio_id: str
    portfolio_name: str
    strategy_id: str
    #: Why auto paused (the gateway outage or fault).
    reason: str


class OrderEfficiencyView(BaseModel):
    """Today's order messages against IBKR's Order Efficiency Ratio limit
    (REQ-EXEC-BRK-16): counts only, never an account or an order."""

    #: IBKR's day (New York).
    day: date
    submitted: int
    cancelled: int
    #: Orders with at least one execution.
    executed: int
    #: ``(submitted + cancelled) / (executed + 1)``.
    ratio: float
    #: The owner is told from this ratio on.
    warn_ratio: float
    limit: float
    #: ``near`` and ``over`` only from a minimum number of messages on.
    status: Literal["ok", "near", "over"]


class GatewayView(BaseModel):
    gateway: str
    mode: Literal["paper", "live"]
    #: ``False`` until the job has checked it once (see ``checked``).
    connected: bool
    #: Whether the job has checked this gateway yet.
    checked: bool
    last_check_at: UtcText | None
    last_ok_at: UtcText | None
    down_since: str | None
    consecutive_failures: int
    #: A real fault (``login_refused``, ``wrong_account``,
    #: ``competing_session``), or ``None``.
    fault: str | None
    #: Whether IBKR is logged in, ``None`` while the gateway does not answer.
    logged_in: bool | None = None
    #: Whether it is the expected account, ``None`` when that is not known.
    account_matches: bool | None = None
    #: When the weekly login has to be approved again.
    next_reauth_at: UtcText
    detail: str | None
    latency_ms: float | None
    order_efficiency: OrderEfficiencyView
    #: When the job paused the auto books of this gateway's portfolios.
    paused_at: UtcText | None
    #: Your portfolios that trade through this gateway, by name.
    your_portfolios: list[str]
    #: Your auto subscriptions paused on this gateway's portfolios.
    paused_books: list[PausedBookView]
    #: Paused auto subscriptions in other people's portfolios (a count only).
    paused_elsewhere: int


class PortfolioBrokerView(BaseModel):
    """One of your portfolios that trades through a gateway."""

    portfolio_id: str
    portfolio_name: str
    mode: Literal["paper", "live"]
    #: ``not_checked`` until the health job has looked once.
    status: Literal["connected", "unavailable", "not_checked"]
    unavailable_since: UtcText | None = None
    #: Your auto subscriptions the outage paused.
    paused_books: list[PausedBookView] = []


class GatewayHealthView(BaseModel):
    #: Whether any gateway is listed in the settings.
    configured: bool
    #: Admins only, empty for everyone else.
    gateways: list[GatewayView]
    #: Your own portfolios that trade through a gateway.
    portfolios: list[PortfolioBrokerView] = []


class GatewayHealthService:
    def __init__(self, context: AppContext) -> None:
        self._ctx = context

    def gateways(self, principal: Principal) -> GatewayHealthView:
        require(principal, Permission.READ)
        listed = self._ctx.settings.brokers.ibkr.gateways
        admin = principal.role == Role.ADMIN
        with self._ctx.state() as state:
            stored = {s.gateway: s for s in gateway_statuses(state)}
            names = sorted(set(listed) | set(stored))
            views: list[GatewayView] = []
            books: list[PortfolioBrokerView] = []
            for name in names:
                cfg = listed.get(name)
                portfolios = list(cfg.portfolios) if cfg is not None else []
                mode = cfg.mode if cfg is not None else stored[name].mode
                status = stored.get(name)
                books += _books(state, principal, mode, status, portfolios)
                if admin:
                    views.append(self._view(state, principal, name, mode, status, portfolios))
        return GatewayHealthView(configured=bool(listed), gateways=views, portfolios=books)

    def _view(
        self,
        state: SqliteState,
        principal: Principal,
        name: str,
        mode: Literal["paper", "live"],
        status: GatewayStatus | None,
        portfolios: list[str],
    ) -> GatewayView:
        mine = _owned(state, principal, portfolios)
        paused = _paused(state, portfolios)
        logged_in, account_matches = _login(status)
        return GatewayView(
            logged_in=logged_in,
            account_matches=account_matches,
            next_reauth_at=next_weekly_login(SYSTEM_CLOCK.now()).isoformat(timespec="seconds"),
            gateway=name,
            mode=mode,
            connected=bool(status and status.connected),
            checked=status is not None,
            last_check_at=status.last_check_at if status else None,
            last_ok_at=status.last_ok_at if status else None,
            down_since=status.down_since if status else None,
            consecutive_failures=status.consecutive_failures if status else 0,
            fault=status.fault if status else None,
            detail=status.detail if status else None,
            latency_ms=status.latency_ms if status else None,
            order_efficiency=self._efficiency(state, name),
            paused_at=status.paused_at if status else None,
            your_portfolios=[mine[pid] for pid in portfolios if pid in mine],
            paused_books=[p for p in paused if p.portfolio_id in mine],
            paused_elsewhere=sum(1 for p in paused if p.portfolio_id not in mine),
        )

    def _efficiency(self, state: SqliteState, gateway: str) -> OrderEfficiencyView:
        settings = self._ctx.settings.brokers.ibkr.efficiency
        counted = order_efficiency(state, gateway, broker_day(SYSTEM_CLOCK.now()))
        return OrderEfficiencyView(
            day=counted.day,
            submitted=counted.submitted,
            cancelled=counted.cancelled,
            executed=counted.executed,
            ratio=counted.ratio,
            warn_ratio=settings.warn_ratio,
            limit=settings.limit,
            status=counted.status(settings),
        )


def _login(status: GatewayStatus | None) -> tuple[bool | None, bool | None]:
    """Logged in, and on the expected account, as the last check found."""
    if status is None:
        return None, None
    if status.connected:
        return True, True
    if status.fault == "login_refused":
        return False, None
    if status.fault == "wrong_account":
        return True, False
    return None, None


def _books(
    state: SqliteState,
    principal: Principal,
    mode: Literal["paper", "live"],
    status: GatewayStatus | None,
    portfolios: list[str],
) -> list[PortfolioBrokerView]:
    """The caller's portfolios on one gateway. No gateway name, fault or
    detail: those are the admin's."""
    mine = _owned(state, principal, portfolios)
    paused = _paused(state, list(mine))
    return [
        PortfolioBrokerView(
            portfolio_id=pid,
            portfolio_name=name,
            mode=mode,
            status="not_checked"
            if status is None
            else "connected"
            if status.connected
            else "unavailable",
            unavailable_since=status.down_since if status and not status.connected else None,
            paused_books=[p for p in paused if p.portfolio_id == pid],
        )
        for pid, name in sorted(mine.items(), key=lambda kv: kv[1])
    ]


def _owned(state: SqliteState, principal: Principal, ids: list[str]) -> dict[str, str]:
    """``{id: name}`` of the portfolios in ``ids`` the caller owns."""
    if not ids:
        return {}
    marks = ",".join("?" * len(ids))
    rows = state.sql(
        f"SELECT id, name FROM portfolios WHERE id IN ({marks}) AND owner_id = ?",
        [*ids, principal.scope.user_id],
    )
    return {r["id"]: r["name"] for r in rows}


def _paused(state: SqliteState, ids: list[str]) -> list[PausedBookView]:
    if not ids:
        return []
    marks = ",".join("?" * len(ids))
    rows = state.sql(
        "SELECT s.id, s.portfolio_id, p.name, s.strategy_id, s.paused_reason"
        " FROM subscriptions s JOIN portfolios p ON p.id = s.portfolio_id"
        f" WHERE s.portfolio_id IN ({marks}) AND s.mode IN ('approve', 'auto')"
        " AND s.paused_reason IS NOT NULL ORDER BY p.name, s.strategy_id",
        ids,
    )
    return [
        PausedBookView(
            subscription_id=r["id"],
            portfolio_id=r["portfolio_id"],
            portfolio_name=r["name"],
            strategy_id=r["strategy_id"],
            reason=r["paused_reason"],
        )
        for r in rows
    ]
