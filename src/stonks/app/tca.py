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

from datetime import UTC, date, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from stonks.accounts import NotFound, Role, Scope, owned_portfolio
from stonks.accounts.audit import AuditLog, text_length
from stonks.app.context import AppContext
from stonks.app.errors import NotFoundError, ValidationError
from stonks.app.pagination import Page
from stonks.app.price_currency import Priced, price_views
from stonks.app.serialize import UtcText
from stonks.app.strategy_names import StrategyNamed
from stonks.auth.errors import PermissionDenied
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.production.tca import (
    GROUP_BYS,
    GroupBy,
    JournalEntry,
    JournalError,
    JournalNote,
    Shortfall,
    ShortfallMissing,
    TcaGroup,
    add_note,
    count_without_decision,
    journal,
    load_order_tca,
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
    is_cost: float | None
    opportunity_cost: float | None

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

    @classmethod
    def of(cls, n: JournalNote) -> JournalNoteView:
        return cls(**n.__dict__)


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
    filled_notional: float | None
    is_cost: float | None
    opportunity_cost: float | None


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
            )
            left_out = count_without_decision(
                state,
                portfolio_id,
                since=since,
                until=until,
                strategy_id=strategy_id,
                ticker=ticker,
            )
            found = state.sql("SELECT base_currency FROM portfolios WHERE id = ?", [portfolio_id])
        base = str(found[0]["base_currency"]).upper() if found else "USD"
        money, missing, stale_rate = self._in_base(rows, by, base)
        return TcaSummaryView(
            portfolio_id=portfolio_id,
            by=by,
            since=since,
            until=until,
            groups=[TcaGroupView.of(g) for g in summarize(rows, by)],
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
        from stonks.fx import FxRates, load_fx_rates, stale_rate_day
        from stonks.production.tca import group_key

        tickers = sorted({r.ticker for r in rows})
        currencies: dict[str, str] = {}
        fx = FxRates([])
        if tickers:
            with self._context.lake() as lake:
                df = lake.sql(
                    "SELECT id, currency FROM instruments WHERE id = ANY(?)"
                    " AND currency IS NOT NULL",
                    [tickers],
                )
                currencies = {str(i): str(c) for i, c in zip(df["id"], df["currency"], strict=True)}
                if any(c != base for c in currencies.values()):
                    fx = load_fx_rates(lake, {*currencies.values(), base})
        sums: dict[str, list[float | None]] = {}
        missing: set[str] = set()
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
            ccy = currencies.get(row.ticker, base)
            day = row.decided_at.date() if row.decided_at is not None else datetime.now(UTC).date()
            rate = 1.0 if ccy == base else fx.rate(ccy, base, day)
            used.append((fx.rate_day(ccy, base, day), day))
            if rate is None:
                missing.add(ccy)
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
        return views, sorted(missing), stale_rate_day(used)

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
