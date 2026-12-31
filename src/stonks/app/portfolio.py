"""PortfolioService — the book as of the latest tick, valued at the latest
stored closes, plus snapshot history.

Every read is of one portfolio the caller owns: :meth:`PortfolioService.resolve`
turns a principal and an optional ``portfolio_id`` into that id (404 for a
portfolio that isn't yours, admins included). Admins get
:meth:`PortfolioService.totals`, sums across every book, never holdings."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, computed_field

from stonks.accounts import AccountsError, AuditLog, NotFound, PortfolioRepository, owned_portfolio
from stonks.accounts import Portfolio as AccountPortfolio
from stonks.accounts.models import DEFAULT_PORTFOLIO_ID
from stonks.app.book_stamp import BookStamped
from stonks.app.context import AppContext
from stonks.app.cost_basis import FillLot, SplitEvent, average_costs
from stonks.app.errors import ConflictError, NotFoundError, ValidationError
from stonks.app.option_marks import option_marks
from stonks.app.pagination import Page
from stonks.app.price_currency import BOOK_CURRENCY, book_currency
from stonks.app.reasons import Reason
from stonks.app.serialize import UtcDatetime, UtcText, finite
from stonks.app.strategy_names import strategy_names
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.connections.models import ConnectionRecord
from stonks.connections.settings import ConnectionsConfig
from stonks.connections.sync_state import SyncState, sync_freshness
from stonks.core.clock import SYSTEM_CLOCK
from stonks.core.instruments import InstrumentBook
from stonks.core.options import is_option_id
from stonks.execution.drift import fractions_below_one
from stonks.fx.units import MoneyUnits, instrument_currencies, latest_marks, money_units
from stonks.insights.flows import flows_or_missing, lake_fx_loader
from stonks.insights.labels import return_label
from stonks.insights.returns import Flow, twr, unconfirmed
from stonks.logging import get_logger
from stonks.options.live.events import settled_fills
from stonks.production.ledger import ledger_filter
from stonks.production.live.practice import own_fills
from stonks.production.live.stages import (
    DEFAULT_STAGE,
    STAGES,
    LiveStage,
    stages_enabled,
    trades_real_money,
)
from stonks.production.live.stamp import BookStamps
from stonks.production.live.stop_support import stop_note
from stonks.production.not_trading import (
    NotTradingReason,
    fetched_every_evening,
    find_not_trading,
)
from stonks.production.pnl import day_change, load_pnl, old_price_day, stale_as_of
from stonks.store.fills import AS_TRADED
from stonks.store.lake import DuckDBLake

_log = get_logger("stonks.app.portfolio")

#: Reporting currency when the held instruments don't agree on one (or the
#: book is empty, or the lake has no currency for them).
DEFAULT_CURRENCY = "USD"


class PositionView(BaseModel):
    ticker: str
    quantity: float
    price: float | None
    price_date: date | None
    market_value: float | None
    weight: float | None = Field(
        description="market_value_base over the book's value in its base currency (cash plus "
        "every holding with a price and an FX rate); null for a holding without either."
    )
    multiplier: float = Field(
        default=1.0,
        description="Units per contract: 1 for a stock, 100 for a standard option. price and "
        "avg_cost are per unit; market_value, cost_basis and unrealized_pnl count it.",
    )
    currency: str | None = Field(
        default=None, description="The instrument's trading currency; null when unknown."
    )
    avg_cost: float | None = Field(
        default=None,
        description="Average cost per share from the fill history (weighted average, fees "
        "included); null when the ledger has no fills for the position.",
    )
    cost_basis: float | None = Field(default=None, description="avg_cost * quantity * multiplier.")
    unrealized_pnl: float | None = Field(
        default=None,
        description="(price - avg_cost) * quantity * multiplier at the latest stored close "
        "(an option's latest quote mark).",
    )
    unrealized_pnl_pct: float | None = Field(
        default=None, description="unrealized_pnl / |cost_basis| (0.05 = +5%)."
    )
    market_value_base: float | None = Field(
        default=None,
        description="market_value in the portfolio's base currency, at the FX rate of the "
        "price date; null when unpriced or no FX rate is stored.",
    )
    not_trading: NotTradingReason | None = Field(
        default=None,
        description="Set when the name no longer trades (delisted, taken over or suspended): "
        "it is valued at its last price, from price_date.",
    )
    sell_at_broker: float | None = Field(
        default=None,
        description="The part below one share that Stonks cannot sell, because the broker's API "
        "takes whole shares only. Sell it at the broker (REQ-LEAD-BUY-10). Null: none.",
    )


class PortfolioView(BookStamped):
    #: When the underlying snapshot was taken; ``None`` before the first tick
    #: (the book is then the configured initial cash).
    taken_at: UtcDatetime | None
    tick_id: str | None
    cash: float
    positions: list[PositionView]
    positions_value: float
    total_value: float
    #: Total value recorded at snapshot time (valued at that tick's prices).
    snapshot_total_value: float | None
    currency: str = Field(
        default=DEFAULT_CURRENCY,
        description="Reporting currency: the currency every held instrument shares, else the "
        "portfolio's base currency (also for an empty book; an instrument with an unknown "
        "currency counts as the base currency). Amounts are not FX-converted.",
    )
    cost_basis: float = Field(
        default=0.0, description="Sum of the positions' cost_basis (positions with a known cost)."
    )
    unrealized_pnl: float = Field(
        default=0.0, description="Sum of the positions' unrealized_pnl (priced, known cost)."
    )
    base_currency: str | None = Field(
        default=None, description="The portfolio's base (reporting) currency."
    )
    positions_value_base: float | None = Field(
        default=None,
        description="positions_value in the base currency; null when a held currency has no FX "
        "rate (see fx_missing).",
    )
    total_value_base: float | None = Field(
        default=None,
        description="Cash (kept in the base currency) plus positions_value_base; null when a "
        "held currency has no FX rate.",
    )
    fx_missing: list[str] = Field(
        default_factory=list,
        description="Held currencies with no stored FX rate to the base currency.",
    )
    fx_stale_day: date | None = Field(
        default=None,
        description="The oldest exchange rate day behind the base amounts that is more than 5 "
        "business days older than the price it converts; null when every rate is fresh "
        "(REQ-BOOKS-FX-9).",
    )

    @computed_field(
        description="The latest price day behind the positions; null when none is priced "
        "(REQ-API-CORE-18)."
    )
    @property
    def data_as_of(self) -> date | None:
        days = [p.price_date for p in self.positions if p.price_date is not None]
        return max(days) if days else None


class SnapshotView(BookStamped):
    id: int
    tick_id: str | None
    taken_at: UtcDatetime
    as_of: date | None = Field(
        default=None, description="The trading day the snapshot is for (null on old rows)."
    )
    cash: float
    positions: dict[str, float]
    total_value: float
    currency: str | None = Field(default=None, description=BOOK_CURRENCY)


class DayChangeView(BaseModel):
    """A book's headline value and change on its latest day. ``/api/pnl``
    and ``/api/insights`` both carry it from
    :func:`stonks.production.pnl.day_change`, so every page shows the same
    number: format ``change_pct`` with one formatter everywhere."""

    day: date = Field(description="The trading day of the latest snapshot.")
    previous_day: date | None = Field(
        description="The day the change is measured from (null with one day of history or "
        "across a gap longer than a long weekend)."
    )
    value: float = Field(description="The book's value at the latest snapshot.")
    change: float | None = Field(
        description="What the book made since previous_day, deposits and withdrawals taken out: "
        "new money is never a gain. Null also when one of them has no exchange rate."
    )
    change_pct: float | None = Field(
        description="The time-weighted return behind change (0.01 = +1%)."
    )
    net_flows: float = Field(
        default=0.0,
        description="Deposits less withdrawals since previous_day. In value, not in change.",
    )
    currency: str | None = Field(default=None, description=BOOK_CURRENCY)
    stale: bool = Field(
        default=False,
        description="The newest price behind the figure (``day``) is older than one trading "
        "day (REQ-PORT-PNL-13).",
    )
    prices_from: date | None = Field(
        default=None,
        description="The day of the oldest price behind the figure: ``day``, or an earlier one "
        "while a position has no newer price (REQ-DATA-LOSS-4).",
    )

    @classmethod
    def of(
        cls,
        rows: Sequence[Any],
        flows: Sequence[Flow] | None,
        *,
        tickers: Iterable[str],
        today: date | None = None,
        old_prices: date | None = None,
        currency: str | None = None,
    ) -> DayChangeView | None:
        """From ``load_pnl`` rows (``None`` without rows) and the book's
        deposits and withdrawals (``None`` when one has no exchange rate).
        ``tickers``: what the book holds, whose exchanges say which days
        traded. ``today``: the
        day staleness is judged on (default: today in UTC). ``old_prices``:
        :func:`stonks.production.pnl.old_price_day` of the book.
        ``currency``: :func:`stonks.app.price_currency.book_currency`."""
        found = day_change(rows, flows)
        if found is None:
            return None
        return cls(
            day=found.day,
            previous_day=found.previous_day,
            value=float(found.value),
            change=finite(found.change),
            change_pct=finite(found.change_pct),
            net_flows=found.net_flows,
            currency=currency,
            stale=old_prices is not None
            or stale_as_of(found.day, today or SYSTEM_CLOCK.now().date(), tickers),
            prices_from=min(found.day, old_prices) if old_prices else found.day,
        )


class LastRunTotalsView(BaseModel):
    """Counts of one trading run over every book, for admins only."""

    tick_id: str
    status: str
    finished_at: UtcText | None
    orders_placed: int | None = Field(description="Null when the totals are suppressed.")
    fills: int | None = Field(description="Null when the totals are suppressed.")


class TotalsSplitView(BaseModel):
    """Paper books or real-money books alone, in the totals currency."""

    portfolios: int = Field(description="Books in this group (with a rate to convert).")
    cash: float = Field(description="In the `currency` of the answer.")
    total_value: float = Field(description="In the `currency` of the answer.")


class PortfolioTotalsView(BaseModel):
    """Sums over every active portfolio's latest snapshot, for admins. No
    tickers and no per-person numbers (decision 2026-09-26). Every book is
    converted to ``currency`` (EUR) at the latest FX rate, and paper and
    real-money books are summed apart and never added together: each sum
    names its kind (REQ-ACCT-TEN-6, REQ-BOOKS-X-11, REQ-PORT-PNL-14)."""

    portfolios: int = Field(description="Active portfolios with at least one snapshot.")
    owners: int = Field(description="People who own those portfolios.")
    currency: str = Field(default="EUR", description="The currency of every sum.")
    paper: TotalsSplitView = Field(
        default_factory=lambda: TotalsSplitView(portfolios=0, cash=0.0, total_value=0.0),
        description="Paper books only (simulated or broker paper).",
    )
    live: TotalsSplitView = Field(
        default_factory=lambda: TotalsSplitView(portfolios=0, cash=0.0, total_value=0.0),
        description="Real-money books only.",
    )
    fx_missing: list[str] = Field(
        default_factory=list,
        description="Book currencies with no FX rate to the totals currency: left out.",
    )
    fx_date: date | None = Field(
        default=None,
        description="The day the FX rates were read for: each book is converted at the"
        " latest rate on or before it (REQ-PORT-PNL-18).",
    )
    fx_stale_day: date | None = Field(
        default=None,
        description="The oldest exchange rate day behind the sums that is more than 5 business "
        "days old; null when every rate is fresh (REQ-BOOKS-FX-9).",
    )
    suppressed: bool = Field(
        default=False,
        description="True when too few other people own books for the sums to hide anyone's "
        "numbers: the paper and live sums then read 0.",
    )
    last_run: LastRunTotalsView | None = Field(
        default=None,
        description="The latest finished trading run's order and fill counts across every "
        "book (null before the first run). Traders see only their own books' counts on "
        "the runs list; this is the one place with the whole run.",
    )


#: Fewest owners besides the viewing admin before money totals are shown,
#: so no sum reveals one person's numbers (BE-43).
TOTALS_MIN_OWNERS = 3

#: Active books with at least one snapshot. A broker book's paper account
#: (``paper_of``) is the same person's book, so it is left out.
TOTALS_PORTFOLIOS_SQL = (
    "SELECT p.id, p.owner_id FROM portfolios p WHERE p.status = 'active' AND p.paper_of IS NULL"
    " AND EXISTS (SELECT 1 FROM portfolio_snapshots s WHERE s.portfolio_id = p.id)"
    " ORDER BY p.id"
)


def _last_run(row: Any, hidden: bool) -> LastRunTotalsView:
    """The run's whole-tick counts (``None`` each while ``hidden``)."""
    summary = json.loads(row["summary_json"]) if row["summary_json"] else {}

    def count(key: str) -> int | None:
        value = summary.get(key)
        return None if hidden or value is None else int(value)

    return LastRunTotalsView(
        tick_id=row["id"],
        status=row["status"],
        finished_at=row["finished_at"],
        orders_placed=count("orders_placed"),
        fills=count("fills"),
    )


def totals_suppressed(owner_ids: set[str], viewer_id: str) -> bool:
    """Whether money totals over books owned by ``owner_ids`` would expose
    someone other than the viewer: fewer than :data:`TOTALS_MIN_OWNERS`
    other owners (books that are all the viewer's own are always shown)."""
    others = owner_ids - {viewer_id}
    return 0 < len(others) < TOTALS_MIN_OWNERS


Trading = Literal["paper", "live"]
BrokerKind = Literal["simulated", "alpaca", "ibkr", "connection"]

PortfolioName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)
]


class PortfolioCreate(BaseModel):
    """A new paper portfolio of yours (simulated fills on the Stonks ledger).
    Broker portfolios come from linking a broker connection."""

    model_config = ConfigDict(extra="forbid")

    name: PortfolioName
    initial_cash: float | None = Field(
        default=None, gt=0, le=1e12, description="Starting cash. Default: the configured amount."
    )
    base_currency: str = Field(default="USD", pattern=r"^[A-Z]{3}$")


class PortfolioRename(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: PortfolioName


class PortfolioStatusUpdate(BaseModel):
    """Pause, resume or archive one of your portfolios (REQ-ACCT-PF-5)."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["active", "paused", "archived"] = Field(
        description="active: trades. paused: trades nothing, syncs and values go on. "
        "archived: as paused, and read-only until it is active again."
    )
    reason: Reason


class TradingModeView(BookStamped):
    """Whether a portfolio trades paper or live money, and through what."""

    portfolio_id: str
    name: str
    trading: Trading = Field(
        description="paper: simulated fills or a paper broker account. live: real money."
    )
    live_stage: LiveStage = Field(
        default="sim_paper",
        description="Where the portfolio stands on the way to real money. A broker portfolio "
        "trades real money only at live_small or live_scale.",
    )
    broker: BrokerKind = Field(
        description="simulated (the Stonks ledger), alpaca (the configured account, default "
        "portfolio only), ibkr (the IB Gateway that serves the default portfolio) or "
        "connection (a linked broker account, synced read-only)."
    )
    detail: str
    is_default: bool = Field(
        default=False, description="The portfolio reads use when no portfolio_id is sent."
    )
    last_sync_at: UtcText | None = Field(
        default=None,
        description="When its broker connection last synced. Null: no connection.",
    )
    last_sync_status: Literal["ok", "partial", "error"] | None = Field(
        default=None, description="How that sync ended. Null: no connection or no sync yet."
    )


class BrokerSyncView(BaseModel):
    """How fresh the broker connection a portfolio reads is
    (REQ-EXEC-CONN-12)."""

    connection_id: str
    provider: str
    state: SyncState
    last_sync_at: UtcDatetime | None = None
    #: Why the last sync failed, in plain words (``error`` only).
    reason: str | None = None
    #: The next automatic try, null when a person must act first.
    next_sync_at: UtcDatetime | None = None


class PortfolioSummaryView(BookStamped):
    id: str
    name: str
    kind: Literal["simulated", "broker"]
    status: Literal["active", "paused", "archived"]
    base_currency: str
    initial_cash: float | None
    broker_connection_id: str | None
    stop_note: str | None = Field(
        default=None,
        description="Why no stop can wait at this portfolio's broker, in one sentence that names "
        "it (eToro, Alpaca); null where one can, and for a paper portfolio.",
    )
    broker_sync: BrokerSyncView | None = Field(
        default=None,
        description="How fresh the broker connection it reads is; null without a connection.",
    )
    trading: Trading
    #: Where the portfolio stands on the way to real money (``sim_paper``, ``gateway_readonly``,
    #: ``broker_paper`` or ``exchange_practice``, ``live_small``, ``live_scale``).
    live_stage: LiveStage = "sim_paper"
    created_at: UtcDatetime
    #: The portfolio reads use when no ``portfolio_id`` is sent.
    is_default: bool = False
    value: float | None = Field(
        default=None,
        description="The book's value at its latest snapshot, in base_currency; null before "
        "the first snapshot.",
    )
    cash: float | None = Field(
        default=None, description="Cash at the latest snapshot; null before the first snapshot."
    )
    holdings: int | None = Field(
        default=None,
        description="Open positions at the latest snapshot; null before the first snapshot.",
    )
    day_change_pct: float | None = Field(
        default=None,
        description="Change on the latest trading day (0.01 = +1%), the same figure as the "
        "Portfolio page's day change; null with one day of history.",
    )
    stale: bool = Field(
        default=False, description="The value rests on a price older than one trading day."
    )
    prices_from: date | None = Field(
        default=None,
        description="The day of the oldest price behind value (REQ-DATA-LOSS-4); null before "
        "the first snapshot.",
    )
    total_return: float | None = Field(
        default=None,
        description="Time-weighted return since the first snapshot (0.05 = +5%), deposits and "
        "withdrawals taken out; null with one day of history or a flow with no FX rate.",
    )
    total_return_not_final: bool = Field(
        default=False,
        description="total_return can still change: cash went up at the broker and is not "
        "confirmed as a deposit (REQ-LEAD-CASH-5).",
    )
    total_return_label: str | None = Field(
        default=None,
        description="What total_return is and the dates it covers: 'TWR 2026-01-02 to 2026-07-02' "
        "(REQ-BOOKS-PNL-10).",
    )
    following: list[str] = Field(
        default_factory=list,
        description="Names of the strategies the book follows (enabled follows that trade it).",
    )


class ConstructionKnobView(BaseModel):
    name: str
    value: Any = None
    #: The value the run before used (null without a run before).
    previous: Any = None
    changed: bool = False


class ConstructionView(BaseModel):
    """How the latest trading run built the portfolio: the constructor, every
    knob value, and the knobs that changed since the run before with old
    and new value (REQ-PORT-CON-16). ``recorded`` is false until a run
    recorded one."""

    portfolio_id: str
    recorded: bool
    tick_id: str | None = None
    as_of: date | None = None
    method: str | None = None
    knobs: list[ConstructionKnobView] = []
    previous_tick_id: str | None = None
    previous_as_of: date | None = None
    method_changed: bool = False


@dataclass(frozen=True)
class HeldMarks:
    """What values a set of holdings, by ticker."""

    #: The latest price in the major currency unit and its day.
    closes: dict[str, tuple[float, date]]
    #: The ISO code of that price.
    currencies: dict[str, str]
    #: Units per contract, options only.
    multipliers: dict[str, float]


class PortfolioService:
    def __init__(self, context: AppContext) -> None:
        self._ctx = context

    def construction(self, portfolio_id: str) -> ConstructionView:
        """The latest run's construction of ``portfolio_id`` against the run
        before. Callers resolve ``portfolio_id`` first."""
        from stonks.production.portfolio_runs import construction_record

        with self._ctx.state() as state:
            found = construction_record(state, portfolio_id)
        if found is None:
            return ConstructionView(portfolio_id=portfolio_id, recorded=False)
        return ConstructionView(
            portfolio_id=portfolio_id,
            recorded=True,
            tick_id=found.tick_id,
            as_of=found.as_of,
            method=found.method,
            knobs=[
                ConstructionKnobView(
                    name=k.name, value=k.value, previous=k.previous, changed=k.changed
                )
                for k in found.knobs
            ],
            previous_tick_id=found.previous_tick_id,
            previous_as_of=found.previous_as_of,
            method_changed=found.method_changed,
        )

    def resolve(self, principal: Principal, portfolio_id: str | None = None) -> str:
        """The portfolio a read is about. ``portfolio_id`` must be the
        caller's (``NotFoundError`` otherwise, so ids don't leak). Without
        one: the default portfolio when the caller owns it, else their
        oldest open one. A service principal reads any book."""
        require(principal, Permission.READ)
        scope = principal.scope
        with self._ctx.state() as state:
            if portfolio_id is not None:
                try:
                    return owned_portfolio(state, scope, portfolio_id).id
                except NotFound as exc:
                    raise NotFoundError(str(exc)) from None
            if scope.is_service:
                return DEFAULT_PORTFOLIO_ID
            rows = state.sql(
                "SELECT p.id FROM portfolios p JOIN users u ON u.id = p.owner_id"
                " WHERE p.owner_id = ? AND u.status = 'active' AND p.status != 'archived'"
                " ORDER BY p.id != ?, p.created_at, p.id LIMIT 1",
                [scope.user_id, DEFAULT_PORTFOLIO_ID],
            )
        if not rows:
            raise NotFoundError("you have no portfolio yet")
        return rows[0]["id"]

    def list_mine(self, principal: Principal) -> list[PortfolioSummaryView]:
        """Your portfolios, oldest first (admins too: never other people's)."""
        require(principal, Permission.READ)
        with self._ctx.state() as state:
            books = PortfolioRepository(state).list(principal.scope)
            stages = _stages(state, books)
            figures = {p.id: self._figures(state, p.id) for p in books}
            following = _following(state, [p.id for p in books])
            synced = _broker_syncs(state, books)
            modes = {m.portfolio_id: m for m in self._modes(state, books, stages)}
            stop_notes = {p.id: stop_note(state, self._ctx.settings, p.id) for p in books}
        default_id = _default_book(books)
        return [
            PortfolioSummaryView(
                id=p.id,
                name=p.name,
                kind=p.kind,
                status=p.status,
                base_currency=p.base_currency,
                initial_cash=p.initial_cash,
                broker_connection_id=p.broker_connection_id,
                stop_note=stop_notes[p.id],
                broker_sync=synced.get(p.broker_connection_id or ""),
                trading=modes[p.id].trading,
                live_stage=modes[p.id].live_stage,
                mode=modes[p.id].mode,
                live=modes[p.id].live,
                created_at=datetime.fromisoformat(p.created_at),
                is_default=p.id == default_id,
                following=following.get(p.id, []),
                **figures[p.id],
            )
            for p in books
        ]

    def _figures(self, state: Any, portfolio_id: str) -> dict[str, Any]:
        """The headline figures of one book from its snapshots (none before
        the first): no lake reads, so the list stays cheap."""
        where, params = ledger_filter(state, "portfolio_snapshots", portfolio_id)
        rows = state.sql(
            f"SELECT cash, positions_json, total_value FROM portfolio_snapshots WHERE {where}"
            " ORDER BY id DESC LIMIT 1",
            params,
        )
        if not rows:
            return {}
        latest = rows[0]
        held = json.loads(latest["positions_json"] or "{}")
        daily = load_pnl(state, portfolio_id=portfolio_id)
        flows, missing = flows_or_missing(
            state, portfolio_id, fx_loader=lake_fx_loader(self._ctx.lake)
        )
        headline = DayChangeView.of(
            daily,
            None if missing else flows or [],
            tickers=[t for t, q in held.items() if q],
            old_prices=old_price_day(state, portfolio_id, SYSTEM_CLOCK.now()),
        )
        points = [(r.day, r.total_value) for r in daily]
        total = None if missing else finite(twr(points, flows or []))
        return {
            "value": float(latest["total_value"]),
            "cash": float(latest["cash"]),
            "holdings": sum(1 for q in held.values() if abs(float(q)) > 1e-12),
            "day_change_pct": headline.change_pct if headline else None,
            "stale": headline.stale if headline else False,
            "prices_from": headline.prices_from if headline else None,
            "total_return": total,
            "total_return_not_final": total is not None and bool(unconfirmed(points, flows or [])),
            "total_return_label": None
            if total is None
            else return_label("TWR", points[0][0], points[-1][0]),
        }

    def create(self, principal: Principal, body: PortfolioCreate) -> PortfolioSummaryView:
        """Open a new paper portfolio owned by the caller. Any role may:
        a simulated book moves no money (open sign-up, viewers paper trade)."""
        require(principal, Permission.PAPER_MANAGE)
        from stonks.quotas.service import quotas_for

        # Every book runs in the daily tick (security review M5).
        quotas_for(self._ctx).check(principal.user_id, "portfolios_active")
        with self._ctx.state() as state:
            try:
                made = PortfolioRepository(state).create(
                    principal.scope,
                    name=body.name,
                    base_currency=body.base_currency,
                    initial_cash=body.initial_cash,
                )
            except AccountsError as exc:
                raise ValidationError(str(exc)) from None
        return self._summary(principal, made.id)

    def rename(
        self, principal: Principal, portfolio_id: str, body: PortfolioRename
    ) -> PortfolioSummaryView:
        """Rename one of your portfolios (404 when it isn't yours). A
        broker portfolio needs ``portfolio.manage`` (the trader role)."""
        require(principal, Permission.PAPER_MANAGE)
        with self._ctx.state() as state:
            try:
                book = PortfolioRepository(state).get(principal.scope, portfolio_id)
            except NotFound as exc:
                raise NotFoundError(str(exc)) from None
            if book.kind == "broker":
                require(principal, Permission.PORTFOLIO_MANAGE)
            try:
                PortfolioRepository(state).rename(principal.scope, portfolio_id, body.name)
            except NotFound as exc:
                raise NotFoundError(str(exc)) from None
            except AccountsError as exc:  # an archived book is read-only
                raise ConflictError(str(exc)) from None
        return self._summary(principal, portfolio_id)

    def set_status(
        self, principal: Principal, portfolio_id: str, body: PortfolioStatusUpdate
    ) -> PortfolioSummaryView:
        """Pause, resume or archive one of your portfolios (REQ-ACCT-PF-5).
        A paused book trades nothing while its syncs and values go on, an
        archived one is read-only. Leaving active pauses its approve and
        auto follows, and a resume never restarts them by itself. The reason
        goes to the audit log. A broker portfolio needs the trader role, and
        opening an archived book again counts against the portfolio quota."""
        require(principal, Permission.PAPER_MANAGE)
        with self._ctx.state() as state:
            try:
                book = PortfolioRepository(state).get(principal.scope, portfolio_id)
            except NotFound as exc:
                raise NotFoundError(str(exc)) from None
        if book.kind == "broker":
            require(principal, Permission.PORTFOLIO_MANAGE)
        if book.status == "archived" and body.status != "archived":
            from stonks.quotas.service import quotas_for

            quotas_for(self._ctx).check(principal.user_id, "portfolios_active")
        with self._ctx.state() as state:
            try:
                PortfolioRepository(state).set_status(
                    principal.scope, portfolio_id, body.status, reason=body.reason
                )
            except NotFound as exc:
                raise NotFoundError(str(exc)) from None
            except AccountsError as exc:  # an archive with business still open
                raise ConflictError(str(exc)) from None
        return self._summary(principal, portfolio_id)

    def close(self, principal: Principal, portfolio_id: str) -> None:
        """Archive one of your portfolios (REQ-API-WRITE-8). Nothing is
        erased: the ledger is the record for tax and the audit log. A
        portfolio already archived is left as it is, so a second delete
        succeeds too. ``ConflictError`` while business is open (REQ-EXEC-X-11)
        and for the default portfolio, which promotions follow."""
        require(principal, Permission.PAPER_MANAGE)
        from stonks.accounts.portfolios import ArchiveRefused

        with self._ctx.state() as state:
            repo = PortfolioRepository(state)
            try:
                book = repo.get(principal.scope, portfolio_id)
            except NotFound as exc:
                raise NotFoundError(str(exc)) from None
            if book.kind == "broker":
                require(principal, Permission.PORTFOLIO_MANAGE)
            if book.status == "archived":
                return
            if book.id == DEFAULT_PORTFOLIO_ID:
                raise ConflictError("the default portfolio cannot be closed")
            try:
                repo.set_status(principal.scope, portfolio_id, "archived")
            except NotFound as exc:
                raise NotFoundError(str(exc)) from None
            except ArchiveRefused as exc:
                raise ConflictError(str(exc)) from None

    def _summary(self, principal: Principal, portfolio_id: str) -> PortfolioSummaryView:
        for view in self.list_mine(principal):
            if view.id == portfolio_id:
                return view
        raise NotFoundError(f"portfolio {portfolio_id} not found")

    def trading_modes(self, principal: Principal) -> list[TradingModeView]:
        """For each of your portfolios: paper or live, and the broker."""
        require(principal, Permission.READ)
        with self._ctx.state() as state:
            books = PortfolioRepository(state).list(principal.scope)
            stages = _stages(state, books)
            return self._modes(state, books, stages)

    def _modes(
        self, state: Any, books: list[AccountPortfolio], stages: dict[str, LiveStage]
    ) -> list[TradingModeView]:
        out: list[TradingModeView] = []
        stamps = BookStamps(state, self._ctx.settings)
        default_id = _default_book(books)
        syncs = _last_syncs(state, [p.broker_connection_id for p in books])
        for p in books:
            stage = stages.get(p.id, DEFAULT_STAGE)
            trading, broker, detail = trading_of(self._ctx.settings, p.id, p.kind, stage)
            out.append(
                TradingModeView(
                    portfolio_id=p.id,
                    name=p.name,
                    trading=trading,
                    live_stage=stage,
                    broker=broker,
                    detail=detail,
                    is_default=p.id == default_id,
                    **syncs.get(p.broker_connection_id or "", {}),
                    **stamps.get(p.id).fields(),
                )
            )
        return out

    def book_trading(self, state: Any, portfolio_ids: Sequence[str]) -> dict[str, Trading]:
        """Paper or live per portfolio, by the same answer as the trading
        modes (the stage for a broker book, the broker for the default)."""
        if not portfolio_ids:
            return {}
        marks = ", ".join("?" * len(portfolio_ids))
        rows = state.sql(
            f"SELECT id, kind FROM portfolios WHERE id IN ({marks})", list(portfolio_ids)
        )
        stages = _stage_rows(state, list(portfolio_ids))
        return {
            r["id"]: trading_of(self._ctx.settings, r["id"], r["kind"], stages.get(r["id"]))[0]
            for r in rows
        }

    def totals(self, principal: Principal, *, ip: str | None = None) -> PortfolioTotalsView:
        """Cash and value of every active portfolio, each converted to the
        totals currency, with paper and real-money books apart (admins).
        Every read is audited (REQ-ACCT-TEN-7)."""
        require(principal, Permission.PORTFOLIO_TOTALS)
        with self._ctx.state() as state:
            books = state.sql(TOTALS_PORTFOLIOS_SQL)
            snaps = state.sql(
                """
                SELECT p.id, upper(COALESCE(p.base_currency, 'USD')) AS currency,
                       s.cash, s.total_value
                  FROM portfolios p
                  JOIN portfolio_snapshots s ON s.id = (
                        SELECT MAX(id) FROM portfolio_snapshots WHERE portfolio_id = p.id)
                 WHERE p.status = 'active' AND p.paper_of IS NULL
                """
            )
            trading = self.book_trading(state, [r["id"] for r in snaps])
            runs = state.sql(
                "SELECT id, status, finished_at, summary_json FROM tick_runs"
                " WHERE finished_at IS NOT NULL ORDER BY finished_at DESC, rowid DESC LIMIT 1"
            )
            AuditLog(state).record_admin_read(
                principal.actor, "totals", target_kind="portfolio", ip=ip
            )
        owners = {str(r["owner_id"]) for r in books}
        hidden = totals_suppressed(owners, principal.user_id)
        split = self.split_totals(
            [
                BookMoney(
                    trading=trading.get(r["id"], "paper"),
                    currency=r["currency"],
                    cash=float(r["cash"] or 0.0),
                    total_value=float(r["total_value"] or 0.0),
                )
                for r in ([] if hidden else snaps)
            ]
        )
        return PortfolioTotalsView(
            portfolios=len(books),
            owners=len(owners),
            currency=split.currency,
            paper=split.paper,
            live=split.live,
            fx_missing=split.fx_missing,
            fx_date=split.fx_date,
            fx_stale_day=split.fx_stale_day,
            suppressed=hidden,
            last_run=_last_run(runs[0], hidden) if runs else None,
        )

    def split_totals(self, books: Sequence[BookMoney]) -> SplitTotals:
        """Sum ``books`` into paper and live, each book converted to the
        totals currency at the latest rate. A book whose currency has no
        rate is left out and its currency named."""
        target = self._ctx.settings.accounts.totals_currency
        currencies = {b.currency for b in books} - {target}
        fx = None
        if currencies:
            from stonks.fx import RatesUsed, load_fx_rates

            with self._ctx.lake() as lake:
                fx = RatesUsed(load_fx_rates(lake, {*currencies, target}))
        today = datetime.now(UTC).date()
        sums: dict[str, list[float]] = {"paper": [0, 0.0, 0.0], "live": [0, 0.0, 0.0]}
        rates = {target: 1.0}
        for code in currencies:
            rate = fx.convert(1.0, code, target, today) if fx else None
            if rate is not None:
                rates[code] = rate
        for b in books:
            rate = rates.get(b.currency)
            if rate is None:
                continue
            group = sums[b.trading]
            group[0] += 1
            group[1] += b.cash * rate
            group[2] += b.total_value * rate

        def view(g: list[float]) -> TotalsSplitView:
            return TotalsSplitView(portfolios=int(g[0]), cash=g[1], total_value=g[2])

        return SplitTotals(
            currency=target,
            paper=view(sums["paper"]),
            live=view(sums["live"]),
            fx_missing=sorted(currencies - set(rates)),
            fx_date=today,
            fx_stale_day=fx.stale if fx else None,
            rates=rates,
        )

    def current(self, portfolio_id: str = DEFAULT_PORTFOLIO_ID) -> PortfolioView:
        """One portfolio's book (default: the default portfolio). Callers
        resolve ``portfolio_id`` through ``accounts.owned_portfolio`` first."""
        with self._ctx.state() as state:
            where, params = ledger_filter(state, "portfolio_snapshots", portfolio_id)
            rows = state.sql(
                f"SELECT * FROM portfolio_snapshots WHERE {where} ORDER BY id DESC LIMIT 1",
                params,
            )
            stamp = BookStamps(state, self._ctx.settings).get(portfolio_id).fields()
            whole_only = _whole_shares_only(state, portfolio_id)
        if not rows:
            cash = self._starting_cash(portfolio_id)
            empty = PortfolioView(
                taken_at=None,
                tick_id=None,
                cash=cash,
                positions=[],
                positions_value=0.0,
                total_value=cash,
                snapshot_total_value=None,
                **stamp,
            )
            return self._with_base(empty, portfolio_id)
        row = rows[0]
        holdings: dict[str, float] = json.loads(row["positions_json"])
        marks = HeldMarks({}, {}, {})
        if holdings:
            with self._ctx.lake() as lake:
                marks = self.held_marks(lake, list(holdings))
        latest, currencies, multipliers = marks.closes, marks.currencies, marks.multipliers
        costs = self._average_costs(portfolio_id)
        stocks = [t for t in holdings if not is_option_id(t)]
        gone = self._not_trading({t: latest[t][1] for t in stocks if t in latest})
        cash = float(row["cash"])

        positions: list[PositionView] = []
        for ticker in sorted(holdings):
            qty = float(holdings[ticker])
            price, price_date = latest.get(ticker, (None, None))
            positions.append(
                _position(
                    ticker,
                    qty,
                    price,
                    price_date,
                    costs.get(ticker),
                    currencies.get(ticker),
                    multipliers.get(ticker, 1.0),
                    gone.get(ticker),
                )
            )
        positions_value = sum(p.market_value or 0.0 for p in positions)
        total = cash + positions_value
        if whole_only:
            long = {t: q for t in stocks if (q := float(holdings[t])) > 0}
            parts = fractions_below_one(long, set(long))
            for p in positions:
                p.sell_at_broker = parts.get(p.ticker)
        held_currencies = {currencies.get(t) for t in holdings}
        view = PortfolioView(
            currency=_single(held_currencies) or DEFAULT_CURRENCY,
            cost_basis=sum(p.cost_basis or 0.0 for p in positions),
            unrealized_pnl=sum(p.unrealized_pnl or 0.0 for p in positions),
            taken_at=datetime.fromisoformat(row["taken_at"]),
            tick_id=row["tick_id"],
            cash=cash,
            positions=positions,
            positions_value=positions_value,
            total_value=total,
            snapshot_total_value=float(row["total_value"]),
            **stamp,
        )
        return self._with_base(view, portfolio_id)

    def _starting_cash(self, portfolio_id: str) -> float:
        """The cash a portfolio starts with, as its first tick seeds it: its
        own, else the install's default."""
        with self._ctx.state() as state:
            rows = state.sql("SELECT initial_cash FROM portfolios WHERE id = ?", [portfolio_id])
        own = rows[0]["initial_cash"] if rows else None
        return float(self._ctx.settings.production.initial_cash if own is None else own)

    def base_currency(self, portfolio_id: str) -> str:
        """The portfolio's base (reporting) currency, USD when unknown."""
        with self._ctx.state() as state:
            rows = state.sql("SELECT base_currency FROM portfolios WHERE id = ?", [portfolio_id])
        return str(rows[0]["base_currency"]).upper() if rows else DEFAULT_CURRENCY

    def _with_base(self, view: PortfolioView, portfolio_id: str) -> PortfolioView:
        """Fill the base-currency fields (roadmap 20.5). Cash is taken as
        already in the base currency. An instrument with no currency in the
        lake is taken to trade in the base currency. Each position converts
        at the FX rate of its price date; a currency with no rate is listed
        in ``fx_missing`` and leaves the base totals null (never guessed).
        Weights are shares of the value that could be converted."""
        from stonks.fx import RatesUsed, load_fx_rates

        base = self.base_currency(portfolio_id)
        view.base_currency = base
        # Report in the base currency unless every holding shares another
        # one: an empty book, unknown or mixed currencies never read as USD.
        view.currency = _single({p.currency or base for p in view.positions}) or base
        needed = {p.currency for p in view.positions if p.currency and p.currency != base}
        fx = None
        if needed:
            with self._ctx.lake() as lake:
                fx = RatesUsed(load_fx_rates(lake, {*needed, base}))
        missing: set[str] = set()
        total = 0.0
        for p in view.positions:
            if p.market_value is None:
                continue
            ccy = p.currency or base
            day = p.price_date or datetime.now(UTC).date()
            value = (
                p.market_value
                if ccy == base or fx is None
                else fx.convert(p.market_value, ccy, base, day)
            )
            if value is None:
                missing.add(ccy)
                continue
            p.market_value_base = value
            total += value
        view.fx_missing = sorted(missing)
        view.fx_stale_day = fx.stale if fx else None
        worth = view.cash + total
        for p in view.positions:
            if p.market_value_base is not None and worth:
                p.weight = p.market_value_base / worth
        if not missing:
            view.positions_value_base = total
            view.total_value_base = worth
        return view

    def snapshots(
        self, *, limit: int, offset: int, portfolio_id: str = DEFAULT_PORTFOLIO_ID
    ) -> Page[SnapshotView]:
        with self._ctx.state() as state:
            where, params = ledger_filter(state, "portfolio_snapshots", portfolio_id)
            total = int(
                state.sql(f"SELECT COUNT(*) FROM portfolio_snapshots WHERE {where}", params)[0][0]
            )
            rows = state.sql(
                f"SELECT * FROM portfolio_snapshots WHERE {where}"
                " ORDER BY id DESC LIMIT ? OFFSET ?",
                [*params, limit, offset],
            )
            stamp = BookStamps(state, self._ctx.settings).get(portfolio_id).fields()
            currency = book_currency(self._ctx, state, portfolio_id) if rows else None
        items = [
            SnapshotView(
                id=r["id"],
                tick_id=r["tick_id"],
                taken_at=datetime.fromisoformat(r["taken_at"]),
                as_of=_snapshot_day(r),
                cash=float(r["cash"]),
                positions=json.loads(r["positions_json"]),
                total_value=float(r["total_value"]),
                currency=currency,
                **stamp,
            )
            for r in rows
        ]
        return Page[SnapshotView](items=items, total=total, limit=limit, offset=offset)

    def _average_costs(self, portfolio_id: str) -> dict[str, float]:
        with self._ctx.state() as state:
            where, params = ledger_filter(state, "fills", portfolio_id, alias="f")
            rows = state.sql(
                f"""
                SELECT f.id, f.ticker, {AS_TRADED}, f.fee, f.filled_at, o.side
                  FROM fills f JOIN orders o ON o.client_id = f.order_client_id
                 WHERE {where}{own_fills(state, portfolio_id)}
                 ORDER BY f.filled_at, f.id
                """,
                params,
            )
            # the splits the book went through, so the average follows the shares
            split_rows = state.sql(
                "SELECT ticker, ex_date, value FROM corporate_action_ledger"
                " WHERE portfolio_id = ? AND kind = 'split' ORDER BY ex_date",
                [portfolio_id],
            )
            settled = settled_fills(state, portfolio_id)
        book = InstrumentBook()
        return average_costs(
            (
                FillLot(
                    ticker=r["ticker"],
                    quantity=float(r["quantity"]) * (1 if r["side"] == "buy" else -1),
                    price=float(r["price"]),
                    fee=float(r["fee"] or 0.0),
                    day=datetime.fromisoformat(str(r["filled_at"])).date(),
                    multiplier=book.multiplier(str(r["ticker"])),
                    fill_id=int(r["id"]),
                    settles_into=settled.get(int(r["id"])),
                )
                for r in rows
            ),
            [
                SplitEvent(
                    r["ticker"], date.fromisoformat(str(r["ex_date"])[:10]), float(r["value"])
                )
                for r in split_rows
            ],
        )

    def ticker_currencies(self, tickers: list[str]) -> dict[str, str]:
        """Each ticker's currency in its major unit (``GBP`` for a London
        stock the lake quotes in pence), as :meth:`latest_closes` prices it."""
        if not tickers:
            return {}
        with self._ctx.lake() as lake:
            return instrument_currencies(lake, tickers)

    def held_marks(self, lake: DuckDBLake, tickers: Sequence[str]) -> HeldMarks:
        """What values ``tickers``, stocks and options alike, from one open
        lake: one book's holdings, or those of many books together."""
        options = [t for t in tickers if is_option_id(t)]
        stocks = [t for t in tickers if not is_option_id(t)]
        units = money_units(lake, stocks) if stocks else MoneyUnits()
        found = HeldMarks(
            closes={
                t: (m.price, m.day) for t, m in latest_marks(lake, stocks, units=units).items()
            },
            currencies=dict(units.currencies),
            multipliers={},
        )
        if options:
            marks, multipliers, currencies = self._option_marks(lake, options)
            found.closes.update(marks)
            found.currencies.update(currencies)
            found.multipliers.update(multipliers)
        return found

    def _option_marks(
        self, lake: DuckDBLake, contract_ids: list[str]
    ) -> tuple[dict[str, tuple[float, date]], dict[str, float], dict[str, str]]:
        """Each held option's latest quote mark (the mid, else the last trade)
        per share with its day, its multiplier and its currency. The
        multiplier comes from ``option_contracts`` when the lake knows the
        contract, else from the id; an unquoted contract stays unpriced."""
        multipliers = {cid: InstrumentBook().multiplier(cid) for cid in contract_ids}
        currencies: dict[str, str] = {}
        contracts = lake.sql(
            "SELECT contract_id, multiplier, currency FROM option_contracts"
            " WHERE contract_id = ANY(?)",
            [contract_ids],
        )
        marks = option_marks(lake, contract_ids)
        for r in contracts.to_dict("records"):
            multipliers[str(r["contract_id"])] = float(r["multiplier"])
            if r["currency"]:
                currencies[str(r["contract_id"])] = str(r["currency"]).upper()
        return marks, multipliers, currencies

    def _not_trading(self, last_dates: dict[str, date]) -> dict[str, NotTradingReason]:
        """The holdings that no longer trade (REQ-LEAD-BRK-14). A read that
        fails leaves the label out, never the portfolio."""
        if not last_dates:
            return {}
        today = SYSTEM_CLOCK.now().date()
        try:
            with self._ctx.lake() as lake:
                daily = fetched_every_evening(lake, self._ctx.settings.production.universe, today)
                found = find_not_trading(
                    lake, last_dates, today, daily=daily, last_dates=last_dates
                )
        except Exception as exc:
            _log.warning("portfolio.not_trading_unreadable", error=str(exc))
            return {}
        return {t: n.reason for t, n in found.items()}

    def latest_closes(self, tickers: list[str]) -> dict[str, tuple[float, date]]:
        """The latest close per ticker in the major currency unit: the
        ledger's average cost is in pounds, so a pence close would be 100
        times too high."""
        if not tickers:
            return {}
        with self._ctx.lake() as lake:
            return {t: (m.price, m.day) for t, m in latest_marks(lake, tickers).items()}


def _position(
    ticker: str,
    qty: float,
    price: float | None,
    price_date: date | None,
    avg_cost: float | None,
    currency: str | None,
    multiplier: float = 1.0,
    not_trading: NotTradingReason | None = None,
) -> PositionView:
    units = qty * multiplier
    cost_basis = None if avg_cost is None else avg_cost * units
    pnl = pnl_pct = None
    if avg_cost is not None and price is not None:
        pnl = (price - avg_cost) * units
        pnl_pct = pnl / abs(cost_basis) if cost_basis else None
    return PositionView(
        ticker=ticker,
        quantity=qty,
        price=price,
        price_date=price_date,
        market_value=None if price is None else units * price,
        weight=None,
        multiplier=multiplier,
        currency=currency,
        avg_cost=avg_cost,
        cost_basis=cost_basis,
        unrealized_pnl=pnl,
        unrealized_pnl_pct=pnl_pct,
        not_trading=not_trading,
    )


def _whole_shares_only(state: Any, portfolio_id: str) -> bool:
    """The portfolio is linked to a broker whose API sells whole shares only."""
    rows = state.sql(
        "SELECT c.provider FROM portfolios p JOIN broker_connections c"
        " ON c.id = p.broker_connection_id WHERE p.id = ?",
        [portfolio_id],
    )
    if not rows:
        return False
    from stonks.connections.registry import provider_classes

    cls = provider_classes().get(rows[0]["provider"])
    return cls is not None and cls.whole_shares_only


def _broker_syncs(state: Any, books: list[AccountPortfolio]) -> dict[str, BrokerSyncView]:
    """The freshness of each connection these books read, by connection id."""
    ids = sorted({p.broker_connection_id for p in books if p.broker_connection_id})
    if not ids:
        return {}
    config = ConnectionsConfig.load()
    now = SYSTEM_CLOCK.now()
    marks = ",".join("?" * len(ids))
    out: dict[str, BrokerSyncView] = {}
    for row in state.sql(f"SELECT * FROM broker_connections WHERE id IN ({marks})", ids):
        record = ConnectionRecord.from_row(row)
        fresh = sync_freshness(record, config, now)
        out[record.id] = BrokerSyncView(
            connection_id=record.id,
            provider=record.provider,
            state=fresh.state,
            last_sync_at=fresh.last_sync_at,  # type: ignore[arg-type]
            reason=fresh.reason,
            next_sync_at=fresh.next_sync_at,  # type: ignore[arg-type]
        )
    return out


def _following(state: Any, portfolio_ids: list[str]) -> dict[str, list[str]]:
    """Names of the strategies each book follows (enabled, trading follows)."""
    if not portfolio_ids:
        return {}
    marks = ",".join("?" * len(portfolio_ids))
    rows = state.sql(
        "SELECT portfolio_id, strategy_id FROM subscriptions"
        f" WHERE enabled = 1 AND mode != 'notify' AND portfolio_id IN ({marks})",
        portfolio_ids,
    )
    names = strategy_names(state, (str(r["strategy_id"]) for r in rows))
    out: dict[str, list[str]] = {}
    for r in rows:
        out.setdefault(str(r["portfolio_id"]), []).append(names[str(r["strategy_id"])])
    return {pid: sorted(set(found)) for pid, found in out.items()}


def _single(values: set[str | None]) -> str | None:
    """The one value every element shares, else ``None``."""
    return next(iter(values)) if len(values) == 1 else None


@dataclass(frozen=True)
class BookMoney:
    """One book's cash and value in its own currency, for the totals."""

    trading: Trading
    currency: str
    cash: float
    total_value: float


@dataclass(frozen=True)
class SplitTotals:
    currency: str
    paper: TotalsSplitView
    live: TotalsSplitView
    fx_missing: list[str]
    #: The day the rates were read for (REQ-PORT-PNL-18).
    fx_date: date | None = None
    #: The oldest rate day past its limit (REQ-BOOKS-FX-9).
    fx_stale_day: date | None = None
    #: What one unit of each book currency is worth in :attr:`currency`. A
    #: currency with no rate is left out.
    rates: Mapping[str, float] = field(default_factory=dict)


def trading_of(
    settings: Any, portfolio_id: str, kind: str, stage: LiveStage | None
) -> tuple[Trading, BrokerKind, str]:
    """Paper or live, the broker and a sentence, for one book."""
    from stonks.execution.brokers import broker_mode

    brokers = settings.brokers
    if portfolio_id == DEFAULT_PORTFOLIO_ID and brokers.kind in ("alpaca", "ibkr"):
        # the one answer the order paths use (manual orders, step-up)
        trading: Trading = "live" if broker_mode(settings) == "live" else "paper"
        return trading, brokers.kind, _default_book_detail(settings, trading)
    if kind == "broker":
        # Real money follows the stage only (docs/design/vocabulary.md).
        trading = "live" if trades_real_money(stage or DEFAULT_STAGE) else "paper"
        return (
            trading,
            "connection",
            "mirrors a broker account through its connection (read-only sync)",
        )
    return "paper", "simulated", "simulated fills on the Stonks ledger"


def _last_syncs(state: Any, connection_ids: Sequence[str | None]) -> dict[str, dict[str, Any]]:
    """The last sync of each broker connection (CHAT-GRND-20)."""
    ids = sorted({c for c in connection_ids if c})
    if not ids:
        return {}
    marks = ", ".join("?" for _ in ids)
    rows = state.sql(
        f"SELECT id, last_sync_at, last_sync_status FROM broker_connections WHERE id IN ({marks})",
        ids,
    )
    return {r[0]: {"last_sync_at": r[1], "last_sync_status": r[2]} for r in rows}


def _default_book(books: Sequence[AccountPortfolio]) -> str | None:
    """The book reads use when no portfolio is named: the default
    portfolio, else the oldest open one."""
    open_books = sorted(
        (p for p in books if p.status != "archived"),
        key=lambda p: (p.id != DEFAULT_PORTFOLIO_ID, p.created_at, p.id),
    )
    return open_books[0].id if open_books else None


def _stage_rows(state: Any, ids: list[str]) -> dict[str, LiveStage]:
    if not ids or not stages_enabled(state):
        return {}
    rows = state.sql(
        f"SELECT id, live_stage FROM portfolios WHERE id IN ({', '.join('?' * len(ids))})", ids
    )
    return {r["id"]: r["live_stage"] for r in rows if r["live_stage"] in STAGES}


def _default_book_detail(settings: Any, trading: Trading) -> str:
    """Where the default book's orders go at Alpaca or an IB Gateway."""
    brokers = settings.brokers
    if brokers.kind == "alpaca":
        return f"orders go to the Alpaca {trading} account"
    for name, gw in brokers.ibkr.gateways.items():
        if DEFAULT_PORTFOLIO_ID in gw.portfolios:
            note = " (live trading not allowed)" if gw.mode == "live" and trading == "paper" else ""
            return f"orders go to the {gw.mode} IB Gateway {name!r}{note}"
    return "no IB Gateway lists the default portfolio"


def _snapshot_day(row: Any) -> date | None:
    """The trading day of a snapshot row (``as_of``, migration 004), or None."""
    try:
        raw = row["as_of"]
    except (IndexError, KeyError):
        return None
    if not raw:
        return None
    return date.fromisoformat(str(raw)[:10])


def _stages(state: Any, books: Sequence[AccountPortfolio]) -> dict[str, LiveStage]:
    """Each book's live stage (``sim_paper`` before migration 037)."""
    return _stage_rows(state, [p.id for p in books])
