"""Put an intraday strategy on one of your own paper portfolios
(REQ-LEAD-INTRA-1).

The person picks a strategy, the tickers, when it may buy, and a daily loss
limit. No admin and no file is involved. The choice is one row
(:mod:`stonks.engine.stored_books`) that the engine reads at its next start,
before the next open. It trades on paper only, on real-time prices the person
may use (:mod:`stonks.streaming.access`).

A portfolio that trades right now keeps what it started with: it is changed
after the close, and Stop trading stops it at once.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from stonks.accounts import NotFound, Portfolio, PortfolioRepository
from stonks.accounts.audit import AuditLog
from stonks.app.context import AppContext
from stonks.app.errors import ConflictError, NotFoundError, ValidationError
from stonks.app.serialize import UtcDatetime
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.core.clock import SYSTEM_CLOCK
from stonks.engine.sessions import SessionRules
from stonks.engine.settings import EngineBookSettings
from stonks.engine.stored_books import StoredBook, StoredBooks
from stonks.production.live.intraday_gate import intraday_checks
from stonks.store.state import SqliteState

if TYPE_CHECKING:
    from stonks.app.stream_host import LivePricesState

#: The most tickers of one intraday portfolio. The vendor streams a limited
#: number of symbols for the whole install.
MAX_TICKERS = 10
#: Trading days the page lists.
DAYS_SHOWN = 10
#: The cash of a paper portfolio that has none written down.
DEFAULT_CASH = 100_000.0

_PRICES_OFF = (
    "Real-time prices are turned off for this install, so nothing can trade during the day."
)
_NO_PRICES: dict[str, str] = {
    "no_key": "This install has no key for real-time prices, so nothing can trade during the day.",
    "not_included": (
        "The data plan of this install has no real-time prices, so nothing can trade during the day."
    ),
}
_NOT_YOURS = (
    "The real-time prices of this install are for the holder of its data key only, so you cannot"
    " trade on them yet."
)
_TOO_SMALL = (
    "This portfolio is set up as a margin account with too little money to trade during the day"
    " under the old pattern day trader rule. Make it a cash account in its account profile, or use"
    " another portfolio."
)
_TRADING_NOW = (
    "This portfolio is trading now. Change it after the close, or use Stop trading to stop it"
    " at once."
)


class IntradayStrategyView(BaseModel):
    id: str
    title: str
    summary: str


class IntradayPlan(BaseModel):
    """What to trade during the day, and within which limits."""

    model_config = ConfigDict(extra="forbid")

    strategy_id: str = Field(min_length=1, max_length=128)
    tickers: list[str] = Field(min_length=1, max_length=MAX_TICKERS)
    #: The fall from the day's high at which nothing new is bought, as a
    #: fraction (0.01 is 1%).
    loss_limit: float = Field(ge=0.001, lt=1.0)
    #: Sell everything too once the limit is reached.
    close_at_limit: bool = False
    #: No buying in the first and the last minutes of the session.
    entry_delay_minutes: int = Field(default=5, ge=0, le=180)
    entry_cutoff_minutes: int = Field(default=10, ge=0, le=180)
    #: Hold nothing overnight.
    flatten_at_close: bool = True

    @field_validator("tickers")
    @classmethod
    def _clean(cls, tickers: list[str]) -> list[str]:
        out = list(dict.fromkeys(t.strip().upper() for t in tickers if t.strip()))
        if not out:
            raise ValueError("pick at least one ticker")
        return out


class IntradayCheckView(BaseModel):
    name: Literal["intraday_sessions", "intraday_orders", "intraday_no_drift", "intraday_fill_cost"]
    passed: bool
    #: What was measured and the limit it needs: counts, bad days, or the
    #: mean cost in bps (null: nothing to measure yet).
    value: float | None
    required: float | None


class IntradayDayView(BaseModel):
    day: date
    finished: bool
    orders: int
    filled_orders: int
    #: ``waiting``, ``same``, ``differs`` or ``not_checked``: whether the
    #: day, replayed after the close, decides the same.
    check: Literal["waiting", "same", "differs", "not_checked"]
    #: The differences, or why there was no replay.
    details: list[str]


class IntradaySetupView(BaseModel):
    portfolio_id: str
    #: Why this portfolio cannot trade during the day, in one sentence
    #: (null: it can).
    blocked: str | None = None
    strategies: list[IntradayStrategyView]
    #: What is set up now, also while it is turned off.
    plan: IntradayPlan | None = None
    #: It trades from the next open.
    on: bool = False
    #: It trades now, so it cannot be changed before the close.
    trading_now: bool = False
    #: The open it trades from next (null while it is off or blocked).
    next_open: UtcDatetime | None = None
    #: The loosest loss limit this portfolio may have, and the usual one.
    largest_loss_limit: float
    usual_loss_limit: float
    max_tickers: int = MAX_TICKERS
    #: What it has to show on paper before it may trade real money.
    checklist: list[IntradayCheckView] = Field(default_factory=list)
    #: Its last trading days, newest first, with the replay's answer.
    days: list[IntradayDayView] = Field(default_factory=list)


class IntradaySetupService:
    def __init__(
        self,
        context: AppContext,
        *,
        live_prices: Callable[[], LivePricesState],
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self._ctx = context
        #: What the app's real-time prices do now (``StreamHostService.state``).
        self._live_prices = live_prices
        self._now = now or SYSTEM_CLOCK.now

    def get(self, principal: Principal, portfolio_id: str) -> IntradaySetupView:
        require(principal, Permission.READ)
        with self._ctx.state() as state:
            return self._view(state, principal, _own(state, principal, portfolio_id))

    def save(
        self, principal: Principal, portfolio_id: str, plan: IntradayPlan
    ) -> IntradaySetupView:
        """Set the portfolio up, or change it, and turn it on."""
        require(principal, Permission.PAPER_MANAGE)
        with self._ctx.state() as state:
            book = _own(state, principal, portfolio_id)
            if blocked := self._blocked(state, principal, book):
                raise ConflictError(blocked)
            self._refuse_while_trading(state, book)
            strategies = {s.id: cls for s, cls in self._strategies(state)}
            strategy = strategies.get(plan.strategy_id)
            if strategy is None:
                raise ValidationError("Pick one of the intraday strategies.")
            self._check_tickers(plan.tickers, strategy)
            largest, _ = self._limits(state, book)
            if plan.loss_limit > largest + 1e-12:
                raise ValidationError(f"The daily loss limit can be at most {largest:.1%} here.")
            before = StoredBooks(state).get(book.id)
            now = self._now().isoformat()
            row = StoredBook(
                portfolio_id=book.id,
                strategy_id=plan.strategy_id,
                tickers=tuple(plan.tickers),
                sessions=_sessions(plan),
                loss_limit=plan.loss_limit,
                close_at_limit=plan.close_at_limit,
                initial_cash=book.initial_cash or DEFAULT_CASH,
                enabled=True,
                created_by=before.created_by if before else str(principal.scope.user_id),
                created_at=before.created_at if before else now,
                updated_at=now,
            )
            with state.transaction():
                StoredBooks(state).save(row)
                AuditLog(state).record(
                    principal.actor,
                    "intraday.set",
                    "portfolio",
                    book.id,
                    portfolio_id=book.id,
                    details=plan.model_dump(mode="json"),
                )
            self._ctx.invalidate_settings()
            return self._view(state, principal, book)

    def turn_off(self, principal: Principal, portfolio_id: str) -> IntradaySetupView:
        """It trades no more from the next open. The set-up stays, to turn
        on again."""
        require(principal, Permission.PAPER_MANAGE)
        with self._ctx.state() as state:
            book = _own(state, principal, portfolio_id)
            stored = StoredBooks(state).get(book.id)
            if stored is None:
                raise NotFoundError("This portfolio has no intraday strategy.")
            self._refuse_while_trading(state, book)
            with state.transaction():
                StoredBooks(state).set_enabled(book.id, False)
                AuditLog(state).record(
                    principal.actor,
                    "intraday.off",
                    "portfolio",
                    book.id,
                    portfolio_id=book.id,
                )
            self._ctx.invalidate_settings()
            return self._view(state, principal, book)

    # ---- internals ------------------------------------------------------------------

    def _view(self, state: SqliteState, principal: Principal, book: Portfolio) -> IntradaySetupView:
        stored = StoredBooks(state).get(book.id)
        blocked = self._blocked(state, principal, book)
        largest, usual = self._limits(state, book)
        on = stored is not None and stored.enabled
        return IntradaySetupView(
            portfolio_id=book.id,
            blocked=blocked,
            strategies=[s for s, _ in self._strategies(state)],
            plan=_plan(stored) if stored is not None else None,
            on=on,
            trading_now=self._trading_now(book),
            next_open=self._next_open() if on and blocked is None else None,
            largest_loss_limit=largest,
            usual_loss_limit=usual,
            checklist=[
                IntradayCheckView.model_validate(
                    {
                        "name": c.name,
                        "passed": bool(c.passed),
                        "value": c.value,
                        "required": c.required,
                    }
                )
                for c in intraday_checks(state, book.id)
            ]
            if stored is not None
            else [],
            days=_days(state, book.id),
        )

    def _blocked(self, state: SqliteState, principal: Principal, book: Portfolio) -> str | None:
        from stonks.streaming.access import may_use_live

        settings = self._ctx.settings
        if book.kind != "simulated":
            return "Only a paper portfolio can trade during the day for now."
        if book.status != "active":
            return "This portfolio is not active."
        if any(b.portfolio_id == book.id for b in self._ctx.base_settings.engine.books):
            return "This portfolio already trades during the day, set up in the server's file."
        if not settings.engine.enabled:
            return "Intraday trading is turned off for this install."
        if not settings.streaming.enabled:
            return _PRICES_OFF
        if no_prices := _NO_PRICES.get(self._live_prices()):
            return no_prices
        if not may_use_live(state, principal.scope.user_id, settings.streaming.source):
            return _NOT_YOURS
        if self._too_small_to_day_trade(state, book):
            return _TOO_SMALL
        return None

    def _too_small_to_day_trade(self, state: SqliteState, book: Portfolio) -> bool:
        """The engine refuses such a book at its start (REQ-LEAD-INTRA-6), so
        the person reads it here first."""
        from stonks.engine.book_checks import EngineBookError, check_day_trading

        stored = StoredBooks(state).get(book.id)
        cash = stored.initial_cash if stored is not None else book.initial_cash or DEFAULT_CASH
        paper = EngineBookSettings(
            id="intraday", portfolio_id=book.id, strategies=["intraday"], initial_cash=cash
        )
        rules = self._ctx.settings.production.risk.rules.account_rules
        try:
            check_day_trading(state, [paper], rules, on=self._now().date())
        except EngineBookError:
            return True
        return False

    def _strategies(self, state: SqliteState) -> list[tuple[IntradayStrategyView, type]]:
        """The intraday strategies: the built-in ones, then the registered
        ones that are On trial or Active and read the engine's bars."""
        from stonks.lab.catalog import strategy_catalog
        from stonks.strategies._wrapping import import_strategy_class
        from stonks.strategies.examples._intraday import IntradayStrategy
        from stonks.strategies.words import plain_title

        out: list[tuple[IntradayStrategyView, type]] = []
        for name, cls in sorted(strategy_catalog().items()):
            if issubclass(cls, IntradayStrategy):
                out.append((_strategy(name, plain_title(cls), cls), cls))
        interval = self._ctx.settings.engine.interval
        for handle in self._ctx.registry_on(state).list_all():
            if handle.status not in ("active", "shadow"):
                continue
            try:
                cls = import_strategy_class(handle.class_path)
            except Exception:  # code that no longer loads cannot trade
                continue
            if not issubclass(cls, IntradayStrategy):
                continue
            if handle.params.get("interval", interval) == interval:
                out.append((_strategy(handle.id, plain_title(cls), cls), cls))
        return out

    def _check_tickers(self, tickers: Sequence[str], strategy: type) -> None:
        from stonks.scheduling.calendar import calendar_for_ticker

        marks = ",".join("?" for _ in tickers)
        with self._ctx.lake() as lake:
            rows = lake.con.execute(
                f"SELECT id, asset_class FROM instruments WHERE id IN ({marks})", list(tickers)
            ).fetchall()
        classes = {str(r[0]): str(r[1]) for r in rows}
        allowed = getattr(strategy, "applicable_asset_classes", ("equity",))
        market = self._ctx.settings.engine.calendar
        for ticker in tickers:
            if ticker not in classes:
                raise ValidationError(
                    f"{ticker} is not in the data. Pick a ticker from the search."
                )
            if calendar_for_ticker(ticker).name != market:
                raise ValidationError(f"{ticker} trades on another market. Pick US tickers.")
            if classes[ticker] not in allowed:
                raise ValidationError(f"This strategy does not trade {ticker}.")

    def _limits(self, state: SqliteState, book: Portfolio) -> tuple[float, float]:
        """The loosest and the usual daily loss limit of the portfolio."""
        from stonks.engine.book_checks import book_risk

        risk, _ = book_risk(state, book.id, [], self._ctx.settings.production.risk)
        rule = risk.rules.intraday_loss_limit
        given = [x for x in (rule.max_loss, rule.hard_loss) if x is not None]
        return max(given), min(given)

    def _trading_now(self, book: Portfolio) -> bool:
        from stonks.engine.status import EngineStatusStore

        settings = self._ctx.settings
        stale = timedelta(seconds=settings.streaming.monitor.stale_after_seconds)
        now = self._now()
        for status in EngineStatusStore(settings.state.path).read_all():
            if status.stopped_at is None and status.is_live(now, stale_after=stale):
                books: list[dict[str, Any]] = status.snapshot.get("books") or []
                if any(b.get("portfolio_id") == book.id for b in books):
                    return True
        return False

    def _refuse_while_trading(self, state: SqliteState, book: Portfolio) -> None:
        if self._trading_now(book):
            raise ConflictError(_TRADING_NOW)

    def _next_open(self) -> datetime | None:
        """The first open the engine still starts for."""
        from stonks.scheduling.calendar import get_calendar

        cfg = self._ctx.settings.engine
        lead = timedelta(minutes=cfg.start_before_open_minutes)
        try:
            return get_calendar(cfg.calendar).next_open(self._now() + lead)
        except Exception:  # past the calendar's last session
            return None


def _days(state: SqliteState, portfolio_id: str) -> list[IntradayDayView]:
    rows = state.sql(
        "SELECT * FROM intraday_sessions WHERE portfolio_id = ? ORDER BY day DESC LIMIT ?",
        [portfolio_id, DAYS_SHOWN],
    )
    return [
        IntradayDayView(
            day=date.fromisoformat(r["day"]),
            finished=bool(r["finished"]),
            orders=int(r["orders"]),
            filled_orders=int(r["filled_orders"]),
            check=r["check_status"],
            details=json.loads(r["check_json"]),
        )
        for r in rows
    ]


def _own(state: SqliteState, principal: Principal, portfolio_id: str) -> Portfolio:
    try:
        return PortfolioRepository(state).get(principal.scope, portfolio_id)
    except NotFound as exc:
        raise NotFoundError(str(exc)) from None


def _strategy(name: str, title: str, cls: type) -> IntradayStrategyView:
    return IntradayStrategyView(id=name, title=title, summary=str(getattr(cls, "summary", "")))


def _sessions(plan: IntradayPlan) -> SessionRules:
    return SessionRules(
        entry_delay_minutes=plan.entry_delay_minutes,
        entry_cutoff_minutes=plan.entry_cutoff_minutes,
        flatten_at_close=plan.flatten_at_close,
    )


def _plan(row: StoredBook) -> IntradayPlan:
    return IntradayPlan(
        strategy_id=row.strategy_id,
        tickers=list(row.tickers),
        loss_limit=row.loss_limit,
        close_at_limit=row.close_at_limit,
        entry_delay_minutes=row.sessions.entry_delay_minutes,
        entry_cutoff_minutes=row.sessions.entry_cutoff_minutes,
        flatten_at_close=row.sessions.flatten_at_close,
    )
