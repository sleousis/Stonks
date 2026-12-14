"""CashFlowService: deposits and withdrawals of your portfolios (roadmap 20.5).

Returns are time and money weighted from these flows
(:mod:`stonks.insights.returns`), so a deposit is never profit.

- Recording one moves the simulated book's cash: the flow row and a new
  ledger snapshot (same positions, cash adjusted, valued at the latest
  closes) are written in one transaction, with an ``audit_log`` row.
- A withdrawal larger than the cash, a date before the book's latest
  snapshot or after today, and a running tick are refused (409). The tick
  refusal says when to try again (``Retry-After``) and writes nothing, so a
  retry needs no clean-up (REQ-BOOKS-FAIL-4).
- A flow in another currency than the book's is converted at the stored
  rate of its day, and the row keeps the amount paid, its currency and that
  rate. With no stored rate it is refused, never guessed.
- A broker book's flows, and a live book's (``live_small`` or
  ``live_scale``), come only from its broker sync, so recording is refused
  there and the refusal names the Connections page (REQ-BOOKS-CF-10).
- A repeat of the same request with the same ``Idempotency-Key`` gets the
  first answer and writes no second flow (REQ-BOOKS-CF-9, the API's
  idempotency middleware).
- Another person's portfolio is a 404, admins included.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from stonks.accounts import NotFound, Role, Scope, owned_portfolio
from stonks.accounts import Portfolio as AccountPortfolio
from stonks.accounts.audit import AuditLog, iso_now
from stonks.app.context import AppContext
from stonks.app.errors import ConflictError, NotFoundError
from stonks.auth.errors import PermissionDenied
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.fx import load_fx_rates
from stonks.insights.flows import RecordedFlow, recorded_flows
from stonks.production.live.stages import REAL_MONEY, get_stage
from stonks.production.prices import load_prices
from stonks.production.tick import _load_or_seed_portfolio, _snapshot_portfolio
from stonks.store.state import SqliteState

#: The caller: a :class:`Principal` (API) or a bare :class:`Scope` (CLI).
Who = Scope | Principal

#: Holdings are valued at their latest close, however old.
_ANY_AGE_DAYS = 36_500

#: Seconds a refusal for a running tick asks the caller to wait.
TICK_RETRY_SECONDS = 60

#: Where a broker book's deposits and withdrawals come from.
_FROM_SYNC = (
    "this portfolio's deposits and withdrawals come only from its broker sync;"
    " sync it on the Connections page"
)


class TickRunningError(ConflictError):
    """A tick is writing the book now (HTTP 409 with ``Retry-After``).
    Nothing was written, so the same request can simply be sent again."""

    def __init__(self) -> None:
        super().__init__(
            "a trading run is running now; try again in about a minute, when it has"
            " finished. Nothing was recorded."
        )
        self.retry_after = TICK_RETRY_SECONDS
        self.headers = {"Retry-After": str(TICK_RETRY_SECONDS)}


class CashFlowCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["deposit", "withdrawal"]
    amount: float = Field(gt=0, le=1e12)
    currency: str | None = Field(
        default=None,
        pattern=r"^[A-Z]{3}$",
        description="The currency of amount. Default: the portfolio's base currency. Another one"
        " is converted at the stored rate of the flow's day.",
    )
    flow_date: date | None = Field(default=None, description="Default: today (UTC).")
    note: str | None = Field(default=None, max_length=200)


class CashFlowView(BaseModel):
    id: int | None = Field(description="The recorded row; null for a flow from a broker sync.")
    portfolio_id: str
    flow_date: date
    kind: Literal["deposit", "withdrawal"]
    amount: float
    currency: str = Field(description="The currency of amount.")
    source: Literal["manual", "broker"]
    note: str | None = None
    original_amount: float | None = Field(
        default=None, description="What was paid, when it was in another currency."
    )
    original_currency: str | None = None
    fx_rate: float | None = Field(
        default=None, description="Units of currency per unit of original_currency, as recorded."
    )


def _view(portfolio_id: str, f: RecordedFlow) -> CashFlowView:
    return CashFlowView(
        id=f.id,
        portfolio_id=portfolio_id,
        flow_date=f.day,
        kind=f.kind,  # type: ignore[arg-type]
        amount=f.amount,
        currency=f.currency,
        source=f.source,  # type: ignore[arg-type]
        note=f.note,
        original_amount=f.original_amount,
        original_currency=f.original_currency,
        fx_rate=f.fx_rate,
    )


def _scope(who: Who) -> Scope:
    return who.scope if isinstance(who, Principal) else who


class CashFlowService:
    def __init__(self, context: AppContext, *, clock: Callable[[], datetime] | None = None) -> None:
        self._ctx = context
        self._clock = clock or (lambda: datetime.now(UTC))

    def list(self, who: Who, portfolio_id: str) -> list[CashFlowView]:
        """Every deposit and withdrawal of one of your portfolios, oldest first."""
        if isinstance(who, Principal):
            require(who, Permission.READ)
        with self._ctx.state() as state:
            self._owned(state, who, portfolio_id)
            return [_view(portfolio_id, f) for f in recorded_flows(state, portfolio_id)]

    def record(self, who: Who, portfolio_id: str, body: CashFlowCreate) -> CashFlowView:
        scope = _scope(who)
        if isinstance(who, Principal):
            require(who, Permission.PORTFOLIO_MANAGE)
        elif not (scope.is_service or Role(scope.role).can_trade):
            raise PermissionDenied("recording cash flows needs a role that can trade")
        today = self._clock().date()
        day = body.flow_date or today
        if day > today:
            raise ConflictError("a cash flow cannot be dated in the future")
        with self._ctx.state() as state:
            account = self._owned(state, who, portfolio_id)
            if account.kind == "broker" or get_stage(state, portfolio_id) in REAL_MONEY:
                raise ConflictError(_FROM_SYNC)
            if state.sql("SELECT 1 FROM tick_runs WHERE status = 'running' LIMIT 1"):
                raise TickRunningError()
            latest = state.sql(
                "SELECT MAX(as_of) AS d FROM portfolio_snapshots WHERE portfolio_id = ?"
                " AND source = 'tick'",
                [portfolio_id],
            )[0]["d"]
            if latest and day < date.fromisoformat(latest):
                raise ConflictError(
                    f"the book has a snapshot on {latest}; a cash flow cannot be dated before it"
                )
            base = account.base_currency.upper()
            rate = self._rate(body.currency or base, base, day)
            amount = body.amount if rate is None else body.amount * rate
            initial = (
                float(account.initial_cash)
                if account.initial_cash is not None
                else float(self._ctx.settings.production.initial_cash)
            )
            marker = _snapshot_marker(state, portfolio_id)
            book = _load_or_seed_portfolio(state, initial, portfolio_id)
            signed = amount if body.kind == "deposit" else -amount
            if book.cash + signed < -1e-9:
                raise ConflictError(
                    f"a withdrawal of {amount:g} is more than the cash ({book.cash:g})"
                )
            held = [t for t, q in book.positions.items() if abs(q) > 1e-12]
            with self._ctx.lake() as lake:
                prices = load_prices(lake, [], held, day, max_staleness_days=_ANY_AGE_DAYS).prices
            book.cash += signed
            original = (None, None, None) if rate is None else (body.amount, body.currency, rate)
            details: dict[str, object] = {"amount": amount, "flow_date": day.isoformat()}
            if rate is not None:
                details |= {
                    "original_amount": body.amount,
                    "original_currency": body.currency,
                    "fx_rate": rate,
                }
            with state.transaction():
                # The book was read outside this write lock: a tick or a
                # manual order may have written it since.
                if state.sql("SELECT 1 FROM tick_runs WHERE status = 'running' LIMIT 1"):
                    raise TickRunningError()
                if _snapshot_marker(state, portfolio_id) != marker:
                    raise ConflictError("the book changed while the flow was checked; try again")
                cur = state.execute(
                    "INSERT INTO portfolio_cash_flows (portfolio_id, flow_date, kind, amount,"
                    " note, created_at, created_by, original_amount, original_currency, fx_rate)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    [
                        portfolio_id,
                        day.isoformat(),
                        body.kind,
                        amount,
                        body.note,
                        iso_now(),
                        scope.actor,
                        *original,
                    ],
                )
                _snapshot_portfolio(state, None, book, prices, day, portfolio_id=portfolio_id)
                AuditLog(state).record(
                    scope.actor,
                    f"cash_flow.{body.kind}",
                    "portfolio",
                    portfolio_id,
                    portfolio_id=portfolio_id,
                    details={"id": cur.lastrowid, **details},
                )
            flow_id = int(cur.lastrowid or 0)
        return CashFlowView(
            id=flow_id,
            portfolio_id=portfolio_id,
            flow_date=day,
            kind=body.kind,
            amount=amount,
            currency=base,
            source="manual",
            note=body.note,
            original_amount=original[0],
            original_currency=original[1],
            fx_rate=original[2],
        )

    def _rate(self, currency: str, base: str, day: date) -> float | None:
        """The stored rate from ``currency`` to ``base`` on ``day``, or
        ``None`` when they are the same. A missing rate is a 409."""
        if currency == base:
            return None
        with self._ctx.lake() as lake:
            rate = load_fx_rates(lake, {currency, base}, end=day).rate(currency, base, day)
        if rate is None:
            raise ConflictError(
                f"no exchange rate from {currency} to {base} is stored on or before {day}, so the"
                f" amount cannot be converted; record it in {base}, or ask an operator to ingest"
                " the rate"
            )
        return rate

    @staticmethod
    def _owned(state: SqliteState, who: Who, portfolio_id: str) -> AccountPortfolio:
        try:
            return owned_portfolio(state, _scope(who), portfolio_id)
        except NotFound as exc:
            raise NotFoundError(str(exc)) from None


def _snapshot_marker(state: SqliteState, portfolio_id: str) -> int:
    """The newest snapshot id of the book (0 for none)."""
    row = state.sql(
        "SELECT COALESCE(MAX(id), 0) AS m FROM portfolio_snapshots WHERE portfolio_id = ?",
        [portfolio_id],
    )[0]
    return int(row["m"])
