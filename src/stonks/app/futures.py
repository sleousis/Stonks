"""FuturesService: paper futures of your portfolios (REQ-LEAD-FUT-4).

The one door for the API, the CLI and the scheduler to
:mod:`stonks.futures`. Research and paper only: nothing here sends an order
to a broker, and live futures are out of scope (LEAD6).

- A person opens one paper futures book on a simulated portfolio of their
  own, with paper money apart from the portfolio's cash, and puts a share
  of it into one dated contract. Another person's portfolio is a 404,
  admins included.
- Contract terms and daily prices are lake data. No vendor loads them, so an
  operator stores them (``operations.run``) through the ``lake_write`` lane.
- ``run`` is the daily ``futures_roll`` job: mark, roll or close, and tell
  the owner the same day about a roll that did not finish.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime
from typing import Any, Literal

import pandas as pd
from pydantic import BaseModel, ConfigDict, Field

from stonks.accounts import NotFound, Role, Scope, owned_portfolio
from stonks.accounts import Portfolio as AccountPortfolio
from stonks.accounts.audit import AuditLog
from stonks.app.context import AppContext
from stonks.app.errors import ConflictError, NotFoundError, ValidationError
from stonks.auth.errors import PermissionDenied
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.core.clock import SYSTEM_CLOCK
from stonks.core.futures import FuturesContract
from stonks.core.interval import Interval
from stonks.core.types import AssetClass
from stonks.futures.daily import FuturesRunSummary, hold, run_futures_books
from stonks.futures.ledger import book_row, open_book
from stonks.store.futures import load_contracts, upsert_contracts

Who = Scope | Principal

LAKE_WRITE_LANE = "lake_write"
#: Fills and alerts a book view shows, newest first.
RECENT = 50
Symbol = Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9._-]+$")


class FuturesContractBody(BaseModel):
    """One dated contract. What is left out stays as stored, and a contract
    with a missing field other than the margin gets no price."""

    model_config = ConfigDict(extra="forbid")

    symbol: str = Symbol
    root: str = Symbol
    asset_class: AssetClass = "equity"
    exchange: str | None = Field(default=None, max_length=32)
    multiplier: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    tick_size: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    session: str | None = Field(
        default=None, max_length=32, description="Its exchange calendar, for example CMES."
    )
    first_notice: date | None = None
    last_trade: date | None = None
    settlement: Literal["cash", "physical"] | None = None
    initial_margin: float | None = Field(default=None, gt=0, allow_inf_nan=False)


class FuturesContractsImport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    contracts: list[FuturesContractBody] = Field(min_length=1, max_length=1000)


class FuturesPrice(BaseModel):
    model_config = ConfigDict(extra="forbid")

    symbol: str = Symbol
    day: date
    close: float = Field(gt=0, allow_inf_nan=False)


class FuturesPricesImport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prices: list[FuturesPrice] = Field(min_length=1, max_length=5000)


class FuturesStored(BaseModel):
    stored: int


class FuturesContractView(FuturesContractBody):
    missing: list[str] = Field(description="What must be known before it gets a price.")


class FuturesBookOpen(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cash: float = Field(
        gt=0,
        le=1e12,
        allow_inf_nan=False,
        description="Paper money, in the portfolio's base currency.",
    )


class FuturesHold(BaseModel):
    model_config = ConfigDict(extra="forbid")

    symbol: str = Symbol
    weight: float = Field(
        ge=-1,
        le=1,
        allow_inf_nan=False,
        description="Share of the book as full contract value. 0 closes, below 0 is short.",
    )


class FuturesPositionView(BaseModel):
    symbol: str
    quantity: int
    last_price: float


class FuturesFillView(BaseModel):
    day: date
    symbol: str
    quantity: int
    price: float
    cost: float = Field(description="In the book's currency.")
    kind: Literal["trade", "roll"]


class FuturesAlertView(BaseModel):
    day: date
    symbol: str
    detail: str


class FuturesBookView(BaseModel):
    portfolio_id: str
    currency: str
    start_cash: float
    value: float = Field(description="Paper money after the last mark, apart from the portfolio.")
    trade_cost: float
    roll_cost: float
    last_day: date | None
    positions: list[FuturesPositionView]
    fills: list[FuturesFillView] = Field(description="Newest first, at most 50.")
    alerts: list[FuturesAlertView] = Field(description="Rolls that did not finish, newest first.")
    notes: list[str] = Field(default_factory=list, description="What the sizing changed.")


class FuturesRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    as_of: date | None = None


class FuturesRunView(BaseModel):
    as_of: date
    books: int
    rolled: int
    closed: int
    failed: int
    broken: int
    alerts_sent: int


def _scope(who: Who) -> Scope:
    return who.scope if isinstance(who, Principal) else who


class FuturesService:
    def __init__(
        self,
        context: AppContext,
        runner: Any | None = None,
        *,
        publish: Callable[[Any], Any] | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._ctx = context
        self._runner = runner
        self._publish = publish
        self._clock = clock or SYSTEM_CLOCK.now

    def today(self) -> date:
        return self._clock().date()

    # ---- lake data ---------------------------------------------------------------

    def contracts(self, who: Who) -> list[FuturesContractView]:
        if isinstance(who, Principal):
            require(who, Permission.READ)
        with self._ctx.lake() as lake:
            stored = load_contracts(lake.con)
        return [
            FuturesContractView.model_validate({**c.to_row(), "missing": list(c.missing())})
            for c in stored
        ]

    def store_contracts(self, who: Who, body: FuturesContractsImport) -> FuturesStored:
        self._operator(who)
        rows = [FuturesContract(**c.model_dump()) for c in body.contracts]

        def write() -> int:
            with self._ctx.lake() as lake, lake.transaction():
                return upsert_contracts(lake.con, rows)

        stored = self._write(write)
        self._audit(who, "futures.contracts_stored", {"contracts": stored})
        return FuturesStored(stored=stored)

    def store_prices(self, who: Who, body: FuturesPricesImport) -> FuturesStored:
        """Daily closes of stored contracts, for today or earlier."""
        self._operator(who)
        late = [p.symbol for p in body.prices if p.day > self.today()]
        if late:
            raise ValidationError(f"{late[0]} has a price for a day that has not come yet")
        frame = pd.DataFrame(
            [
                {
                    "ticker": p.symbol,
                    "timestamp": pd.Timestamp(p.day),
                    "open": p.close,
                    "high": p.close,
                    "low": p.close,
                    "close": p.close,
                    "adj_close": p.close,
                    "volume": 0,
                }
                for p in body.prices
            ]
        ).drop_duplicates(["ticker", "timestamp"], keep="last")

        def write() -> int:
            with self._ctx.lake() as lake:
                names = sorted(set(frame["ticker"]))
                known = {c.symbol for c in load_contracts(lake.con, symbols=names)}
                unknown = [n for n in names if n not in known]
                if unknown:
                    raise ValidationError(f"{unknown[0]} is not a stored futures contract")
                return lake.upsert_bars(frame, Interval.parse("1d"), source="futures_file")

        stored = self._write(write)
        self._audit(who, "futures.prices_stored", {"prices": stored})
        return FuturesStored(stored=stored)

    # ---- books -------------------------------------------------------------------

    def book(self, who: Who, portfolio_id: str) -> FuturesBookView:
        if isinstance(who, Principal):
            require(who, Permission.READ)
        with self._ctx.state() as state:
            self._owned(state, who, portfolio_id)
            return self._view(state, portfolio_id)

    def open(self, who: Who, portfolio_id: str, body: FuturesBookOpen) -> FuturesBookView:
        with self._ctx.state() as state:
            account = self._tradable(state, who, portfolio_id)
            try:
                with state.transaction():
                    open_book(state, portfolio_id, body.cash, account.base_currency)
                    self._log(state, who, "futures.book_opened", portfolio_id, body.model_dump())
            except ValueError as exc:
                raise ConflictError(str(exc)) from None
            return self._view(state, portfolio_id)

    def hold(self, who: Who, portfolio_id: str, body: FuturesHold) -> FuturesBookView:
        with self._ctx.state() as state:
            account = self._tradable(state, who, portfolio_id)
            if body.weight < 0 and not account.allow_short:
                raise ConflictError("this portfolio does not allow short positions")
            try:
                with self._ctx.lake() as lake:
                    notes = hold(state, lake, portfolio_id, body.symbol, body.weight, self.today())
            except (ValueError, LookupError) as exc:
                raise ConflictError(str(exc)) from None
            self._log(state, who, "futures.held", portfolio_id, body.model_dump())
            return self._view(state, portfolio_id, notes)

    # ---- the daily job -----------------------------------------------------------

    def run(self, who: Who | None = None, as_of: date | None = None) -> FuturesRunSummary:
        """Mark and roll every book. ``who=None`` is the scheduler in this process."""
        if who is not None:
            self._operator(who)
        day = as_of or self.today()
        if day > self.today():
            raise ValidationError("a book is marked when the day has come, never before")
        with self._ctx.state() as state, self._ctx.lake() as lake:
            return run_futures_books(state, lake, day, self._publisher(state))

    def run_view(self, who: Who, as_of: date | None = None) -> FuturesRunView:
        day = as_of or self.today()
        return FuturesRunView(as_of=day, **self.run(who, day).as_dict())

    # ---- helpers -----------------------------------------------------------------

    def _publisher(self, state: Any) -> Callable[[Any], Any]:
        if self._publish is not None:
            return self._publish
        from stonks.notify.router import configured_router

        return configured_router(state).publish

    def _write(self, fn: Callable[[], int]) -> int:
        return fn() if self._runner is None else self._runner.run_in_lane(LAKE_WRITE_LANE, fn)

    @staticmethod
    def _operator(who: Who) -> None:
        if isinstance(who, Principal):
            require(who, Permission.OPERATIONS_RUN)
        elif not who.is_service:
            raise PermissionDenied("only an operator may do this")

    @staticmethod
    def _owned(state: Any, who: Who, portfolio_id: str) -> AccountPortfolio:
        try:
            return owned_portfolio(state, _scope(who), portfolio_id)
        except NotFound as exc:
            raise NotFoundError(str(exc)) from None

    def _tradable(self, state: Any, who: Who, portfolio_id: str) -> AccountPortfolio:
        """The portfolio when ``who`` may trade paper futures in it."""
        from stonks.app.plans import trades_at_broker

        scope = _scope(who)
        if isinstance(who, Principal):
            require(who, Permission.PORTFOLIO_MANAGE)
        elif not (scope.is_service or Role(scope.role).can_trade):
            raise PermissionDenied("your role may not change a portfolio")
        account = self._owned(state, who, portfolio_id)
        if account.status == "archived":
            raise ConflictError("this portfolio is archived, so it cannot change")
        if trades_at_broker(self._ctx, state, portfolio_id, account.kind):
            raise ConflictError("futures are for paper only, so choose a simulated portfolio")
        return account

    @staticmethod
    def _log(state: Any, who: Who, action: str, portfolio_id: str, details: Any) -> None:
        AuditLog(state).record(
            _scope(who).actor,
            action,
            "portfolio",
            portfolio_id,
            portfolio_id=portfolio_id,
            details=details,
        )

    def _audit(self, who: Who, action: str, details: dict[str, int]) -> None:
        with self._ctx.state() as state:
            AuditLog(state).record(_scope(who).actor, action, "lake", details=details)

    @staticmethod
    def _view(state: Any, portfolio_id: str, notes: list[str] | None = None) -> FuturesBookView:
        row = book_row(state, portfolio_id)
        if row is None:
            raise NotFoundError("this portfolio has no paper futures book")

        def rows(sql: str) -> list[dict[str, Any]]:
            return [dict(r) for r in state.sql(sql, [portfolio_id])]

        return FuturesBookView(
            portfolio_id=portfolio_id,
            currency=row.currency,
            start_cash=row.start_cash,
            value=row.cash,
            trade_cost=row.trade_cost,
            roll_cost=row.roll_cost,
            last_day=row.last_day,
            positions=[
                FuturesPositionView(**r)
                for r in rows(
                    "SELECT symbol, quantity, last_price FROM futures_paper_positions"
                    " WHERE portfolio_id = ? ORDER BY symbol"
                )
            ],
            fills=[
                FuturesFillView(**r)
                for r in rows(
                    "SELECT day, symbol, quantity, price, cost, kind FROM futures_paper_fills"
                    f" WHERE portfolio_id = ? ORDER BY id DESC LIMIT {RECENT}"
                )
            ],
            alerts=[
                FuturesAlertView(**r)
                for r in rows(
                    "SELECT day, symbol, detail FROM futures_roll_alerts WHERE portfolio_id = ?"
                    f" ORDER BY day DESC, symbol LIMIT {RECENT}"
                )
            ],
            notes=notes or [],
        )
