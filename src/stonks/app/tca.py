"""TcaService: transaction cost analysis and the trade journal for the CLI,
the API and MCP (BL-32, roadmap 9.3.4). The math lives in
:mod:`stonks.production.tca`; this module scopes it to the caller.

Summaries and the journal read one portfolio, resolved by the caller
(``PortfolioService.resolve`` in the API). An order's detail and its notes
look the order up and check that the caller owns its portfolio: another
user's order reads as missing (404), never forbidden. Only a note's author
edits it.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from stonks.accounts import NotFound, Role, Scope, owned_portfolio
from stonks.accounts.audit import AuditLog, text_length
from stonks.app.context import AppContext
from stonks.app.errors import NotFoundError, ValidationError
from stonks.app.pagination import Page
from stonks.app.price_currency import Priced, price_views, shared_currency
from stonks.app.serialize import UtcText
from stonks.app.strategy_names import StrategyNamed
from stonks.auth.errors import PermissionDenied
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.core.clock import SYSTEM_CLOCK
from stonks.insights.period_report import parse_period
from stonks.production.execution_quality import QualityGroup, quality_groups
from stonks.production.live.stages import LiveStage, stage_timeline
from stonks.production.order_kinds import OrderKind
from stonks.production.tca import (
    GROUP_BYS,
    GroupBy,
    JournalEntry,
    JournalError,
    JournalNote,
    JournalNoteVersion,
    Shortfall,
    ShortfallMissing,
    TcaGroup,
    add_note,
    count_without_decision,
    journal,
    load_order_tca,
    note_history,
    summarize,
    update_note,
)
from stonks.store.state import SqliteState

#: The caller: a :class:`Principal` (API, MCP) or a bare :class:`Scope`
#: (the CLI and in-process services).
Who = Scope | Principal


def _scope(who: Who) -> Scope:
    return who.scope if isinstance(who, Principal) else who


# ---- requests and views ----------------------------------------------------------


class NoteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: str = Field(min_length=1, max_length=4000)


class ShortfallView(BaseModel):
    """Implementation shortfall of one order. Costs are positive, in bps of
    the filled quantity's value at the decision price; ``null`` while an
    input is not known yet."""

    side: str
    ordered_quantity: float
    filled_quantity: float
    decision_price: float
    #: Market price when the order arrived, before costs.
    arrival_price: float | None
    #: Volume-weighted fill price.
    fill_price: float | None
    #: The next session's open (the price a backtest fills at).
    benchmark_price: float | None
    #: The next session's close.
    post_close_price: float | None
    #: The cost model's estimate at the decision.
    expected_bps: float | None
    delay_bps: float | None
    impact_bps: float | None
    fee_bps: float | None
    is_bps: float | None
    #: Cost of the unfilled part, in bps of its value.
    opportunity_bps: float | None
    #: How much more live paid than the backtest's next-open convention.
    convention_bps: float | None
    #: Shortfall plus opportunity cost, in bps of the whole order.
    total_bps: float | None
    is_cost: float | None = Field(description="In the `currency` of the order.")
    opportunity_cost: float | None = Field(description="In the `currency` of the order.")

    @classmethod
    def of(cls, s: Shortfall) -> ShortfallView:
        return cls(**s.as_dict())


class JournalNoteView(BaseModel):
    id: int
    order_client_id: str
    author: str
    note: str
    created_at: UtcText
    updated_at: UtcText
    versions: int = Field(
        default=1, description="How many versions are kept, the current text included."
    )

    @classmethod
    def of(cls, n: JournalNote) -> JournalNoteView:
        return cls(**n.__dict__)


class JournalNoteVersionView(BaseModel):
    """One saved text of an order note (REQ-BOOKS-TCA-12)."""

    version: int = Field(description="1 for the first text, then one more per edit.")
    note: str
    saved_by: str = Field(description='Who saved it: "user:<id>" or "service:<name>".')
    saved_at: UtcText

    @classmethod
    def of(cls, v: JournalNoteVersion) -> JournalNoteVersionView:
        return cls(**v.__dict__)


class JournalEntryView(Priced, StrategyNamed):
    """One order: why it was placed, the signal context, the outcome and the
    notes people added."""

    client_id: str
    portfolio_id: str | None
    strategy_id: str | None
    ticker: str
    side: str
    quantity: float
    status: str
    status_reason: str | None
    created_at: UtcText
    decided_at: UtcText | None
    decision_price: float | None
    #: signal, exit_no_pick, risk_rule or manual; null for orders placed
    #: before TCA was recorded.
    trigger: str | None
    #: The decision context: score, rank, candidates, constructor, target weight.
    context: dict[str, Any] | None
    shortfall: ShortfallView | None
    #: Why ``shortfall`` is null: ``no_decision_price`` when the order
    #: recorded no decision price (a manual order placed while prices were
    #: stale, or an imported trade). Such an order is left out of summaries.
    shortfall_missing: ShortfallMissing | None = None
    #: Move in the trade's favour from the decision to the next close, bps.
    next_session_move_bps: float | None
    notes: list[JournalNoteView]

    @classmethod
    def of(cls, e: JournalEntry) -> JournalEntryView:
        return cls(
            client_id=e.client_id,
            portfolio_id=e.portfolio_id,
            strategy_id=e.strategy_id,
            ticker=e.ticker,
            side=e.side,
            quantity=e.quantity,
            status=e.status,
            status_reason=e.status_reason,
            created_at=e.created_at,
            decided_at=e.decided_at,
            decision_price=e.decision_price,
            trigger=e.trigger,
            context=dict(e.context) if e.context is not None else None,
            shortfall=ShortfallView.of(e.shortfall) if e.shortfall is not None else None,
            shortfall_missing=e.shortfall_missing,
            next_session_move_bps=e.next_session_move_bps,
            notes=[JournalNoteView.of(n) for n in e.notes],
        )


class TcaGroupView(BaseModel):
    """Costs of a group of orders, weighted by notional, in bps."""

    key: str
    orders: int
    filled_orders: int
    currency: str | None = Field(
        default=None,
        description="The currency of the group's amounts: the one its orders share. Null when they "
        "differ (the amounts are then added up unconverted, read groups_base) or it is unknown.",
    )
    filled_notional: float
    is_cost: float
    is_bps: float | None
    delay_bps: float | None
    impact_bps: float | None
    fee_bps: float | None
    opportunity_cost: float
    opportunity_bps: float | None
    convention_bps: float | None
    #: The cost model's estimate, over the orders that recorded one.
    expected_bps: float | None
    #: Realised shortfall minus the estimate, over the same orders.
    model_gap_bps: float | None

    @classmethod
    def of(cls, g: TcaGroup) -> TcaGroupView:
        return cls(**g.as_dict())


class TcaMoneyView(BaseModel):
    """A group's money figures in the portfolio's base currency (roadmap
    20.5), each order converted at the FX rate of its decision day. Null
    when an order's currency has no rate."""

    key: str
    filled_notional: float | None = Field(description="In the `base_currency` of the answer.")
    is_cost: float | None = Field(description="In the `base_currency` of the answer.")
    opportunity_cost: float | None = Field(description="In the `base_currency` of the answer.")


class TcaSummaryView(BaseModel):
    portfolio_id: str
    by: GroupBy
    since: date | None
    until: date | None
    groups: list[TcaGroupView]
    #: Orders under the same filters left out of every group because they
    #: recorded no decision price, so there is no shortfall to weigh.
    orders_without_decision: int = 0
    base_currency: str | None = None
    groups_base: list[TcaMoneyView] = []
    fx_missing: list[str] = []
    fx_stale_day: date | None = Field(
        default=None,
        description="The oldest exchange rate day behind the base amounts that is more than 5 "
        "business days older than the order; null when every rate is fresh (REQ-BOOKS-ST-3).",
    )


#: Whose money an order traded.
Series = Literal["paper", "live"]


class QualityGroupView(BaseModel):
    """How one kind of order was filled, weighted by value in the base
    currency."""

    key: str = Field(description='The order type, or "algo:<name>" for an algo.')
    kind: OrderKind
    algo: str | None = None
    orders: int
    filled: int = Field(description="Filled in full.")
    part_filled: int
    unfilled: int
    working: int = Field(description="Still at the broker, not in the fill rate.")
    rejected: int = Field(description="Refused by the broker, not in the fill rate.")
    fill_rate: float | None = Field(
        description="The filled share of what was ordered, by value, of the orders that are done."
    )
    improvement_bps: float | None = Field(
        description="Price improvement in bps, positive when fills beat the market they met: the "
        "far side of the live quote held at the send, else the arrival price."
    )
    improved: int
    worse: int
    measured: int = Field(description="Orders with a price improvement figure.")
    against_quote: int = Field(description="Those measured against a live quote.")
    is_bps: float | None = Field(
        description="Shortfall of the orders with a cost estimate, in bps, costs positive."
    )
    expected_bps: float | None = Field(description="The cost model's estimate for them.")
    model_gap_bps: float | None = Field(description="Shortfall minus the estimate.")

    @classmethod
    def of(cls, g: QualityGroup) -> QualityGroupView:
        return cls(**g.__dict__)


class ExecutionQualityView(BaseModel):
    """One month of a portfolio's orders by order type (REQ-EXEC-TCA-3)."""

    portfolio_id: str
    month: str = Field(description="2026-03.")
    start: date
    end: date
    complete: bool = Field(description="False while the month is still running.")
    series: Series = Field(
        description="live (real money) when the month has a real-money order, else paper. The "
        "two are never mixed."
    )
    other_series_orders: int = Field(
        description="Orders of the month on the other side of the move to real money, left out."
    )
    orders_without_decision: int = Field(
        description="Orders with no decision price, so nothing to measure against, left out."
    )
    base_currency: str
    fx_missing: list[str] = Field(
        default_factory=list,
        description="Currencies with no exchange rate. Their orders are left out.",
    )
    fx_missing_orders: int = 0
    groups: list[QualityGroupView]


@dataclass(frozen=True)
class OrderMoney:
    """What the journal export adds to an order (REQ-BOOKS-TCA-13): its
    stage when it was placed, and its money in the base currency. ``None``
    amounts have no exchange rate or no decision price."""

    stage: LiveStage
    series: Series
    base_currency: str
    fx_rate: float | None
    fx_date: date | None
    filled_notional: float | None
    shortfall: float | None
    opportunity_cost: float | None


class _BaseRates:
    """The rate from each instrument's currency into the base one, per day,
    remembering the currencies that had none. Amounts in the ledger are in
    the major unit, and so is the currency here (pounds, not pence). An
    instrument with no currency is taken as the base one."""

    def __init__(self, context: AppContext, tickers: Iterable[str], base: str) -> None:
        from stonks.fx import FxRates, load_fx_rates
        from stonks.fx.units import money_units

        self.base = base
        self.missing: set[str] = set()
        self._currencies: dict[str, str] = {}
        self._fx = FxRates([])
        wanted = sorted(set(tickers))
        if not wanted:
            return
        with context.lake() as lake:
            self._currencies = dict(money_units(lake, wanted).currencies)
            if any(c != base for c in self._currencies.values()):
                self._fx = load_fx_rates(lake, {*self._currencies.values(), base})

    def rate(self, ticker: str, day: date) -> float | None:
        ccy = self._currencies.get(ticker, self.base)
        if ccy == self.base:
            return 1.0
        rate = self._fx.rate(ccy, self.base, day)
        if rate is None:
            self.missing.add(ccy)
        return rate

    def rate_day(self, ticker: str, day: date) -> date | None:
        return self._fx.rate_day(self._currencies.get(ticker, self.base), self.base, day)


def _base_currency(state: SqliteState, portfolio_id: str) -> str:
    found = state.sql("SELECT base_currency FROM portfolios WHERE id = ?", [portfolio_id])
    return str(found[0]["base_currency"] or "USD").upper() if found else "USD"


# ---- the service -----------------------------------------------------------------


def _check_write(who: Who) -> None:
    """``portfolio.manage`` for a signed-in person; the shell acting as a
    person (``--user``) gets that person's rights."""
    if isinstance(who, Principal):
        require(who, Permission.PORTFOLIO_MANAGE)
    elif not (who.is_service or Role(who.role).can_trade):
        raise PermissionDenied("writing notes needs a role that can trade")


class TcaService:
    def __init__(self, context: AppContext) -> None:
        self._context = context

    def summary(
        self,
        portfolio_id: str,
        *,
        by: GroupBy = "all",
        since: date | None = None,
        until: date | None = None,
        strategy_id: str | None = None,
        ticker: str | None = None,
    ) -> TcaSummaryView:
        """Shortfall of one portfolio's orders grouped ``by`` strategy,
        ticker, portfolio or period (day, ISO week, month)."""
        if by not in GROUP_BYS:
            raise ValidationError(f"by must be one of {', '.join(GROUP_BYS)}")
        with self._context.state() as state:
            rows = load_order_tca(
                state,
                portfolio_id,
                since=since,
                until=until,
                strategy_id=strategy_id,
                ticker=ticker,
                default_broker=self._context.settings.brokers.kind,
            )
            left_out = count_without_decision(
                state,
                portfolio_id,
                since=since,
                until=until,
                strategy_id=strategy_id,
                ticker=ticker,
            )
            base = _base_currency(state, portfolio_id)
        money, missing, stale_rate = self._in_base(rows, by, base)
        from stonks.production.tca import group_key

        traded: dict[str, set[str]] = {}
        for row in rows:
            traded.setdefault(group_key(row, by), set()).add(row.ticker)
        groups = [TcaGroupView.of(g) for g in summarize(rows, by)]
        for group in groups:
            group.currency = shared_currency(self._context, traded[group.key], default=base)
        return TcaSummaryView(
            portfolio_id=portfolio_id,
            by=by,
            since=since,
            until=until,
            groups=groups,
            orders_without_decision=left_out,
            base_currency=base,
            groups_base=money,
            fx_missing=missing,
            fx_stale_day=stale_rate,
        )

    def _in_base(
        self, rows: list[Any], by: GroupBy, base: str
    ) -> tuple[list[TcaMoneyView], list[str], date | None]:
        """Filled notional, shortfall and opportunity cost per group in
        ``base``, the currencies with no rate, and the oldest rate day past its
        limit. An instrument with no currency is taken as ``base``."""
        from stonks.fx import stale_rate_day
        from stonks.production.tca import group_key

        rates = _BaseRates(self._context, (r.ticker for r in rows), base)
        sums: dict[str, list[float | None]] = {}
        used: list[tuple[date | None, date]] = []

        def add(slot: list[float | None], i: int, amount: float | None, rate: float | None) -> None:
            if amount is None or slot[i] is None:
                return
            if rate is None:
                slot[i] = None
            else:
                slot[i] = (slot[i] or 0.0) + amount * rate

        for row in rows:
            slot = sums.setdefault(group_key(row, by), [0.0, 0.0, 0.0])
            day = row.decided_at.date() if row.decided_at is not None else datetime.now(UTC).date()
            rate = rates.rate(row.ticker, day)
            used.append((rates.rate_day(row.ticker, day), day))
            s = row.shortfall
            add(slot, 0, s.filled_notional, rate)
            add(slot, 1, s.is_cost, rate)
            add(slot, 2, s.opportunity_cost, rate)
        views = [
            TcaMoneyView(
                key=k,
                filled_notional=v[0],
                is_cost=v[1],
                opportunity_cost=v[2],
            )
            for k, v in sorted(sums.items())
        ]
        return views, sorted(rates.missing), stale_rate_day(used)

    def quality(
        self, portfolio_id: str, month: str, *, today: date | None = None
    ) -> ExecutionQualityView:
        """One month of the portfolio's orders by order type: fill rate,
        price improvement and cost against the model (REQ-EXEC-TCA-3). Real
        money and paper are never in one report."""
        try:
            wanted = parse_period(month)
        except ValueError:
            wanted = None
        if wanted is None or wanted.kind != "month":
            raise ValidationError(f"{month!r} is not a month: use 2026-03")
        today = today or SYSTEM_CLOCK.now().date()
        if wanted.start > today:
            raise ValidationError(f"{wanted.key} has not started yet")
        with self._context.state() as state:
            rows = load_order_tca(
                state,
                portfolio_id,
                since=wanted.start,
                until=wanted.end,
                default_broker=self._context.settings.brokers.kind,
            )
            left_out = count_without_decision(
                state, portfolio_id, since=wanted.start, until=wanted.end
            )
            base = _base_currency(state, portfolio_id)
            placed = self._placed_on(state, portfolio_id)
        split: dict[Series, list[Any]] = {"live": [], "paper": []}
        for row in rows:
            split[placed(row.created_at or row.decided_at)[1]].append(row)
        series: Series = "live" if split["live"] else "paper"
        if not rows:
            end = datetime.combine(min(wanted.end, today), datetime.max.time(), UTC)
            series = placed(end)[1]
        mine = split[series]
        rates = _BaseRates(self._context, (r.ticker for r in mine), base)
        weights = {
            r.client_id: rate
            for r in mine
            if (rate := rates.rate(r.ticker, (r.decided_at or r.created_at).date())) is not None
        }
        return ExecutionQualityView(
            portfolio_id=portfolio_id,
            month=wanted.key,
            start=wanted.start,
            end=wanted.end,
            complete=wanted.end < today,
            series=series,
            other_series_orders=len(rows) - len(mine),
            orders_without_decision=left_out,
            base_currency=base,
            fx_missing=sorted(rates.missing),
            fx_missing_orders=len(mine) - len(weights),
            groups=[QualityGroupView.of(g) for g in quality_groups(mine, weights)],
        )

    def _placed_on(
        self, state: SqliteState, portfolio_id: str
    ) -> Callable[[datetime | None], tuple[LiveStage, Series]]:
        """The stage a moment fell in, and whether it was real money: the
        same answer the portfolio's own paper or live stamp gives."""
        from stonks.app.portfolio import trading_of

        found = state.sql("SELECT kind FROM portfolios WHERE id = ?", [portfolio_id])
        kind = str(found[0]["kind"]) if found else "paper"
        stage_at = stage_timeline(state, portfolio_id)
        settings = self._context.settings

        def at(when: datetime | None) -> tuple[LiveStage, Series]:
            stage = stage_at(when or SYSTEM_CLOCK.now())
            return stage, trading_of(settings, portfolio_id, kind, stage)[0]

        return at

    def money(
        self, portfolio_id: str, entries: Sequence[JournalEntryView]
    ) -> dict[str, OrderMoney]:
        """What the journal export adds per order, by client id."""
        with self._context.state() as state:
            base = _base_currency(state, portfolio_id)
            placed = self._placed_on(state, portfolio_id)
        rates = _BaseRates(self._context, (e.ticker for e in entries), base)
        out: dict[str, OrderMoney] = {}
        for e in entries:
            day = _moment(e.decided_at or e.created_at).date()
            stage, series = placed(_moment(e.created_at))
            rate = rates.rate(e.ticker, day)
            s = e.shortfall

            def in_base(amount: float | None, rate: float | None = rate) -> float | None:
                return None if amount is None or rate is None else amount * rate

            out[e.client_id] = OrderMoney(
                stage=stage,
                series=series,
                base_currency=base,
                fx_rate=rate,
                fx_date=rates.rate_day(e.ticker, day) if rate is not None else None,
                filled_notional=in_base(s.filled_quantity * s.decision_price if s else None),
                shortfall=in_base(s.is_cost if s else None),
                opportunity_cost=in_base(s.opportunity_cost if s else None),
            )
        return out

    def journal(
        self,
        portfolio_id: str,
        *,
        since: date | None = None,
        strategy_id: str | None = None,
        ticker: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Page[JournalEntryView]:
        """One portfolio's orders, newest first, with reason, context,
        outcome and notes."""
        with self._context.state() as state:
            entries, total = journal(
                state,
                portfolio_id,
                since=since,
                strategy_id=strategy_id,
                ticker=ticker,
                limit=limit,
                offset=offset,
            )
        items = [JournalEntryView.of(e) for e in entries]
        price_views(self._context, items, portfolio_id=portfolio_id)
        return Page[JournalEntryView](
            items=items,
            total=total,
            limit=limit,
            offset=offset,
        )

    def order(self, who: Who, client_id: str) -> JournalEntryView:
        """One order of the caller's, in full."""
        scope = _scope(who)
        if isinstance(who, Principal):
            require(who, Permission.READ)
        with self._context.state() as state:
            portfolio_id = self._order_portfolio(state, scope, client_id)
            entries, _ = journal(state, portfolio_id, client_id=client_id, limit=1)
        if not entries:
            raise NotFoundError(f"order {client_id!r} not found")
        entry = JournalEntryView.of(entries[0])
        price_views(self._context, [entry], portfolio_id=portfolio_id)
        return entry

    def add_note(self, who: Who, client_id: str, request: NoteRequest) -> JournalNoteView:
        """Add a note to one of the caller's orders."""
        scope = _scope(who)
        _check_write(who)
        with self._context.state() as state:
            portfolio_id = self._order_portfolio(state, scope, client_id)
            try:
                with state.transaction():
                    note = add_note(
                        state, client_id, portfolio_id, author=scope.actor, note=request.note
                    )
                    AuditLog(state).record(
                        scope.actor,
                        "journal.note.add",
                        "journal_note",
                        str(note.id),
                        portfolio_id=portfolio_id,
                        details={
                            "client_id": client_id,
                            "old": None,
                            "new": {"note_chars": text_length(note.note)},
                        },
                    )
            except JournalError as exc:
                raise NotFoundError(str(exc)) from None
            except ValueError as exc:
                raise ValidationError(str(exc)) from None
        return JournalNoteView.of(note)

    def update_note(self, who: Who, note_id: int, request: NoteRequest) -> JournalNoteView:
        """Replace the text of a note the caller wrote."""
        scope = _scope(who)
        _check_write(who)
        with self._context.state() as state:
            rows = state.sql("SELECT portfolio_id, note FROM journal_notes WHERE id = ?", [note_id])
            if not rows:
                raise NotFoundError(f"note {note_id} not found")
            portfolio_id = self._owned(state, scope, rows[0]["portfolio_id"], f"note {note_id}")
            try:
                with state.transaction():
                    note = update_note(
                        state, note_id, portfolio_id, author=scope.actor, note=request.note
                    )
                    AuditLog(state).record(
                        scope.actor,
                        "journal.note.edit",
                        "journal_note",
                        str(note_id),
                        portfolio_id=portfolio_id,
                        details={
                            "old": {"note_chars": text_length(rows[0]["note"])},
                            "new": {"note_chars": text_length(note.note)},
                        },
                    )
            except JournalError as exc:
                raise NotFoundError(str(exc)) from None
            except ValueError as exc:
                raise ValidationError(str(exc)) from None
        return JournalNoteView.of(note)

    def note_history(self, who: Who, note_id: int) -> list[JournalNoteVersionView]:
        """Every saved text of a note on one of the caller's orders, newest
        first (REQ-BOOKS-TCA-12)."""
        scope = _scope(who)
        if isinstance(who, Principal):
            require(who, Permission.READ)
        with self._context.state() as state:
            rows = state.sql("SELECT portfolio_id FROM journal_notes WHERE id = ?", [note_id])
            if not rows:
                raise NotFoundError(f"note {note_id} not found")
            portfolio_id = self._owned(state, scope, rows[0]["portfolio_id"], f"note {note_id}")
            return [
                JournalNoteVersionView.of(v) for v in note_history(state, note_id, portfolio_id)
            ]

    # ---- helpers -------------------------------------------------------------------

    def _order_portfolio(self, state: SqliteState, scope: Scope, client_id: str) -> str:
        rows = state.sql("SELECT portfolio_id FROM orders WHERE client_id = ?", [client_id])
        if not rows or rows[0]["portfolio_id"] is None:
            raise NotFoundError(f"order {client_id!r} not found")
        return self._owned(state, scope, rows[0]["portfolio_id"], f"order {client_id!r}")

    @staticmethod
    def _owned(state: SqliteState, scope: Scope, portfolio_id: str, what: str) -> str:
        try:
            return owned_portfolio(state, scope, portfolio_id).id
        except NotFound:
            raise NotFoundError(f"{what} not found") from None


def _moment(text: str) -> datetime:
    at = datetime.fromisoformat(text)
    return at.replace(tzinfo=UTC) if at.tzinfo is None else at
