"""Engine books for the people who own them (owner decision ADV4,
REQ-ADV-IMON-8).

A trader whose portfolio has an intraday engine book sees that book on
their own portfolio page: whether the engine runs, its intraday P&L, its
open orders and the halts on the portfolio. They can stop their own book
without admin rights. An admin sees and stops every book, but reads only
how many orders another person's book has open, never the orders
(REQ-API-AUTH-18).

Stopping a book is Stop trading on its portfolio (a portfolio halt that
stops all new orders). The engine reads the halts on every bar close: it
cancels the book's working orders and sends nothing new until a person
resumes trading. The daily trading run on the same portfolio stops too,
since a halt covers the whole portfolio.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

from pydantic import BaseModel, Field

from stonks.accounts import Scope
from stonks.accounts.audit import AuditLog
from stonks.app.book_stamp import BookStamped
from stonks.app.context import AppContext
from stonks.app.errors import NotFoundError
from stonks.app.price_currency import BOOK_CURRENCY, book_currency
from stonks.app.serialize import UtcDatetime, UtcText
from stonks.app.stream import ENGINE_OFF
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.engine.status import EngineStatusStore
from stonks.execution.reconcile import NON_TERMINAL_STATUSES
from stonks.logging import get_logger
from stonks.production.live.stamp import BookStamps
from stonks.store.state import SqliteState

_log = get_logger("stonks.app.engine_books")


class EngineOrderView(BaseModel):
    client_id: str
    ticker: str
    side: str
    quantity: float
    status: str
    created_at: UtcText


class EngineHaltView(BaseModel):
    id: int
    kind: str
    #: ``all``: no new orders. ``buys``: no new buys.
    halt: str
    scope: str
    reason: str


class EngineBookView(BookStamped):
    id: str
    portfolio_id: str
    #: Null for an admin looking at another person's book: it carries its
    #: PAPER or LIVE stamp, never the name its owner gave it.
    portfolio_name: str | None = None
    strategies: list[str]
    broker: str
    #: The tickers the book owns in a portfolio shared with the daily
    #: trading run (null: every engine ticker).
    tickers: list[str] | None = None
    #: The engine process runs and reports.
    running: bool
    #: The engine builds bars from delayed quotes (paper books only).
    delayed_data: bool
    #: A halt stops every new order of the book now.
    stopped: bool
    #: Today's intraday P&L of the portfolio (null before the first mark).
    pnl: float | None = None
    currency: str | None = Field(default=None, description=BOOK_CURRENCY)
    day_return: float | None = None
    pnl_at: UtcDatetime | None = None
    #: The working orders, newest first. Empty for an admin looking at
    #: another person's book: ``open_orders_count`` still says how many.
    open_orders: list[EngineOrderView] = Field(default_factory=list)
    open_orders_count: int = 0
    halts: list[EngineHaltView] = Field(default_factory=list)


class EngineBooksView(BaseModel):
    #: ``[engine] enabled``.
    engine_enabled: bool
    #: One plain sentence while the engine is turned off, else null.
    note: str | None = None
    items: list[EngineBookView]


class StopEngineBookRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


class EngineBooksService:
    def __init__(self, context: AppContext, *, now: Any = None) -> None:
        self._ctx = context
        self._now = now or (lambda: datetime.now(UTC))

    def list(
        self, principal: Principal | Scope, portfolio_id: str | None = None
    ) -> EngineBooksView:
        """The engine books the caller may see: their own portfolios' books,
        or every book for an admin (``portfolio_id``: only that one)."""
        scope = _scope(principal, Permission.READ)
        settings = self._ctx.settings
        running, delayed = self._engine_state()
        items: list[EngineBookView] = []
        with self._ctx.state() as state:
            visible = _visible_portfolios(state, scope)
            stamps = BookStamps(state, settings)
            for book in settings.engine.books:
                if visible is not None and book.portfolio_id not in visible:
                    continue
                if portfolio_id is not None and book.portfolio_id != portfolio_id:
                    continue
                items.append(self._view(state, scope, book, running, delayed, stamps))
        enabled = settings.engine.enabled
        return EngineBooksView(
            engine_enabled=enabled, note=None if enabled else ENGINE_OFF, items=items
        )

    def stop(
        self, principal: Principal | Scope, book_id: str, request: StopEngineBookRequest
    ) -> EngineBookView:
        """Stop one engine book: Stop trading on its portfolio. The owner
        stops their own book; an admin stops any. Idempotent."""
        scope = _scope(principal, Permission.KILLSWITCH_USER)
        book = next((b for b in self._ctx.settings.engine.books if b.id == book_id), None)
        with self._ctx.state() as state:
            visible = _visible_portfolios(state, scope)
            if book is None or (visible is not None and book.portfolio_id not in visible):
                raise NotFoundError(f"engine book {book_id!r} not found")
            self._trip(state, scope, book, request.reason)
            running, delayed = self._engine_state()
            stamps = BookStamps(state, self._ctx.settings)
            return self._view(state, scope, book, running, delayed, stamps)

    # ---- internals -------------------------------------------------------------------

    def _trip(self, state: SqliteState, scope: Scope, book: Any, reason: str) -> None:
        from stonks.production.halts import escalate_halt, notify_trip, trip_halt

        with state.transaction():
            halt, created = trip_halt(
                state,
                "kill",
                reason=f"engine book {book.id} stopped: {reason}",
                actor=scope.actor,
                scope="portfolio",
                portfolio_id=book.portfolio_id,
                halt="all",
                on=self._now().date(),
            )
            if not created and halt.halt == "buys":
                # a Stop trading of buys only grows to all new orders
                halt = escalate_halt(state, halt.id, actor=scope.actor, reason=reason)
                created = True
            if created:
                AuditLog(state).record(
                    scope.actor,
                    "engine_book.stop",
                    "risk_halt",
                    str(halt.id),
                    portfolio_id=book.portfolio_id,
                    details={"book": book.id, "reason": reason},
                )
                from stonks.engine.history import EngineHistory

                EngineHistory(state).record(
                    "halt",
                    actor=scope.actor,
                    reason=reason,
                    book_id=book.id,
                    portfolio_id=book.portfolio_id,
                    details={"halt_id": halt.id, "kind": halt.kind, "halt": halt.halt},
                )
        if created:
            try:
                notify_trip(state, halt)
            except Exception as exc:  # the halt is stored; the alert is best effort
                _log.warning("engine_book.notify_failed", book=book.id, error=str(exc))
        _log.warning("engine_book.stopped", book=book.id, actor=scope.actor, created=created)

    def _engine_state(self) -> tuple[bool, bool]:
        """Whether an engine process runs now, and on delayed data."""
        stale = timedelta(seconds=self._ctx.settings.streaming.monitor.stale_after_seconds)
        try:
            rows = EngineStatusStore(self._ctx.settings.state.path).read_all()
        except Exception as exc:  # a busy or older state DB reads as not running
            _log.warning("engine_book.status_unreadable", error=str(exc))
            return False, False
        now = self._now()
        live = [s for s in rows if s.is_live(now, stale_after=stale)]
        return bool(live), any(bool(s.snapshot.get("delayed_data")) for s in live)

    def _view(
        self,
        state: SqliteState,
        scope: Scope,
        book: Any,
        running: bool,
        delayed: bool,
        stamps: BookStamps,
    ) -> EngineBookView:
        from stonks.production.halts import active_halts

        today = self._now().date()
        rows = state.sql(
            "SELECT owner_id, name FROM portfolios WHERE id = ?",
            [book.portfolio_id],
        )
        portfolio = dict(rows[0]) if rows else {}
        owner_id = portfolio.get("owner_id")
        reads_details = scope.is_service or scope.user_id == owner_id
        halts = active_halts(
            state,
            today,
            portfolio_id=book.portfolio_id,
            user_id=owner_id,
        )
        pnl = _latest_pnl(state, book.portfolio_id, today)
        return EngineBookView(
            id=book.id,
            portfolio_id=book.portfolio_id,
            portfolio_name=portfolio.get("name") if reads_details else None,
            **stamps.get(book.portfolio_id).fields(),
            strategies=book.strategy_ids,
            broker=book.broker,
            tickers=sorted(book.tickers) or None,
            running=running,
            delayed_data=running and delayed,
            stopped=any(h.halt == "all" for h in halts),
            pnl=pnl.get("pnl"),
            currency=book_currency(self._ctx, state, book.portfolio_id, converted=False)
            if pnl
            else None,
            day_return=pnl.get("day_return"),
            pnl_at=pnl.get("at"),
            open_orders=_open_orders(state, book.portfolio_id) if reads_details else [],
            open_orders_count=_open_order_count(state, book.portfolio_id),
            halts=[
                EngineHaltView(id=h.id, kind=h.kind, halt=h.halt, scope=h.scope, reason=h.reason)
                for h in halts
            ],
        )


def _scope(who: Principal | Scope, permission: Permission) -> Scope:
    if isinstance(who, Principal):
        require(who, permission)
        return who.scope
    return who


def _visible_portfolios(state: SqliteState, scope: Scope) -> set[str] | None:
    """Portfolios whose engine book ``scope`` may see and stop (``None``:
    every one, for an admin or a service)."""
    from stonks.accounts.models import Role

    if scope.is_service or Role(scope.role) == Role.ADMIN:
        return None
    rows = state.sql(
        "SELECT id FROM portfolios WHERE owner_id = ? AND status != 'archived'", [scope.user_id]
    )
    return {r["id"] for r in rows}


def _latest_pnl(state: SqliteState, portfolio_id: str, day: date) -> dict[str, Any]:
    try:
        rows = state.sql(
            "SELECT pnl, day_return, at FROM intraday_snapshots WHERE portfolio_id = ?"
            " AND strategy_id = '' AND day = ? ORDER BY at DESC LIMIT 1",
            [portfolio_id, day.isoformat()],
        )
    except Exception:  # before migration 043
        return {}
    if not rows:
        return {}
    r = rows[0]
    return {
        "pnl": float(r["pnl"]),
        "day_return": None if r["day_return"] is None else float(r["day_return"]),
        "at": datetime.fromisoformat(str(r["at"])),
    }


def _working(state: SqliteState, portfolio_id: str) -> tuple[str, list[Any]]:
    """The WHERE clause and parameters of a portfolio's working orders."""
    from stonks.production.ledger import ledger_filter

    where, params = ledger_filter(state, "orders", portfolio_id)
    marks = ",".join("?" for _ in NON_TERMINAL_STATUSES)
    return f"status IN ({marks}) AND {where}", [*NON_TERMINAL_STATUSES, *params]


def _open_order_count(state: SqliteState, portfolio_id: str) -> int:
    where, params = _working(state, portfolio_id)
    return int(state.sql(f"SELECT COUNT(*) AS n FROM orders WHERE {where}", params)[0]["n"])


def _open_orders(state: SqliteState, portfolio_id: str) -> list[EngineOrderView]:
    where, params = _working(state, portfolio_id)
    rows = state.sql(
        f"SELECT client_id, ticker, side, quantity, status, created_at FROM orders"
        f" WHERE {where} ORDER BY created_at DESC LIMIT 50",
        params,
    )
    return [
        EngineOrderView(
            client_id=r["client_id"],
            ticker=r["ticker"],
            side=r["side"],
            quantity=float(r["quantity"]),
            status=r["status"],
            created_at=str(r["created_at"]),
        )
        for r in rows
    ]
